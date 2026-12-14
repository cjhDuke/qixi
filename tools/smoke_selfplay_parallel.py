"""Exercise the real mixed-size self-play entry with optional search actors."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import threading
import time

import numpy as np
import torch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from az import load_net  # noqa: E402
from parallel_search import ENV_NAME  # noqa: E402
from training import selfplay_plan_size  # noqa: E402
import training_selfplay  # noqa: E402


def compare_samples(reference, candidate):
    policy_error = 0.0
    value_error = 0.0
    length_mismatches = {}
    for size in sorted(reference):
        expected = reference[size]
        actual = candidate.get(size, [])
        if len(expected) != len(actual):
            length_mismatches[str(size)] = [len(expected), len(actual)]
        for (_, expected_policy, expected_value), (
                _, actual_policy, actual_value) in zip(expected, actual):
            policy_error = max(
                policy_error,
                float(np.abs(expected_policy - actual_policy).max()),
            )
            value_error = max(
                value_error,
                abs(float(expected_value) - float(actual_value)),
            )
    return {
        "policyMaxAbs": policy_error,
        "valueMaxAbs": value_error,
        "lengthMismatches": length_mismatches,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model",
        type=Path,
        default=ROOT / "app/models/gomoku-checkpoints/round-00200.pt",
    )
    parser.add_argument("--games", type=int, default=40)
    parser.add_argument("--visits", type=int, default=8)
    parser.add_argument("--profile-visits", action="store_true",
                        help="use the real per-size GPU visit budget")
    parser.add_argument("--seed", type=int, default=20261215)
    parser.add_argument("--actors", type=int, nargs="+", default=[8])
    parser.add_argument("--parallel-only", action="store_true",
                        help="skip the serial reference run")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("该冒烟需要 CUDA")
    plan_count = selfplay_plan_size(args.games)
    plan = training_selfplay.plan_round(
        np.random.default_rng(args.seed),
        1,
        count=args.games,
        reserve_count=plan_count - args.games,
    )
    net, checkpoint_round = load_net(args.model, torch.device("cuda"))

    def run(actor_count):
        os.environ[ENV_NAME] = str(actor_count)
        started = time.perf_counter()
        result = training_selfplay.play_round(
            net,
            plan,
            np.random.default_rng(args.seed + 1),
            threading.Event(),
            None,
            simulation_visits=None if args.profile_visits else args.visits,
            target_games=args.games,
        )
        elapsed = time.perf_counter() - started
        return result, elapsed

    serial = None
    serial_seconds = None
    serial_positions = None
    if not args.parallel_only:
        serial, serial_seconds = run(0)
        serial_positions = sum(len(rows) for rows in serial["samples"].values())
    payload = {
        "model": str(args.model),
        "checkpointRound": checkpoint_round,
        "games": args.games,
        "plannedGames": plan_count,
        "visits": (
            "profile" if args.profile_visits else args.visits
        ),
        "serial": (
            {
                "seconds": serial_seconds,
                "samples": serial_positions,
                "health": serial["health"],
                "gamesBySize": serial["gamesBySize"],
            }
            if serial is not None else None
        ),
        "parallel": [],
    }
    for actor_count in args.actors:
        result, elapsed = run(actor_count)
        positions = sum(len(rows) for rows in result["samples"].values())
        payload["parallel"].append({
            "actorCount": actor_count,
            "seconds": elapsed,
            "samples": positions,
            "health": result["health"],
            "gamesBySize": result["gamesBySize"],
            "speedup": (
                serial_seconds / elapsed if serial_seconds is not None else None
            ),
            "comparison": (
                compare_samples(serial["samples"], result["samples"])
                if serial is not None else None
            ),
        })
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    print(encoded)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
