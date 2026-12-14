"""Benchmark the opt-in mixed-size parallel search on a fixed sample set."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import statistics
import sys
import time

import numpy as np
import torch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from az import (  # noqa: E402
    load_net,
    prepare_training_inference,
    searches,
    training_inference_label,
)
from parallel_search import ParallelSearchBackend  # noqa: E402
from rules import Position  # noqa: E402
import training_profile  # noqa: E402


@dataclass(slots=True)
class CaseResult:
    seconds: list[float]
    roots: list

    @property
    def median_seconds(self):
        return statistics.median(self.seconds)


def load_positions(path, per_size, counts=None):
    payload = torch.load(path, map_location="cpu", weights_only=False)
    samples = payload.get("samples", {})
    positions = []
    source = {}
    for size in sorted(int(value) for value in samples):
        target = per_size if counts is None else int(counts.get(size, 0))
        if target <= 0:
            continue
        rows = samples.get(size, samples.get(str(size), []))
        accepted = 0
        for index, (planes, _, turn) in enumerate(rows):
            board = (
                np.asarray(planes[0], dtype=np.int8)
                - np.asarray(planes[1], dtype=np.int8)
            ).reshape(-1)
            position = Position(board=tuple(int(value) for value in board),
                                turn=int(turn))
            if position.ended or not position.legal_moves:
                continue
            positions.append(position)
            accepted += 1
            if accepted >= target:
                break
        if accepted < target:
            raise ValueError(f"{size} 路冻结局面不足：需要 {target}，实际 {accepted}")
        source[str(size)] = accepted
    if len({position.size for position in positions}) < 2:
        raise ValueError("基准样本必须包含多种棋盘尺寸")
    return positions, source


def run_case(net, positions, visits, repeats, actor_count=None, inference=None,
             warmup_seconds=1.0):
    backend = None
    startup = 0.0
    try:
        if actor_count is not None:
            started = time.perf_counter()
            backend = ParallelSearchBackend(net, actor_count, inference=inference)
            startup = time.perf_counter() - started
        searcher = backend.search if backend is not None else searches

        def search(rng, visit_count):
            if backend is None:
                return searcher(
                    net,
                    positions,
                    visit_count,
                    rng,
                    prior_temperature=1.2,
                    noise_total=10.83,
                    inference=inference,
                )
            return searcher(
                positions,
                visit_count,
                rng,
                prior_temperature=1.2,
                noise_total=10.83,
            )

        warmup_started = time.perf_counter()
        warmup_runs = 0
        while (warmup_runs == 0
               or time.perf_counter() - warmup_started < warmup_seconds):
            search(np.random.default_rng(7 + warmup_runs), 1)
            warmup_runs += 1
        warmup = time.perf_counter() - warmup_started
        timings = []
        roots = None
        for repeat in range(repeats):
            started = time.perf_counter()
            roots = search(
                np.random.default_rng(100 + repeat),
                visits,
            )
            timings.append(time.perf_counter() - started)
        return CaseResult(timings, roots), startup, warmup
    finally:
        if backend is not None:
            backend.close()


def compare_roots(reference, candidate, positions):
    policy_errors = []
    value_errors = []
    best_mismatches = 0
    visit_errors = []
    for expected, actual, position in zip(reference, candidate, positions):
        cells = position.size * position.size
        expected_policy = expected.visit_policy(cells)
        actual_policy = actual.visit_policy(cells)
        policy_errors.append(
            float(np.abs(expected_policy - actual_policy).max()))
        value_errors.append(abs(float(expected.value - actual.value)))
        best_mismatches += expected.best_move() != actual.best_move()
        visit_errors.append(abs(int(expected.count) - int(actual.count)))
    return {
        "policyMaxAbs": max(policy_errors, default=0.0),
        "valueMaxAbs": max(value_errors, default=0.0),
        "bestMoveMismatches": best_mismatches,
        "visitCountMaxAbs": max(visit_errors, default=0),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("samples", type=Path)
    parser.add_argument("--model", type=Path,
                        default=ROOT / "app/models/gomoku-checkpoints/round-00200.pt")
    parser.add_argument("--per-size", type=int, default=5)
    parser.add_argument("--quota", type=int, metavar="GAMES",
                        help="按真实混训配额抽取冻结局面，例如 240")
    parser.add_argument("--visits", type=int, default=32)
    parser.add_argument("--profile-visits", action="store_true",
                        help="use the real 9-to-15 GPU training visit budget")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--warmup-seconds", type=float, default=1.0,
                        help="warm the GPU clocks before each timed case")
    parser.add_argument("--actors", type=int, nargs="+", default=[2, 4])
    parser.add_argument(
        "--inference",
        choices=("baseline", "fused", "compile"),
        default="baseline",
        help="baseline keeps autocast; fused folds BN+FP16; compile enables TorchInductor",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("该基准需要 CUDA")
    counts = training_profile.quota_sizes(args.quota) if args.quota else None
    positions, source = load_positions(args.samples, args.per_size, counts)
    net, checkpoint_round = load_net(args.model, torch.device("cuda"))
    profile_visits = {
        str(size): int(round(192 + (size - 9) * (320 - 192) / 6))
        for size in range(9, 16)
    }
    visits = (
        [
            profile_visits[str(position.size)]
            for position in positions
        ]
        if args.profile_visits
        else args.visits
    )
    inference = None
    inference_startup = 0.0
    inference_backend = training_inference_label(net)
    if args.inference != "baseline":
        started = time.perf_counter()
        inference = prepare_training_inference(
            net, allow_compile=args.inference == "compile")
        inference_startup = time.perf_counter() - started
        if inference is None:
            raise SystemExit("当前环境无法启用 CUDA 优化推理")
        inference_backend = training_inference_label(net, inference)
    try:
        serial, serial_startup, serial_warmup = run_case(
            net, positions, visits, args.repeats, inference=inference,
            warmup_seconds=args.warmup_seconds)
        result = {
            "model": str(args.model),
            "checkpointRound": checkpoint_round,
            "inferenceRequested": args.inference,
            "inferenceBackend": inference_backend,
            "inferenceStartupSeconds": inference_startup,
            "visits": (
                args.visits
                if not args.profile_visits
                else profile_visits
            ),
            "positions": len(positions),
            "positionsBySize": source,
            "quota": counts,
            "serial": {
                "actorCount": 0,
                "startupSeconds": serial_startup,
                "warmupSeconds": serial_warmup,
                "seconds": serial.seconds,
                "medianSeconds": serial.median_seconds,
                "visitsPerSecond": (
                    sum(root.count for root in serial.roots)
                    / serial.median_seconds
                ),
            },
            "parallel": [],
        }
        for actor_count in args.actors:
            parallel, startup, warmup = run_case(
                net, positions, visits, args.repeats,
                actor_count, inference=inference,
                warmup_seconds=args.warmup_seconds)
            result["parallel"].append({
                "actorCount": actor_count,
                "startupSeconds": startup,
                "warmupSeconds": warmup,
                "seconds": parallel.seconds,
                "medianSeconds": parallel.median_seconds,
                "visitsPerSecond": (
                    sum(root.count for root in parallel.roots)
                    / parallel.median_seconds
                ),
                "speedup": serial.median_seconds / parallel.median_seconds,
                "comparison": compare_roots(
                    serial.roots, parallel.roots, positions),
            })
    finally:
        if inference is not None:
            inference.close()
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    print(encoded)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
