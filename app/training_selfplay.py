"""Mixed-size self-play scheduling for five-in-a-row training."""
from dataclasses import dataclass

import numpy as np

import training_profile
from az import best, encode, searches
from rules import Position


PRIOR_TEMPERATURE = 1.2
NOISE_TOTAL = 10.83


@dataclass
class _Game:
    game_id: str
    size: int
    opening_seed: int
    move_seed: int
    position: Position
    last: int | None
    history: list
    move_rng: np.random.Generator


def plan_round(rng, round_index, count=100):
    """Build one round's immutable game schedule."""
    if count < 0:
        raise ValueError("训练局数不能为负数。")
    sizes = training_profile.sample_sizes(rng, count)
    opening_seeds = rng.integers(0, 2 ** 31 - 1, size=count)
    move_seeds = rng.integers(0, 2 ** 31 - 1, size=count)
    return [
        {
            "gameId": f"{round_index}-{index}",
            "size": int(size),
            "openingSeed": int(opening_seeds[index]),
            "moveSeed": int(move_seeds[index]),
        }
        for index, size in enumerate(sizes)
    ]


def _cancelled(cancel):
    if cancel is None:
        return False
    is_set = getattr(cancel, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return bool(cancel()) if callable(cancel) else bool(cancel)


def _start_game(task):
    size = training_profile._size(task["size"])
    opening_seed = int(task["openingSeed"])
    rated, extra = training_profile.openings_for(size)
    openings = rated + extra
    opening = openings[opening_seed % len(openings)]
    opening = training_profile.transform_opening(
        opening, size, (opening_seed // len(openings)) % 8
    )
    position = Position(board=training_profile.make_board(size))
    for point in opening:
        position = position.play(point)
    return _Game(
        game_id=str(task["gameId"]),
        size=size,
        opening_seed=opening_seed,
        move_seed=int(task["moveSeed"]),
        position=position,
        last=opening[-1] if opening else None,
        history=[],
        move_rng=np.random.default_rng(int(task["moveSeed"])),
    )


def _policy(root, cells):
    policy = np.zeros(cells, dtype=np.float32)
    for move, child in root.children.items():
        policy[move] = child.count
    total = float(policy.sum())
    if total > 0:
        policy /= total
    else:
        valid = list(root.children)
        if valid:
            policy[valid] = 1.0 / len(valid)
    return policy


def _preview(root, position):
    """Render a root search of the current position as the next-move preview."""
    visits = int(root.count)
    if visits < 1 or not root.children:
        return None
    entries = sorted(
        root.children.items(),
        key=lambda item: (-item[1].count, -item[1].prior, item[0]),
    )[:5]
    return {
        "kind": "next",
        "move": None,
        "ply": sum(stone != 0 for stone in position.board),
        "turn": int(position.turn),
        "value": max(-1.0, min(1.0, float(root.value))),
        "target": None,
        "visits": visits,
        "candidates": [
            {"move": int(point), "prior": float(child.prior), "visits": int(child.count)}
            for point, child in entries
        ],
    }


def _advance(games, indices, net, visits, rng, cancel, observer=None):
    roots = searches(
        net,
        [games[index].position for index in indices],
        visits,
        rng,
        cancelled=lambda: _cancelled(cancel),
        prior_temperature=PRIOR_TEMPERATURE,
        noise_total=NOISE_TOTAL,
    )
    completed = []
    example = None
    for index, root in zip(indices, roots):
        if _cancelled(cancel):
            break
        game = games[index]
        position = game.position
        cells = game.size * game.size
        policy = _policy(root, cells)
        if not policy.any():
            legal = position.legal_moves
            policy[legal] = 1.0 / len(legal)
        temperature = training_profile.move_temperature(
            # 开局手数计入探索阶段，与现有单尺寸训练保持一致。
            sum(stone != 0 for stone in position.board),
            game.size,
        )
        if temperature == 0 or not policy.any():
            move = best(root) if root.children else position.legal_moves[0]
        else:
            weights = policy if temperature == 1 else policy ** (1.0 / temperature)
            weights = weights / weights.sum()
            move = int(game.move_rng.choice(cells, p=weights))
        game.history.append((encode(position), policy, position.turn))
        game.position = position.play(move)
        game.last = move
        if index == observer and not game.position.ended:
            preview = searches(
                net,
                [game.position],
                visits,
                None,
                cancelled=lambda: _cancelled(cancel),
            )[0]
            example = _preview(preview, game.position)
        if game.position.ended:
            completed.append((game.size, game.position.result))
    return completed, example


def _active_by_size(games, sizes):
    active = {}
    for size in sizes:
        indices = [index for index, game in enumerate(games)
                   if game.size == size and not game.position.ended]
        if indices:
            active[size] = indices
    return active


def _choose_observer(active, previous_size, shown_sizes):
    unseen = [(size, indices) for size, indices in active.items() if size not in shown_sizes]
    pool = unseen or list(active.items())
    different = [(size, indices) for size, indices in pool if size != previous_size]
    pool = different or pool
    return pool[0][1][0]


def _health(games):
    finished = [game for game in games if game.position.ended]
    count = len(finished)
    results = [game.position.result if game.position.result is not None else 0
               for game in finished]
    plies = [sum(stone != 0 for stone in game.position.board) for game in finished]
    black, white, draws = results.count(1), results.count(-1), results.count(0)
    average = sum(plies) / count if count else 0.0
    return {
        "blackWins": black,
        "whiteWins": white,
        "draws": draws,
        "averagePlies": round(average, 1),
    }


def _result(games, sizes):
    samples = {size: [] for size in sizes}
    games_by_size = {size: 0 for size in sizes}
    for game in games:
        if not game.position.ended:
            continue
        games_by_size[game.size] += 1
        value = game.position.result if game.position.result is not None else 0
        for planes, policy, turn in game.history:
            samples[game.size].append((planes, policy, turn * value))
    return {"samples": samples, "health": _health(games), "gamesBySize": games_by_size}


def play_round(net, plan, rng, cancel, publish):
    """Play one mixed-size round and return per-size training samples.

    ``plan`` is normally produced by :func:`plan_round`. Each game keeps its
    planned size, opening seed and move seed. Games are progressed in
    same-size batches; the published board follows one game to the end before
    switching to an active game of another size.

    On cancellation this function stops promptly. It returns the partial
    result for games that already finished, or ``None`` when no game finished
    yet (unfinished games have no terminal value target and are discarded).
    """
    tasks = list(plan)
    if not tasks:
        return {"samples": {}, "health": _health([]), "gamesBySize": {}}
    if hasattr(net, "eval"):
        net.eval()
    games = [_start_game(task) for task in tasks]
    sizes = tuple(size for size in training_profile.TRAINING_SIZES
                  if any(game.size == size for game in games))
    games_by_size = {size: 0 for size in sizes}
    for game in games:
        if game.position.ended:
            games_by_size[game.size] += 1

    shown_sizes = set()
    observer = 0
    example = None

    def publish_state(index):
        if publish is None or index is None:
            return
        game = games[index]
        shown_sizes.add(game.size)
        positions = sum(len(item.history) for item in games)
        state = {
            "board": list(game.position.board),
            "boardSize": game.size,
            "gameId": game.game_id,
            "ply": sum(stone != 0 for stone in game.position.board),
            "last": game.last,
            "learning": {
                "games": sum(games_by_size.values()),
                "positions": positions,
                "gamesBySize": dict(games_by_size),
                "example": example,
            },
            "gamesBySize": dict(games_by_size),
        }
        publish(state)

    publish_state(observer)
    stopped = False
    while True:
        active = _active_by_size(games, sizes)
        if not active:
            break
        progressed = False
        for size in sizes:
            indices = active.get(size)
            if not indices:
                continue
            if _cancelled(cancel):
                stopped = True
                break
            visits = training_profile.search_visits(net, size)
            try:
                completed, trace = _advance(
                    games, indices, net, visits, rng, cancel, observer
                )
            except RuntimeError:
                if _cancelled(cancel):
                    stopped = True
                    break
                raise
            if trace is not None:
                example = trace
            for finished_size, _ in completed:
                games_by_size[finished_size] += 1
            progressed = True
            if games[observer].position.ended:
                previous_size = games[observer].size
                active_now = _active_by_size(games, sizes)
                if active_now:
                    observer = _choose_observer(active_now, previous_size, shown_sizes)
                    example = None
                    publish_state(observer)
                else:
                    example = None
                    publish_state(observer)
                    observer = None
            else:
                publish_state(observer)
        if stopped or not progressed:
            break

    if _cancelled(cancel) and not any(game.position.ended for game in games):
        return None
    return _result(games, sizes)
