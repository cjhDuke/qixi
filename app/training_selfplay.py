"""Mixed-size self-play scheduling for five-in-a-row training."""
from dataclasses import dataclass

import numpy as np

import parallel_search
import training_profile
from az import (
    best,
    encode,
    prepare_training_inference,
    searches,
    training_inference_label,
)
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
    moves: list
    history: list
    side_history: list
    side_attempts: int
    side_finished: int
    move_rng: np.random.Generator
    finished_order: int | None = None
    opening_plies: int = 0


def plan_round(rng, round_index, count=100, reserve_count=0):
    """Build one round's immutable game schedule."""
    if count < 0:
        raise ValueError("训练局数不能为负数。")
    if reserve_count < 0:
        raise ValueError("备用训练局数不能为负数。")
    quotas = training_profile.quota_sizes(count)
    reserve_quotas = training_profile.quota_sizes(reserve_count)
    sizes = [size for size in training_profile.TRAINING_SIZES
             for _ in range(quotas[size])]
    reserves = [size for size in training_profile.TRAINING_SIZES
                for _ in range(reserve_quotas[size])]
    rng.shuffle(sizes)
    rng.shuffle(reserves)
    sizes.extend(reserves)
    opening_seeds = rng.integers(0, 2 ** 31 - 1, size=len(sizes))
    move_seeds = rng.integers(0, 2 ** 31 - 1, size=len(sizes))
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
    size = int(task["size"])
    opening_seed = int(task["openingSeed"])
    position = Position(board=training_profile.make_board(size))
    opening = task.get("opening", ())
    for move in opening:
        position = position.play(int(move))
    if position.ended:
        raise ValueError("训练开局不能已终局")
    return _Game(
        game_id=str(task["gameId"]),
        size=size,
        opening_seed=opening_seed,
        move_seed=int(task["moveSeed"]),
        position=position,
        last=opening[-1] if opening else None,
        moves=list(opening),
        opening_plies=len(opening),
        history=[],
        side_history=[],
        side_attempts=0,
        side_finished=0,
        move_rng=np.random.default_rng([opening_seed, int(task["moveSeed"])]),
    )


def _policy(root, cells):
    return root.visit_policy(cells)


def _preview(root, position):
    """Render a root search of the current position as the next-move preview."""
    candidates = root.candidate_stats()
    visits = sum(count for _, _, count in candidates)
    if visits < 1 or not candidates:
        return None
    entries = sorted(candidates, key=lambda item: (-item[2], -item[1], item[0]))[:5]
    return {
        "kind": "next",
        "move": None,
        "ply": sum(stone != 0 for stone in position.board),
        "turn": int(position.turn),
        "value": max(-1.0, min(1.0, float(root.value))),
        "target": None,
        "visits": visits,
        "candidates": [
            {"move": int(point), "prior": float(prior), "visits": int(count)}
            for point, prior, count in entries
        ],
    }


def _sample_policy(policy, temperature, rng):
    positive = policy > 0
    if not positive.any():
        return int(rng.integers(0, len(policy)))
    values = np.zeros_like(policy)
    values[positive] = np.power(policy[positive], 1.0 / temperature)
    values /= values.sum()
    return int(rng.choice(len(policy), p=values))


def _canonical_key(moves, size):
    """Collapse the eight rotations/reflections to one game-history identity."""
    sequences = []
    for symmetry in range(8):
        sequence = []
        for point in moves:
            row, column = divmod(point, size)
            for _ in range(symmetry % 4):
                row, column = size - 1 - column, row
            if symmetry >= 4:
                column = size - 1 - column
            sequence.append(row * size + column)
        sequences.append(tuple(sequence))
    return min(sequences)


def _position_key(planes, turn, size):
    """Canonicalize the two board planes under the eight board symmetries."""
    board = np.asarray(planes[:2]).reshape(2, size, size)
    keys = []
    for symmetry in range(8):
        transformed = np.rot90(board, k=symmetry % 4, axes=(-2, -1))
        if symmetry >= 4:
            transformed = transformed[:, :, ::-1]
        keys.append((int(turn), np.ascontiguousarray(transformed).tobytes()))
    return min(keys)


def _entropy(policy):
    values = np.asarray(policy, dtype=np.float64)
    values = values[values > 0]
    return float(-(values * np.log(values)).sum()) if values.size else 0.0


