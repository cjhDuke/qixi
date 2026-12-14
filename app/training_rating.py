"""混训的综合晋级对局、内置参考基准与随机落子基准。"""
from __future__ import annotations

import numpy as np

from az import best, searches
from rules import Position

try:
    from training_profile import openings_for as _profile_openings_for
except ImportError:  # 独立工作树中尚无训练方案模块时保持可测试
    _profile_openings_for = None


RATING_VISITS = 16
GATE_VISITS = 32
GATE_MIN_RATE = 0.52
RATING_RANDOM_SEED = 0x51495849
EVALUATION_RANDOM_SEED = 0x4556414C
RATING_FIRST_PAIRS = ((9, 4), (15, 8))
RATING_EXTRA_PAIRS = ((9, 2), (15, 4))


_RATING_OPENINGS = (
    (40, 41, 31, 49), (40, 30, 42, 38), (40, 31, 39, 41),
    (40, 32, 49, 30), (40, 41, 30, 50), (40, 50, 39, 32),
)

_EXTRA_OPENINGS = (
    (40, 31, 39, 50), (40, 30, 41, 48), (40, 41, 32, 48), (40, 31, 50, 39),
    (40, 30, 49, 32), (40, 41, 48, 31), (40, 30, 32, 49), (40, 31, 48, 50),
    (40, 32, 39, 49), (40, 31, 42, 30), (40, 30, 38, 31), (40, 41, 22, 50),
)


