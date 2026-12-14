"""独立战术核验，在同等搜索量下复测合法的单胜点和单防点。"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import best, load_net, searches
from rules import Position, five_windows, wins
from training import REFERENCE
from training_rating import RATING_VISITS


def problems(size, seed, count):
    rng = np.random.default_rng(seed)
    seen = set()
    for kind in ("win", "block"):
        made = 0
        while made < count:
            side = 1 if made % 2 == 0 else -1
            owner = side if kind == "win" else -side
            line = rng.choice(five_windows(size))
            target = int(rng.choice(line))
            stones = {owner: [int(p) for p in line if p != target], -owner: []}
            remaining = [i for i in range(size * size) if i not in line]
            rng.shuffle(remaining)
            black = int(rng.integers(5, 12))
            for color, amount in ((1, black), (-1, black - int(side == -1))):
                while len(stones[color]) < amount:
                    stones[color].append(remaining.pop())
                rng.shuffle(stones[color])
            state = Position(board=(0,) * (size * size))
            sequence = []
            while stones[state.turn] and not state.ended:
                move = stones[state.turn].pop()
                sequence.append(move)
                state = state.play(move)
            if state.ended or state.board in seen or wins(state, owner) != [target]:
                continue
            if kind == "block" and wins(state, side):
                continue
            seen.add(state.board)
            made += 1
            yield state, {"kind": kind, "target": target, "moves": sequence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    records = {}
    for size in (9, 15):
        boards, quizzes = zip(*problems(size, 99081 + size, 100))
        results = []
        for path in [REFERENCE, *args.weights]:
            net, number = load_net(path, device)
            answers = [best(root) for root in searches(net, boards, RATING_VISITS)]
            hits = {kind: sum(q["kind"] == kind and q["target"] == a
                              for q, a in zip(quizzes, answers)) for kind in ("win", "block")}
            print(size, path.name, number, hits)
            results.append(dict(file=path.name, round=number, hits=hits, answers=answers))
        records[size] = {"questions": quizzes, "results": results, "visits": RATING_VISITS}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(records, stream, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
