"""Bounded local self-play training, independent of the active game and its models."""
from copy import deepcopy
from datetime import datetime, timezone
from heapq import nlargest
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from uuid import uuid4

import numpy as np
import torch
from torch.nn import functional as F

from az import Network, best, encode, load_net, searches
from compute_metrics import ComputeMetrics
from rules import CELLS, Position, RULES


MAX_ROUNDS = 20
GAMES = 4
VISITS = 8
OUTPUT = Path(__file__).resolve().parent / "runs" / "local-training"
OUTPUT_RELATIVE = "app/runs/local-training/"
REPORT_NAME = re.compile(r"(\d{14})-([a-f0-9]{12})-result\.json")
CHECKPOINT_NAME = re.compile(r"[a-f0-9]{12}-latest\.pt")
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
REPORT_LIMIT = 30
REPORT_BYTES = 16384


OPENINGS = ((40, 41, 31, 49), (40, 30, 42, 38))


RATING_OPENINGS = OPENINGS + ((40, 31, 39, 41), (40, 32, 49, 30),
                              (40, 41, 30, 50), (40, 50, 39, 32))
RATING_VISITS = 16
RATING_ANCHOR = 1000
RATING_REFERENCE = 1500
RATING_RANDOM_SEED = 0x51495849
RATING_MIN = 100
RATING_MAX = 3000
RATING_VERSION = 2
BUILTINS = Path(__file__).resolve().parent / "models" / "gomoku-checkpoints"
REFERENCE = BUILTINS / "round-00200.pt"
BUILTIN_OPPONENTS = {20: "初级 · 第20轮", 80: "中级 · 第80轮", 200: "高级 · 第200轮"}


def paired_games(candidate, baseline, openings, visits, cancelled):
    # Batch all active boards on the same side of the match in one network call.
    positions = []
    for opening in openings:
        position = Position()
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


def performance(results, anchor=RATING_REFERENCE):
    """Estimate performance against an Elo anchor with one virtual draw."""
    if not isinstance(results, str) or not re.fullmatch("[WDL]{12}", results):
        raise ValueError("Invalid rating games")
    points = results.count("W") + results.count("D") / 2
    rate = (points + 0.5) / (len(results) + 1)
    return round(anchor + 400 * math.log10(rate / (1 - rate)))


def benchmark_games(net, reference, cancel):
    games = paired_games(net, reference, RATING_OPENINGS, RATING_VISITS, cancel)
    return "".join(game["result"][0].upper() for game in games)


def random_games(net, cancel, openings=RATING_OPENINGS, visits=RATING_VISITS):
    """Play the rated model against a reproducible, uniformly random legal player."""
    positions = []
    for opening in openings:
        position = Position()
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


def random_benchmark_games(net, cancel, openings=RATING_OPENINGS, visits=RATING_VISITS):
    games = random_games(net, cancel, openings, visits)
    return "".join(game["result"][0].upper() for game in games)


