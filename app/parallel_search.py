"""Linux CUDA search actors with one shared batched inference owner."""
from __future__ import annotations

from dataclasses import dataclass
import math
import multiprocessing as mp
from multiprocessing.connection import wait as wait_connections
import os
from pathlib import Path
import sys
import time

import numpy as np
import torch

from az import Node, _predict_mixed_batch, _symmetry_permutations, searches


DEFAULT_ACTORS = 0
MAX_ACTORS = 12
MIN_POSITIONS = 64
MIN_ACTIVE_POSITIONS = 24
ENV_NAME = "QIXI_SELFPLAY_ACTORS"
CGROUP_ROOT = Path("/sys/fs/cgroup")


def configured_actors():
    """Return the explicit actor count, or None to auto-select on Linux CUDA."""
    raw = os.environ.get(ENV_NAME)
    if raw is None or not raw.strip():
        return None
    raw = raw.strip()
    try:
        count = int(raw)
    except ValueError as exc:
        raise ValueError(f"{ENV_NAME} 必须是 0 到 {MAX_ACTORS} 的整数") from exc
    if not 0 <= count <= MAX_ACTORS:
        raise ValueError(f"{ENV_NAME} 必须是 0 到 {MAX_ACTORS} 的整数")
    return count


def _cgroup_cpu_limit(root=CGROUP_ROOT):
    """Read the Linux container CPU quota, which os.cpu_count() ignores."""
    try:
        fields = (root / "cpu.max").read_text(encoding="ascii").split()
        if len(fields) >= 2 and fields[0] != "max":
            quota, period = int(fields[0]), int(fields[1])
            if quota > 0 and period > 0:
                return max(1, math.ceil(quota / period))
    except (OSError, ValueError):
        pass
    try:
        quota = int(
            (root / "cpu" / "cpu.cfs_quota_us").read_text(encoding="ascii"))
        period = int(
            (root / "cpu" / "cpu.cfs_period_us").read_text(encoding="ascii"))
        if quota > 0 and period > 0:
            return max(1, math.ceil(quota / period))
    except (OSError, ValueError):
        pass
    return None


def _affinity_cpu_count():
    affinity = getattr(os, "sched_getaffinity", None)
    if callable(affinity):
        try:
            return max(1, len(affinity(0)))
        except OSError:
            pass
    return max(1, os.cpu_count() or 2)


def available_cpu_cores():
    """Return usable CPU count without oversubscribing a cgroup quota."""
    cores = _affinity_cpu_count()
    quota = _cgroup_cpu_limit()
    return min(cores, quota) if quota is not None else cores