def _choose_opening_move(game, policy, temperature, seen_prefixes):
    allowed = policy
    depth = len(game.moves)
    if seen_prefixes is not None and depth < len(seen_prefixes):
        filtered = policy.copy()
        seen = seen_prefixes[depth]
        for move in np.flatnonzero(policy):
            if _canonical_key((*game.moves, int(move)), game.size) in seen:
                filtered[move] = 0
        if filtered.any():
            allowed = filtered
    move = _sample_policy(allowed, temperature, game.move_rng)
    if seen_prefixes is not None and depth < len(seen_prefixes):
        seen_prefixes[depth].add(_canonical_key((*game.moves, move), game.size))
    return move


def _side_position_move(position, policy, main_move, rng):
    """Choose KataGomo-style alternative policy action for a side-position row."""
    allowed = np.asarray(policy, dtype=np.float64).copy()
    allowed[main_move] = 0.0
    allowed[allowed <= 0] = 0.0
    if not allowed.any():
        return None
    sample = float(rng.random())
    cutoff = training_profile.SIDE_POLICY_TEMPERATURE_1_PROB
    if sample < cutoff:
        return _sample_policy(allowed, 1.0, rng)
    if sample < cutoff + training_profile.SIDE_POLICY_TEMPERATURE_2_PROB:
        return _sample_policy(allowed, 2.0, rng)
    legal = [move for move in position.legal_moves if move != main_move]
    return int(rng.choice(legal)) if legal else None


def _search_side_positions(games, side_jobs, net, visits, cancel,
                           backend=None, inference=None):
    """Search alternative branches in one mixed-size batch and collect MCTS targets."""
    if not side_jobs:
        return
    positions = [side_position for _, side_position in side_jobs]
    visit_values = (
        [int(visits[side_position.size]) for side_position in positions]
        if isinstance(visits, dict)
        else [int(visits)] * len(positions)
    )
    options = {
        "parent_estimate": True,
        "cancelled": lambda: _cancelled(cancel),
        "prior_temperature": PRIOR_TEMPERATURE,
        "noise_total": NOISE_TOTAL,
        "noise_mask": [False] * len(positions),
    }
    roots = (
        backend.search(positions, visit_values, None, **options)
        if backend is not None
        else searches(
            net, positions, visit_values, None, inference=inference, **options)
    )
    for (game_index, side_position), root in zip(side_jobs, roots):
        if _cancelled(cancel):
            break
        game = games[game_index]
        policy = _policy(root, side_position.size * side_position.size)
        if not policy.any():
            continue
        game.side_history.append((
            encode(side_position),
            policy,
            max(-1.0, min(1.0, float(root.value))),
            int(side_position.turn),
            sum(stone != 0 for stone in side_position.board),
        ))


def _advance(games, indices, net, visits, rng, cancel, observer=None, seen_prefixes=None,
             backend=None, inference=None, side_buffer=None, budget=None):
    # 所有活跃棋局同步前进，FCN 会把不同尺寸的叶子合成一个推理批次。
    visit_values = ([visits[games[index].size] for index in indices]
                    if isinstance(visits, dict) else [visits] * len(indices))
    if budget is not None:
        visit_values = [budget(games[i]) for i in indices]
    noise_mask = [training_profile.root_noise_enabled(len(games[index].history) + games[index].opening_plies,
                                                       games[index].size)
                  for index in indices]
    symmetries = ([int(rng.integers(8)) for _ in indices]
                  if rng is not None else [0] * len(indices))
    active_positions = [games[index].position for index in indices]
    search_rng = rng if any(noise_mask) else None
    options = {
        "parent_estimate": True,
        "cancelled": lambda: _cancelled(cancel),
        "prior_temperature": PRIOR_TEMPERATURE,
        "noise_total": NOISE_TOTAL,
        "symmetries": symmetries,
        "noise_mask": noise_mask,
    }
    roots = (
        backend.search(active_positions, visit_values, search_rng, **options)
        if backend is not None
        else searches(
            net, active_positions, visit_values, search_rng,
            inference=inference, **options)
    )
    completed = []
    example = None
    side_jobs = []
    for index, root in zip(indices, roots):
        if _cancelled(cancel):
            break
        game = games[index]
        position = game.position
        cells = game.size * game.size
        policy = _policy(root, cells)
        if not policy.any():
            raise RuntimeError("自对弈搜索未给出合法候选")
        temperature = training_profile.move_temperature(len(game.history) + game.opening_plies, game.size)
        prefixes = (seen_prefixes.get(game.size)
                    if isinstance(seen_prefixes, dict) else seen_prefixes)
        move = (best(root) if rng is None else
                _choose_opening_move(game, policy, temperature, prefixes))
        if rng is not None and game.move_rng.random() < training_profile.SIDE_POSITION_PROB:
            game.side_attempts += 1
            side_move = _side_position_move(
                position, policy, move, game.move_rng)
            if side_move is None:
                game.side_finished += 1
            else:
                side_position = position.play(side_move)
                if side_position.ended:
                    game.side_finished += 1
                else:
                    side_jobs.append((index, side_position))
        if index == observer:
            # 展示同一棵搜索树与落子前局面，避免为预览再做一次完整搜索。
            example = (position, game.last, _preview(root, position))
        game.history.append((encode(position), policy, position.turn))
        game.moves.append(move)
        game.position = position.play(move)
        game.last = move
        if game.position.ended:
            completed.append((index, game.size, game.position.result))
    if side_jobs:
        if side_buffer is not None:
            side_buffer.extend(side_jobs)
        elif not _cancelled(cancel):
            _search_side_positions(
                games, side_jobs, net, visits, cancel, backend, inference)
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


