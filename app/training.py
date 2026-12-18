"""Bounded local self-play training, independent of the active game and its models."""
from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from heapq import nlargest
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from uuid import uuid4

import numpy as np
import torch
from torch.nn import functional as F

from az import FCNNetwork, Network, best, encode, load_net, searches, rating_graphs
from compute_metrics import ComputeMetrics
from model_labels import trained_model_name
from rules import Position, RULES, rules_for
import training_profile
import training_rating
import training_selfplay
import training_update


MAX_ROUNDS = 100
GAMES = 200
VISITS = training_profile.GAMEPLAY_VISITS
BOARD_SIZES = (9, 15)
DEFAULT_BOARD_SIZE = 9
REPLAY_ROUNDS = 12
REPLAY_SAMPLES = training_update.REPLAY_SAMPLES
SCRATCH_LR = 2e-3
SCRATCH_MIN_LR = 2.5e-4
FINE_TUNE_LR = 1e-4
FINE_TUNE_BACKBONE_LR = 1e-5
FINE_TUNE_MIN_LR = 1e-5
FINE_TUNE_BACKBONE_MIN_LR = 1e-6
FINE_TUNE_VALUE_WEIGHT = 0.5
LEARNING_RATE_DECAY = 0.85
LEARNING_RATE_SCHEDULE = "exponential"
TRAIN_EPOCHS = 8
VALIDATION_INTERVAL = 2
VALIDATION_RATIO = 0.1
GATE_MIN_RATE = 0.52
SELF_PLAY_PRIOR_TEMPERATURE = 1.2
SELF_PLAY_NOISE_TOTAL = 10.83
SELF_PLAY_VISITS = dict(training_profile.GPU_VISITS)
TEMPERATURE_PLIES = training_profile.TEMPERATURE_PLIES
CPU_TRAIN_THREADS = 8
OUTPUT = Path(__file__).resolve().parent / "runs" / "local-training"
OUTPUT_RELATIVE = "app/runs/local-training/"
REPORT_NAME = re.compile(r"(\d{14})-([a-f0-9]{12})-result\.json")
CHECKPOINT_NAME = re.compile(r"[a-f0-9]{12}-latest\.pt")
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}|[\w.-]{1,64}@(?:[\w.-]{1,253}|\[[a-fA-F0-9:]+\]):[0-9]{1,5}", re.ASCII)
REPORT_LIMIT = 30
# 每轮含七个尺寸的胜负与训练诊断，按轮数限制报告读取大小。
REPORT_BYTES = MAX_ROUNDS * 8 * 1024


OPENINGS = ((40, 41, 31, 49), (40, 30, 42, 38))


RATING_OPENINGS = OPENINGS + ((40, 31, 39, 41), (40, 32, 49, 30),
                              (40, 41, 30, 50), (40, 50, 39, 32))
EXTRA_OPENINGS = (
    (40, 31, 39, 50), (40, 30, 41, 48), (40, 41, 32, 48), (40, 31, 50, 39),
    (40, 30, 49, 32), (40, 41, 48, 31), (40, 30, 32, 49), (40, 31, 48, 50),
    (40, 32, 39, 49), (40, 31, 42, 30), (40, 30, 38, 31), (40, 41, 22, 50),
)
RATING_VISITS = 16
RATING_ANCHOR = 1000
RATING_REFERENCE = 1500
RATING_RANDOM_SEED = 0x51495849
RATING_MIN = 100
RATING_MAX = 3000
RATING_VERSION = 3
BUILTINS = Path(__file__).resolve().parent / "models" / "gomoku-checkpoints"
REFERENCE = BUILTINS / "round-00200.pt"
BUILTIN_OPPONENTS = {20: "初级 · 第20轮", 80: "中级 · 第80轮",
                     200: "高级 · 第200轮", 3: "自训 · 第3轮",
                     98: "自训 · 第98轮", 44: "自训 · 第44轮"}
PROFILE_ID = training_profile.PROFILE_ID
CONTINUOUS_ID = training_profile.CONTINUOUS_ID
TRAINING_SIZES = training_profile.TRAINING_SIZES
PLAYABLE_SIZES = training_profile.PLAYABLE_SIZES
BATCH_SIZE = training_update.BATCH_SIZE


def _board(size):
    if size not in BOARD_SIZES:
        raise ValueError("训练棋盘尺寸须为 9 或 15。")
    return (0,) * (size * size)