def _rating_record(results):
    if results is None:
        return None
    if (not isinstance(results, str) or len(results) not in (4, 12)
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
    delta = round(k * len(results) * (record["scoreRate"] - expected))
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


def builtin_models():
    models = []
    try:
        paths = sorted((path for path in BUILTINS.iterdir()
                        if not path.is_symlink() and path.is_file()
                        and re.fullmatch(r"round-\d{5,}\.pt", path.name)),
                       key=lambda path: path.name)
    except OSError:
        return models
    for path in paths:
        number = int(path.name[6:-3])
        filename = path.name
        reference = BUILTIN_RESULTS.get(number)
        random = BUILTIN_RANDOM_RESULTS.get(number)
        rated = (calibrated_rating(reference, random) if reference is not None else {
            "rating": None, "rawRating": None, "ratingAdjustment": 0,
            "ratingAdjustmentReason": "",
        })
        models.append({
            "id": f"builtin:{number}", "key": f"builtin:{number}", "kind": "builtin",
            "category": "内置模型", "round": number, "name": f"内置第 {number} 轮",
            "file": filename, "opponent": BUILTIN_OPPONENTS.get(number),
            "seedKey": f"builtin:{number}", "seedable": True,
            "playable": number in BUILTIN_OPPONENTS,
            "reference": reference, "random": random, "randomAnchor": RATING_ANCHOR,
            "ratingVersion": RATING_VERSION if rated["rating"] is not None else 0,
            "ratingSource": "random-anchor" if rated["rating"] is not None else "unrated",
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
        match = metric.get("match")
        if match is not None:
            if not isinstance(match, str) or not re.fullmatch("[WDL]{4}", match):
                raise ValueError("Invalid paired games")
            row.update(match=match, winRate=match.count("W") / len(match),
                       scoreRate=(match.count("W") + match.count("D") / 2) / len(match))
        rating = previous
        adjustments = []
        if match is not None:
            delta = elo_update(rating, match, previous)
            rating = _bounded_rating(rating + delta)
            adjustments.append({"source": "previous", "delta": delta})
        reference = metric.get("reference")
        if reference is not None:
            _rating_record(reference)
            delta = elo_update(rating, reference, reference_rating)
            rating = _bounded_rating(rating + delta)
            row.update(reference=reference, referenceRating=reference_rating,
                       rawScoreRate=_rating_record(reference)["scoreRate"])
            adjustments.append({"source": "reference", "delta": delta})
        random = metric.get("random")
        adjustment, reason = random_sanity_adjustment(rating, random)
        if adjustment:
            rating = _bounded_rating(rating + adjustment)
            adjustments.append({"source": "random", "delta": adjustment, "reason": reason})
        if random is not None:
            row["random"] = random
            row["randomScoreRate"] = _rating_record(random)["scoreRate"]
        row.update(elo=rating, delta=rating - previous, ratingVersion=RATING_VERSION,
                   ratingAnchor=RATING_ANCHOR, ratingAdjustments=adjustments,
                   referenceRating=reference_rating)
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
    if metrics and any(metric.get("ratingVersion") == RATING_VERSION for metric in metrics):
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
            if not isinstance(results, str) or not re.fullmatch("[WDL]{4}", results):
                raise ValueError("Invalid paired games")
            points = results.count("W") + results.count("D") / 2
            delta = int(32 * (points - len(results) / 2))
            row.update(match=results, winRate=results.count("W") / len(results),
                       scoreRate=points / len(results), delta=delta)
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
            if not isinstance(metric["vsSeed"], str) or not re.fullmatch("[WDL]{4}", metric["vsSeed"]):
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


def _clean_report(data, name):
    """Select only the known fields; never trust paths from the stored JSON."""
    stamp, run_id = REPORT_NAME.fullmatch(name).groups()
    if not isinstance(data, dict) or data.get("id") != run_id:
        raise ValueError("Invalid report ID")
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
        return {"kind": "upload", "id": run_id, "label": label, "status": "finished",
                "startedAt": data["startedAt"], "finishedAt": data["finishedAt"],
                "sourceRound": bounded(data["sourceRound"], 0, 10**9), "location": "local",
                "compute": "本机", "checkpoint": f"{OUTPUT_RELATIVE}{run_id}-latest.pt",
                "manifest": f"{OUTPUT_RELATIVE}{name}", "metrics": [], "completedRounds": 1}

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
            (location == "local" and compute != "本机") or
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
    return {**({"seed": seed} if seed else {}), **({"seedName": label} if label else {}),
            **({"seedRating": seed_rating} if seed_rating is not None else {}),
            "id": run_id, "startedAt": data["startedAt"],
            "finishedAt": data["finishedAt"], "status": status,
            "rounds": rounds, "completedRounds": count, "games": bounded(data["games"], 0, count * GAMES),
            "samples": bounded(data["samples"], 0, count * GAMES * CELLS), "metrics": rated_metrics(cleaned),
            "elapsed": elapsed, "compute": compute, "location": location, "checkpoint": checkpoint,
            "manifest": f"{OUTPUT_RELATIVE}{name}"}


class Training:
    def __init__(self, output=OUTPUT, device="cpu"):
        self.output = Path(output)
        self.device = torch.device(device)
        self.remote = None
        self.host_metrics = None
        self.process = None
        self.worker = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.closed = False
        self.state = {"phase": "idle", "rounds": 0, "games": 0, "samples": 0, "metrics": [],
                      "board": [], "last": None, "checkpoint": "", "elapsed": 0, "learning": None, "learner": None}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _update(self, **changes):
        with self.lock:
            self.state.update(changes)

    def _learning(self, **changes):
        with self.lock:
            self.state["learning"] = {**(self.state["learning"] or {}), **changes}

    def set_remote(self, remote):
        with self.lock:
            self.remote = remote

    def start(self, rounds, seed=None, seed_name=None, seed_rating=None):
        if type(rounds) is not int or not 1 <= rounds <= MAX_ROUNDS:
            raise ValueError("训练轮数须为 1–20 的整数。")
        if seed_rating is None:
            seed_rating = next((model["rating"] for model in builtin_models()
                                if seed is not None and seed == BUILTINS / model["file"]), RATING_ANCHOR)
        if type(seed_rating) is not int or not RATING_MIN <= seed_rating <= RATING_MAX:
            raise ValueError("无效的起始 Elo。")
        with self.lock:
            if self.closed or self.state["phase"] in ("running", "stopping"):
                raise ValueError("当前已有训练任务，或正在关闭。")
            if seed and self.remote is not None:
                raise ValueError("从本机权重继续训练前，请先将训练算力切换至本机。")
            self.cancel.clear()
            self.state = {"phase": "running", "rounds": rounds, "games": 0, "samples": 0,
                          "metrics": [], "board": [0] * CELLS, "last": None,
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
            self.state["compute"] = remote.alias if remote else "本机"
            target, args = (self._run_remote, (rounds, remote)) if remote else (self._run, (rounds, seed))
            worker = threading.Thread(target=target, args=args, daemon=True)
            try:
                worker.start()
                self.worker = worker
            except RuntimeError:
                self._finish_locked("failed")
        return self.snapshot()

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
        run_id = uuid4().hex[:12]
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        name = f"{now:%Y%m%d%H%M%S}-{run_id}-result.json"
        report = _clean_report(dict(kind="upload", label=source.name, sourceRound=index,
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
        path = self.output / name
        temporary = path.with_suffix(".tmp")
        checkpoint = self.state["checkpoint"].removeprefix("远程：")
        report = {key: self.state[key] for key in ("rounds", "games", "samples", "metrics", "elapsed", "compute")}
        if "seed" in self.state:
            report["seed"] = self.state["seed"]
        if "seedName" in self.state:
            report["seedName"] = self.state["seedName"]
        if "seedRating" in self.state:
            report["seedRating"] = self.state["seedRating"]
        report.update(id=self.run_id, startedAt=self.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      finishedAt=finish.strftime("%Y-%m-%dT%H:%M:%SZ"), status=status,
                      location="remote" if self.remote_run else "local", checkpoint=checkpoint)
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

    def _run_remote(self, rounds, remote):
        from remote_compute import clean_training_snapshot

        process = None
        started = time.monotonic()
        outcome = "failed"
        error = "远程训练未完成。请检查 SSH 别名、远程环境和工作进程。"
        try:
            process = remote.training(rounds)
            with self.lock:
                self.process = process
                cancelled = self.cancel.is_set()
            if cancelled:
                self._signal_remote_stop(process)
            while line := process.stdout.readline(65537):
                snapshot = clean_training_snapshot(line, rounds)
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
                if self.cancel.is_set() and outcome == "failed":
                    outcome = "cancelled"
                self._finish_locked(outcome, error=error if outcome == "failed" else "",
                                    elapsed=max(self.state["elapsed"], int(time.monotonic() - started)))

    def _round_data(self, net, rng, started):
        positions = [Position() for _ in range(GAMES)]
        histories = [[] for _ in positions]
        example = None
        with self.lock:
            previous = self.state["learner"]
        round_started = time.monotonic()
        net.eval()
        while not all(position.ended for position in positions):
            if self.cancel.is_set():
                return None
            active = [i for i, position in enumerate(positions) if not position.ended]
            roots = searches(net, [positions[i] for i in active], VISITS, rng)
            for i, root in zip(active, roots):
                position = positions[i]
                policy = np.zeros(CELLS, dtype=np.float32)
                for move, child in root.children.items():
                    policy[move] = child.count
                policy /= policy.sum()
                move = int(rng.choice(CELLS, p=policy))
                histories[i].append((encode(position), policy, position.turn))
                positions[i] = position.play(move)
                if i == 0:
                    ordered = sorted(root.children, key=lambda p: (-root.children[p].count,
                                                                    -root.children[p].prior, p))
                    top = ordered[:5]
                    if move not in top:
                        top = [*top[:4], move]
                    example = {
                        "move": move, "ply": len(histories[0]), "turn": position.turn,
                        "value": float(root.value), "visits": sum(child.count for child in root.children.values()),
                        "target": position.turn * positions[0].result if positions[0].ended else None,
                        "candidates": [{"move": p, "prior": float(root.children[p].prior),
                                        "visits": root.children[p].count} for p in top],
                    }
            now = time.monotonic()
            produced = sum(map(len, histories))
            selfplay_seconds = previous["selfPlaySeconds"] + (now - round_started)
            generated = previous["generatedPositions"] + produced
            with self.lock:
                self.state.update(board=list(positions[0].board), last=example["move"],
                                  elapsed=int(now - started),
                                  learning={**self.state["learning"], "example": example,
                                            "games": sum(position.ended for position in positions),
                                            "positions": produced},
                                  learner={**self.state["learner"], "generatedPositions": generated,
                                           "selfPlaySeconds": selfplay_seconds,
                                           "positionsPerSecond": generated / selfplay_seconds if selfplay_seconds else None})
        self._learning(stage="samples")
        return [(board, policy, turn * final.result)
                for final, history in zip(positions, histories)
                for board, policy, turn in history]

    def _run(self, rounds, seed=None):
        started = time.monotonic()
        phase = "finished"
        try:
            rng = np.random.default_rng()
            net = load_net(seed, self.device)[0] if seed else Network(width=32, blocks=2).to(self.device)
            reference = load_net(REFERENCE)[0] if REFERENCE.is_file() else None
            reference_rating = next((model["rating"] for model in builtin_models() if model["round"] == 200),
                                    RATING_REFERENCE)
            with self.lock:
                seed_rating = self.state["seedRating"]
            optimizer = torch.optim.AdamW(net.parameters(), lr=0.002)
            self._update(learner={
                "architecture": dict(net.config), "device": next(net.parameters()).device.type,
                "learningRate": optimizer.param_groups[0]["lr"], "checkpointRound": 0,
                "updates": 0, "generatedPositions": 0, "selfPlaySeconds": 0.0,
                "positionsPerSecond": None, "latestBatch": None,
            })
            metrics = []
            sample_count = updates = 0
            for index in range(1, rounds + 1):
                self._update(board=[0] * CELLS, last=None, learning={
                    "stage": "selfplay", "round": index, "games": 0, "gameTotal": GAMES,
                    "positions": 0, "batches": 0, "batch": 0, "example": None,
                })
                data = self._round_data(net, rng, started)
                if data is None or self.cancel.is_set():
                    break
                previous = deepcopy(net).eval()
                if index == 1:
                    initial_net = previous
                net.train()
                policy_total, value_total = 0.0, 0.0
                groups = np.array_split(rng.permutation(len(data)), (len(data) + 63) // 64)
                endings = [result for _, _, result in data]
                targets = [endings.count(result) for result in (-1, 0, 1)]
                self._learning(stage="update", batches=len(groups), targets=targets)
                for batch, group in enumerate(groups, 1):
                    if self.cancel.is_set():
                        break
                    boards, policies, results = zip(*(data[i] for i in group))
                    logits, values = net(torch.from_numpy(np.stack(boards)).to(self.device))
                    policy_loss = -(torch.from_numpy(np.stack(policies)).to(self.device) * logits.log_softmax(1)).sum(1).mean()
                    value_loss = F.mse_loss(values, torch.tensor(results, dtype=torch.float32, device=self.device))
                    loss = policy_loss + value_loss
                    if not torch.isfinite(loss).item():
                        raise ValueError("Non-finite training loss")
                    optimizer.zero_grad()
                    loss.backward()
                    optimizer.step()
                    policy_batch, value_batch = policy_loss.item(), value_loss.item()
                    policy_total += policy_batch * len(group)
                    value_total += value_batch * len(group)
                    updates += 1
                    with self.lock:
                        self.state.update(
                            learning={**self.state["learning"], "batch": batch},
                            learner={**self.state["learner"], "updates": updates,
                                     "latestBatch": {"round": index, "batch": batch,
                                                     "policy": policy_batch, "value": value_batch}})
                if self.cancel.is_set():
                    break
                self._learning(stage="save")
                self.output.mkdir(parents=True, exist_ok=True)
                if _is_link(self.output):
                    raise OSError("Invalid training output")
                checkpoint = self.output / f"{self.run_id}-latest.pt"
                temporary = checkpoint.with_suffix(".tmp")
                try:
                    torch.save({"rules": RULES["gomoku"], "config": net.config,
                                "weights": {name: tensor.cpu() for name, tensor in net.state_dict().items()},
                                "round": index}, temporary)
                    if index > 1:
                        archive = self.output / f"{self.run_id}-r{index - 1}.pt"
                        with checkpoint.open("rb") as source, archive.open("xb") as dest:
                            shutil.copyfileobj(source, dest)
                    temporary.replace(checkpoint)
                finally:
                    temporary.unlink(missing_ok=True)
                metrics = [*metrics, {"round": index, "policy": policy_total / len(data),
                                      "value": value_total / len(data)}]
                sample_count += len(data)
                with self.lock:
                    self.state.update(metrics=metrics, games=index * GAMES, samples=sample_count,
                                      checkpoint=f"{OUTPUT_RELATIVE}{checkpoint.name}",
                                      elapsed=int(time.monotonic() - started),
                                      learning={**self.state["learning"], "stage": "evaluate"},
                                      learner={**self.state["learner"], "checkpointRound": index})
                outcomes = {"win": "W", "draw": "D", "loss": "L"}
                try:
                    games = paired_games(net.eval(), previous, OPENINGS, VISITS, self.cancel)
                    match = "".join(outcomes[game["result"]] for game in games)
                    evaluation = {"match": match, "vsSeed": match}
                    if index > 1 and not self.cancel.is_set():
                        initial_games = paired_games(net, initial_net, OPENINGS, VISITS, self.cancel)
                        evaluation["vsSeed"] = "".join(outcomes[game["result"]] for game in initial_games)
                    if not self.cancel.is_set():
                        evaluation["random"] = random_benchmark_games(deepcopy(net).cpu(), self.cancel)
                    if reference is not None and not self.cancel.is_set():
                        if index == 1:
                            builtin = next((n for n in BUILTIN_RESULTS if seed == BUILTINS / f"round-{n:05}.pt"), None)
                            evaluation["initial"] = (BUILTIN_RESULTS[builtin] if builtin else
                                                     benchmark_games(deepcopy(previous).cpu(), reference, self.cancel))
                        if not self.cancel.is_set():
                            # Rate the saved file, not a potentially different in-memory network.
                            candidate, saved_round = load_net(checkpoint)
                            if saved_round != index:
                                raise ValueError("Unexpected checkpoint round")
                            evaluation["reference"] = benchmark_games(candidate, reference, self.cancel)
                except RuntimeError:
                    if not self.cancel.is_set():
                        raise
                    break
                if self.cancel.is_set():
                    break
                metrics = rated_metrics_v2([*metrics[:-1], {**metrics[-1], **evaluation}],
                                           seed_rating, reference_rating)
                self._update(metrics=metrics, elapsed=int(time.monotonic() - started))
                self._learning(stage="complete")
        except Exception:
            phase = "failed"
        finally:
            with self.lock:
                if phase == "finished" and (self.cancel.is_set() or len(self.state["metrics"]) < rounds):
                    phase = "cancelled"
                self._finish_locked(phase, elapsed=int(time.monotonic() - started))
