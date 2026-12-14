"""Evaluate a candidate on held-out mixed-size Gomoku openings."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import threading

import numpy as np
import torch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from az import load_net  # noqa: E402
import training  # noqa: E402
import training_rating  # noqa: E402


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def heldout_openings(size, count, seed=0x4556414C):
    return training_rating.heldout_openings(size, count, seed)


def _point(result):
    return {"win": 1.0, "draw": 0.5, "loss": 0.0}[result["result"]]


def summarize(results):
    games = len(results)
    wins = sum(result["result"] == "win" for result in results)
    draws = sum(result["result"] == "draw" for result in results)
    losses = games - wins - draws
    points = wins + draws / 2
    return {
        "games": games,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "scoreRate": points / games if games else None,
        "blackScoreRate": (
            sum(_point(result) for result in results
                if result["side"] == "black")
            / sum(result["side"] == "black" for result in results)
        ),
        "whiteScoreRate": (
            sum(_point(result) for result in results
                if result["side"] == "white")
            / sum(result["side"] == "white" for result in results)
        ),
    }


def opening_pairs(results, size):
    pairs = {}
    for result in results:
        pairs.setdefault(int(result["opening"]), []).append(result)
    return {
        "size": size,
        "pairs": [
            [_point(result) for result in pairs[index]]
            for index in sorted(pairs)
        ],
    }


def cluster_interval(blocks, seed=20261215, samples=5000):
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(samples):
        points = []
        for pairs in blocks:
            indices = rng.integers(0, len(pairs), size=len(pairs))
            points.extend(
                value
                for index in indices
                for value in pairs[int(index)]
            )
        values.append(sum(points) / len(points))
    return [
        float(np.quantile(values, 0.025)),
        float(np.quantile(values, 0.975)),
    ]


def elo_delta(score):
    score = min(1 - 1e-6, max(1e-6, float(score)))
    return 400 * math.log10(score / (1 - score))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--reference",
        type=Path,
        default=ROOT / "app/models/gomoku-checkpoints/round-00200.pt",
    )
    parser.add_argument("--visits", type=int, default=16)
    parser.add_argument("--pairs-9", type=int, default=16)
    parser.add_argument("--pairs-15", type=int, default=32)
    parser.add_argument("--seed", type=int, default=0x4556414C)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("该评估需要 CUDA")
    device = torch.device("cuda")
    candidate, candidate_round = load_net(args.candidate, device)
    reference, reference_round = load_net(args.reference, device)
    candidate.board_size = reference.board_size = None
    cancel = threading.Event()
    games = []
    blocks = []
    per_size = {}
    opening_counts = {9: args.pairs_9, 15: args.pairs_15}
    for size in (9, 15):
        openings = heldout_openings(size, opening_counts[size], args.seed)
        results = list(training.paired_games(
            candidate,
            reference,
            openings,
            args.visits,
            cancel,
            size,
        ))
        if len(results) != opening_counts[size] * 2:
            raise RuntimeError(f"{size} 路评估未完成")
        for result in results:
            result["size"] = size
        games.extend(results)
        per_size[str(size)] = summarize(results)
        blocks.append(opening_pairs(results, size)[
            "pairs"
        ])
    overall = summarize(games)
    interval = cluster_interval(blocks)
    payload = {
        "candidate": str(args.candidate),
        "candidateSha256": _digest(args.candidate),
        "candidateRound": candidate_round,
        "reference": str(args.reference),
        "referenceSha256": _digest(args.reference),
        "referenceRound": reference_round,
        "visits": args.visits,
        "openingSeed": args.seed,
        "heldoutOpenings": {
            "9": args.pairs_9,
            "15": args.pairs_15,
        },
        "overall": {
            **overall,
            "scoreRate95CIByOpeningPair": interval,
            "eloDelta": elo_delta(overall["scoreRate"]),
            "confirmedImprovement": interval[0] > 0.5,
        },
        "bySize": per_size,
        "results": games,
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    print(encoded)
    if args.result:
        args.result.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
