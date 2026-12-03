"""对称去重的局面，换色对局及模型导出。"""
import hashlib
import itertools
import json
import random
import shutil
import tempfile
from pathlib import Path

import numpy as np
import torch

from az import best, load_net, searches
from rules import Position, RULES, line, replay

LEVELS = ("初级", "中级", "高级")
VISITS = 64


def fingerprint(board):
    arr = np.array(board, dtype=np.int8).reshape(9, 9)
    return min(view.tobytes().hex() for k in range(4)
               for view in (np.rot90(arr, k), np.fliplr(np.rot90(arr, k))))


def wins(state, color):
    return [p for p in state.empty if line(state.board, p, color)]


def material(seed, count, seen):
    rng = random.Random(seed)
    openings, puzzles = [], []
    while len(openings) < count:
        opening = rng.sample(range(81), 4)
        state = replay("gomoku", opening)[-1]
        key = fingerprint(state.board)
        if key not in seen:
            seen.add(key)
            openings.append(opening)
    for kind in ("成五", "唯一防点", "多解成五", "两步胜"):
        made = 0
        while made < (12 if count == 40 else 4):
            dx, dy = rng.choice([(1, 0), (0, 1), (1, 1), (1, -1)])
            x, y = rng.randrange(9), rng.randrange(9)
            if not (0 <= x+5*dx < 9 and 0 <= y+5*dy < 9):
                continue
            segment = [(y+i*dy)*9+x+i*dx for i in range(6)]
            length = 3 if kind == "两步胜" else 4
            own = segment[1:1+length]
            others = [p for p in range(81) if p not in segment]
            # 摆成从空盘可达的局面，轮到黑或白由合法走子顺序确定。
            next_color = rng.choice((1, -1))
            owner = -next_color if kind == "唯一防点" else next_color
            blocked = [segment[0]] if kind in ("成五", "唯一防点") else []
            stones = {owner: own + rng.sample(others, 1), -owner: blocked[:]}
            others = [p for p in others if p not in stones[owner]]
            target = len(stones[owner]) + (owner == -1 and next_color == -1) - (owner == 1 and next_color == -1)
            stones[-owner] += rng.sample(others, target - len(blocked))
            moves = []
            for i, black in enumerate(stones[1]):
                moves.append(black)
                if i < len(stones[-1]):
                    moves.append(stones[-1][i])
            try:
                state = replay("gomoku", moves)[-1]
            except ValueError:
                continue
            if state.ended:
                continue
            immediate, danger = wins(state, state.turn), wins(state, -state.turn)
            if kind == "成五" and len(immediate) == 1:
                answers = immediate
            elif kind == "多解成五" and len(immediate) >= 2:
                answers = immediate
            elif kind == "唯一防点" and not immediate and len(danger) == 1:
                answers = danger
            elif kind == "两步胜" and not immediate and not danger:
                answers = [p for p in state.empty if len(wins(state.play(p), state.turn)) >= 2]
            else:
                continue
            key = fingerprint(state.board)
            if answers and key not in seen:
                seen.add(key)
                puzzles.append(dict(kind=kind, moves=moves, answers=answers))
                made += 1
    return dict(openings=openings, puzzles=puzzles)


def arena(first, second, openings, visits=VISITS):
    # 两个模型在同一批起始局面各执一次黑。按行棋模型合批。
    records = []
    for color in (1, -1):
        states = [replay("gomoku", opening)[-1] for opening in openings]
        while any(not s.ended for s in states):
            for side, net in ((color, first), (-color, second)):
                ids = [i for i, s in enumerate(states) if not s.ended and s.turn == side]
                if ids:
                    roots = searches(net, [states[i] for i in ids], visits)
                    for i, root in zip(ids, roots):
                        states[i] = states[i].play(best(root))
        records.append([s.result * color for s in states])
    points = lambda seq: sum((v + 1)/2 for v in seq) / len(seq)
    return dict(black=points(records[0]), white=points(records[1]),
                score=points(records[0]+records[1]), results=records)


