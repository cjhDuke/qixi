"""Opt-in, CPU-only head-to-head checks of app-owned Gomoku checkpoints."""
import json
from pathlib import Path
import re
import threading
import time
from uuid import uuid4

from az import best, load_net, searches
from rules import Position


BASELINE = Path(__file__).resolve().parent / "models" / "gomoku-checkpoints" / "round-00200.pt"
BASELINE_NAME = "内置第 200 轮"
BASELINE_ROUND = 200
VISITS = 16
# Points are row-major 9 x 9. For each opening, swap the tested model's color.
OPENINGS = ((40, 41, 31, 49), (40, 30, 42, 38))
MAX_WEIGHTS = 32 * 1024 * 1024
MAX_RESULT = 32 * 1024
RUN_ID = re.compile(r"[a-f0-9]{12}")


def _regular(path, root, limit):
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
        return False
    return 0 < path.stat().st_size <= limit


def _summary(results):
    wins = sum(result["result"] == "win" for result in results)
    draws = sum(result["result"] == "draw" for result in results)
    losses = len(results) - wins - draws
    return {"games": len(results), "wins": wins, "draws": draws, "losses": losses,
            "scoreRate": (wins + draws / 2) / len(results) if results else None}


def _state(run_id="", status="idle", **extra):
    return {"runId": run_id, "status": status, "rounds": 0, "baseline": BASELINE_NAME,
            "visitsPerMove": VISITS, "totalGames": len(OPENINGS) * 2,
            **_summary([]), "elapsed": 0, "results": [], "saved": False, "error": "", **extra}


