"""Bounded local self-play training, independent of the active game and its models."""
from datetime import datetime, timezone
from heapq import nlargest
import json
import math
from pathlib import Path
import re
import subprocess
import threading
import time
from uuid import uuid4

import numpy as np
import torch
from torch.nn import functional as F

from az import Network, encode, searches
from compute_metrics import ComputeMetrics
from rules import CELLS, Position, RULES


MAX_ROUNDS = 20
GAMES = 4
VISITS = 8
OUTPUT = Path(__file__).resolve().parent / "runs" / "local-training"
OUTPUT_RELATIVE = "app/runs/local-training/"
REPORT_NAME = re.compile(r"(\d{14})-([a-f0-9]{12})-result\.json")
CHECKPOINT_NAME = re.compile(r"[a-f0-9]{12}-latest\.pt")
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
REPORT_LIMIT = 30
REPORT_BYTES = 16384


def _is_link(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _clean_report(data, name):
    """Select only the known fields; never trust paths from the stored JSON."""
    stamp, run_id = REPORT_NAME.fullmatch(name).groups()
    if not isinstance(data, dict) or data.get("id") != run_id:
        raise ValueError("Invalid report ID")
    start, finish = (datetime.strptime(data[key], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                     for key in ("startedAt", "finishedAt"))
    if finish < start or finish.strftime("%Y%m%d%H%M%S") != stamp:
        raise ValueError("Invalid report timestamp")

    def bounded(value, lo, hi):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError("Invalid report count")
        return value

    status = data["status"]
    if status not in ("finished", "cancelled", "failed"):
        raise ValueError("Invalid report status")
    rounds = bounded(data["rounds"], 1, MAX_ROUNDS)
    elapsed = bounded(data["elapsed"], 0, 366 * 86400)
    metrics = data["metrics"]
    if not isinstance(metrics, list) or len(metrics) > rounds:
        raise ValueError("Invalid report metrics")
    cleaned = []
    for index, row in enumerate(metrics, 1):
        bounded(row["round"], index, index)
        policy, value = row["policy"], row["value"]
        if not all(type(n) in (int, float) and 0 <= n <= 1e9 and math.isfinite(n) for n in (policy, value)):
            raise ValueError("Invalid report loss")
        cleaned.append({"round": index, "policy": policy, "value": value})
    count = len(cleaned)
    if status == "finished" and count != rounds:
        raise ValueError("Incomplete finished report")

    location, compute, checkpoint = (data[key] for key in ("location", "compute", "checkpoint"))
    if (location not in ("local", "remote") or
            (location == "local" and compute != "本机") or
            (location == "remote" and (not isinstance(compute, str) or not ALIAS.fullmatch(compute)))):
        raise ValueError("Invalid compute location")
    if checkpoint:
        if (not isinstance(checkpoint, str) or not checkpoint.startswith(OUTPUT_RELATIVE)
                or not CHECKPOINT_NAME.fullmatch(checkpoint[len(OUTPUT_RELATIVE):])
                or (location == "local" and checkpoint != f"{OUTPUT_RELATIVE}{run_id}-latest.pt")):
            raise ValueError("Invalid checkpoint")
    elif checkpoint != "":
        raise ValueError("Invalid checkpoint")

    return {"id": run_id, "startedAt": data["startedAt"], "finishedAt": data["finishedAt"], "status": status,
            "rounds": rounds, "completedRounds": count, "games": bounded(data["games"], 0, count * GAMES),
            "samples": bounded(data["samples"], 0, count * GAMES * CELLS), "metrics": cleaned,
            "elapsed": elapsed, "compute": compute, "location": location, "checkpoint": checkpoint,
            "manifest": f"{OUTPUT_RELATIVE}{name}"}


class Training:
    def __init__(self, output=OUTPUT, device="cpu"):
        self.output = Path(output)
        self.device = torch.device(device)
        self.remote = None
        self.host_metrics = None
        self.process = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.closed = False
        self.state = {"phase": "idle", "rounds": 0, "games": 0, "samples": 0, "metrics": [],
                      "board": [], "last": None, "checkpoint": "", "elapsed": 0, "learning": None, "learner": None}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _update(self, **changes):
        with self.lock:
            self.state.update(changes)

    def _learning(self, **changes):
        with self.lock:
            self.state["learning"] = {**(self.state["learning"] or {}), **changes}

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
                          "checkpoint": "", "elapsed": 0,
                          "learning": {"stage": "prepare", "round": 1}, "learner": None}
            remote = self.remote
            self.run_id = uuid4().hex[:12]
            self.state["runId"] = self.run_id
            self.host_metrics = ComputeMetrics(remote=remote, run_id=self.run_id, idle_timeout=5)
            self.started_at = datetime.now(timezone.utc)
            self.remote_run = remote is not None
            self.state["compute"] = remote.alias if remote else "本机"
            target, args = (self._run_remote, (rounds, remote)) if remote else (self._run, (rounds,))
            worker = threading.Thread(target=target, args=args, daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self._finish_locked("failed")
        return self.snapshot()

    def reports(self):
        """Return recent validated reports, without accepting a filename from the UI."""
        try:
            if _is_link(self.output):
                return []
            root = self.output.resolve(strict=True)
            matches = (p for p in root.iterdir() if REPORT_NAME.fullmatch(p.name))
            paths = nlargest(REPORT_LIMIT * 2, matches, key=lambda p: p.name)
        except OSError:
            return []
        reports = []
        for path in paths:
            try:
                if _is_link(path) or not path.is_file():
                    continue
                with path.open("rb") as file:
                    raw = file.read(REPORT_BYTES + 1)
                if len(raw) > REPORT_BYTES:
                    continue
                reports.append(_clean_report(json.loads(raw), path.name))
            except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
                continue
            if len(reports) >= REPORT_LIMIT:
                break
        return reports

    def _finish_locked(self, status, **changes):
        if self.host_metrics:
            self.host_metrics.close(wait=False)
            self.host_metrics = None
        self.state.update(phase=status, **changes)
        finish = max(datetime.now(timezone.utc), self.started_at)
        name = f"{finish:%Y%m%d%H%M%S}-{self.run_id}-result.json"
        path = self.output / name
        temporary = path.with_suffix(".tmp")
        checkpoint = self.state["checkpoint"].removeprefix("远程：")
        report = {key: self.state[key] for key in ("rounds", "games", "samples", "metrics", "elapsed", "compute")}
        report.update(id=self.run_id, startedAt=self.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      finishedAt=finish.strftime("%Y-%m-%dT%H:%M:%SZ"), status=status,
                      location="remote" if self.remote_run else "local", checkpoint=checkpoint)
        created = False
        try:
            report = _clean_report(report, name)
            self.output.mkdir(parents=True, exist_ok=True)
            if _is_link(self.output):
                raise OSError("Unsupported result location")
            with temporary.open("x", encoding="utf-8") as file:
                created = True
                json.dump(report, file, ensure_ascii=False, allow_nan=False)
            temporary.replace(path)
        except (OSError, ValueError, KeyError, TypeError):
            self.state["reportError"] = "训练结果记录未能保存。请检查训练输出目录。"
        finally:
            try:
                if created:
                    temporary.unlink(missing_ok=True)
            except OSError:
                pass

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
            if self.host_metrics:
                self.host_metrics.close(wait=False)
            self.cancel.set()
            process = self.process
        if process is not None:
            self._kill_if_running(process)

    def _run_remote(self, rounds, remote):
        from remote_compute import clean_training_snapshot

        process = None
        started = time.monotonic()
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
                self._finish_locked(outcome, error=error if outcome == "failed" else "",
                                    elapsed=max(self.state["elapsed"], int(time.monotonic() - started)))

    def _round_data(self, net, rng, started):
        positions = [Position() for _ in range(GAMES)]
        histories = [[] for _ in positions]
        example = None
        with self.lock:
            previous = self.state["learner"]
        round_started = time.monotonic()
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
                    ordered = sorted(root.children, key=lambda p: (-root.children[p].count,
                                                                    -root.children[p].prior, p))
                    top = ordered[:5]
                    if move not in top:
                        top = [*top[:4], move]
                    example = {
                        "move": move, "ply": len(histories[0]), "turn": position.turn,
                        "value": float(root.value), "visits": sum(child.count for child in root.children.values()),
                        "target": position.turn * positions[0].result if positions[0].ended else None,
                        "candidates": [{"move": p, "prior": float(root.children[p].prior),
                                        "visits": root.children[p].count} for p in top],
                    }
            now = time.monotonic()
            produced = sum(map(len, histories))
            selfplay_seconds = previous["selfPlaySeconds"] + (now - round_started)
            generated = previous["generatedPositions"] + produced
            with self.lock:
                self.state.update(board=list(positions[0].board), last=example["move"],
                                  elapsed=int(now - started),
                                  learning={**self.state["learning"], "example": example,
                                            "games": sum(position.ended for position in positions),
                                            "positions": produced},
                                  learner={**self.state["learner"], "generatedPositions": generated,
                                           "selfPlaySeconds": selfplay_seconds,
                                           "positionsPerSecond": generated / selfplay_seconds if selfplay_seconds else None})
        self._learning(stage="samples")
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
            self._update(learner={
                "architecture": dict(net.config), "device": next(net.parameters()).device.type,
                "learningRate": optimizer.param_groups[0]["lr"], "checkpointRound": 0,
                "updates": 0, "generatedPositions": 0, "selfPlaySeconds": 0.0,
                "positionsPerSecond": None, "latestBatch": None,
            })
            metrics = []
            sample_count = updates = 0
            for index in range(1, rounds + 1):
                self._update(board=[0] * CELLS, last=None, learning={
                    "stage": "selfplay", "round": index, "games": 0, "gameTotal": GAMES,
                    "positions": 0, "batches": 0, "batch": 0, "example": None,
                })
                data = self._round_data(net, rng, started)
                if data is None or self.cancel.is_set():
                    break
                net.train()
                policy_total, value_total = 0.0, 0.0
                groups = np.array_split(rng.permutation(len(data)), (len(data) + 63) // 64)
                endings = [result for _, _, result in data]
                targets = [endings.count(result) for result in (-1, 0, 1)]
                self._learning(stage="update", batches=len(groups), targets=targets)
                for batch, group in enumerate(groups, 1):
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
                    policy_batch, value_batch = policy_loss.item(), value_loss.item()
                    policy_total += policy_batch * len(group)
                    value_total += value_batch * len(group)
                    updates += 1
                    with self.lock:
                        self.state.update(
                            learning={**self.state["learning"], "batch": batch},
                            learner={**self.state["learner"], "updates": updates,
                                     "latestBatch": {"round": index, "batch": batch,
                                                     "policy": policy_batch, "value": value_batch}})
                if self.cancel.is_set():
                    break
                self._learning(stage="save")
                self.output.mkdir(parents=True, exist_ok=True)
                checkpoint = self.output / f"{self.run_id}-latest.pt"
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
                with self.lock:
                    self.state.update(metrics=metrics, games=index * GAMES, samples=sample_count,
                                      checkpoint=f"{OUTPUT_RELATIVE}{checkpoint.name}",
                                      elapsed=int(time.monotonic() - started),
                                      learning={**self.state["learning"], "stage": "complete"},
                                      learner={**self.state["learner"], "checkpointRound": index})
        except Exception:
            phase = "failed"
        finally:
            with self.lock:
                if phase == "finished" and len(self.state["metrics"]) < rounds:
                    phase = "cancelled"
                self._finish_locked(phase, elapsed=int(time.monotonic() - started))
