"""Bounded local self-play training, independent of the active game and its models."""
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4

import numpy as np
import torch
from torch.nn import functional as F

from az import Network, encode, searches
from rules import CELLS, Position, RULES


MAX_ROUNDS = 20
GAMES = 4
VISITS = 8
OUTPUT = Path(__file__).resolve().parent / "runs" / "local-training"


class Training:
    def __init__(self, output=OUTPUT, device="cpu"):
        self.output = output
        self.device = torch.device(device)
        self.remote = None
        self.process = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.closed = False
        self.state = {"phase": "idle", "rounds": 0, "games": 0, "samples": 0, "metrics": [],
                      "board": [], "last": None, "checkpoint": "", "elapsed": 0}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _update(self, **changes):
        with self.lock:
            self.state.update(changes)

    def set_remote(self, remote):
        with self.lock:
            self.remote = remote

    def start(self, rounds):
        if type(rounds) is not int or not 1 <= rounds <= MAX_ROUNDS:
            raise ValueError("训练轮数须为 1–20 的整数。")
        with self.lock:
            if self.closed or self.state["phase"] in ("running", "stopping"):
                raise ValueError("当前已有训练任务，或正在关闭。")
            self.cancel.clear()
            self.state = {"phase": "running", "rounds": rounds, "games": 0, "samples": 0,
                          "metrics": [], "board": [0] * CELLS, "last": None,
                          "checkpoint": "", "elapsed": 0}
            remote = self.remote
            self.state["compute"] = remote.alias if remote else "本机"
            target, args = (self._run_remote, (rounds, remote)) if remote else (self._run, (rounds,))
            worker = threading.Thread(target=target, args=args, daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self.state["phase"] = "failed"
        return self.snapshot()

    @staticmethod
    def _kill_if_running(process):
        try:
            if process.poll() is None:
                process.kill()
        except OSError:
            pass

    @classmethod
    def _signal_remote_stop(cls, process):
        try:
            process.stdin.write(b"quit\n")
            process.stdin.flush()
        except (OSError, ValueError):
            cls._kill_if_running(process)
        timer = threading.Timer(8, cls._kill_if_running, args=(process,))
        timer.daemon = True
        timer.start()

    def stop(self):
        process = None
        with self.lock:
            if self.state["phase"] == "running":
                self.state["phase"] = "stopping"
                self.cancel.set()
                process = self.process
        if process is not None:
            self._signal_remote_stop(process)
        return self.snapshot()

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel.set()
            process = self.process
        if process is not None:
            self._kill_if_running(process)

    def _run_remote(self, rounds, remote):
        from remote_compute import clean_training_snapshot

        process = None
        outcome = "failed"
        error = "远程训练未完成。请检查 SSH 别名、远程环境和工作进程。"
        try:
            process = remote.training(rounds)
            with self.lock:
                self.process = process
                cancelled = self.cancel.is_set()
            if cancelled:
                self._signal_remote_stop(process)
            while line := process.stdout.readline(65537):
                snapshot = clean_training_snapshot(line, rounds)
                with self.lock:
                    if not self.cancel.is_set() or snapshot["phase"] not in ("running", "stopping"):
                        self.state.update(**{key: value for key, value in snapshot.items() if key != "phase"})
                if snapshot["phase"] in ("finished", "cancelled", "failed"):
                    outcome = snapshot["phase"]
                    if process.wait(timeout=10) != 0:
                        outcome = "failed"
                    break
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            outcome = "failed"
        finally:
            if process is not None:
                self._kill_if_running(process)
                process.wait()
                process.stdout.close()
                process.stdin.close()
            with self.lock:
                self.process = None
                if self.cancel.is_set() and outcome == "failed":
                    outcome = "cancelled"
                self.state.update(phase=outcome, error=error if outcome == "failed" else "")

    def _round_data(self, net, rng, started):
        positions = [Position() for _ in range(GAMES)]
        histories = [[] for _ in positions]
        net.eval()
        while not all(position.ended for position in positions):
            if self.cancel.is_set():
                return None
            active = [i for i, position in enumerate(positions) if not position.ended]
            roots = searches(net, [positions[i] for i in active], VISITS, rng)
            for i, root in zip(active, roots):
                position = positions[i]
                policy = np.zeros(CELLS, dtype=np.float32)
                for move, child in root.children.items():
                    policy[move] = child.count
                policy /= policy.sum()
                move = int(rng.choice(CELLS, p=policy))
                histories[i].append((encode(position), policy, position.turn))
                positions[i] = position.play(move)
                if i == 0:
                    self._update(board=list(positions[i].board), last=move,
                                 elapsed=int(time.monotonic() - started))
        return [(board, policy, turn * final.result)
                for final, history in zip(positions, histories)
                for board, policy, turn in history]

    def _run(self, rounds):
        started = time.monotonic()
        phase = "finished"
        try:
            rng = np.random.default_rng()
            net = Network(width=32, blocks=2).to(self.device)
            optimizer = torch.optim.AdamW(net.parameters(), lr=0.002)
            run_id = uuid4().hex[:12]
            metrics = []
            sample_count = 0
            for index in range(1, rounds + 1):
                data = self._round_data(net, rng, started)
                if data is None or self.cancel.is_set():
                    break
                net.train()
                policy_total, value_total = 0.0, 0.0
                for group in np.array_split(rng.permutation(len(data)), (len(data) + 63) // 64):
                    if self.cancel.is_set():
                        break
                    boards, policies, results = zip(*(data[i] for i in group))
                    logits, values = net(torch.from_numpy(np.stack(boards)).to(self.device))
                    policy_loss = -(torch.from_numpy(np.stack(policies)).to(self.device) * logits.log_softmax(1)).sum(1).mean()
                    value_loss = F.mse_loss(values, torch.tensor(results, dtype=torch.float32, device=self.device))
                    loss = policy_loss + value_loss
                    if not torch.isfinite(loss).item():
                        raise ValueError("Non-finite training loss")
                    optimizer.zero_grad()
                    loss.backward()
                    optimizer.step()
                    policy_total += policy_loss.item() * len(group)
                    value_total += value_loss.item() * len(group)
                if self.cancel.is_set():
                    break
                self.output.mkdir(parents=True, exist_ok=True)
                checkpoint = self.output / f"{run_id}-latest.pt"
                temporary = checkpoint.with_suffix(".tmp")
                try:
                    torch.save({"rules": RULES["gomoku"], "config": net.config,
                                "weights": {name: tensor.cpu() for name, tensor in net.state_dict().items()},
                                "round": index}, temporary)
                    temporary.replace(checkpoint)
                finally:
                    temporary.unlink(missing_ok=True)
                metrics = [*metrics, {"round": index, "policy": policy_total / len(data),
                                      "value": value_total / len(data)}]
                sample_count += len(data)
                self._update(metrics=metrics, games=index * GAMES, samples=sample_count,
                             checkpoint=f"app/runs/local-training/{checkpoint.name}",
                             elapsed=int(time.monotonic() - started))
        except Exception:
            phase = "failed"
        finally:
            with self.lock:
                if phase == "finished" and len(self.state["metrics"]) < rounds:
                    phase = "cancelled"
                self.state.update(phase=phase, elapsed=int(time.monotonic() - started))