def _finished_games(games, target=None, target_by_size=None):
    """Return games in completion order, optionally capped at a target count."""
    finished = [
        (index, game)
        for index, game in enumerate(games)
        if game.position.ended
    ]
    finished.sort(key=lambda item: (
        getattr(item[1], "finished_order", None) is None,
        (getattr(item[1], "finished_order", None)
         if getattr(item[1], "finished_order", None) is not None else item[0]),
    ))
    games = [game for _, game in finished]
    if target_by_size is not None:
        selected = []
        counts = {int(size): 0 for size in target_by_size}
        for game in games:
            size = int(game.size)
            limit = int(target_by_size.get(size, 0))
            if counts.get(size, 0) >= limit:
                continue
            selected.append(game)
            counts[size] = counts.get(size, 0) + 1
        return selected
    return games if target is None else games[:max(0, target)]


def _result(games, sizes, target=None, target_by_size=None):
    completed_games = _finished_games(games)
    games = _finished_games(games, target, target_by_size)
    samples = {size: [] for size in sizes}
    games_by_size = {size: 0 for size in sizes}
    seen_games = {size: set() for size in sizes}
    seen_openings = {size: set() for size in sizes}
    duplicates = {size: 0 for size in sizes}
    duplicate_openings = {size: 0 for size in sizes}
    seen_positions = {size: set() for size in sizes}
    unique_positions = {size: 0 for size in sizes}
    duplicate_positions = {size: 0 for size in sizes}
    entropy_total = {size: 0.0 for size in sizes}
    entropy_count = {size: 0 for size in sizes}
    side_samples = {size: 0 for size in sizes}
    side_attempts = {size: 0 for size in sizes}
    side_finished = {size: 0 for size in sizes}
    for game in games:
        for ply, (planes, policy, turn) in enumerate(game.history):
            entropy_total[game.size] += _entropy(policy)
            entropy_count[game.size] += 1
            if ply < training_profile.OPENING_SIGNATURE_PLIES:
                continue
            key = _position_key(planes, turn, game.size)
            if key in seen_positions[game.size]:
                duplicate_positions[game.size] += 1
            else:
                seen_positions[game.size].add(key)
                unique_positions[game.size] += 1
        for planes, policy, _, turn, ply in getattr(game, "side_history", ()):
            entropy_total[game.size] += _entropy(policy)
            entropy_count[game.size] += 1
            if ply < training_profile.OPENING_SIGNATURE_PLIES:
                continue
            key = _position_key(planes, turn, game.size)
            if key in seen_positions[game.size]:
                duplicate_positions[game.size] += 1
            else:
                seen_positions[game.size].add(key)
                unique_positions[game.size] += 1
    for game in games:
        games_by_size[game.size] += 1
        side_attempts[game.size] += int(getattr(game, "side_attempts", 0))
        side_finished[game.size] += int(getattr(game, "side_finished", 0))
        game_key = _canonical_key(game.moves, game.size)
        if game_key in seen_games[game.size]:
            duplicates[game.size] += 1
            continue
        seen_games[game.size].add(game_key)
        opening_key = _canonical_key(game.moves[:training_profile.OPENING_SIGNATURE_PLIES],
                                     game.size)
        if opening_key in seen_openings[game.size]:
            duplicate_openings[game.size] += 1
        else:
            seen_openings[game.size].add(opening_key)
        value = game.position.result if game.position.result is not None else 0
        for planes, policy, turn in game.history:
            # Value labels are from the side-to-move perspective for each row.
            samples[game.size].append((planes, policy, value * turn))
        for planes, policy, side_value, _, _ in getattr(game, "side_history", ()):
            # Side rows keep the MCTS root value from the side-to-move viewpoint.
            samples[game.size].append((planes, policy, side_value))
            side_samples[game.size] += 1
    health = _health(games)
    unique = sum(games_by_size[size] - duplicates[size] for size in sizes)
    openings = sum(len(seen_openings[size]) for size in sizes)
    completed = sum(games_by_size.values())
    unique_position_count = sum(unique_positions.values())
    duplicate_position_count = sum(duplicate_positions.values())
    repeated_positions = unique_position_count + duplicate_position_count
    entropy_weight = sum(entropy_count.values())
    health.update(
        uniqueGames=unique,
        duplicateGames=sum(duplicates.values()),
        uniqueOpenings=openings,
        duplicateOpenings=sum(duplicate_openings.values()),
        openingDiversity=openings / completed if completed else 0.0,
        uniquePositions=unique_position_count,
        duplicatePositions=duplicate_position_count,
        repeatedPositionRate=(duplicate_position_count / repeated_positions
                              if repeated_positions else 0.0),
        selfPlayPolicyEntropy=(sum(entropy_total.values()) / entropy_weight
                               if entropy_weight else 0.0),
        sidePositionAttempts=sum(side_attempts.values()),
        sidePositions=sum(side_samples.values()),
        skippedFinishedForks=sum(side_finished.values()),
        completedGamesBySize={
            str(size): sum(game.size == size for game in completed_games)
            for size in sizes
        },
        discardedGamesBySize={
            str(size): (
                sum(game.size == size for game in completed_games)
                - sum(game.size == size for game in games)
            )
            for size in sizes
        },
    )
    health["bySize"] = {
        str(size): {**_health([game for game in games if game.size == size]),
                    "positions": len(samples[size]),
                    "uniqueGames": games_by_size[size] - duplicates[size],
                    "duplicateGames": duplicates[size],
                    "uniqueOpenings": len(seen_openings[size]),
                    "duplicateOpenings": duplicate_openings[size],
                    "uniquePositions": unique_positions[size],
                    "duplicatePositions": duplicate_positions[size],
                    "sidePositionAttempts": side_attempts[size],
                    "sidePositions": side_samples[size],
                    "skippedFinishedForks": side_finished[size],
                    "selfPlayPolicyEntropy": (entropy_total[size] / entropy_count[size]
                                              if entropy_count[size] else 0.0)}
        for size in sizes
    }
    return {"samples": samples, "health": health, "gamesBySize": games_by_size}