def tactics(net, puzzles, visits=VISITS, mistakes=None):
    states = [replay("gomoku", p["moves"])[-1] for p in puzzles]
    roots = searches(net, states, visits)
    results = {}
    for p, root in zip(puzzles, roots):
        chosen = best(root)
        correct = chosen in p["answers"]
        results.setdefault(p["kind"], []).append(correct)
        if not correct and mistakes is not None and p["kind"] not in mistakes:
            mistakes[p["kind"]] = dict(moves=p["moves"], answers=p["answers"], chosen=chosen)
    return {k: sum(v)/len(v) for k, v in results.items()}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def qualifies(pairs, scores):
    return (len(pairs) == 2 and all(pair["score"] >= 0.60 for pair in pairs)
            and min(scores[k] for k in ("成五", "唯一防点", "多解成五")) >= 0.75)


def evaluate(a):
    rounds = sorted(set(a.rounds))
    if len(rounds) < 3:
        raise ValueError("至少需要三个不同轮次的候选版本")
    report = a.run / f"evaluation-{a.attempt}.json"
    if report.exists():
        raise FileExistsError("该验收批次已有报告，重新验收请使用新的 --attempt")
    nets, hashes, run_ids = {}, {}, set()
    for r in rounds:
        path = a.run / f"round-{r:05}.pt"
        meta = torch.load(path, weights_only=True, map_location="cpu")
        if meta["round"] != r:
            raise ValueError("轮次不匹配")
        run_ids.add(meta["run_id"])
        hashes[r] = digest(path)
        nets[r] = load_net(path, a.device)[0]
    if len(run_ids) != 1:
        raise ValueError("三个档位必须来自同一次训练")
    seen = set()
    screening = material(901, 6, seen)
    for old in a.run.glob("evaluation-*.json"):
        seen.update(json.loads(old.read_text(encoding="utf-8"))["used_positions"])
    totals = {r: 0.0 for r in rounds}
    matches = {}
    for r, s in itertools.combinations(rounds, 2):
        match = arena(nets[r], nets[s], screening["openings"])
        matches[f"{r}/{s}"] = match
        totals[r] += match["score"]
        totals[s] += 1-match["score"]
    quiz = {r: tactics(nets[r], screening["puzzles"]) for r in rounds}
    ordered = sorted(rounds, key=lambda r: (totals[r], sum(quiz[r].values()), r))
    choices = [ordered[0], ordered[len(ordered)//2], ordered[-1]]
    holdout = material(30000+a.attempt, 40, seen)
    pairs = [arena(nets[hi], nets[lo], holdout["openings"]) for lo, hi in zip(choices, choices[1:])]
    mistakes = {r: {} for r in choices}
    scores = {r: tactics(nets[r], holdout["puzzles"], mistakes=mistakes[r]) for r in choices}
    evidence = dict(run_id=run_ids.pop(), rules=RULES["gomoku"], visits=VISITS, rounds=choices,
                    hashes=hashes, screening_matches=matches, screening_tactics=quiz, holdout=holdout,
                    adjacent=pairs, tactics=scores, mistakes=mistakes, used_positions=sorted(seen),
                    passed=qualifies(pairs, scores[choices[-1]]))
    report.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    from results_page import write_report
    write_report(report)
    print(f"{report} 通过={evidence['passed']} 轮次={choices}")


def export(a):
    data = json.loads(a.report.read_text(encoding="utf-8"))
    rounds = data["rounds"]
    if not data["passed"] or not qualifies(data["adjacent"], data["tactics"][str(rounds[-1])]):
        raise ValueError("验收未通过，无法发布三档权重")
    if a.out.exists():
        raise FileExistsError("导出目录已存在，请指定新的目录")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out.parent) as tmp:
        bundle = Path(tmp) / "gomoku"
        bundle.mkdir()
        levels = {}
        for level, r in zip(LEVELS, rounds):
            file = f"round-{r:05}.pt"
            dest = bundle / file
            shutil.copyfile(a.report.parent / file, dest)
            sha = digest(dest)
            if sha != data["hashes"][str(r)]:
                raise ValueError("权重与对应评测结果不符")
            levels[level] = dict(file=file, round=r, sha256=sha)
        manifest = dict(rules=data["rules"], run_id=data["run_id"], visits=data["visits"], levels=levels)
        (bundle / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.copyfile(a.report, bundle / "evaluation.json")
        bundle.rename(a.out)
    print(a.out)