def openings_for(size):
    """Return rated and extra openings in the selected board's coordinates."""
    if size == 9:
        return RATING_OPENINGS, EXTRA_OPENINGS
    if size != 15:
        raise ValueError("训练棋盘尺寸须为 9 或 15。")
    scale = lambda opening: tuple((point // 9 + 3) * 15 + point % 9 + 3 for point in opening)
    return (tuple(scale(opening) for opening in RATING_OPENINGS),
            tuple(scale(opening) for opening in EXTRA_OPENINGS))


def selfplay_openings(size):
    rated, extra = openings_for(size)
    return tuple(rated) + tuple(extra)


def selfplay_plan_size(game_target):
    """Add reserve games so finished games do not collapse inference batches."""
    if game_target < 20:
        return game_target
    return game_target + game_target // 5


def _transform_opening(opening, size, symmetry):
    points = []
    for point in opening:
        row, column = divmod(point, size)
        for _ in range(symmetry % 4):
            row, column = size - 1 - column, row
        if symmetry >= 4:
            column = size - 1 - column
        points.append(row * size + column)
    return tuple(points)


def _search_visits(net, board_size=DEFAULT_BOARD_SIZE):
    """Keep self-play and gate search depth identical within a run's device."""
    parameter = next(net.parameters(), None) if net is not None else None
    return SELF_PLAY_VISITS[board_size] if parameter is not None and parameter.device.type == "cuda" else VISITS


def move_temperature(plies, board_size):
    """Sample only the opening; Gomoku games are much shorter than Go."""
    return training_profile.move_temperature(plies, board_size)


def scheduled_learning_rate(base_lr, minimum_lr, round_index):
    """Apply the same monotonic exponential schedule to scratch and fine-tune runs."""
    if round_index < 1 or base_lr < minimum_lr or minimum_lr <= 0:
        raise ValueError("Invalid learning-rate schedule")
    return max(float(minimum_lr),
               float(base_lr) * LEARNING_RATE_DECAY ** (round_index - 1))


@contextmanager
def _visit_budget():
    """Let tests and low-budget callers override the frozen mixed-training visits."""
    original_profile = training_profile.search_visits
    original_rating = training_rating.RATING_VISITS
    original_gate = training_rating.GATE_VISITS
    changed_profile = VISITS != training_profile.CPU_VISITS
    changed_rating = VISITS < original_rating
    changed_gate = VISITS != original_gate
    if changed_profile:
        def profile_visits(net, size):
            parameter = next(iter(net.parameters()), None) if net is not None else None
            if getattr(getattr(parameter, "device", None), "type", None) == "cuda":
                return original_profile(net, size)
            return int(VISITS)
        training_profile.search_visits = profile_visits
    if changed_rating:
        training_rating.RATING_VISITS = int(VISITS)
    if changed_gate:
        training_rating.GATE_VISITS = int(VISITS)
    try:
        yield
    finally:
        training_profile.search_visits = original_profile
        training_rating.RATING_VISITS = original_rating
        training_rating.GATE_VISITS = original_gate


def _score_rate(results):
    return (results.count("W") + results.count("D") / 2) / len(results) if results else None


def paired_games(candidate, baseline, openings, visits, cancelled, board_size=DEFAULT_BOARD_SIZE):
    # Batch all active boards on the same side of the match in one network call.
    positions = []
    for opening in openings:
        position = Position(board=_board(board_size))
        for point in opening:
            position = position.play(point)
        positions.extend((position, position))
    while not all(position.ended for position in positions):
        if cancelled.is_set():
            return
        for net, is_candidate in ((candidate, True), (baseline, False)):
            active = [i for i, position in enumerate(positions) if not position.ended and
                      (position.turn == (1 if i % 2 == 0 else -1)) == is_candidate]
            if not active:
                continue
            roots = searches(net, [positions[i] for i in active], visits, cancelled=cancelled.is_set)
            for i, root in zip(active, roots):
                positions[i] = positions[i].play(best(root))
    for i, position in enumerate(positions):
        result = position.result * (1 if i % 2 == 0 else -1)
        yield {"opening": i // 2 + 1, "side": "black" if i % 2 == 0 else "white",
               "result": "win" if result > 0 else "loss" if result < 0 else "draw",
               "plies": sum(stone != 0 for stone in position.board)}


def _legacy_gate_match(candidate, previous, cancel, board_size=DEFAULT_BOARD_SIZE):
    outcomes = {"win": "W", "draw": "D", "loss": "L"}
    results = ""
    rated, extra = openings_for(board_size)
    for openings in (rated, extra):
        games = paired_games(candidate, previous, openings, _search_visits(candidate, board_size), cancel, board_size)
        block = "".join(outcomes[game["result"]] for game in games)
        if cancel.is_set() or len(block) != 2 * len(openings):
            return None
        results += block
        points = results.count("W") + results.count("D") / 2
        if GATE_MIN_RATE == 0 or abs(points - len(results) / 2) > 2:
            break
    return results


def _mixed_net(net):
    """New mixed-training networks have no single fixed board size."""
    return isinstance(net, FCNNetwork) and getattr(net, "board_size", None) is None


def gate_match(candidate, previous, cancel, board_size=DEFAULT_BOARD_SIZE,
               on_update=None, visits_for=None):
    """Use the mixed-size gate for FCN candidates; keep legacy callers working."""
    if _mixed_net(candidate):
        if visits_for is None:
            visits_for = lambda size: _search_visits(candidate, size)
        return training_rating.gate_match(candidate, previous, cancel, on_update=on_update,
                                          visits_for=visits_for)
    return _legacy_gate_match(candidate, previous, cancel, board_size)


def performance(results, anchor=RATING_REFERENCE):
    """Estimate performance against an Elo anchor with one virtual draw."""
    if not isinstance(results, str) or not re.fullmatch("[WDL]{12}", results):
        raise ValueError("Invalid rating games")
    points = results.count("W") + results.count("D") / 2
    rate = (points + 0.5) / (len(results) + 1)
    return round(anchor + 400 * math.log10(rate / (1 - rate)))


def benchmark_games(net, reference, cancel, board_size=DEFAULT_BOARD_SIZE, on_update=None):
    """Benchmark a mixed-size FCN, retaining the archived 9/15 calibration path."""
    if _mixed_net(net):
        return training_rating.benchmark_games(net, reference, cancel, on_update=on_update)
    games = paired_games(net, reference, openings_for(board_size)[0], RATING_VISITS, cancel, board_size)
    return "".join(game["result"][0].upper() for game in games)


def random_games(net, cancel, openings=None, visits=RATING_VISITS, board_size=DEFAULT_BOARD_SIZE):
    """Play the rated model against a reproducible, uniformly random legal player."""
    openings = openings_for(board_size)[0] if openings is None else openings
    positions = []
    for opening in openings:
        position = Position(board=_board(board_size))
        for point in opening:
            position = position.play(point)
        positions.extend((position, position))
    rng = np.random.default_rng(RATING_RANDOM_SEED)
    while not all(position.ended for position in positions):
        if cancel.is_set():
            return
        active = [i for i, position in enumerate(positions) if not position.ended]
        model_turn = [i for i in active if (positions[i].turn == (1 if i % 2 == 0 else -1))]
        if model_turn:
            roots = searches(net, [positions[i] for i in model_turn], visits,
                             cancelled=cancel.is_set)
            if roots is None or cancel.is_set():
                return
            for i, root in zip(model_turn, roots):
                positions[i] = positions[i].play(best(root))
        for i in active:
            if positions[i].ended:
                continue
            if positions[i].turn != (1 if i % 2 == 0 else -1):
                legal = positions[i].legal_moves
                if not legal:
                    positions[i] = positions[i].play(-1)
                    continue
                positions[i] = positions[i].play(int(rng.choice(legal)))
    for i, position in enumerate(positions):
        result = position.result * (1 if i % 2 == 0 else -1)
        yield {"opening": i // 2 + 1, "side": "black" if i % 2 == 0 else "white",
               "result": "win" if result > 0 else "loss" if result < 0 else "draw",
               "plies": sum(stone != 0 for stone in position.board)}


def random_benchmark_games(net, cancel, openings=None, visits=RATING_VISITS,
                           board_size=DEFAULT_BOARD_SIZE, on_update=None):
    if _mixed_net(net) and openings is None and board_size == DEFAULT_BOARD_SIZE:
        games = training_rating.random_games(net, cancel, on_update=on_update)
        return "".join(game["result"][0].upper() for game in games)
    games = random_games(net, cancel, openings, visits, board_size)
    return "".join(game["result"][0].upper() for game in games)


def replay_sample(data, replay, rng):
    """Sample across the entire window of self-play by incumbent models."""
    if isinstance(data, dict):
        return training_update.replay_sample(data, replay, rng)
    recent = [sample for older in replay for sample in older]
    if not recent:
        return data, 0
    count = min(REPLAY_SAMPLES, len(data), len(recent))
    indices = rng.choice(len(recent), size=count, replace=False)
    return [*data, *(recent[index] for index in indices)], count


def split_validation(data, rng, ratio=VALIDATION_RATIO):
    """Hold out a deterministic slice of the current round for epoch selection."""
    fitting, validation = {}, {}
    for size, items in data.items():
        items = list(items)
        validation_count = max(1, int(len(items) * ratio)) if len(items) >= 4 else 0
        if validation_count <= 0:
            fitting[size] = items
            continue
        order = rng.permutation(len(items))
        held = set(int(index) for index in order[:validation_count])
        fitting[size] = [sample for index, sample in enumerate(items) if index not in held]
        validation[size] = [items[index] for index in sorted(held)]
    return fitting, validation


def augment_batch(boards, policies, rng):
    """同一局面与策略标签同步旋转、镜像，价值标签保持不变。"""
    planes = np.stack(boards)
    moves = np.stack(policies).reshape(len(boards), *planes.shape[-2:])
    cells = planes.shape[-2] * planes.shape[-1]
    for i, symmetry in enumerate(rng.integers(8, size=len(boards))):
        for array in (planes, moves):
            view = np.rot90(array[i], int(symmetry % 4), axes=(-2, -1))
            array[i] = (view[..., ::-1] if symmetry >= 4 else view).copy()
    return planes, moves.reshape(len(boards), cells)


def freeze_batch_norm(net):
    """Keep pretrained BatchNorm statistics stable on small fine-tuning batches."""
    for module in net.modules():
        if isinstance(module, torch.nn.BatchNorm2d):
            module.eval()


def _cpu_training_thread_count():
    logical = max(1, os.cpu_count() or 1)
    override = os.environ.get("QIXI_CPU_THREADS", "").strip()
    if override:
        try:
            requested = int(override)
        except ValueError:
            requested = 0
        if 1 <= requested <= 64:
            return min(requested, logical)
    return max(1, min(CPU_TRAIN_THREADS, logical))


@contextmanager
def _cpu_training_threads(device):
    """Raise CPU training threads temporarily without lowering explicit settings."""
    if device.type != "cpu":
        yield None
        return
    previous = torch.get_num_threads()
    override = os.environ.get("QIXI_CPU_THREADS", "").strip()
    requested = _cpu_training_thread_count()
    explicit = False
    if override:
        try:
            explicit = 1 <= int(override) <= 64
        except ValueError:
            explicit = False
    target = requested if explicit else max(previous, requested)
    changed = target != previous
    if changed:
        torch.set_num_threads(target)
    try:
        yield target
    finally:
        if changed:
            torch.set_num_threads(previous)


def _snapshot_training_state(net, optimizer):
    """Copy weights and optimizer state on CPU so a rejected round can be rolled back."""
    weights = {name: tensor.detach().cpu().clone() for name, tensor in net.state_dict().items()}
    saved = optimizer.state_dict()
    state = {
        "state": {key: {name: (value.detach().cpu().clone() if torch.is_tensor(value) else value)
                        for name, value in values.items()}
                  for key, values in saved["state"].items()},
        "param_groups": deepcopy(saved["param_groups"]),
    }
    return weights, state


def _restore_training_state(net, optimizer, snapshot):
    weights, state = snapshot
    net.load_state_dict(weights)
    optimizer.load_state_dict(deepcopy(state))


def _rating_record(results):
    if results is None:
        return None
    if (not isinstance(results, str) or len(results) not in (4, 12, 24, 36, 48)
            or not re.fullmatch("[WDL]+", results)):
        raise ValueError("Invalid rating games")
    points = results.count("W") + results.count("D") / 2
    return {"results": results, "wins": results.count("W"), "draws": results.count("D"),
            "losses": results.count("L"), "scoreRate": points / len(results)}


def _bounded_rating(rating):
    return max(RATING_MIN, min(RATING_MAX, round(rating)))


def elo_update(rating, results, opponent_rating, *, k=24, max_delta=160):
    """Apply one bounded Elo update to a short head-to-head sample."""
    record = _rating_record(results)
    if record is None:
        return 0
    expected = 1 / (1 + 10 ** ((opponent_rating - rating) / 400))
    delta = round(k * min(12, len(results)) * (record["scoreRate"] - expected))
    return max(-max_delta, min(max_delta, delta))


def random_sanity_adjustment(rating, results):
    """Keep extreme ratings consistent with the 1000-point random-move anchor."""
    record = _rating_record(results)
    if record is None:
        return 0, ""
    rate = record["scoreRate"]
    if rate >= .75 and rating < 1125:
        return 1125 - rating, "对随机落子基准明显偏强，已上调到保守下限"
    if rate <= .25 and rating > 900:
        return 900 - rating, "对随机落子基准明显偏弱，已下调到保守上限"
    if rate > .5 and rating < RATING_ANCHOR:
        return RATING_ANCHOR - rating, "对随机落子基准得分占优，已上调到基准分"
    if rate < .5 and rating > 1350:
        return 1350 - rating, "对随机落子基准的得分不支持高分段，已做封顶校正"
    return 0, ""


def calibrated_rating(reference_results, random_results=None, base_rating=RATING_REFERENCE):
    """Estimate a checkpoint rating and conservatively reconcile random-move evidence."""
    raw = performance(reference_results, base_rating)
    adjustment, reason = random_sanity_adjustment(raw, random_results)
    return {"rating": _bounded_rating(raw + adjustment), "rawRating": raw,
            "ratingAdjustment": adjustment, "ratingAdjustmentReason": reason}


# Measured using benchmark_games on the bundled checkpoints. Keep in sync with
# RATING_OPENINGS and RATING_VISITS (verified by the calibration test).
BUILTIN_RESULTS = {20: "DLLLLDLLLLLL", 80: "DLDDLDLDDLDL", 200: "LWDDWLDDDDWL"}

# Measured with random_benchmark_games. The random player is the 1000 Elo anchor.
BUILTIN_RANDOM_RESULTS = {20: "WWWWWWWWWWWW", 80: "WWWWWWWWWWWW", 200: "WWWWWWWWWWWW"}


def _builtin_manifest_metadata():
    try:
        payload = json.loads((BUILTINS / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    levels = payload.get("levels")
    default_time = payload.get("trainedAt")
    records = {}
    if isinstance(levels, dict):
        for level, record in levels.items():
            if not isinstance(record, dict) or type(record.get("round")) is not int:
                continue
            entry = dict(record)
            entry["level"] = level
            if "trainedAt" not in entry and default_time:
                entry["trainedAt"] = default_time
            records[record["round"]] = entry
    return records


def builtin_models():
    models = []
    try:
        paths = sorted((path for path in BUILTINS.iterdir()
                        if not path.is_symlink() and path.is_file()
                        and re.fullmatch(r"round-\d{5,}\.pt", path.name)),
                       key=lambda path: path.name)
    except OSError:
        return models
    metadata = _builtin_manifest_metadata()
    for path in paths:
        number = int(path.name[6:-3])
        filename = path.name
        meta = metadata.get(number, {})
        reference = BUILTIN_RESULTS.get(number)
        random = BUILTIN_RANDOM_RESULTS.get(number)
        if reference is not None:
            rated = calibrated_rating(reference, random)
            rating_version = RATING_VERSION
            rating_source = "random-anchor"
        else:
            random = meta.get("random") if isinstance(meta.get("random"), str) else None
            raw_rating = meta.get("rating")
            if type(raw_rating) is int and not isinstance(raw_rating, bool) and RATING_MIN <= raw_rating <= RATING_MAX:
                rated = {"rating": raw_rating, "rawRating": raw_rating,
                         "ratingAdjustment": 0, "ratingAdjustmentReason": ""}
                version = meta.get("ratingVersion", RATING_VERSION)
                rating_version = version if type(version) is int and 1 <= version <= RATING_VERSION else RATING_VERSION
                source = meta.get("ratingSource")
                rating_source = source if isinstance(source, str) and source else "training"
            else:
                rated = {"rating": None, "rawRating": None, "ratingAdjustment": 0,
                         "ratingAdjustmentReason": ""}
                rating_version = 0
                rating_source = "unrated"
        trained_at = meta.get("trainedAt") if isinstance(meta.get("trainedAt"), str) else ""
        sizes = meta.get("sizes")
        sizes = ([size for size in sizes if type(size) is int and size in TRAINING_SIZES]
                 if isinstance(sizes, list) else [])
        if not sizes:
            sizes = list(BOARD_SIZES)
        models.append({
            "id": f"builtin:{number}", "key": f"builtin:{number}", "kind": "builtin",
            "category": "内置模型", "round": number,
            "name": trained_model_name(trained_at, rated["rating"], number),
            "trainedAt": trained_at,
            "file": filename, "opponent": BUILTIN_OPPONENTS.get(number),
            "boardSize": DEFAULT_BOARD_SIZE, "sizes": sizes,
            "seedKey": f"builtin:{number}", "seedable": True,
            "playable": number in BUILTIN_OPPONENTS,
            "reference": reference, "random": random, "randomAnchor": RATING_ANCHOR,
            "ratingVersion": rating_version,
            "ratingSource": rating_source,
            **rated,
        })
    return models


def rated_metrics_v2(metrics, initial_rating, reference_rating):
    """Rebuild bounded per-round ratings from the saved outcomes."""
    previous = initial_rating
    rows = []
    for index, metric in enumerate(metrics, 1):
        if not isinstance(metric, dict) or metric.get("round") != index:
            raise ValueError("Invalid metric round")
        row = {key: metric[key] for key in ("round", "policy", "value")}
        if "selfPlay" in metric:
            row["selfPlay"] = metric["selfPlay"]
        if isinstance(metric.get("diagnostics"), dict):
            row["diagnostics"] = dict(metric["diagnostics"])
        accepted = metric.get("accepted")
        if accepted is not None and type(accepted) is not bool:
            raise ValueError("Invalid gate result")
        match = metric.get("match")
        if match is not None:
            record = _rating_record(match)
            if record is None:
                raise ValueError("Invalid paired games")
            row.update(match=match, winRate=record["wins"] / len(match), scoreRate=record["scoreRate"])
            row.update(gateBlackRate=_score_rate(match[0::2]), gateWhiteRate=_score_rate(match[1::2]))
            if "diagnostics" in row:
                first, extra = training_rating.gate_openings()
                by_size = {str(size): "" for size in PLAYABLE_SIZES}
                for offset, (size, _) in enumerate(first + extra):
                    by_size[str(size)] += match[2 * offset:2 * offset + 2]
                row["diagnostics"]["gateBySize"] = by_size
        rating = previous
        adjustments = []
        if match is not None and accepted is not False:
            delta = elo_update(rating, match, previous)
            rating = _bounded_rating(rating + delta)
            adjustments.append({"source": "previous", "delta": delta})
        elif accepted is False:
            adjustments.append({"source": "gate", "delta": 0})
        reference = metric.get("reference")
        if reference is not None:
            _rating_record(reference)
            # 晋级赛已经给出相对上一版的连续分差；独立参考局只作诊断，
            # 否则同一段进步会同时通过上一版和内置参考重复计入 Elo。
            delta = 0
            if match is None and accepted is not False:
                delta = elo_update(rating, reference, reference_rating)
                rating = _bounded_rating(rating + delta)
            row.update(reference=reference, referenceRating=reference_rating,
                       rawScoreRate=_rating_record(reference)["scoreRate"])
            adjustments.append({"source": "reference", "delta": delta})
        random = metric.get("random")
        adjustment, reason = random_sanity_adjustment(rating, random)
        if adjustment and accepted is not False:
            rating = _bounded_rating(rating + adjustment)
            adjustments.append({"source": "random", "delta": adjustment, "reason": reason})
        if random is not None:
            row["random"] = random
            row["randomScoreRate"] = _rating_record(random)["scoreRate"]
        row.update(elo=rating, delta=rating - previous, ratingVersion=RATING_VERSION,
                   ratingAnchor=RATING_ANCHOR, ratingAdjustments=adjustments,
                   referenceRating=reference_rating)
        if accepted is not None:
            row["accepted"] = accepted
        if "gateScoreRate" in metric:
            row["gateScoreRate"] = metric["gateScoreRate"]
        if "replay" in metric:
            row["replay"] = metric["replay"]
        for name in ("initial", "vsSeed", "startRating"):
            if name in metric:
                row[name] = metric[name]
        if index == 1:
            row["startRating"] = initial_rating
        rows.append(row)
        previous = rating
    return rows


def rated_metrics(metrics):
    """Rebuild comparable ratings, retaining legacy relative scores for old reports."""
    if metrics and any(type(metric.get("ratingVersion")) is int
                       and metric["ratingVersion"] in (2, RATING_VERSION) for metric in metrics):
        initial = metrics[0].get("startRating", RATING_ANCHOR)
        reference_rating = metrics[0].get("referenceRating")
        if type(initial) is not int:
            raise ValueError("Invalid starting rating")
        if type(reference_rating) is not int:
            reference_rating = next((item["rating"] for item in builtin_models() if item["round"] == 200),
                                    RATING_REFERENCE)
        return rated_metrics_v2(metrics, initial, reference_rating)
    rating = 1500
    rows = []
    for metric in metrics:
        row = {key: metric[key] for key in ("round", "policy", "value")}
        results = metric.get("match")
        if results is not None:
            record = _rating_record(results)
            if record is None:
                raise ValueError("Invalid paired games")
            points = record["wins"] + record["draws"] / 2
            delta = int(32 * (points - len(results) / 2))
            row.update(match=results, winRate=results.count("W") / len(results),
                       scoreRate=record["scoreRate"], delta=delta)
            if rating is not None:
                rating += delta
                row["elo"] = rating
        else:
            rating = None
        if "reference" in metric:
            row["reference"] = metric["reference"]
            row["rating"] = performance(row["reference"])
        if not rows and "initial" in metric:
            row["initial"] = metric["initial"]
            row["startRating"] = performance(row["initial"])
        if "vsSeed" in metric:
            if _rating_record(metric["vsSeed"]) is None:
                raise ValueError("Invalid seed games")
            row["vsSeed"] = metric["vsSeed"]
        if "rating" in row:
            before = rows[-1].get("rating") if rows else row.get("startRating")
            row["elo"] = row["rating"]
            row["delta"] = row["rating"] - before if before is not None else None
        rows.append(row)
    return rows


def _is_link(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _builtin_round(path):
    if path is None:
        return None
    try:
        resolved = Path(path).resolve(strict=True)
    except OSError:
        return None
    match = re.fullmatch(r"round-(\d{5})\.pt", resolved.name)
    if not match or resolved.parent != BUILTINS.resolve():
        return None
    return int(match.group(1))


def best_round(metrics):
    eligible = (row for row in metrics if row.get("accepted") is True and type(row.get("elo")) is int)
    winner = max(eligible, key=lambda row: (row["elo"], row["round"]), default=None)
    return winner["round"] if winner else 0


def _clean_report(data, name):
    """Select only the known fields; never trust paths from the stored JSON."""
    stamp, run_id = REPORT_NAME.fullmatch(name).groups()
    if not isinstance(data, dict) or data.get("id") != run_id:
        raise ValueError("Invalid report ID")
    board_size = data.get("boardSize")
    raw_sizes = data.get("trainingSizes")
    if raw_sizes is None:
        board_size = DEFAULT_BOARD_SIZE if board_size is None else board_size
        if type(board_size) is not int or board_size not in BOARD_SIZES:
            raise ValueError("Invalid board size")
        training_sizes = [board_size]
    else:
        if (not isinstance(raw_sizes, list) or not 1 <= len(raw_sizes) <= len(TRAINING_SIZES)
                or any(type(size) is not int or size not in TRAINING_SIZES for size in raw_sizes)
                or len(set(raw_sizes)) != len(raw_sizes)):
            raise ValueError("Invalid training sizes")
        training_sizes = sorted(raw_sizes)
        if board_size is not None and (type(board_size) is not int or board_size not in BOARD_SIZES):
            raise ValueError("Invalid board size")
    cells = max(training_sizes) ** 2
    profile_id = data.get("profileId")
    if profile_id is not None and (not isinstance(profile_id, str) or not profile_id.isprintable()
                                   or not 1 <= len(profile_id) <= 64):
        raise ValueError("Invalid training profile")
    raw_games_by_size = data.get("gamesBySize")
    games_by_size = {}
    if raw_games_by_size is not None:
        if not isinstance(raw_games_by_size, dict) or len(raw_games_by_size) > len(TRAINING_SIZES):
            raise ValueError("Invalid games by size")
        for key, value in raw_games_by_size.items():
            if isinstance(key, str) and key.isdigit():
                key = int(key)
            if type(key) is not int or key not in TRAINING_SIZES:
                raise ValueError("Invalid games by size")
            if type(value) is not int or value < 0:
                raise ValueError("Invalid games by size")
            games_by_size[str(key)] = value
    architecture = None
    raw_architecture = data.get("architecture")
    if raw_architecture is not None:
        if (not isinstance(raw_architecture, dict)
                or type(raw_architecture.get("width")) is not int
                or type(raw_architecture.get("blocks")) is not int
                or not 1 <= raw_architecture["width"] <= 512
                or not 0 <= raw_architecture["blocks"] <= 32
                or (raw_architecture.get("arch") not in (None, "fcn"))):
            raise ValueError("Invalid network architecture")
        architecture = {"width": raw_architecture["width"], "blocks": raw_architecture["blocks"]}
        if raw_architecture.get("arch") == "fcn":
            architecture["arch"] = "fcn"
    start, finish = (datetime.strptime(data[key], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                     for key in ("startedAt", "finishedAt"))
    if finish < start or finish.strftime("%Y%m%d%H%M%S") != stamp:
        raise ValueError("Invalid report timestamp")

    def bounded(value, lo, hi):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError("Invalid report count")
        return value

    if data.get("kind") == "upload":
        label = data["label"]
        if (not isinstance(label, str) or not label.lower().endswith(".pt")
                or Path(label).name != label or len(label) > 255 or not label.isprintable()):
            raise ValueError("Invalid weight name")
        report = {"kind": "upload", "id": run_id, "label": label, "status": "finished",
                  "startedAt": data["startedAt"], "finishedAt": data["finishedAt"],
                  "sourceRound": bounded(data["sourceRound"], 0, 10**9), "location": "local",
                  **({"boardSize": board_size} if board_size is not None else {}),
                  **({"architecture": architecture} if architecture else {}),
                  "compute": "本机", "checkpoint": f"{OUTPUT_RELATIVE}{run_id}-latest.pt",
                  "manifest": f"{OUTPUT_RELATIVE}{name}", "metrics": [], "completedRounds": 1}
        if profile_id is not None:
            report["profileId"] = profile_id
        if raw_sizes is not None:
            report["trainingSizes"] = training_sizes
        return report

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
        cleaned.append(row)
    count = len(cleaned)
    if status == "finished" and count != rounds:
        raise ValueError("Incomplete finished report")

    location, compute, checkpoint = (data[key] for key in ("location", "compute", "checkpoint"))
    if (location not in ("local", "remote") or
            (location == "local" and compute != "本机" and not (
                data.get("retrieved") is True and isinstance(compute, str) and ALIAS.fullmatch(compute))) or
            (location == "remote" and (not isinstance(compute, str) or not ALIAS.fullmatch(compute)))):
        raise ValueError("Invalid compute location")
    if checkpoint:
        if (not isinstance(checkpoint, str) or not checkpoint.startswith(OUTPUT_RELATIVE)
                or not CHECKPOINT_NAME.fullmatch(checkpoint[len(OUTPUT_RELATIVE):])
                or (location == "local" and checkpoint != f"{OUTPUT_RELATIVE}{run_id}-latest.pt")):
            raise ValueError("Invalid checkpoint")
    elif checkpoint != "":
        raise ValueError("Invalid checkpoint")

    seed = data.get("seed")
    if seed is not None and (not isinstance(seed, str) or not re.fullmatch(
            r"(?:[a-f0-9]{12}-(?:latest|r[1-9]|r1[0-9]|r20)|round-00(?:050|125|200)|[^/\\\x00-\x1f]{1,255}\.pt)",
            seed, re.IGNORECASE)):
        raise ValueError("Invalid seed checkpoint")
    label = data.get("seedName")
    if label is not None and (not isinstance(label, str) or not label.isprintable()
                              or len(label) > 300 or "/" in label or chr(92) in label):
        raise ValueError("Invalid model label")
    seed_rating = data.get("seedRating")
    if seed_rating is not None and (type(seed_rating) is not int
                                    or not RATING_MIN <= seed_rating <= RATING_MAX):
        raise ValueError("Invalid seed rating")
    metrics = rated_metrics(cleaned)
    best_only = data.get("bestOnly") is True
    selected = best_round(metrics) if best_only else max(
        (row["round"] for row in cleaned if row.get("accepted") is not False), default=0)
    continuous = profile_id == CONTINUOUS_ID
    if continuous:
        selected = count
        for raw, metric in zip(cleaned, metrics, strict=True):
            metric["champion"] = bounded(raw["champion"], 0, metric["round"])
            if raw.get("device") in ("cpu", "cuda"):
                metric["device"] = raw["device"]
            for key in ("seconds", "lr", "train", "validation", "reviewed", "selected", "epochCount",
                        "validationLoss", "gateLow", "gateHigh", "baselineLow", "baselineHigh"):
                if key in raw and type(raw[key]) in (float, int) and 0 <= raw[key] <= 1e9:
                    metric[key] = raw[key]
            if raw.get("rollback") is True:
                metric["rollback"] = True
            for key, lengths in (("gateWdl", (100, 200)), ("baselineWdl", (200,)), ("blindWdl", (500,))):
                if key in raw:
                    wdl = raw[key]
                    if not isinstance(wdl, str) or len(wdl) not in lengths or not re.fullmatch("[WDL]+", wdl):
                        raise ValueError("Invalid continuous evaluation")
                    metric[key] = wdl
    max_games = count * (300 if continuous else GAMES)
    games = bounded(data["games"], 0, max_games)
    if raw_games_by_size is None:
        games_by_size = {str(training_sizes[0]): games}
    report = {**({"retrieved": True} if location == "local" and compute != "本机" else {}),
              **({"bestOnly": True} if best_only else {}),
              **({"seed": seed} if seed else {}), **({"seedName": label} if label else {}),
              **({"seedRating": seed_rating} if seed_rating is not None else {}),
              "id": run_id, "startedAt": data["startedAt"],
              "finishedAt": data["finishedAt"], "status": status,
              **({"boardSize": board_size} if board_size is not None else {}),
              **({"architecture": architecture} if architecture else {}),
              "rounds": rounds, "completedRounds": count,
              "checkpointRound": selected if checkpoint else 0,
              "trainingSizes": training_sizes, "gamesBySize": games_by_size,
              "games": games,
              "samples": bounded(data["samples"], 0, max_games * cells), "metrics": metrics,
              "elapsed": elapsed, "compute": compute, "location": location, "checkpoint": checkpoint,
              "manifest": f"{OUTPUT_RELATIVE}{name}"}
    if profile_id is not None:
        report["profileId"] = profile_id
    return report


def _sample_size(planes):
    array = np.asarray(planes)
    if array.ndim == 3 and array.shape[-1] == array.shape[-2]:
        return int(array.shape[-1])
    return DEFAULT_BOARD_SIZE


def _bucket_samples(samples):
    """Normalize a per-size sample mapping or a legacy flat sample list."""
    if isinstance(samples, dict):
        return {int(size): list(items) for size, items in samples.items() if items}
    buckets = {}
    for planes, policy, value in samples or ():
        buckets.setdefault(_sample_size(planes), []).append((planes, policy, value))
    return buckets


def _normalize_round_data(result):
    """Accept the mixed round tuple or a legacy ``(samples, health)`` patch."""
    if result is None:
        return None
    if not isinstance(result, (tuple, list)):
        raise ValueError("训练轮次数据格式无效")
    if len(result) == 3:
        samples, health, counts = result
    elif len(result) == 2:
        samples, health = result
        counts = {}
    else:
        raise ValueError("训练轮次数据格式无效")
    samples = _bucket_samples(samples)
    counts = {int(size): int(count or 0) for size, count in (counts or {}).items()}
    if not counts:
        total = (int((health or {}).get("blackWins", 0)) +
                 int((health or {}).get("whiteWins", 0)) +
                 int((health or {}).get("draws", 0)))
        if samples:
            counts[next(iter(samples))] = total
    counts = {size: counts.get(size, 0) for size in TRAINING_SIZES}
    return samples, health or {}, counts


class Training:
    def __init__(self, output=OUTPUT, device="cpu", *, manual_submit=False, rng_seed=None):
        self.output = Path(output)
        self.simulation_visits = None
        self.rng_seed = rng_seed
        self.manual_submit = manual_submit
        self.draft = None
        self.work_dir = self.output
        self.device = torch.device(device)
        self.remote = None
        self.host_metrics = None
        self.process = None
        self.worker = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.closed = False
        self._reset_state()

    def snapshot(self):
        with self.lock:
            snapshot = {**self.state, "localDevice": self.device.type}
            if self.local_started is not None and snapshot["phase"] in ("running", "stopping"):
                snapshot["elapsed"] = max(snapshot["elapsed"], int(time.monotonic() - self.local_started))
            return snapshot

    def _update(self, **changes):
        with self.lock:
            self.state.update(changes)

    def _learning(self, **changes):
        with self.lock:
            learning = {**(self.state["learning"] or {}), **changes}
            if changes.get("stage") in ("prepare", "selfplay", "samples", "update", "save", "transfer"):
                learning.pop("evaluation", None)
            self.state["learning"] = learning

    def _publish_evaluation(self, phase, update):
        game = update.get("game") if isinstance(update, dict) else None
        if not isinstance(game, dict):
            return
        size = game.get("size")
        board = game.get("board")
        if type(size) is not int or not isinstance(board, list) or len(board) != size * size:
            return
        number = game.get("number")
        if type(number) is not int or number < 1:
            return
        ply = game.get("ply")
        if type(ply) is not int or ply < 0:
            ply = sum(stone != 0 for stone in board)
        summary = {
            "phase": phase,
            "completed": int(update.get("completed") or 0),
            "total": int(update.get("total") or 0),
            "wins": int(update.get("wins") or 0),
            "draws": int(update.get("draws") or 0),
            "losses": int(update.get("losses") or 0),
            "game": {
                "number": number,
                "opening": int(game.get("opening") or 0),
                "side": "black" if game.get("side") == "black" else "white",
                "size": size,
                "last": game.get("last"),
                "ply": ply,
                "turn": "black" if game.get("turn") == "black" else "white",
                "ended": bool(game.get("ended")),
                "result": game.get("result") if game.get("ended") else None,
            },
        }
        with self.lock:
            self.state.update(
                board=list(board),
                boardSize=size,
                gameId=f"{phase}-{number}",
                ply=ply,
                last=game.get("last"),
            )
            self.state["learning"] = {
                **(self.state["learning"] or {}),
                "stage": "evaluate",
                "evaluation": summary,
            }

    def set_remote(self, remote):
        with self.lock:
            self.remote = remote

    def start(self, rounds, seed=None, seed_name=None, seed_rating=None, board_size=None, *,
              profile_id=None, simulation_visits=None, resume=None):
        if type(rounds) is not int or not 1 <= rounds <= MAX_ROUNDS:
            raise ValueError(f"训练轮数须为 1–{MAX_ROUNDS} 的整数。")
        if simulation_visits is not None and (type(simulation_visits) is not int or simulation_visits < 1):
            raise ValueError("模拟搜索次数必须为正整数。")
        if profile_id is not None and profile_id not in (PROFILE_ID, CONTINUOUS_ID):
            raise ValueError("训练方案无效，请更新棋习后重试。")
        continuous = profile_id == CONTINUOUS_ID
        if continuous and (rounds < training_profile.CONTINUOUS_ROUNDS_MIN
                           or rounds % training_profile.CONTINUOUS_ROUNDS_STEP):
            raise ValueError(
                f"连续混训轮数须为 {training_profile.CONTINUOUS_ROUNDS_STEP} 的倍数"
                f"（{training_profile.CONTINUOUS_ROUNDS_MIN}–{MAX_ROUNDS}）。")
        if continuous and (not seed or resume is not None):
            raise ValueError("连续混训需要 FCN 起始模型，不能与旧版断点同时使用。")
        builtin_round = _builtin_round(seed)
        loaded = load_net(seed)[0] if seed else None
        if loaded is not None and not isinstance(loaded, FCNNetwork):
            raise ValueError("连续混训只接受全卷积（FCN）起始权重，请改选新版自训模型或内置权重。")
        if board_size is None:
            board_size = DEFAULT_BOARD_SIZE
        if type(board_size) is not int or board_size not in BOARD_SIZES:
            raise ValueError("训练棋盘尺寸须为 9 或 15。")
        if seed_rating is None:
            seed_rating = next((model["rating"] for model in builtin_models()
                                if seed is not None and seed == BUILTINS / model["file"]),
                               RATING_ANCHOR)
        if type(seed_rating) is not int or not RATING_MIN <= seed_rating <= RATING_MAX:
            raise ValueError("无效的起始 Elo。")
        with self.lock:
            if self.closed or self.state["phase"] in ("running", "stopping"):
                raise ValueError("当前已有训练任务，或正在关闭。")
            if self.state.get("pending"):
                raise ValueError("请先提交或放弃上一次训练结果。")
            if self.remote is not None:
                from remote_compute import MAX_TRAINING_ROUNDS
                if rounds > MAX_TRAINING_ROUNDS:
                    raise ValueError(f"远程训练最多支持 {MAX_TRAINING_ROUNDS} 轮。")
            self.simulation_visits = simulation_visits
            self.resume = resume
            if (seed and builtin_round is None and self.remote is not None
                    and getattr(self.remote, "kind", "alias") != "password"):
                raise ValueError("当前远程连接方式无法上传起始模型，请改用密码连接或选择内置模型。")
            if self.manual_submit:
                if _is_link(self.output):
                    raise ValueError("训练输出目录无效。")
                self.output.mkdir(parents=True, exist_ok=True)
                self.draft = tempfile.TemporaryDirectory(dir=self.output, prefix=".draft-")
                self.work_dir = Path(self.draft.name)
            self.cancel.clear()
            self.state = {"phase": "running", "profileId": profile_id or PROFILE_ID,
                          "simulationVisits": self.simulation_visits,
                          "trainingSizes": list(TRAINING_SIZES),
                          "playableSizes": list(PLAYABLE_SIZES), "rounds": rounds,
                          "round": 1, "completedInRound": 0,
                          "games": 0, "samples": 0, "metrics": [],
                          "board": [0] * (board_size * board_size),
                          "boardSize": board_size, "gameId": None, "ply": 0, "last": None,
                          "gamesBySize": {size: 0 for size in TRAINING_SIZES},
                          "checkpoint": "", "elapsed": 0,
                          "ratingAnchor": RATING_ANCHOR, "seedRating": seed_rating,
                          "learning": {"stage": "prepare", "round": 1}, "learner": None}
            remote = self.remote
            self.run_id = uuid4().hex[:12]
            self.state["runId"] = self.run_id
            self.host_metrics = ComputeMetrics(remote=remote, run_id=self.run_id, idle_timeout=5)
            if seed:
                self.state["seed"] = seed.name
            if seed_name:
                self.state["seedName"] = seed_name
            self.started_at = datetime.now(timezone.utc)
            self.remote_run = remote is not None
            self.local_started = None if self.remote_run else time.monotonic()
            self.state["compute"] = remote.alias if remote else "本机"
            target, args = ((self._run_remote, (rounds, remote, seed, seed_name, seed_rating, board_size,
                                                profile_id, simulation_visits, builtin_round))
                            if remote else (self._run, (rounds, seed, board_size)))
            if continuous:
                target, args = ((self._run_remote,
                                 (rounds, remote, seed, seed_name, seed_rating, board_size,
                                  profile_id, simulation_visits, builtin_round))
                                if remote else
                                (self._run_continuous, (rounds, seed, simulation_visits)))
            worker = threading.Thread(target=target, args=args, daemon=True)
            try:
                worker.start()
                self.worker = worker
            except RuntimeError:
                self._finish_locked("failed")
        return self.snapshot()

    def _reset_state(self):
        self.local_started = None
        self.state = {"phase": "idle", "profileId": CONTINUOUS_ID,
                      "trainingSizes": [], "playableSizes": list(PLAYABLE_SIZES),
                      "rounds": 0, "round": 0, "completedInRound": 0,
                      "games": 0, "samples": 0, "metrics": [], "board": [],
                      "boardSize": 0, "gameId": None, "ply": 0, "last": None,
                      "gamesBySize": {}, "checkpoint": "", "elapsed": 0,
                      "learning": None, "learner": None}

    def forget_saved(self, run_id, whole_run):
        with self.lock:
            if self.state.get("runId") == run_id and self.state.get("submitted"):
                if whole_run:
                    self._reset_state()
                elif not (self.output / f"{run_id}-latest.pt").is_file():
                    self.state["checkpoint"] = ""
                    self.state["learner"] = None

    def resolve_draft(self, run_id, submit):
        with self.lock:
            if not self.state.get("pending") or run_id != self.run_id:
                raise ValueError("待提交任务已变化，请刷新后重试。")
            if submit:
                if _is_link(self.output) or _is_link(self.work_dir):
                    raise ValueError("训练输出目录无效。")
                for source, filename in self.pending_files:
                    if not source.is_file() or _is_link(source):
                        raise ValueError("训练临时文件缺失，请检查训练目录。")
                    dest = self.output / filename
                    if not dest.exists() or not source.samefile(dest):
                        os.link(source, dest)
                self.state.update(pending=False, submitted=True)
            else:
                self._reset_state()
            self.draft.cleanup()
            self.draft = None
            return dict(self.state)

    def upload(self, source):
        """Validate the exact bytes that will be saved, without activating a model."""
        source = Path(source)
        if source.suffix.lower() != ".pt" or _is_link(self.output):
            raise ValueError("Invalid source or destination")
        with source.open("rb") as file:
            raw = file.read(32 * 1024 * 1024 + 1)
        if len(raw) > 32 * 1024 * 1024:
            raise ValueError("Oversized checkpoint")
        model, index = load_net(io.BytesIO(raw))
        with torch.inference_mode():
            outputs = model(torch.from_numpy(encode(Position())[None]))
            if not all(torch.isfinite(item).all() for item in outputs):
                raise ValueError("Invalid model output")
        board_size = getattr(model, "board_size", DEFAULT_BOARD_SIZE)
        training_sizes = list(TRAINING_SIZES) if board_size is None else [board_size]
        run_id = uuid4().hex[:12]
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        name = f"{now:%Y%m%d%H%M%S}-{run_id}-result.json"
        report = _clean_report(dict(kind="upload", label=source.name, sourceRound=index,
                                    boardSize=board_size, architecture=dict(model.config),
                                    trainingSizes=training_sizes,
                                    profileId=PROFILE_ID if board_size is None else None,
                                    id=run_id, startedAt=stamp, finishedAt=stamp), name)
        self.output.mkdir(parents=True, exist_ok=True)
        with (self.output / f"{run_id}-latest.pt").open("xb") as file:
            file.write(raw)
        with (self.output / name).open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False)
        report["weights"] = [{"round": 1, "filename": f"{run_id}-latest.pt"}]
        return report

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
        if self.manual_submit and (status == "failed" or not self.state["metrics"]):
            self.draft.cleanup()
            self.draft = None
            return
        path = self.work_dir / name
        temporary = path.with_suffix(".tmp")
        checkpoint = self.state["checkpoint"].removeprefix("远程：")
        report = {key: self.state[key] for key in ("rounds", "games", "samples", "metrics", "elapsed", "compute")}
        report["profileId"] = self.state.get("profileId", PROFILE_ID)
        report["trainingSizes"] = list(self.state.get("trainingSizes") or TRAINING_SIZES)
        report["gamesBySize"] = {str(size): int(count) for size, count in
                                 (self.state.get("gamesBySize") or {}).items()}
        learner = self.state.get("learner")
        architecture = learner.get("architecture") if learner else None
        if isinstance(architecture, dict) and architecture:
            report["architecture"] = dict(architecture)
        continuous = report["profileId"] == CONTINUOUS_ID
        if self.manual_submit or continuous:
            report["bestOnly"] = True
            if not continuous and not best_round(report["metrics"]):
                checkpoint = ""
                self.state["checkpoint"] = ""
        if "seed" in self.state:
            report["seed"] = self.state["seed"]
        if "seedName" in self.state:
            report["seedName"] = self.state["seedName"]
        if "seedRating" in self.state:
            report["seedRating"] = self.state["seedRating"]
        report.update(id=self.run_id, startedAt=self.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      finishedAt=finish.strftime("%Y-%m-%dT%H:%M:%SZ"), status=status,
                      location="remote" if self.remote_run and not self.manual_submit else "local",
                      retrieved=self.remote_run and self.manual_submit, checkpoint=checkpoint)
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
            if self.manual_submit:
                selected = report["checkpointRound"]
                self.pending_files = []
                if selected:
                    last = selected if continuous else max(
                        row["round"] for row in report["metrics"] if row.get("accepted") is True)
                    suffix = "latest" if self.remote_run or selected == last else f"r{selected}"
                    self.pending_weight = self.work_dir / f"{self.run_id}-{suffix}.pt"
                    self.pending_files.append((self.pending_weight, f"{self.run_id}-latest.pt"))
                if continuous:
                    folder = self.work_dir / self.run_id
                    if folder.is_dir():
                        for artifact in folder.iterdir():
                            if (artifact.name in ("continuous.pt", "metrics.json", "blind.json")
                                    or artifact.match("champion-*.pt")):
                                self.pending_files.append((artifact, f"{self.run_id}-{artifact.name}"))
                self.pending_files.append((path, name))
                self.state.update(pending=True, bestOnly=True, checkpointRound=selected)
                if self.state.get("learner"):
                    self.state["learner"] = {**self.state["learner"], "checkpointRound": selected}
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
            worker = self.worker
        if process is not None:
            self._kill_if_running(process)
        # Let an interrupted local comparison persist already saved rounds on exit.
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2)
        if self.draft and (worker is None or not worker.is_alive()):
            self.draft.cleanup()
            self.draft = None

    def _run_remote(self, rounds, remote, seed=None, seed_name=None, seed_rating=None,
                    board_size=DEFAULT_BOARD_SIZE, profile_id=None, simulation_visits=None,
                    builtin_round=None):
        from remote_compute import clean_training_snapshot

        process = None
        started = time.monotonic()
        outcome = "failed"
        error = "远程训练未完成。请检查 SSH 别名、远程环境和工作进程。"
        options = {"board_size": board_size}
        if profile_id is not None:
            options.update(profile_id=profile_id, training_sizes=list(TRAINING_SIZES))
        if simulation_visits is not None:
            options["simulation_visits"] = simulation_visits
        if builtin_round is not None and getattr(remote, "kind", "alias") != "password":
            options["builtin_round"] = builtin_round
            seed = None
        snapshot_sizes = options.get("training_sizes")
        try:
            if self.manual_submit:
                process = remote.training(rounds, seed, seed_name, seed_rating, draft=True,
                                          **options)
            else:
                process = (remote.training(rounds, seed, seed_name, seed_rating, **options)
                           if seed is not None or seed_name is not None
                           else remote.training(rounds, **options))
            with self.lock:
                self.process = process
                cancelled = self.cancel.is_set()
            if cancelled:
                self._signal_remote_stop(process)
            next_heartbeat = 0.0
            while line := process.stdout.readline(65537):
                snapshot = clean_training_snapshot(line, rounds, board_size,
                                                   training_sizes=snapshot_sizes)
                if (profile_id is not None and snapshot["phase"] == "running"
                        and time.monotonic() >= next_heartbeat):
                    # 只在持续收到有效进度时续期。旧版工作端会忽略未知控制行。
                    process.stdin.write(b"ping\n")
                    process.stdin.flush()
                    next_heartbeat = time.monotonic() + 15
                if self.manual_submit:
                    snapshot["checkpoint"] = ""
                    if snapshot["phase"] in ("finished", "cancelled"):
                        self._learning(stage="transfer")
                        snapshot["checkpoint"] = self._receive_weights(
                            process.stdout, snapshot["metrics"],
                            checkpoint_round=(len(snapshot["metrics"])
                                              if profile_id == CONTINUOUS_ID else 0))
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
                if self.cancel.is_set() and outcome == "failed" and not (self.manual_submit and self.state["metrics"]):
                    outcome = "cancelled"
                self._finish_locked(outcome, error=error if outcome == "failed" else "",
                                    elapsed=max(self.state["elapsed"], int(time.monotonic() - started)))

    def _receive_weights(self, stream, metrics, checkpoint_round=0):
        index = checkpoint_round if checkpoint_round else best_round(metrics)
        latest = ""
        if index:
            header = stream.readline(80).split()
            if len(header) != 3 or header[:2] != [b"weight", str(index).encode()]:
                raise ValueError("远端权重序号无效")
            size = int(header[2])
            if not 0 < size <= 32 * 1024 * 1024:
                raise ValueError("远端权重大小无效")
            path = self.work_dir / f"{self.run_id}-latest.pt"
            with path.open("xb") as dest:
                while size:
                    chunk = stream.read(min(size, 65536))
                    if not chunk:
                        raise ValueError("远端权重传输中断")
                    dest.write(chunk)
                    size -= len(chunk)
            latest = OUTPUT_RELATIVE + path.name
        if stream.readline(80).strip() != b"done":
            raise ValueError("远端训练结果不完整")
        return latest

    def _round_data(self, net, rng, started, round_index=1):
        """Plan and play one mixed-size round, returning per-size samples."""
        with self.lock:
            base_games = {int(key): int(value) for key, value in
                          (self.state.get("gamesBySize") or {}).items()}
            base_learning = dict(self.state.get("learning") or {})
            base_learning.pop("evaluation", None)
            learner = self.state.get("learner")
            base_learner = dict(learner or {})
        round_started = time.monotonic()
        plan = training_selfplay.plan_round(
            rng,
            round_index,
            count=GAMES,
            reserve_count=selfplay_plan_size(GAMES) - GAMES,
        )

        def publish(partial):
            counts = {size: int((partial.get("gamesBySize") or {}).get(size, 0) or 0)
                      for size in TRAINING_SIZES}
            cumulative = {size: base_games.get(size, 0) + counts[size]
                          for size in TRAINING_SIZES}
            state_learning = partial.get("learning") or {}
            positions = int(state_learning.get("positions", 0) or 0)
            now = time.monotonic()
            generated = int(base_learner.get("generatedPositions", 0) or 0) + positions
            seconds = float(base_learner.get("selfPlaySeconds", 0) or 0) + (now - round_started)
            with self.lock:
                self.state.update(
                    board=list(partial.get("board") or self.state.get("board") or []),
                    boardSize=partial.get("boardSize", self.state.get("boardSize", 0)),
                    gameId=str(partial["gameId"]) if partial.get("gameId") else None,
                    ply=int(partial.get("ply", 0) or 0),
                    last=partial.get("last"),
                    gamesBySize=cumulative,
                    completedInRound=sum(counts.values()),
                    games=sum(cumulative.values()),
                    elapsed=int(now - started),
                    learning={**base_learning, "stage": "selfplay", "round": round_index,
                              "games": sum(counts.values()), "gameTotal": GAMES,
                              "positions": positions, "gamesBySize": counts,
                              "example": state_learning.get("example")},
                )
                if learner is not None:
                    runtime = {}
                    if type(partial.get("searchActors")) is int:
                        runtime["searchActors"] = partial["searchActors"]
                    if isinstance(partial.get("inferenceBackend"), str):
                        runtime["inferenceBackend"] = partial["inferenceBackend"]
                    self.state["learner"] = {
                        **base_learner, "generatedPositions": generated,
                        "selfPlaySeconds": seconds,
                        "positionsPerSecond": generated / seconds if seconds else None,
                        **runtime,
                    }

        with _visit_budget():
            result = training_selfplay.play_round(net, plan, rng, self.cancel, publish,
                                                  simulation_visits=self.simulation_visits,
                                                  target_games=GAMES)
        if result is None:
            return None
        finished_at = time.monotonic()
        samples = {int(size): list(items) for size, items in
                   (result.get("samples") or {}).items() if items}
        final_positions = sum(len(items) for items in samples.values())
        with self.lock:
            self.state["learning"] = {
                **(self.state["learning"] or {}),
                "stage": "samples", "positions": final_positions,
            }
            learner_state = self.state.get("learner")
            if learner_state is not None:
                generated = int(base_learner.get("generatedPositions", 0) or 0) + final_positions
                seconds = (float(base_learner.get("selfPlaySeconds", 0) or 0)
                           + finished_at - round_started)
                self.state["learner"] = {
                    **learner_state,
                    "generatedPositions": generated,
                    "selfPlaySeconds": seconds,
                    "positionsPerSecond": generated / seconds if seconds else None,
                }
        counts = {int(size): int(count or 0) for size, count in
                  (result.get("gamesBySize") or {}).items()}
        health = result.get("health") or {
            "blackWins": 0, "whiteWins": 0, "draws": 0,
            "averagePlies": 0.0,
        }
        return samples, health, counts

    def _run_continuous(self, rounds, seed, simulation_visits=None):
        with _cpu_training_threads(self.device) as cpu_threads:
            self._run_continuous_session(rounds, seed, simulation_visits, cpu_threads)

    def _run_continuous_session(self, rounds, seed, simulation_visits, cpu_threads):
        phase = "finished"
        rows = []
        samples = 0
        latest = self.work_dir / f"{self.run_id}-latest.pt"
        try:
            template = torch.load(seed, map_location="cpu", weights_only=True)
        except Exception:
            template = {}
        config = template.get("config") if isinstance(template, dict) else None
        architecture = ({"width": config["width"], "blocks": config["blocks"]}
                        if isinstance(config, dict)
                        and type(config.get("width")) is int and type(config.get("blocks")) is int
                        else {})

        def stage(index, name):
            if name == "openings":
                self._update(round=index, completedInRound=0, gameId=None, ply=0, last=None,
                             board=[0]*225, boardSize=15,
                             learning=dict(stage=name, round=index, games=0, gameTotal=total))
            else:
                self._learning(stage=name, round=index)

        def notify(**values):
            if "blindResult" in values:
                rows[-1] = {**rows[-1], "blindWdl": values["blindResult"]["wdl"]}
                self._update(metrics=list(rows))
            self._learning(**values)

        def publish(partial):
            current = partial["learning"]
            self._update(**{k: partial[k] for k in ("board", "boardSize", "gameId", "ply", "last")},
                         completedInRound=current["games"],
                         learning={**current, "stage": "selfplay", "round": len(rows)+1, "gameTotal": total,
                                   "inferenceBackend": partial.get("inferenceBackend"),
                                   "searchActors": partial.get("searchActors")})

        def completed(row, ema, template):
            nonlocal samples
            index = row["round"]
            counts = {n: index * v for n, v in ct.QUOTA.items()}
            ct.save_model(latest, ema, template, index, counts)
            metric = {key: row[key] for key in ("round", "policy", "value", "champion")}
            metric.update(device=self.device.type, seconds=row["seconds"], lr=row["lr"],
                          train=row["train"], validation=row["validation"], reviewed=row["reviewed"],
                          selected=row["selected"], epochCount=len(row["epochs"]),
                          validationLoss=row["epochs"][row["selected"]-1][2])
            if "gate" in row:
                metric.update(gateLow=row["gate"]["low"], gateHigh=row["gate"]["high"],
                              baselineLow=row["baseline"]["low"], baselineHigh=row["baseline"]["high"])
                metric.update(gateWdl=row["gate"]["wdl"], baselineWdl=row["baseline"]["wdl"],
                              rollback=row.get("rollback", False))
            rows.append(metric)
            samples += row["samples"]
            self._update(metrics=list(rows), gamesBySize=counts, completedInRound=total,
                         games=index*total, samples=samples, checkpoint=OUTPUT_RELATIVE + latest.name)
            self._learning(stage="complete", games=total)

        try:
            import training_continuous as ct
            total = sum(ct.QUOTA.values())
            self._update(learner=dict(architecture=architecture, device=self.device.type,
                                      valueWeight=.5, quota=ct.QUOTA, updatePrecision="fp32",
                                      cpuThreads=cpu_threads))
            ct.run_session(seed, self.work_dir / self.run_id, device=self.device, rounds=rounds,
                           simulation_visits=simulation_visits,
                           cancel=self.cancel, publish=publish, stage=stage, completed=completed, notify=notify)
        except Exception as exc:
            if isinstance(exc, InterruptedError) and self.cancel.is_set():
                phase = "cancelled"
            else:
                phase = "failed"
                self._update(error=f"连续混训失败 · {type(exc).__name__}: {exc}")
        finally:
            with self.lock:
                self._finish_locked(phase, elapsed=int(time.monotonic() - self.local_started))

    def _run(self, rounds, seed=None, board_size=DEFAULT_BOARD_SIZE):
        with _cpu_training_threads(self.device) as cpu_threads:
            self._run_training(rounds, seed, board_size, cpu_threads)

    def _run_training(self, rounds, seed=None, board_size=DEFAULT_BOARD_SIZE, cpu_threads=None):
        started = time.monotonic()
        phase = "finished"
        try:
            rng_for = lambda tag: np.random.default_rng(
                self.rng_seed if self.rng_seed is None else [self.rng_seed, tag]
            )
            play_rng = rng_for(0x53454C46)
            train_rng = rng_for(0x54524149)
            net = (load_net(seed, self.device)[0] if seed else
                   FCNNetwork(width=32, blocks=2).to(self.device))
            if not isinstance(net, FCNNetwork):
                raise ValueError("混训只接受全卷积（FCN）网络")
            net.board_size = None
            use_triton = self.device.type == "cuda" and os.environ.get("QIXI_TRITON") == "1"
            reference = load_net(REFERENCE, self.device)[0] if REFERENCE.is_file() else None
            reference_rating = next((model["rating"] for model in builtin_models()
                                     if model["round"] == 200), RATING_REFERENCE)
            with self.lock:
                seed_rating = self.state["seedRating"]
            learning_rate = FINE_TUNE_LR if seed else SCRATCH_LR
            minimum_learning_rate = FINE_TUNE_MIN_LR if seed else SCRATCH_MIN_LR
            value_weight = FINE_TUNE_VALUE_WEIGHT if seed else 1.0
            if seed:
                backbone = [parameter for name, parameter in net.named_parameters()
                            if name.startswith("body.")]
                heads = [parameter for name, parameter in net.named_parameters()
                         if not name.startswith("body.")]
                optimizer = torch.optim.AdamW([
                    {"params": heads, "lr": learning_rate, "role": "heads"},
                    {"params": backbone, "lr": FINE_TUNE_BACKBONE_LR,
                     "role": "backbone"},
                ])
            else:
                optimizer = torch.optim.AdamW(net.parameters(), lr=learning_rate)
            # 仅晋级模型负责生产数据；被拒绝的轮次回滚到最近一次晋级状态。
            initial_net = previous = deepcopy(net).eval()
            # SSH 上传会改变文件名，按实际网络参数及运行统计识别同一对手。
            seed_is_reference = False
            if seed and reference is not None:
                original, anchor = initial_net.state_dict(), reference.state_dict()
                seed_is_reference = (original.keys() == anchor.keys() and all(
                    torch.equal(original[key], anchor[key]) for key in original))
            accepted_state = _snapshot_training_state(net, optimizer)
            learner_state = {
                "architecture": dict(net.config), "device": next(net.parameters()).device.type,
                "updatePrecision": "fp32", "ratingGraphs": use_triton,
                "learningRate": optimizer.param_groups[0]["lr"], "valueWeight": value_weight,
                "backboneLearningRate": (FINE_TUNE_BACKBONE_LR if seed else learning_rate),
                "learningRateSchedule": LEARNING_RATE_SCHEDULE,
                "learningRateFloor": minimum_learning_rate,
                "checkpointRound": 0,
                "updates": 0, "generatedPositions": 0, "selfPlaySeconds": 0.0,
                "positionsPerSecond": None, "latestBatch": None,
            }
            if cpu_threads is not None:
                learner_state["cpuThreads"] = cpu_threads
            self._update(learner=learner_state)
            metrics = []
            sample_count = updates = accepted_round = 0
            replay = deque(maxlen=REPLAY_ROUNDS)
            games_by_size = {size: 0 for size in TRAINING_SIZES}
            trained_sizes = set()
            if self.resume:
                from training_resume import pack_replay, save_session, unpack_replay
                session_path, saved = self.resume
                metrics = rated_metrics(saved["metrics"])
                sample_count = saved["samples"]
                updates = sum(row["diagnostics"]["optimizerSteps"] for row in metrics)
                games_by_size = {int(k): v for k, v in saved["gamesBySize"].items()}
                trained_sizes = {s for s, n in games_by_size.items() if n}
                accepted_round = saved["model"]["round"]
                checkpoint = self.work_dir / f"{self.run_id}-latest.pt"
                torch.save(saved["model"], checkpoint)
                if saved["best"]["round"] != accepted_round:
                    torch.save(saved["best"], self.work_dir / f"{self.run_id}-r{saved['best']['round']}.pt")
                net.load_state_dict(saved["model"]["weights"])
                previous = deepcopy(net).eval()
                if saved["optimizer"] is not None:
                    optimizer.load_state_dict(deepcopy(saved["optimizer"]))
                    play_rng.bit_generator.state = saved["playRng"]
                    train_rng.bit_generator.state = saved["trainRng"]
                    replay.extend(unpack_replay(bucket) for bucket in saved["replay"])
                else:
                    # The older weights-only format never persisted RNG or AdamW state.
                    play_rng = rng_for(0x53454C46 + len(metrics))
                    train_rng = rng_for(0x54524149 + len(metrics))
                accepted_state = _snapshot_training_state(net, optimizer)
                started -= saved["elapsed"]
                with self.lock:
                    self.local_started = started
                self._update(metrics=metrics, samples=sample_count, games=sum(games_by_size.values()),
                             gamesBySize=dict(games_by_size), elapsed=saved["elapsed"],
                             checkpoint=f"{OUTPUT_RELATIVE}{checkpoint.name}",
                             learner={**self.state["learner"], "updates": updates,
                                      "generatedPositions": sample_count, "checkpointRound": accepted_round,
                                      "selfPlaySeconds": sum(r["diagnostics"]["selfPlaySeconds"] for r in metrics)})
            with _visit_budget(), rating_graphs(use_triton):
                for index in range(len(metrics) + 1, rounds + 1):
                    round_started = time.monotonic()
                    if self.device.type == "cuda":
                        torch.cuda.reset_peak_memory_stats(self.device)
                    self._update(round=index, completedInRound=0, gameId=None, ply=0,
                                 usingReplay=bool(replay),
                                 gamesBySize=dict(games_by_size), learning={
                                     "stage": "selfplay", "round": index, "games": 0,
                                     "gameTotal": GAMES, "positions": 0, "batches": 0,
                                     "batch": 0, "example": None,
                                 })
                    round_data = self._round_data(previous, play_rng, started, index)
                    normalized = _normalize_round_data(round_data)
                    if normalized is None or self.cancel.is_set():
                        break
                    data, selfplay, round_counts = normalized
                    update_started = time.monotonic()
                    for size, count in round_counts.items():
                        games_by_size[size] = games_by_size.get(size, 0) + count
                    trained_sizes.update(size for size, items in data.items() if items)
                    net.train()
                    if seed:
                        freeze_batch_norm(net)
                    for group in optimizer.param_groups:
                        if group.get("role") == "backbone":
                            group["lr"] = scheduled_learning_rate(
                                FINE_TUNE_BACKBONE_LR,
                                FINE_TUNE_BACKBONE_MIN_LR,
                                index,
                            )
                        else:
                            group["lr"] = scheduled_learning_rate(
                                FINE_TUNE_LR if seed else SCRATCH_LR,
                                minimum_learning_rate,
                                index,
                            )
                    epochs = int(TRAIN_EPOCHS)
                    fitting_data, validation_data = split_validation(data, train_rng)
                    training_data, replay_count = replay_sample(fitting_data, replay, train_rng)
                    training_data = _bucket_samples(training_data)
                    validation_samples = sum(len(items) for items in validation_data.values())
                    validation_epochs = set()
                    if epochs >= VALIDATION_INTERVAL and validation_samples:
                        validation_epochs = set(range(VALIDATION_INTERVAL, epochs + 1, VALIDATION_INTERVAL))
                        validation_epochs.add(epochs)
                    best_validation = None
                    best_epoch = 0
                    best_snapshot = None
                    batch_options = {}
                    if use_triton:
                        from triton_fcn import RoundSamples
                        batch_options["gpu_samples"] = RoundSamples(training_data)
                    endings = [value for items in data.values() for _, _, value in items]
                    targets = [sum(1 for value in endings if value < 0),
                               sum(1 for value in endings if value == 0),
                               sum(1 for value in endings if value > 0)]
                    policy_total = value_total = 0.0
                    stats = {}
                    grad_sum = entropy_sum = samples_processed = 0.0
                    processed_batches = 0

                    def on_batch(batch, total, policy_loss, value_loss):
                        nonlocal updates, grad_sum, entropy_sum
                        updates += 1
                        grad_sum += stats["gradNorm"]
                        entropy_sum += stats["policyEntropy"] * len(epoch_batches[batch - 1][1])
                        with self.lock:
                            self.state.update(
                                learning={**self.state["learning"], "epoch": epoch,
                                          "epochs": epochs, "batch": batch,
                                          "batches": len(epoch_batches),
                                          "roundBatch": processed_batches + batch,
                                          "roundBatches": len(epoch_batches) * epochs},
                                learner={**self.state["learner"], "updates": updates,
                                         "latestBatch": {"round": index, "epoch": epoch,
                                                         "epochs": epochs, "batch": batch,
                                                         "policy": policy_loss,
                                                         "value": value_loss, **stats}})

                    for epoch in range(1, epochs + 1):
                        epoch_batches = training_update.make_batches(
                            training_data, train_rng, batch_size=BATCH_SIZE)
                        epoch_samples = sum(len(items) for _, items in epoch_batches)
                        if epoch_samples != sum(map(len, fitting_data.values())) + replay_count:
                            raise ValueError("训练样本与自对弈及回放数量不一致")
                        self._learning(stage="update", targets=targets, epoch=epoch,
                                       epochs=epochs, batches=len(epoch_batches),
                                       batch=0, roundBatch=processed_batches,
                                       roundBatches=len(epoch_batches) * epochs,
                                       replay=replay_count)
                        epoch_policy, epoch_value = training_update.train_batches(
                            net, optimizer, epoch_batches, train_rng, on_batch=on_batch,
                            cancel=self.cancel, stats=stats, value_weight=value_weight, **batch_options)
                        policy_total += epoch_policy
                        value_total += epoch_value
                        samples_processed += epoch_samples
                        processed_batches += len(epoch_batches)
                        if self.cancel.is_set():
                            break
                        if epoch in validation_epochs:
                            net.eval()
                            validation_value, validation_count = training_update.validation_loss(
                                net, validation_data, value_weight=value_weight)
                            net.train()
                            if seed:
                                freeze_batch_norm(net)
                            if validation_count and (
                                    best_validation is None or validation_value < best_validation):
                                best_validation = validation_value
                                best_epoch = epoch
                                best_snapshot = _snapshot_training_state(net, optimizer)
                                self._learning(bestEpoch=best_epoch,
                                               bestValidationLoss=round(best_validation, 6))
                    batch_options.clear()
                    if self.cancel.is_set():
                        break
                    selected_epoch = best_epoch or epochs
                    if best_snapshot is not None:
                        _restore_training_state(net, optimizer, best_snapshot)
                    net.eval()
                    eval_started = time.monotonic()
                    self._learning(stage="evaluate", evaluation=None, selectedEpoch=selected_epoch)

                    def on_evaluation(phase):
                        return lambda update: self._publish_evaluation(phase, update)

                    gate_visits = _search_visits(net, DEFAULT_BOARD_SIZE)
                    gate = gate_match(
                        net.eval(), previous, self.cancel,
                        on_update=on_evaluation("gate"),
                    )
                    gate_rate = None
                    gate_black = gate_white = None
                    accepted = True
                    if gate is not None and not self.cancel.is_set():
                        gate_rate = _score_rate(gate)
                        gate_black = _score_rate(gate[0::2])
                        gate_white = _score_rate(gate[1::2])
                        accepted = GATE_MIN_RATE == 0 or gate_rate >= GATE_MIN_RATE
                    cancelled = self.cancel.is_set() or gate is None
                    if cancelled and self.manual_submit:
                        break
                    save_candidate = accepted or cancelled
                    if accepted and not cancelled:
                        previous = deepcopy(net).eval()
                        accepted_state = _snapshot_training_state(net, optimizer)
                    if not cancelled:
                        # 数据由本轮开始时的已晋级模型生成；即使候选被拒绝，
                        # 这批起始模型对局也可作为下一轮回放，避免反复遗忘。
                        replay.append(data)
                    self._learning(stage="save")
                    checkpoint = self.work_dir / f"{self.run_id}-latest.pt"
                    checkpoint_value = self.state["checkpoint"]
                    if save_candidate:
                        self.output.mkdir(parents=True, exist_ok=True)
                        if _is_link(self.output):
                            raise OSError("Invalid training output")
                        temporary = checkpoint.with_suffix(".tmp")
                        try:
                            torch.save({
                                "formatVersion": 2, "rules": "freestyle",
                                "config": dict(net.config), "round": index,
                                "profileId": PROFILE_ID,
                                "trainedSizes": sorted(trained_sizes),
                                "gamesBySize": {str(size): int(games_by_size.get(size, 0))
                                                for size in TRAINING_SIZES},
                                "weights": {name: tensor.cpu() for name, tensor
                                            in net.state_dict().items()},
                            }, temporary)
                            if accepted_round:
                                archive = self.work_dir / f"{self.run_id}-r{accepted_round}.pt"
                                with checkpoint.open("rb") as source, archive.open("xb") as dest:
                                    shutil.copyfileobj(source, dest)
                            temporary.replace(checkpoint)
                        finally:
                            temporary.unlink(missing_ok=True)
                        accepted_round = index
                        checkpoint_value = f"{OUTPUT_RELATIVE}{checkpoint.name}"
                    diagnostics = {
                        "learningRate": optimizer.param_groups[0]["lr"],
                        "backboneLearningRate": (
                            optimizer.param_groups[1]["lr"] if seed else
                            optimizer.param_groups[0]["lr"]),
                        "learningRateSchedule": LEARNING_RATE_SCHEDULE,
                        "learningRateFloor": minimum_learning_rate,
                        "valueWeight": value_weight,
                        "policySource": "mcts-visits",
                        "searchActors": selfplay.get("searchActors", 0),
                        "inferenceBackend": selfplay.get("inferenceBackend"),
                        "updatePrecision": "fp32",
                        "ratingGraphs": use_triton,
                        "simulationVisits": self.simulation_visits,
                        "seed": self.rng_seed,
                        "device": self.device.type,
                        "gateVisits": gate_visits,
                        "uniqueGames": selfplay.get("uniqueGames"),
                        "duplicateGames": selfplay.get("duplicateGames"),
                        "uniqueOpenings": selfplay.get("uniqueOpenings"),
                        "openingDiversity": selfplay.get("openingDiversity"),
                        "uniquePositions": selfplay.get("uniquePositions"),
                        "duplicatePositions": selfplay.get("duplicatePositions"),
                        "repeatedPositionRate": selfplay.get("repeatedPositionRate"),
                        "selfPlayPolicyEntropy": selfplay.get("selfPlayPolicyEntropy"),
                        "sidePositionAttempts": selfplay.get("sidePositionAttempts"),
                        "sidePositions": selfplay.get("sidePositions"),
                        "skippedFinishedForks": selfplay.get("skippedFinishedForks"),
                        "gradNorm": round(grad_sum / processed_batches, 4) if processed_batches else None,
                        "maxGradNorm": round(stats["maxGradNorm"], 4) if stats else None,
                        "clippedGradNorm": round(stats["clippedGradNorm"], 4) if stats.get("clippedGradNorm") is not None else None,
                        "policyEntropy": round(entropy_sum / samples_processed, 4) if samples_processed else None,
                        "trainEpochs": epochs,
                        "selectedEpoch": selected_epoch,
                        "validationSamples": validation_samples,
                        "validationLoss": (round(best_validation, 6)
                                           if best_validation is not None else None),
                        "optimizerSteps": processed_batches,
                        "selfPlaySeconds": round(update_started - round_started, 2),
                        "updateSeconds": round(eval_started - update_started, 2),
                        "evaluationSeconds": round(time.monotonic() - eval_started, 2),
                        "roundSeconds": round(time.monotonic() - round_started, 2),
                    }
                    if self.device.type == "cuda":
                        diagnostics["peakAllocatedMiB"] = round(
                            torch.cuda.max_memory_allocated(self.device) / 2**20, 1)
                    if cpu_threads is not None:
                        diagnostics["cpuThreads"] = cpu_threads
                    row = {"round": index, "diagnostics": diagnostics,
                           "policy": policy_total / samples_processed if samples_processed else 0.0,
                           "value": value_total / samples_processed if samples_processed else 0.0,
                           "replay": replay_count, "selfPlay": selfplay}
                    if gate is not None:
                        row.update(match=gate, accepted=accepted, gateScoreRate=gate_rate,
                                   gateBlackRate=gate_black, gateWhiteRate=gate_white)
                    metrics = [*metrics, row]
                    sample_count += len(endings)
                    with self.lock:
                        self.state.update(
                            metrics=metrics, games=sum(games_by_size.values()),
                            samples=sample_count, checkpoint=checkpoint_value,
                            completedInRound=sum(round_counts.values()),
                            gamesBySize=dict(games_by_size),
                            elapsed=int(time.monotonic() - started),
                            learning={**self.state["learning"],
                                      "stage": "complete" if cancelled or not accepted else "evaluate"},
                            learner={**self.state["learner"], "checkpointRound": accepted_round,
                                     "replaySamples": replay_count})
                    if cancelled:
                        break
                    evaluation = {"match": gate}
                    if not seed_is_reference and not self.cancel.is_set():
                        # 起始模型对照使用完全独立的评估开局；门禁对局不参与棋力判断。
                        seed_games = training_rating.mixed_games(
                            net, initial_net, training_rating.evaluation_openings(),
                            lambda size: training_rating.RATING_VISITS, self.cancel,
                            on_update=on_evaluation("seed"))
                        if seed_games and len(seed_games) == 12:
                            evaluation["vsSeed"] = "".join(
                                {"win": "W", "draw": "D", "loss": "L"}[game["result"]]
                                for game in seed_games)
                    try:
                        net.eval()
                        if not self.cancel.is_set():
                            random_results = random_benchmark_games(
                                net, self.cancel, on_update=on_evaluation("random"))
                            if random_results:
                                evaluation["random"] = random_results
                        if reference is not None and not self.cancel.is_set():
                            if index == 1:
                                initial_results = benchmark_games(
                                    initial_net, reference, self.cancel,
                                    on_update=on_evaluation("reference"))
                                if initial_results:
                                    evaluation["initial"] = initial_results
                            if not self.cancel.is_set():
                                if accepted:
                                    # 晋级后复核落盘权重，避免内存与报告不一致。
                                    candidate, saved_round = load_net(checkpoint, self.device)
                                    if saved_round != index:
                                        raise ValueError("Unexpected checkpoint round")
                                else:
                                    # 被拒绝的候选也进入独立评估，供后续调参判断真实棋力。
                                    candidate = net
                                reference_results = benchmark_games(
                                    candidate, reference, self.cancel,
                                    on_update=on_evaluation("reference"))
                                if reference_results:
                                    evaluation["reference"] = reference_results
                                    if seed_is_reference:
                                        # 对起始模型的独立评估结果同时用于起始基准展示。
                                        evaluation["vsSeed"] = reference_results
                    except RuntimeError:
                        if not self.cancel.is_set():
                            raise
                        break
                    if self.cancel.is_set():
                        break
                    evaluation["diagnostics"] = {
                        **diagnostics, "evaluationSeconds": round(time.monotonic() - eval_started, 2),
                        "roundSeconds": round(time.monotonic() - round_started, 2),
                    }
                    if self.device.type == "cuda":
                        evaluation["diagnostics"]["peakAllocatedMiB"] = round(
                            torch.cuda.max_memory_allocated(self.device) / 2**20, 1)
                    metrics = rated_metrics_v2([*metrics[:-1], {**metrics[-1], **evaluation}],
                                               seed_rating, reference_rating)
                    self._update(metrics=metrics, elapsed=int(time.monotonic() - started))
                    if not accepted:
                        _restore_training_state(net, optimizer, accepted_state)
                    if self.resume:
                        if accepted:
                            saved["model"] = torch.load(checkpoint, map_location="cpu", weights_only=True)
                            if best_round(metrics) == index:
                                saved["best"] = saved["model"]
                        saved["replay"] = (saved["replay"] + [pack_replay(data)])[-REPLAY_ROUNDS:]
                        saved.update(metrics=metrics, samples=sample_count, gamesBySize=dict(games_by_size),
                                     elapsed=int(time.monotonic() - started), optimizer=accepted_state[1],
                                     playRng=play_rng.bit_generator.state, trainRng=train_rng.bit_generator.state)
                        save_session(session_path, saved)
                    self._learning(stage="complete")
        except Exception as exc:
            phase = "failed"
            state = self.snapshot()
            stage = (state.get("learning") or {}).get("stage", "prepare")
            labels = {"prepare": "初始化", "selfplay": "自对弈", "samples": "采样",
                      "update": "参数更新", "evaluate": "评估", "save": "保存权重"}
            self._update(error=f"第 {state['round']} 轮 · {labels.get(stage, stage)}失败 · "
                               f"{type(exc).__name__}: {exc}")
        finally:
            with self.lock:
                if phase == "finished" and (self.cancel.is_set() or len(self.state["metrics"]) < rounds):
                    phase = "cancelled"
                self._finish_locked(phase, elapsed=int(time.monotonic() - started))