def play_round(net, plan, rng, cancel, publish, *, simulation_visits=None, target_games=None,
               budget=None, collect_games=None):
    """Play one mixed-size round and return per-size training samples.

    ``plan`` is normally produced by :func:`plan_round`. Each game keeps its
    planned size, opening seed and move seed. Games are progressed in
    same-size batches; the published board follows one game to the end before
    switching to an active game of another size.

    On cancellation this function stops promptly. It returns the partial
    result for games that already finished, or ``None`` when no game finished
    yet (unfinished games have no terminal value target and are discarded).

    A plan may contain reserve games so completed games can keep the inference
    batch full through the round's long tail. ``target_games`` caps the returned
    and published completed-game count without changing the training samples.
    """
    tasks = list(plan)
    if not tasks:
        return {"samples": {}, "health": _health([]), "gamesBySize": {}}
    target_games = len(tasks) if target_games is None else min(len(tasks), target_games)
    if target_games < 0:
        raise ValueError("目标局数不能为负数。")
    target_by_size = {
        size: sum(task["size"] == size for task in tasks[:target_games])
        for size in training_profile.TRAINING_SIZES
    }
    if hasattr(net, "eval"):
        net.eval()
    games = [_start_game(task) for task in tasks]
    inference = prepare_training_inference(
        net, allow_compile=len(tasks) >= parallel_search.MIN_POSITIONS)
    backend = parallel_search.backend_for_round(
        net, games, inference=inference)
    search_actors = backend.actor_count if backend is not None else 0
    inference_backend = training_inference_label(net, inference)
    sizes = tuple(size for size in training_profile.TRAINING_SIZES
                  if any(game.size == size for game in games))
    seen_prefixes = {
        size: [set() for _ in range(training_profile.OPENING_SIGNATURE_PLIES)]
        for size in sizes
    }
    games_by_size = {size: 0 for size in sizes}
    for game in games:
        if game.position.ended:
            games_by_size[game.size] += 1

    shown_sizes = set()
    observer = 0
    example = None
    finished_order = 0

    def selected_games():
        return _finished_games(games, target_by_size=target_by_size)

    def publish_state(index):
        if publish is None or index is None:
            return
        game = games[index]
        shown_sizes.add(game.size)
        position, last, trace = example or (game.position, game.last, None)
        completed = selected_games()
        completed_counts = {size: 0 for size in sizes}
        for item in completed:
            completed_counts[item.size] += 1
        positions = sum(
            len(item.history) + len(getattr(item, "side_history", ())) for item in games)
        state = {
            "board": list(position.board),
            "boardSize": game.size,
            "gameId": game.game_id,
            "ply": sum(stone != 0 for stone in position.board),
            "last": last,
            "searchActors": search_actors,
            "inferenceBackend": training_inference_label(net, inference),
            "learning": {
                "games": len(completed),
                "positions": positions,
                "gamesBySize": completed_counts,
                "example": trace,
            },
            "gamesBySize": completed_counts,
        }
        publish(state)

    publish_state(observer)
    stopped = False
    side_jobs = []
    try:
        while True:
            active = _active_by_size(games, sizes)
            if not active:
                break
            progressed = False
            if _cancelled(cancel):
                stopped = True
                break
            indices = [index for size in sizes for index in active.get(size, [])]
            visits = {
                size: (training_profile.search_visits(net, size)
                       if simulation_visits is None else simulation_visits)
                for size in active
            }
            try:
                completed, trace = _advance(
                    games, indices, net, visits, rng, cancel, observer,
                    seen_prefixes, backend, inference, side_jobs, **({"budget": budget} if budget else {}))
            except RuntimeError:
                if _cancelled(cancel):
                    stopped = True
                else:
                    raise
            if stopped:
                break
            if trace is not None:
                example = trace
            for finished_index, finished_size, _ in completed:
                games[finished_index].finished_order = finished_order
                finished_order += 1
                games_by_size[finished_size] += 1
            progressed = True

            if observer is not None and games[observer].position.ended:
                previous_size = games[observer].size
                active_now = _active_by_size(games, sizes)
                if active_now:
                    observer = _choose_observer(
                        active_now, previous_size, shown_sizes)
                    example = None
                    publish_state(observer)
                else:
                    example = None
                    publish_state(observer)
                    observer = None
            elif observer is not None:
                publish_state(observer)
            if stopped or not progressed:
                break
            selected_counts = {size: 0 for size in sizes}
            for game in selected_games():
                selected_counts[game.size] += 1
            if all(selected_counts[size] >= target_by_size[size]
                   for size in sizes):
                break
        if side_jobs and not stopped and not _cancelled(cancel):
            selected_ids = {id(game) for game in selected_games()}
            pending_sides = [
                (index, position) for index, position in side_jobs
                if id(games[index]) in selected_ids
            ]
            if pending_sides:
                side_visits = {}
                for _, position in pending_sides:
                    size = position.size
                    if size not in side_visits:
                        side_visits[size] = (
                            training_profile.search_visits(net, size)
                            if simulation_visits is None else simulation_visits
                        )
                _search_side_positions(
                    games, pending_sides, net, side_visits, cancel,
                    backend, inference)
    finally:
        if backend is not None:
            backend.close()
        if inference is not None:
            inference.close()

    if _cancelled(cancel) and not any(game.position.ended for game in games):
        return None
    inference_backend = training_inference_label(net, inference)
    if collect_games is not None:
        collect_games(selected_games())
    result = _result(games, sizes, target_by_size=target_by_size)
    planned_counts = {
        size: sum(task["size"] == size for task in tasks[:target_games])
        for size in sizes
    }
    reserve_counts = {
        size: sum(task["size"] == size for task in tasks[target_games:])
        for size in sizes
    }
    result["health"].update(
        plannedGamesBySize={str(size): planned_counts[size] for size in sizes},
        reserveGamesBySize={str(size): reserve_counts[size] for size in sizes},
        searchActors=search_actors,
        inferenceBackend=inference_backend,
    )
    return result