def _scale_opening(opening, size):
    gap = size - 9
    if gap < 0:
        raise ValueError("开局模板只支持不小于 9 路的棋盘")
    offset = gap // 2
    return tuple((point // 9 + offset) * size + point % 9 + offset
                 for point in opening)


def _fallback_openings_for(size):
    return (_scale_opening_many(_RATING_OPENINGS, size),
            _scale_opening_many(_EXTRA_OPENINGS, size))


def _scale_opening_many(openings, size):
    return tuple(_scale_opening(opening, size) for opening in openings)


def openings_for(size):
    """返回指定尺寸的评级开局与加赛开局。"""
    if _profile_openings_for is not None:
        return _profile_openings_for(size)
    return _fallback_openings_for(size)


def _transform_opening(opening, size, symmetry):
    points = []
    for point in opening:
        row, column = divmod(int(point), size)
        for _ in range(symmetry % 4):
            row, column = size - 1 - column, row
        if symmetry >= 4:
            column = size - 1 - column
        points.append(row * size + column)
    return tuple(points)


def _opening_family(opening, size):
    """Return all eight board-symmetry forms of one opening."""
    return {_transform_opening(opening, size, symmetry) for symmetry in range(8)}


def _unique_openings(pool, count, size):
    chosen = []
    seen = set()
    for opening in pool:
        key = tuple(int(point) for point in opening)
        identity = min(_opening_family(key, size))
        if identity in seen:
            continue
        seen.add(identity)
        chosen.append(key)
        if len(chosen) == count:
            return chosen
    raise ValueError("开局模板数量不足")


def gate_openings():
    """返回首批 12 对与加赛 6 对 (size, opening)，按 9 路、15 路分组。"""
    rated9, extra9 = openings_for(9)
    rated15, extra15 = openings_for(15)
    pools = {9: (*rated9, *extra9), 15: (*rated15, *extra15)}
    first, extra = [], []
    for size, first_count, extra_count in (
        (9, RATING_FIRST_PAIRS[0][1], RATING_EXTRA_PAIRS[0][1]),
        (15, RATING_FIRST_PAIRS[1][1], RATING_EXTRA_PAIRS[1][1]),
    ):
        chosen = _unique_openings(pools[size], first_count + extra_count, size)
        first.extend((size, opening) for opening in chosen[:first_count])
        extra.extend((size, opening) for opening in chosen[first_count:])
    return first, extra


_evaluation_openings = None


def evaluation_openings():
    """Build fixed held-out openings that never overlap the promotion set."""
    global _evaluation_openings
    if _evaluation_openings is not None:
        return _evaluation_openings
    first, extra = gate_openings()
    promotion = set()
    for size, opening in (*first, *extra):
        promotion.update(_opening_family(opening, size))
    rng = np.random.default_rng(EVALUATION_RANDOM_SEED)
    result = []
    for size, count in ((9, 2), (15, 4)):
        size_result = []
        size_families = set()
        coordinates = np.asarray([divmod(move, size) for move in range(size * size)])
        middle = (size - 1) / 2
        distance = np.abs(coordinates - middle).sum(axis=1)
        while len(size_result) < count:
            position = Position(board=(0,) * (size * size))
            moves = []
            while len(moves) < 4:
                ranked = sorted(position.legal_moves, key=lambda move: (distance[move], move))
                move = int(rng.choice(ranked[:max(12, size)]))
                moves.append(move)
                position = position.play(move)
            opening = tuple(moves)
            family = _opening_family(opening, size)
            if position.ended or family & promotion or family & size_families:
                continue
            size_families.update(family)
            size_result.append(opening)
        result.extend((size, opening) for opening in size_result)
    _evaluation_openings = tuple(result)
    return _evaluation_openings


def heldout_openings(size, count, seed=EVALUATION_RANDOM_SEED):
    """Generate six-move held-out openings disjoint from every gate family."""
    if size not in (9, 15):
        raise ValueError("独立复测仅支持 9 路和 15 路")
    if type(count) is not int or count < 1:
        raise ValueError("独立复测开局数须为正整数")
    first, extra = gate_openings()
    promotion = set()
    for gate_size, opening in (*first, *extra):
        if gate_size == size:
            promotion.update(_opening_family(opening, size))
    rng = np.random.default_rng([int(seed), int(size)])
    center = size // 2
    pool = [
        row * size + column
        for row in range(max(0, center - 3), min(size, center + 4))
        for column in range(max(0, center - 3), min(size, center + 4))
    ]
    selected = []
    seen = set()
    while len(selected) < count:
        points = tuple(int(value) for value in rng.choice(pool, size=6, replace=False))
        position = Position(board=(0,) * (size * size))
        for point in points:
            position = position.play(point)
        family = _opening_family(points, size)
        if position.ended or family & promotion or family & seen:
            continue
        seen.update(family)
        selected.append(points)
    return selected


def _cancelled(cancel):
    if cancel is None:
        return False
    if hasattr(cancel, "is_set"):
        return bool(cancel.is_set())
    if callable(cancel):
        return bool(cancel())
    return bool(cancel)


def _cancel_check(cancel):
    if cancel is None:
        return None
    if hasattr(cancel, "is_set"):
        return cancel.is_set
    if callable(cancel):
        return cancel
    return lambda: bool(cancel)


def _visits(visits_for, size):
    value = visits_for(size) if callable(visits_for) else visits_for[size]
    value = int(value)
    if value < 1:
        raise ValueError("搜索访问次数必须为正整数")
    return value


def _new_games(pairs):
    games = []
    for pair_index, (size, opening) in enumerate(pairs):
        size = int(size)
        position = Position(board=(0,) * (size * size))
        for point in opening:
            position = position.play(int(point))
        for side_index in (0, 1):
            games.append({
                "pair": pair_index,
                "size": size,
                "candidateColor": 1 if side_index == 0 else -1,
                "position": position,
            })
    return games


def _record(games):
    results = []
    for game in games:
        position = game["position"]
        if not position.ended:
            return None
        value = (position.result or 0) * game["candidateColor"]
        results.append({
            "opening": game["pair"] + 1,
            "side": "black" if game["candidateColor"] == 1 else "white",
            "result": "win" if value > 0 else "loss" if value < 0 else "draw",
            "plies": sum(stone != 0 for stone in position.board),
            "size": game["size"],
        })
    return results


def mixed_games(candidate, baseline, pairs, visits_for, cancel):
    """按尺寸分组推进候选与基准的换色对局，返回候选视角的结果。"""
    games = _new_games(pairs)
    while True:
        if _cancelled(cancel):
            return None
        active = [game for game in games if not game["position"].ended]
        if not active:
            break
        for size in sorted({game["size"] for game in active}):
            group = [game for game in active if game["size"] == size and
                     not game["position"].ended]
            if not group:
                continue
            visits = _visits(visits_for, size)
            sides = (
                (candidate, [game for game in group
                             if game["position"].turn == game["candidateColor"]]),
                (baseline, [game for game in group
                            if game["position"].turn == -game["candidateColor"]]),
            )
            moved = False
            for net, items in sides:
                if not items:
                    continue
                roots = searches(net, [game["position"] for game in items], visits,
                                 cancelled=_cancel_check(cancel))
                if roots is None or _cancelled(cancel):
                    return None
                for game, root in zip(items, roots):
                    game["position"] = game["position"].play(best(root))
                    moved = True
            if not moved:
                raise RuntimeError("对局没有可推进的一方")
    return _record(games)


def score_rate(results):
    """WDL 字符串的得分率：胜 1、和 0.5、负 0。"""
    if not results:
        return None
    return (results.count("W") + results.count("D") / 2) / len(results)


def _wdl(games):
    outcome = {"win": "W", "draw": "D", "loss": "L"}
    return "".join(outcome[game["result"]] for game in games)


def gate_match(candidate, previous, cancel):
    """先下首批 24 局，接近均势时再加赛 12 局，返回 WDL 或 None。"""
    first, extra = gate_openings()
    visits = lambda size: GATE_VISITS
    games = mixed_games(candidate, previous, first, visits, cancel)
    if games is None or _cancelled(cancel) or len(games) != 2 * len(first):
        return None
    results = _wdl(games)
    points = results.count("W") + results.count("D") / 2
    if abs(points - len(results) / 2) > 2:
        return results
    games = mixed_games(candidate, previous, extra, visits, cancel)
    if games is None or _cancelled(cancel) or len(games) != 2 * len(extra):
        return None
    return results + _wdl(games)


def benchmark_games(net, reference, cancel):
    """在独立评估集上对内置参考权重下 12 局。"""
    pairs = evaluation_openings()
    games = mixed_games(net, reference, pairs, lambda size: RATING_VISITS, cancel)
    if games is None or _cancelled(cancel) or len(games) != 2 * len(pairs):
        return ""
    return _wdl(games)


def random_games(net, cancel):
    """在独立评估集上对固定随机种子的均匀随机玩家下 12 局。"""
    games = _new_games(evaluation_openings())
    rng = np.random.default_rng(RATING_RANDOM_SEED)
    while True:
        if _cancelled(cancel):
            return []
        active = [game for game in games if not game["position"].ended]
        if not active:
            break
        for size in sorted({game["size"] for game in active}):
            items = [game for game in active if game["size"] == size and
                     not game["position"].ended and
                     game["position"].turn == game["candidateColor"]]
            if not items:
                continue
            roots = searches(net, [game["position"] for game in items], RATING_VISITS,
                             cancelled=_cancel_check(cancel))
            if roots is None or _cancelled(cancel):
                return []
            for game, root in zip(items, roots):
                game["position"] = game["position"].play(best(root))
        for game in games:
            if game["position"].ended:
                continue
            if game["position"].turn == game["candidateColor"]:
                continue
            legal = game["position"].legal_moves
            if not legal:
                return []
            game["position"] = game["position"].play(int(rng.choice(legal)))
    return _record(games)