def _valid_id(run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("无效的训练记录标识。")
    return run_id


def _output_root(training):
    output = training.output
    if output.is_symlink() or getattr(output, "is_junction", lambda: False)():
        raise OSError("Invalid evaluation directory")
    return output.resolve(strict=True)


def trained_checkpoint(training, run_id):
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
    try:
        root = _output_root(training)
        path = root / filename
        if not _regular(path, root, MAX_WEIGHTS):
            raise OSError("Missing or invalid checkpoint")
    except OSError:
        raise ValueError("找不到可读取的本机自训权重。") from None
    return report, path


class TrainingEvaluation:
    def __init__(self, training, baseline=BASELINE):
        self.training = training
        self.baseline = Path(baseline)
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.closed = False
        self.state = _state()

    def _paths(self, run_id):
        root = _output_root(self.training)
        return root, root / f"{run_id}-evaluation.json"

    def _load(self, run_id):
        try:
            root, path = self._paths(run_id)
            if not _regular(path, root, MAX_RESULT):
                return None
            with path.open("rb") as file:
                raw = file.read(MAX_RESULT + 1)
            if len(raw) > MAX_RESULT:
                return None
            payload = json.loads(raw)
            if payload["runId"] != run_id or payload["version"] != 1:
                return None
            rounds, elapsed, visits = (payload[key] for key in ("rounds", "elapsed", "visitsPerMove"))
            if (type(rounds) is not int or not 1 <= rounds <= 20 or type(elapsed) not in (int, float)
                    or not 0 <= elapsed <= 86400 or type(visits) is not int or not 1 <= visits <= 128):
                return None
            results = payload["results"]
            if not isinstance(results, list) or len(results) != len(OPENINGS) * 2:
                return None
            cleaned = []
            for i, row in enumerate(results):
                opening, side, result, plies = (row[k] for k in ("opening", "side", "result", "plies"))
                if (type(opening) is not int or opening != i // 2 + 1 or
                        side != ("black" if i % 2 == 0 else "white") or
                        result not in ("win", "loss", "draw") or
                        type(plies) is not int or not len(OPENINGS[opening - 1]) <= plies <= 81):
                    return None
                cleaned.append({"opening": opening, "side": side, "result": result, "plies": plies})
            return _state(run_id, "finished", rounds=rounds, visitsPerMove=visits, elapsed=elapsed,
                          results=cleaned, saved=True, **_summary(cleaned))
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            return None

    def snapshot(self, run_id=None):
        if run_id is not None:
            run_id = _valid_id(run_id)
        with self.lock:
            if run_id is None or self.state["runId"] == run_id:
                return dict(self.state)
        return self._load(run_id) or _state(run_id)

    def start(self, run_id):
        run_id = _valid_id(run_id)
        with self.lock:
            if self.closed or self.state["status"] in ("running", "stopping"):
                raise ValueError("当前已有模型评估，或窗口正在关闭。")
            if self.training.snapshot()["phase"] in ("running", "stopping"):
                raise ValueError("请先结束当前训练，再执行本机模型评估。")
            report, candidate = trained_checkpoint(self.training, run_id)
            _, result_path = self._paths(run_id)
            try:
                if not _regular(self.baseline, self.baseline.parent.resolve(strict=True), MAX_WEIGHTS):
                    raise OSError("Missing or invalid checkpoint")
            except OSError:
                raise ValueError("找不到可读取的内置基准权重。") from None
            self.cancelled.clear()
            rounds = report["completedRounds"]
            self.state = _state(run_id, "running", rounds=rounds)
            worker = threading.Thread(target=self._run, args=(candidate, result_path, run_id, rounds), daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self.state.update(status="failed", error="无法启动评估工作线程。")
            return dict(self.state)

    def stop(self, run_id=None):
        if run_id is not None:
            run_id = _valid_id(run_id)
        with self.lock:
            if run_id is not None and self.state["runId"] != run_id:
                raise ValueError("该训练记录没有正在进行的评估。")
            if self.state["status"] == "running":
                self.cancelled.set()
                self.state["status"] = "stopping"
            return dict(self.state)

    def close(self):
        with self.lock:
            self.closed = True
            self.cancelled.set()

    def _matches(self, candidate, baseline):
        for opening_index, opening in enumerate(OPENINGS, 1):
            positions = [Position(), Position()]
            for point in opening:
                positions = [position.play(point) for position in positions]
            while not all(position.ended for position in positions):
                if self.cancelled.is_set():
                    return
                for net, is_candidate in ((candidate, True), (baseline, False)):
                    active = [i for i, position in enumerate(positions) if not position.ended and
                              (position.turn == (1 if i == 0 else -1)) == is_candidate]
                    if not active:
                        continue
                    roots = searches(net, [positions[i] for i in active], VISITS,
                                     cancelled=self.cancelled.is_set)
                    for i, root in zip(active, roots):
                        positions[i] = positions[i].play(best(root))
            for i, position in enumerate(positions):
                result = position.result * (1 if i == 0 else -1)
                yield {"opening": opening_index, "side": "black" if i == 0 else "white",
                       "result": "win" if result > 0 else "loss" if result < 0 else "draw",
                       "plies": sum(stone != 0 for stone in position.board)}

    def _run(self, candidate_path, result_path, run_id, rounds):
        started = time.monotonic()
        results = []
        status, error, saved = "finished", "", False
        try:
            if self.cancelled.is_set():
                return
            candidate, loaded_round = load_net(candidate_path)
            baseline, baseline_round = load_net(self.baseline)
            if loaded_round != rounds or baseline_round != BASELINE_ROUND:
                raise ValueError("Unexpected checkpoint round")
            for result in self._matches(candidate, baseline):
                results = [*results, result]
                with self.lock:
                    self.state.update(results=results, elapsed=round(time.monotonic() - started, 3), **_summary(results))
        except Exception:
            status, error = "failed", "模型评估出错，请检查权重和运行环境。"
        finally:
            with self.lock:
                elapsed = round(time.monotonic() - started, 3)
                if self.cancelled.is_set():
                    status, error = "cancelled", ""
                if status == "finished" and len(results) == len(OPENINGS) * 2:
                    temporary = result_path.with_name(f".{run_id}-{uuid4().hex}.tmp")
                    try:
                        with temporary.open("x", encoding="utf-8") as file:
                            json.dump({"version": 1, "runId": run_id, "rounds": rounds, "elapsed": elapsed,
                                       "visitsPerMove": VISITS, "results": results}, file, allow_nan=False)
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
                self.state.update(status=status, error=error, saved=saved, elapsed=elapsed)

