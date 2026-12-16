"""Opt-in, CPU-only head-to-head checks of app-owned Gomoku checkpoints."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from uuid import uuid4

from az import load_net
from model_labels import imported_model_name, trained_model_name
from recycle_bin import recycle_file
from training import (
    BOARD_SIZES, DEFAULT_BOARD_SIZE, RATING_ANCHOR, RATING_OPENINGS as OPENINGS,
    RATING_REFERENCE, RATING_VERSION, RATING_VISITS as VISITS, REFERENCE, builtin_models,
    MAX_ROUNDS, calibrated_rating, performance,
)


BASELINE = REFERENCE
BASELINE_NAME = "内置参考模型"
BASELINE_ROUND = 200
MAX_WEIGHTS = 32 * 1024 * 1024
MAX_RESULT = 32 * 1024
RATING_VERSION_V3 = 3
RATING_SIZES = (9, 15)
RATING_GAMES = 12
TOTAL_GAMES = RATING_GAMES * 2
RUN_ID = re.compile(r"[a-f0-9]{12}")
CUSTOM_WEIGHT = re.compile(r"[^/\\\x00-\x1f]{1,255}\.pt", re.IGNORECASE)
CUSTOM_ROOT = Path(__file__).resolve().parent / "models" / "gomoku-custom"
SIZE_SUFFIX = re.compile(r"\s*(?:[·•\-—|]\s*)?[（(]?\s*(?:9|15)\s*路\s*[)）]?\s*$")
_DIGESTS = {}


def _regular(path, root, limit):
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
        return False
    return 0 < path.stat().st_size <= limit


def _progress_summary(results, random_results=None, version=RATING_VERSION):
    wins = sum(result["result"] == "win" for result in results)
    draws = sum(result["result"] == "draw" for result in results)
    losses = len(results) - wins - draws
    random_results = random_results or []
    random_wins = sum(result["result"] == "win" for result in random_results)
    random_draws = sum(result["result"] == "draw" for result in random_results)
    return {
        "games": len(results), "wins": wins, "draws": draws, "losses": losses,
        "scoreRate": (wins + draws / 2) / len(results) if results else None,
        "randomResults": random_results, "randomGames": len(random_results),
        "randomWins": random_wins, "randomDraws": random_draws,
        "randomLosses": len(random_results) - random_wins - random_draws,
        "randomScoreRate": ((random_wins + random_draws / 2) / len(random_results)
                            if random_results else None),
        "completedGames": len(results) + len(random_results),
        "totalGames": (TOTAL_GAMES if version == RATING_VERSION_V3
                       else len(results) + len(random_results)),
    }


def _summary(results, random_results=None, version=RATING_VERSION):
    progress = _progress_summary(results, random_results, version)
    reference = "".join(r["result"][0].upper() for r in results) if len(results) == RATING_GAMES else None
    random = ("".join(r["result"][0].upper() for r in random_results)
              if random_results is not None and len(random_results) == RATING_GAMES else None)
    rating = calibrated_rating(reference, random) if reference is not None else {
        "rating": None, "rawRating": None, "ratingAdjustment": 0, "ratingAdjustmentReason": ""}
    return {
        **_state_defaults(), **progress, "rating": rating["rating"], "rawRating": rating["rawRating"],
        "ratingAdjustment": rating["ratingAdjustment"],
        "ratingAdjustmentReason": rating["ratingAdjustmentReason"],
        "ratingVersion": version if random is not None else 1,
        "ratingAnchor": RATING_ANCHOR, "referenceRating": _reference_rating(),
        "randomRating": performance(random, RATING_ANCHOR) if random is not None else None,
    }


def _state_defaults():
    return {
        "rating": None, "rawRating": None, "ratingAdjustment": 0, "ratingAdjustmentReason": "",
        "randomResults": [], "randomGames": 0, "randomWins": 0, "randomDraws": 0,
        "randomLosses": 0, "randomScoreRate": None, "randomRating": None,
    }


def _reference_rating():
    return next((model["rating"] for model in builtin_models() if model["round"] == BASELINE_ROUND),
                RATING_REFERENCE)


def _baseline_name():
    return next((model["name"] for model in builtin_models() if model["round"] == BASELINE_ROUND),
                BASELINE_NAME)


def _display_name(name):
    """Drop board-size suffixes from generated catalog names."""
    if not isinstance(name, str):
        return name
    cleaned = SIZE_SUFFIX.sub("", name).strip()
    return cleaned or name


def _custom_label(path):
    sidecar = path.with_suffix(".json")
    try:
        if sidecar.is_file() and not sidecar.is_symlink() and sidecar.stat().st_size <= 4096:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            name = data.get("name") if isinstance(data, dict) else None
            if isinstance(name, str) and name.isprintable() and 1 <= len(name) <= 200:
                return name
    except (OSError, ValueError):
        pass
    return imported_model_name(path.name, None)


def _digest(path):
    try:
        if path is None or path.is_symlink() or not path.is_file():
            return None
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if key in _DIGESTS:
            return _DIGESTS[key]
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if len(_DIGESTS) >= 256:
            _DIGESTS.clear()
        _DIGESTS[key] = digest
        return digest
    except OSError:
        return None


def _model_rank(model):
    return (model.get("rating") is not None,
            (model.get("ratingVersion") or 0) >= RATING_VERSION_V3,
            bool(model.get("evaluable")), bool(model.get("playable")))


def _model_source(model):
    return {key: model[key] for key in ("id", "kind", "runId", "round", "file", "name")
            if key in model}


def _merge_models(catalog):
    """Merge catalog rows that point at the same weight file (sha256)."""
    merged, seen = [], {}
    for model, path in catalog:
        digest = _digest(path)
        if digest is None:
            merged.append(model)
            continue
        kept = seen.get(digest)
        if kept is None:
            entry = dict(model)
            entry["sources"] = [_model_source(model)]
            seen[digest] = entry
            merged.append(entry)
            continue
        kept["sources"].append(_model_source(model))
        if _model_rank(model) > _model_rank(kept):
            sources = kept["sources"]
            kept.clear()
            kept.update(model)
            kept["sources"] = sources
    return merged


def _state(run_id="", status="idle", **extra):
    return {"runId": run_id, "status": status, "rounds": 0,
            "boardSize": DEFAULT_BOARD_SIZE,
            "baseline": _baseline_name() + " + 随机落子基准",
            "visitsPerMove": VISITS, **_summary([]),
            "trainingSizes": list(RATING_SIZES),
            "totalGames": TOTAL_GAMES, "elapsed": 0, "results": [],
            "evaluationStage": "", "currentGame": None,
            "saved": False, "error": "", **extra}


def _valid_id(run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("无效的训练记录标识。")
    return run_id


def _output_root(training):
    output = training.output
    if output.is_symlink() or getattr(output, "is_junction", lambda: False)():
        raise OSError("Invalid evaluation directory")
    return output.resolve(strict=True)


def trained_checkpoint(training, run_id, index=None):
    """Resolve only an app-owned, completed local checkpoint for import or evaluation."""
    run_id = _valid_id(run_id)
    report = next((report for report in training.reports() if report["id"] == run_id), None)
    if not report:
        raise ValueError("找不到对应的训练报告。")
    if report["location"] != "local":
        raise ValueError("权重留在 SSH 主机上，当前操作只支持本机权重。")
    filename = f"{run_id}-latest.pt"
    if (report["status"] not in ("finished", "cancelled") or not report["completedRounds"]
            or report["checkpoint"] != f"app/runs/local-training/{filename}"):
        raise ValueError("此训练没有可用的已保存权重。")
    if index is not None:
        if type(index) is not int or not 1 <= index <= report["completedRounds"]:
            raise ValueError("无效的权重轮次。")
        if index != report.get("checkpointRound", report["completedRounds"]):
            filename = f"{run_id}-r{index}.pt"
    try:
        root = _output_root(training)
        path = root / filename
        if not _regular(path, root, MAX_WEIGHTS):
            raise OSError("Missing or invalid checkpoint")
    except OSError:
        raise ValueError("找不到可读取的本机自训权重。") from None
    return report, path


def custom_checkpoint(name):
    """Resolve a filename from the app-owned imported-model directory."""
    if not isinstance(name, str) or Path(name).name != name or not CUSTOM_WEIGHT.fullmatch(name):
        raise ValueError("无效的五子棋权重文件名。")
    try:
        root = CUSTOM_ROOT.resolve(strict=True)
        path = root / name
        if not _regular(path, root, MAX_WEIGHTS):
            raise OSError
    except OSError:
        raise ValueError("找不到可读取的已导入五子棋权重。") from None
    return path


class TrainingEvaluation:
    def __init__(self, training, baseline=BASELINE):
        self.training = training
        self.baseline = Path(baseline)
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.closed = False
        self.state = _state()
        self.index = None

    @staticmethod
    def _result_name(run_id, index, legacy=False, version=RATING_VERSION_V3):
        suffix = "" if index is None else f"-r{index}"
        kind = "evaluation" if legacy else f"rating-v{version}"
        return f"{run_id}{suffix}-{kind}.json"

    def _paths(self, run_id, index=None):
        root = _output_root(self.training)
        return root, root / self._result_name(run_id, index)

    def _load(self, run_id, index=None, board_size=DEFAULT_BOARD_SIZE):
        try:
            root, path = self._paths(run_id, index)
            if not path.exists():
                path = root / self._result_name(run_id, index, version=2)
            if not path.exists():
                path = root / f"{run_id}{'' if index is None else f'-r{index}'}-rating.json"
            if not path.exists():
                path = root / self._result_name(run_id, index, legacy=True)
            if not _regular(path, root, MAX_RESULT):
                return None
            with path.open("rb") as file:
                raw = file.read(MAX_RESULT + 1)
            if len(raw) > MAX_RESULT:
                return None
            payload = json.loads(raw)
            version = payload["version"]
            if payload["runId"] != run_id or version not in (1, 2, RATING_VERSION_V3):
                return None
            rounds, elapsed, visits = (payload[key] for key in ("rounds", "elapsed", "visitsPerMove"))
            if (type(rounds) is not int or not 0 <= rounds <= 10**9 or (index is not None and rounds != index)
                    or type(elapsed) not in (int, float)
                    or not 0 <= elapsed <= 86400 or type(visits) is not int or not 1 <= visits <= 128):
                return None
            if version == RATING_VERSION_V3:
                sizes = payload.get("trainingSizes")
                if (not isinstance(sizes, list) or not 1 <= len(sizes) <= len(RATING_SIZES)
                        or any(type(size) is not int or size not in RATING_SIZES for size in sizes)
                        or len(set(sizes)) != len(sizes)):
                    return None
                cleaned = self._clean_v3_results(payload["results"])
                random_results = self._clean_v3_results(payload.get("randomResults"))
                if cleaned is None or random_results is None:
                    return None
                return _state(run_id, "finished", rounds=rounds, boardSize=None,
                              trainingSizes=sorted(sizes), visitsPerMove=visits, elapsed=elapsed,
                              results=cleaned, saved=True,
                              **_summary(cleaned, random_results, version=RATING_VERSION_V3))
            if type(board_size) is not int or board_size not in BOARD_SIZES:
                return None
            if payload.get("boardSize", board_size) != board_size:
                return None
            results = payload["results"]
            if not isinstance(results, list) or len(results) not in (4, len(OPENINGS) * 2):
                return None
            cleaned = self._clean_results(results, board_size)
            if cleaned is None:
                return None
            random_results = []
            if version == 2:
                if len(results) != len(OPENINGS) * 2 or not isinstance(payload.get("randomResults"), list):
                    return None
                random_results = self._clean_results(payload["randomResults"], board_size)
                if random_results is None or len(random_results) != len(OPENINGS) * 2:
                    return None
            return _state(run_id, "finished", rounds=rounds, boardSize=board_size,
                          trainingSizes=[board_size],
                          visitsPerMove=visits, elapsed=elapsed,
                          results=cleaned, saved=True,
                          **_summary(cleaned, random_results, version=version))
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            return None

    @staticmethod
    def _clean_results(results, board_size=DEFAULT_BOARD_SIZE):
        if type(board_size) is not int or board_size not in BOARD_SIZES:
            return None
        cells = board_size * board_size
        cleaned = []
        for i, row in enumerate(results):
            if not isinstance(row, dict):
                return None
            opening, side, result, plies = (row.get(k) for k in ("opening", "side", "result", "plies"))
            if (i >= len(OPENINGS) * 2 or type(opening) is not int or opening != i // 2 + 1 or
                    side != ("black" if i % 2 == 0 else "white") or
                    result not in ("win", "loss", "draw") or
                    type(plies) is not int or not len(OPENINGS[opening - 1]) <= plies <= cells):
                return None
            cleaned.append({"opening": opening, "side": side, "result": result, "plies": plies})
        return cleaned

    @staticmethod
    def _clean_v3_results(results):
        if not isinstance(results, list) or len(results) != RATING_GAMES:
            return None
        cleaned = []
        for i, row in enumerate(results):
            if not isinstance(row, dict):
                return None
            opening, side, result, plies, size = (
                row.get(key) for key in ("opening", "side", "result", "plies", "size"))
            if (type(size) is not int or size not in RATING_SIZES or type(opening) is not int
                    or opening != i // 2 + 1 or side != ("black" if i % 2 == 0 else "white")
                    or result not in ("win", "loss", "draw") or type(plies) is not int
                    or not 4 <= plies <= size * size):
                return None
            cleaned.append({"opening": opening, "side": side, "result": result,
                            "plies": plies, "size": size})
        if (any(cleaned[i]["size"] != cleaned[i + 1]["size"] for i in range(0, len(cleaned), 2))
                or sum(row["size"] == 9 for row in cleaned) != 4):
            return None
        return cleaned

    def _archive_index(self, run_id, index):
        if index is None:
            return None
        if type(index) is not int or not 1 <= index <= MAX_ROUNDS:
            raise ValueError("无效的权重轮次。")
        report = next((r for r in self.training.reports() if r["id"] == run_id), None)
        if not report or index > report["completedRounds"]:
            raise ValueError("找不到对应的权重轮次。")
        return None if index == report.get("checkpointRound", report["completedRounds"]) else index

    def snapshot(self, run_id=None, index=None):
        if run_id is not None:
            run_id = _valid_id(run_id)
        index = self._archive_index(run_id, index)
        with self.lock:
            if run_id is None or (self.state["runId"] == run_id and self.index == index):
                return dict(self.state)
        return self._load(run_id, index) or _state(run_id)

    def reports(self, *, best_only=False):
        reports = self.training.reports()
        if not reports:
            return reports
        try:
            root = _output_root(self.training)
            names = {p.name for p in root.iterdir()}
        except OSError:
            return reports
        for report in reports:
            if report["location"] != "local" or not report["checkpoint"]:
                continue
            count = report.get("checkpointRound", report["completedRounds"])
            run_id = report["id"]
            weights = []
            for number in ([count] if report.get("bestOnly") else range(1, count + 1)):
                index = None if number == count else number
                filename = f"{run_id}-latest.pt" if index is None else f"{run_id}-r{index}.pt"
                try:
                    if filename not in names or not _regular(root / filename, root, MAX_WEIGHTS):
                        continue
                except OSError:
                    continue
                weight = {"round": number, "filename": filename}
                metric = report["metrics"][number - 1] if report.get("metrics") else {}
                rating = metric.get("rating", metric.get("elo"))
                if rating is not None:
                    weight.update(rating=rating, ratingVersion=metric.get("ratingVersion", 1),
                                  ratingSource="training")
                    for key in ("reference", "random", "ratingAdjustment", "ratingAdjustmentReason"):
                        if key in metric:
                            weight[key] = metric[key]
                names_for_result = (
                    self._result_name(run_id, index),
                    self._result_name(run_id, index, version=2),
                    f"{run_id}{'' if index is None else f'-r{index}'}-rating.json",
                    self._result_name(run_id, index, legacy=True),
                )
                has_result = any(name in names for name in names_for_result)
                saved = (self._load(run_id, index, report.get("boardSize", DEFAULT_BOARD_SIZE))
                         if has_result else None)
                if saved and saved["rounds"] == report.get("sourceRound", number):
                    if saved["rating"] is not None and saved["visitsPerMove"] == VISITS:
                        weight.update(rating=saved["rating"], ratingVersion=saved["ratingVersion"],
                                      ratingSource="evaluation",
                                      ratingAdjustment=saved["ratingAdjustment"],
                                      ratingAdjustmentReason=saved["ratingAdjustmentReason"])
                    weight["benchmark"] = {
                        **{k: saved[k] for k in ("wins", "draws", "losses", "scoreRate")},
                        "randomWins": saved["randomWins"], "randomDraws": saved["randomDraws"],
                        "randomLosses": saved["randomLosses"], "randomScoreRate": saved["randomScoreRate"],
                    }
                weights.append(weight)
            if best_only and weights:
                report["weightCount"] = len(weights)
                weights = [max(weights, key=lambda item: (item.get("rating", -1), item["round"]))]
            report["weights"] = weights
        return reports

    def recycle(self, run_id, index=None):
        run_id = _valid_id(run_id)
        if index is not None and (type(index) is not int or not 1 <= index <= MAX_ROUNDS):
            raise ValueError("无效的模型轮次。")
        with self.lock:
            if self.closed or self.state["status"] in ("running", "stopping"):
                raise ValueError("请先结束模型评估。")
            if self.training.snapshot()["phase"] in ("running", "stopping"):
                raise ValueError("请先结束当前训练。")
            report = next((item for item in self.reports() if item["id"] == run_id), None)
            if report is None:
                raise ValueError("找不到对应的训练记录，请刷新后重试。")
            weights = report.get("weights", [])
            if index is not None:
                weights = [weight for weight in weights if weight["round"] == index]
                if not weights:
                    raise ValueError("该模型已不存在或不在本机。")
            root = _output_root(self.training)
            paths = []
            for weight in weights:
                path = root / weight["filename"]
                if not _regular(path, root, MAX_WEIGHTS):
                    raise ValueError("模型文件已变化，请刷新后重试。")
                prefix = path.stem.removesuffix("-latest")
                for suffix in ("rating-v3", "rating-v2", "rating", "evaluation"):
                    result = root / f"{prefix}-{suffix}.json"
                    if result.exists():
                        if not _regular(result, root, MAX_RESULT):
                            raise ValueError("评估文件无效，已取消删除。")
                        paths.append(result)
                paths.append(path)
            whole_run = index is None or report.get("kind") == "upload"
            if whole_run:
                manifest = root / Path(report["manifest"]).name
                if not _regular(manifest, root, MAX_RESULT):
                    raise ValueError("训练记录已变化，请刷新后重试。")
                paths.append(manifest)
            for completed, path in enumerate(paths):
                try:
                    recycle_file(path)
                except OSError:
                    raise ValueError(f"已回收 {completed}/{len(paths)} 个文件。请检查 Windows 回收站和文件占用情况。") from None
            if self.state["runId"] == run_id:
                self.state = _state()
                self.index = None
            self.training.forget_saved(run_id, whole_run)

    def models(self):
        """Return one validated catalog of every locally selectable Gomoku model."""
        reports = self.reports(best_only=True)

        def sizes(report):
            architecture = report.get("architecture")
            if isinstance(architecture, dict) and architecture.get("arch") == "fcn":
                return list(BOARD_SIZES)
            reported = report.get("trainingSizes")
            if isinstance(reported, list):
                values = sorted({size for size in reported if type(size) is int and 9 <= size <= 15})
                if values:
                    return values
            return [DEFAULT_BOARD_SIZE]

        catalog = []
        catalog.append(({
            "id": "anchor:random", "key": "", "seedKey": "", "kind": "anchor",
            "category": "基准", "name": f"随机落子基准 · {RATING_ANCHOR} Elo", "rating": RATING_ANCHOR,
            "boardSize": None, "sizes": list(BOARD_SIZES),
            "ratingVersion": RATING_VERSION, "ratingSource": "anchor",
            "seedable": True, "playable": False, "evaluable": False,
        }, None))
        catalog.extend(({
            **model, "seedable": True, "playable": True, "evaluable": False,
        }, REFERENCE.parent / model["file"]) for model in builtin_models())
        try:
            root = _output_root(self.training)
        except OSError:
            root = None
        for report in reports:
            for weight in report.get("weights", []):
                catalog.append(({
                    "id": f"{report['id']}:{weight['round']}",
                    "key": f"{report['id']}:{weight['round']}",
                    "seedKey": f"{report['id']}:{weight['round']}",
                    "kind": "upload" if report.get("kind") == "upload" else "training",
                    "category": "导入模型" if report.get("kind") == "upload" else "自训模型",
                    "name": (imported_model_name(_display_name(report.get("label")), weight.get("rating"))
                             if report.get("kind") == "upload" else
                             trained_model_name(report.get("finishedAt"), weight.get("rating"),
                                               weight["round"])),
                    "rating": weight.get("rating"), "ratingVersion": weight.get("ratingVersion", 1),
                    "ratingSource": weight.get("ratingSource", "training"),
                    "ratingAdjustment": weight.get("ratingAdjustment", 0),
                    "ratingAdjustmentReason": weight.get("ratingAdjustmentReason", ""),
                    "reference": weight.get("reference"), "random": weight.get("random"),
                    "runId": report["id"], "round": weight["round"], "file": weight["filename"],
                    "boardSize": report.get("boardSize", DEFAULT_BOARD_SIZE),
                    "sizes": sizes(report),
                    "seedable": True, "playable": True, "evaluable": True,
                }, root / weight["filename"] if root is not None else None))
        try:
            if CUSTOM_ROOT.is_dir() and not CUSTOM_ROOT.is_symlink():
                for path in sorted(CUSTOM_ROOT.iterdir(), key=lambda item: item.name.casefold()):
                    if (path.is_symlink() or not path.is_file() or not CUSTOM_WEIGHT.fullmatch(path.name)
                            or path.stat().st_size > MAX_WEIGHTS):
                        continue
                    catalog.append(({
                        "id": f"custom:{path.name}", "key": f"custom:{path.name}",
                        "seedKey": f"custom:{path.name}", "kind": "custom",
                        "category": "已导入对局模型",
                        "name": _custom_label(path), "file": path.name,
                        "opponent": "自选 · " + path.name, "rating": None, "ratingVersion": 0,
                        "boardSize": None, "sizes": list(BOARD_SIZES),
                        "ratingSource": "unrated", "seedable": True, "playable": True,
                        "evaluable": False,
                    }, path))
        except OSError:
            pass
        return _merge_models(catalog)

    def start(self, run_id, index=None):
        run_id = _valid_id(run_id)
        with self.lock:
            if self.closed or self.state["status"] in ("running", "stopping"):
                raise ValueError("当前已有模型评估，或窗口正在关闭。")
            if self.training.snapshot()["phase"] in ("running", "stopping"):
                raise ValueError("请先结束当前训练，再执行本机模型评估。")
            report, candidate = trained_checkpoint(self.training, run_id, index)
            if index == report.get("checkpointRound", report["completedRounds"]):
                index = None
            _, result_path = self._paths(run_id, index)
            try:
                if not _regular(self.baseline, self.baseline.parent.resolve(strict=True), MAX_WEIGHTS):
                    raise OSError("Missing or invalid checkpoint")
            except OSError:
                raise ValueError("找不到可读取的内置基准权重。") from None
            self.cancelled.clear()
            self.index = index
            rounds = index or report.get("sourceRound") or report.get("checkpointRound", report["completedRounds"])
            self.state = _state(run_id, "running", rounds=rounds, boardSize=None,
                                trainingSizes=list(RATING_SIZES),
                                evaluationStage="preparing", currentGame=None)
            worker = threading.Thread(target=self._run, args=(candidate, result_path, run_id, rounds),
                                      daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self.state.update(status="failed", error="无法启动评估工作线程。")
            return dict(self.state)

    def stop(self, run_id=None, index=None):
        if run_id is not None:
            run_id = _valid_id(run_id)
        index = self._archive_index(run_id, index)
        with self.lock:
            if run_id is not None and (self.state["runId"] != run_id or self.index != index):
                raise ValueError("该训练记录没有正在进行的评估。")
            if self.state["status"] == "running":
                self.cancelled.set()
                self.state["status"] = "stopping"
            return dict(self.state)

    def close(self):
        with self.lock:
            self.closed = True
            self.cancelled.set()

    @staticmethod
    def _rating_module():
        import training_rating
        return training_rating

    def _matches(self, candidate, baseline, on_update=None):
        rating = self._rating_module()
        pairs = rating.evaluation_openings()
        if on_update is None:
            return rating.mixed_games(candidate, baseline, pairs, lambda size: VISITS, self.cancelled)
        return rating.mixed_games(candidate, baseline, pairs, lambda size: VISITS, self.cancelled,
                                  on_update=on_update)

    @staticmethod
    def _current_game(game, offset=0):
        if not isinstance(game, dict):
            return None
        current = dict(game)
        current["number"] = int(game.get("number", 1)) + offset
        return current

    def _live_update(self, results, random_results, started, stage, game, offset=0):
        progress = _progress_summary(results, random_results, RATING_VERSION_V3)
        with self.lock:
            if self.cancelled.is_set():
                return
            self.state.update(
                results=results,
                elapsed=round(time.monotonic() - started, 3),
                evaluationStage=stage,
                currentGame=self._current_game(game, offset),
                **progress,
            )

    def _run(self, candidate_path, result_path, run_id, rounds):
        started = time.monotonic()
        results = []
        random_results = []
        status, error, saved = "finished", "", False
        try:
            if self.cancelled.is_set():
                return
            candidate, loaded_round = load_net(candidate_path)
            baseline, baseline_round = load_net(self.baseline)
            if loaded_round != rounds or baseline_round != BASELINE_ROUND:
                raise ValueError("Unexpected checkpoint round")

            def update_baseline(snapshot):
                live = snapshot.get("results") or []
                self._live_update(live, [], started, "baseline", snapshot.get("game"))

            matches = self._matches(candidate, baseline, update_baseline)
            if matches is None:
                if self.cancelled.is_set():
                    return
                raise RuntimeError("基准模型换色对局未完成。")
            results = matches
            if len(results) != RATING_GAMES:
                raise ValueError("基准模型换色对局结果不完整。")
            with self.lock:
                if self.cancelled.is_set():
                    return
                self.state.update(
                    results=results,
                    elapsed=round(time.monotonic() - started, 3),
                    evaluationStage="random",
                    currentGame=None,
                    **_summary(results, version=RATING_VERSION_V3),
                )
            if not self.cancelled.is_set():

                def update_random(snapshot):
                    live = snapshot.get("results") or []
                    self._live_update(results, live, started, "random",
                                      snapshot.get("game"), offset=RATING_GAMES)

                random_results = self._rating_module().random_games(
                    deepcopy(candidate).cpu(), self.cancelled, on_update=update_random)
                if self.cancelled.is_set():
                    return
                if len(random_results) != RATING_GAMES:
                    raise ValueError("随机落子基准对局结果不完整。")
                with self.lock:
                    self.state.update(
                        elapsed=round(time.monotonic() - started, 3),
                        **_summary(results, random_results, version=RATING_VERSION_V3),
                    )
        except Exception:
            status, error = "failed", "模型评估出错，请检查权重和运行环境。"
        finally:
            with self.lock:
                elapsed = round(time.monotonic() - started, 3)
                if self.cancelled.is_set():
                    status, error = "cancelled", ""
                if status == "finished" and len(results) == RATING_GAMES:
                    if len(random_results) != RATING_GAMES:
                        status, error = "failed", "随机落子基准对局未生成完整结果。"
                    else:
                        temporary = result_path.with_name(f".{run_id}-{uuid4().hex}.tmp")
                        try:
                            with temporary.open("x", encoding="utf-8") as file:
                                json.dump({"version": RATING_VERSION_V3, "runId": run_id,
                                           "rounds": rounds, "trainingSizes": list(RATING_SIZES),
                                           "elapsed": elapsed, "visitsPerMove": VISITS,
                                           "results": results, "randomResults": random_results},
                                          file, allow_nan=False)
                            temporary.replace(result_path)
                            saved = True
                        except (OSError, ValueError):
                            error = "评估已完成，但未能保存评估记录。"
                        finally:
                            try:
                                temporary.unlink(missing_ok=True)
                            except OSError:
                                pass
                elif status == "finished":
                    status, error = "failed", "评估没有生成完整的换色结果。"
                self.state.update(status=status, error=error, saved=saved, elapsed=elapsed,
                                  evaluationStage="", currentGame=None)