def recommended_actors(positions=None):
    """Choose a conservative actor count from available cores and root count."""
    cores = available_cpu_cores()
    count = min(MAX_ACTORS, max(2, cores - 2))
    if positions is not None:
        count = min(count, max(2, int(positions) // 16))
    return count


def _device(net):
    parameter = next(net.parameters(), None)
    return getattr(parameter, "device", None)


def backend_for_round(net, positions=None, inference=None):
    """Create a persistent actor pool for Linux CUDA training rounds."""
    if os.name == "nt":
        if not configured_actors():
            return None
    elif not sys.platform.startswith("linux"):
        return None
    device = _device(net)
    if getattr(device, "type", device) != "cuda":
        return None
    if positions is not None and len(positions) < MIN_POSITIONS:
        return None
    count = configured_actors()
    if count is None:
        count = recommended_actors(None if positions is None else len(positions))
    if count < 2:
        return None
    if inference is None:
        return ParallelSearchBackend(net, count)
    return ParallelSearchBackend(net, count, inference=inference)


@dataclass(slots=True)
class RootSummary:
    """The root fields consumed after one training-room search returns."""

    moves: tuple
    priors: tuple
    counts: tuple
    total: float
    count: int

    @property
    def value(self):
        return self.total / self.count if self.count else 0.0

    def candidate_stats(self):
        return [
            (int(move), float(prior), int(count))
            for move, prior, count in zip(self.moves, self.priors, self.counts)
        ]

    def visit_policy(self, cells):
        policy = np.zeros(cells, dtype=np.float32)
        for move, count in zip(self.moves, self.counts):
            if count:
                policy[int(move)] = int(count)
        total = float(policy.sum())
        if total:
            policy /= total
        return policy

    def best_move(self):
        if not self.moves:
            return None
        index = max(range(len(self.moves)),
                    key=lambda value: (self.counts[value], self.priors[value]))
        return int(self.moves[index])

    def has_children(self):
        return bool(self.moves)


def _root_summary(root):
    candidates = root.candidate_stats()
    return RootSummary(
        moves=tuple(int(move) for move, _, _ in candidates),
        priors=tuple(float(prior) for _, prior, _ in candidates),
        counts=tuple(int(count) for _, _, count in candidates),
        total=float(root.total),
        count=int(root.count),
    )


def _actor_failure(kind, exc):
    return {
        "kind": kind,
        "error": f"{type(exc).__name__}: {exc}",
    }


def _receive_reply(conn):
    reply = conn.recv()
    if reply is None or reply.get("kind") == "abort":
        return None
    if reply.get("kind") == "error":
        raise RuntimeError(reply.get("error", "搜索进程出错"))
    return reply


def _actor_main(index, conn):
    """Run tree search only, blocking once per step for shared GPU inference."""
    try:
        conn.send({"kind": "ready", "actor": index})
        while True:
            try:
                task = conn.recv()
            except EOFError:
                return
            if task is None or task.get("kind") == "abort":
                return
            if task.get("op") != "run":
                raise ValueError("未知搜索任务")
            try:
                positions = task["positions"]
                global_indices = task["globalIndices"]
                visits = task["visits"]
                exploration = task["exploration"]
                parent_estimate = task["parentEstimate"]
                symmetries = task["symmetries"]
                noise_vectors = task["noiseVectors"]
                prior_temperature = task["priorTemperature"]
                deadline = task["deadline"]
                roots = [Node(state=state) for state in positions]
                step = 0
                while True:
                    pending = []
                    paths = []
                    any_active = False
                    for local_index, (state, root) in enumerate(
                            zip(positions, roots)):
                        if root.count > visits[local_index]:
                            continue
                        any_active = True
                        first_visit = root.count == 0
                        node, path = root, [root]
                        while node.count and node.has_children():
                            move, child = node.select(
                                exploration, parent_estimate=parent_estimate)
                            if child.state is None:
                                child.state = state.play(
                                    move, record_winning=False)
                            state, node = child.state, child
                            path.append(child)
                        if state.ended:
                            paths.append((path, state.result * state.turn))
                            continue
                        size = state.size
                        board = np.asarray(
                            state.board, dtype=np.int8).reshape(-1)
                        symmetry = int(symmetries[local_index]) % 8
                        if symmetry:
                            permutation, _ = _symmetry_permutations(
                                size, symmetry)
                            board = board[permutation]
                        pending.append({
                            "positionIndex": int(global_indices[local_index]),
                            "state": state,
                            "node": node,
                            "path": path,
                            "size": size,
                            "symmetry": symmetry,
                            "firstVisit": first_visit,
                            "board": board.tobytes(),
                            "turn": int(state.turn),
                        })
                    if not any_active:
                        conn.send({
                            "kind": "done",
                            "actor": index,
                            "roots": [_root_summary(root) for root in roots],
                        })
                        break
                    if pending:
                        conn.send({
                            "kind": "step",
                            "actor": index,
                            "step": step,
                            "leaves": [
                                {
                                    "positionIndex": item["positionIndex"],
                                    "size": item["size"],
                                    "turn": item["turn"],
                                    "board": item["board"],
                                }
                                for item in pending
                            ],
                        })
                        reply = _receive_reply(conn)
                        if reply is None:
                            return
                        if "packed" in reply:
                            scores_matrix = reply["packed"][:, :-1]
                            values = reply["packed"][:, -1]
                        else:
                            scores_matrix = np.asarray(
                                reply["scores"], dtype=np.float32)
                            values = np.asarray(reply["values"], dtype=np.float32)
                        if (scores_matrix.ndim != 2
                                or len(values) != len(pending)
                                or scores_matrix.shape[0] != len(pending)):
                            raise RuntimeError("搜索推理返回数量不一致")
                        for leaf_index, item in enumerate(pending):
                            size = item["size"]
                            scores = np.array(
                                scores_matrix[leaf_index, :size * size],
                                dtype=np.float32, copy=True)
                            symmetry = item["symmetry"]
                            if symmetry:
                                _, inverse = _symmetry_permutations(
                                    size, symmetry)
                                scores = scores[inverse]
                            valid = item["state"].legal_moves
                            scores = scores[valid]
                            noise = noise_vectors[leaf_index]
                            apply_noise = item["firstVisit"] and noise is not None
                            if apply_noise:
                                scores = scores / prior_temperature
                            probs = np.exp(scores - scores.max())
                            probs /= probs.sum()
                            if apply_noise:
                                probs = (
                                    0.75 * probs
                                    + 0.25 * np.asarray(noise)
                                )
                            item["node"].expansion = (valid, probs)
                            paths.append((item["path"], float(values[leaf_index])))
                    for path, value in paths:
                        for node in reversed(path):
                            node.count += 1
                            node.total += value
                            value = -value
                    if (step >= 1 and deadline is not None
                            and time.monotonic() >= deadline):
                        conn.send({
                            "kind": "done",
                            "actor": index,
                            "roots": [_root_summary(root) for root in roots],
                        })
                        break
                    step += 1
            except BaseException as exc:
                conn.send(_actor_failure("actor-error", exc))
                return
    except (EOFError, BrokenPipeError, KeyboardInterrupt):
        return


class ParallelSearchBackend:
    """One CUDA owner plus CPU workers that each keep one pending leaf per root."""

    def __init__(self, net, actor_count, inference=None):
        if actor_count < 2 or actor_count > MAX_ACTORS:
            raise ValueError("搜索进程数无效")
        self.net = net
        self.actor_count = actor_count
        self.device = _device(net)
        self.inference = inference
        self.context = mp.get_context("spawn" if os.name == "nt" else "forkserver")
        self.connections = []
        self.processes = []
        self.started = []
        self.closed = False
        self._broken = False
        try:
            for index in range(actor_count):
                parent_conn, child_conn = self.context.Pipe(duplex=True)
                process = self.context.Process(
                    target=_actor_main,
                    args=(index, child_conn),
                    name=f"qixi-search-{index}",
                    daemon=True,
                )
                self.connections.append(parent_conn)
                self.processes.append(process)
                process.start()
                child_conn.close()
                self.started.append(process)
            self._conn_to_actor = {
                conn: index for index, conn in enumerate(self.connections)
            }
            self._wait_ready(timeout=60 if os.name == "nt" else 15)
        except BaseException:
            self.close()
            raise

    def _wait_ready(self, timeout=15):
        remaining = set(range(self.actor_count))
        deadline = time.monotonic() + timeout
        while remaining:
            wait = min(0.25, max(0.0, deadline - time.monotonic()))
            ready = wait_connections(
                [self.connections[index] for index in sorted(remaining)],
                timeout=wait,
            )
            if not ready:
                if time.monotonic() >= deadline:
                    raise RuntimeError("搜索进程响应超时")
                continue
            for conn in ready:
                actor = self._conn_to_actor[conn]
                try:
                    message = conn.recv()
                except EOFError as exc:
                    raise RuntimeError("搜索进程启动失败") from exc
                if message.get("kind") == "actor-error":
                    raise RuntimeError(message["error"])
                if (message.get("kind") != "ready"
                        or message.get("actor") != actor):
                    raise RuntimeError("搜索进程握手无效")
                remaining.remove(actor)

    def _abort_workers(self):
        for conn in self.connections:
            try:
                conn.send({"kind": "abort"})
            except (BrokenPipeError, EOFError, OSError):
                pass

    @torch.inference_mode()
    def _predict(self, leaves):
        if not leaves:
            return []
        count = len(leaves)
        sizes = np.fromiter(
            (int(item["size"]) for item in leaves),
            dtype=np.intp, count=count,
        )
        max_size = int(sizes.max())
        compact = all("board" in item for item in leaves)
        uniform = bool(np.all(sizes == max_size))
        inputs = np.zeros((count, 3, max_size, max_size), dtype=np.float32)
        masks = None if uniform else np.zeros(
            (count, 1, max_size, max_size), dtype=np.float32)
        if compact:
            for size in np.unique(sizes):
                indices = np.flatnonzero(sizes == size)
                boards = np.frombuffer(
                    b"".join(leaves[int(index)]["board"] for index in indices),
                    dtype=np.int8,
                ).reshape(len(indices), size * size)
                turns = np.fromiter(
                    (int(leaves[int(index)]["turn"]) for index in indices),
                    dtype=np.int8, count=len(indices),
                )[:, None]
                inputs[indices, 0, :size, :size] = (
                    boards == turns).reshape(-1, size, size)
                inputs[indices, 1, :size, :size] = (
                    boards == -turns).reshape(-1, size, size)
                inputs[indices, 2, :size, :size] = (
                    turns == 1).reshape(-1, 1, 1)
                if masks is not None:
                    masks[indices, 0, :size, :size] = 1.0
        else:
            for index, item in enumerate(leaves):
                size = int(item["size"])
                inputs[index, :, :size, :size] = item["planes"]
                if masks is not None:
                    masks[index, 0, :size, :size] = 1.0
        inference = getattr(self, "inference", None)
        if inference is not None:
            logits, values = inference.predict(
                inputs, sizes, max_size, masks)
        else:
            logits, values = _predict_mixed_batch(
                self.net, inputs, sizes, max_size, self.device, masks)
        predictions = []
        for index, (item, scores, value) in enumerate(
                zip(leaves, logits, values)):
            size = int(item["size"])
            predictions.append({
                "scores": np.asarray(scores).reshape(
                    max_size, max_size)[:size, :size].reshape(-1),
                "value": float(value),
                "size": size,
            })
        return predictions

    def search(self, positions, visits, rng=None, *, max_time=0,
               exploration=1.5, cancelled=None, prior_temperature=1.0,
               noise_total=None, parent_estimate=False, symmetries=None,
               noise_mask=None):
        if self.closed or self._broken:
            raise RuntimeError("搜索进程池已关闭")
        count = len(positions)
        if isinstance(visits, dict):
            visit_values = [int(visits[state.size]) for state in positions]
        elif isinstance(visits, (int, np.integer)):
            visit_values = [int(visits)] * count
        else:
            visit_values = [int(value) for value in visits]
            if len(visit_values) != count:
                raise ValueError("访问次数数量与棋盘数量不一致")
        if count < MIN_ACTIVE_POSITIONS:
            return searches(
                self.net, positions, visits, rng, max_time=max_time,
                exploration=exploration, cancelled=cancelled,
                prior_temperature=prior_temperature, noise_total=noise_total,
                parent_estimate=parent_estimate, symmetries=symmetries,
                noise_mask=noise_mask, inference=getattr(self, "inference", None),
            )
        symmetry_values = (
            [int(value) % 8 for value in symmetries]
            if symmetries is not None else [0] * count
        )
        if len(symmetry_values) != count:
            raise ValueError("对称采样数量与棋盘数量不一致")
        noise_vectors = [None] * count
        if rng is not None:
            for index, state in enumerate(positions):
                if noise_mask is not None and not noise_mask[index]:
                    continue
                legal = state.legal_moves
                alpha = (
                    noise_total / len(legal) if noise_total else 0.3)
                noise_vectors[index] = rng.dirichlet(
                    np.full(len(legal), alpha))
        actor_count = min(self.actor_count, count)
        order = sorted(
            range(count),
            key=lambda index: (
                -(visit_values[index] + 1) * positions[index].size
                * positions[index].size,
                index,
            ),
        )
        sections = [[] for _ in range(actor_count)]
        loads = [0] * actor_count
        for index in order:
            actor = min(
                range(actor_count), key=lambda item: (loads[item], item))
            sections[actor].append(index)
            loads[actor] += (
                (visit_values[index] + 1)
                * positions[index].size
                * positions[index].size
            )
        active = set(range(actor_count))
        deadline = time.monotonic() + max_time if max_time else None
        summaries = [None] * count
        try:
            for actor, indices in enumerate(sections):
                if not indices:
                    active.discard(actor)
                    continue
                self.connections[actor].send({
                    "op": "run",
                    "positions": [positions[index] for index in indices],
                    "globalIndices": [int(index) for index in indices],
                    "visits": [visit_values[index] for index in indices],
                    "symmetries": [symmetry_values[index] for index in indices],
                    "noiseVectors": [noise_vectors[index] for index in indices],
                    "exploration": exploration,
                    "priorTemperature": prior_temperature,
                    "parentEstimate": parent_estimate,
                    "deadline": deadline,
                })
            while active:
                if cancelled and cancelled():
                    raise RuntimeError("模型任务已停止")
                waiting = set(active)
                messages = {}
                while waiting:
                    if cancelled and cancelled():
                        raise RuntimeError("模型任务已停止")
                    timeout = 0.2
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise RuntimeError("搜索达到时间上限")
                        timeout = min(timeout, remaining)
                    ready = wait_connections(
                        [self.connections[actor] for actor in sorted(waiting)],
                        timeout=timeout,
                    )
                    if not ready:
                        if deadline is not None and time.monotonic() >= deadline:
                            raise RuntimeError("搜索达到时间上限")
                        continue
                    for conn in ready:
                        actor = self._conn_to_actor[conn]
                        try:
                            message = conn.recv()
                        except EOFError as exc:
                            raise RuntimeError("搜索进程已退出") from exc
                        kind = message.get("kind")
                        if kind == "actor-error":
                            raise RuntimeError(
                                message.get("error", "搜索进程出错"))
                        if kind == "done":
                            roots = message.get("roots") or []
                            indices = sections[actor]
                            if len(roots) != len(indices):
                                raise RuntimeError("搜索进程返回根节点数量不一致")
                            for index, root in zip(indices, roots):
                                summaries[index] = root
                            active.discard(actor)
                        elif kind == "step":
                            messages[actor] = message
                        else:
                            raise RuntimeError(
                                f"搜索进程返回未知消息: {kind}")
                        waiting.discard(actor)
                if not messages:
                    continue
                ordered = []
                for actor in sorted(messages):
                    for local_index, leaf in enumerate(
                            messages[actor].get("leaves", [])):
                        ordered.append((
                            int(leaf["positionIndex"]),
                            actor,
                            local_index,
                            leaf,
                        ))
                ordered.sort(key=lambda item: item[0])
                leaves = [item[3] for item in ordered]
                if leaves and hasattr(getattr(self, "inference", None), "predict_compact"):
                    packed = self.inference.predict_compact(leaves)
                    indices_by_actor = {a: [0] * len(msg["leaves"]) for a, msg in messages.items()}
                    for row, (_, actor, local_index, _) in enumerate(ordered):
                        indices_by_actor[actor][local_index] = row
                    for actor, indices in indices_by_actor.items():
                        self.connections[actor].send({"kind": "prediction", "packed": packed[indices]})
                    continue
                predictions = self._predict(leaves)
                if len(predictions) != len(leaves):
                    raise RuntimeError("搜索推理返回数量不一致")
                actor_predictions = {
                    actor: [None] * len(messages[actor].get("leaves", []))
                    for actor in messages
                }
                for (_, actor, local_index, _), prediction in zip(
                        ordered, predictions):
                    actor_predictions[actor][local_index] = prediction
                for actor in sorted(messages):
                    predictions_for_actor = actor_predictions[actor]
                    max_leaf_size = max(
                        int(prediction["size"])
                        for prediction in predictions_for_actor
                    )
                    scores = np.zeros(
                        (
                            len(predictions_for_actor),
                            max_leaf_size * max_leaf_size,
                        ),
                        dtype=np.float32,
                    )
                    values = np.empty(
                        len(predictions_for_actor), dtype=np.float32)
                    for row, prediction in enumerate(predictions_for_actor):
                        size = int(prediction["size"])
                        scores[row, :size * size] = np.asarray(
                            prediction["scores"], dtype=np.float32)
                        values[row] = float(prediction["value"])
                    self.connections[actor].send({
                        "kind": "prediction",
                        "maxSize": max_leaf_size,
                        "scores": scores,
                        "values": values,
                    })
            if any(summary is None for summary in summaries):
                raise RuntimeError("搜索进程返回根节点数量不一致")
            return summaries
        except BaseException:
            self._broken = True
            self._abort_workers()
            raise

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._abort_workers()
        for conn in self.connections:
            try:
                conn.close()
            except OSError:
                pass
        for process in self.started:
            process.join(timeout=2)
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False
