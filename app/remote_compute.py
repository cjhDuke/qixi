"""Trusted OpenSSH transport. No user input is interpolated into remote commands."""
from dataclasses import dataclass, field
import base64
import json
import math
import random
import re
import shutil
import subprocess
import threading

from training_profile import CONTINUOUS_ROUNDS_MIN, CONTINUOUS_ROUNDS_STEP


ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
CHECKPOINT = re.compile(r"\A[a-f0-9]{12}-latest\.pt\Z")
MAX_SNAPSHOT = 65536
MAX_FRAME = 4_000_000
# Continuous rounds plan 300 games; legacy mixed rounds use 200.
MAX_TRAINING_GAMES = 300
MAX_TRAINING_VISITS = 512
MAX_TRAINING_BATCHES = 256
MAX_TRAINING_EPOCHS = 64
MIXED_PROFILE_ID = "gomoku-mixed-v1"
CONTINUOUS_PROFILE_ID = "gomoku-continuous-v1"
TRAINING_SIZES = (9, 10, 11, 12, 13, 14, 15)
PLAYABLE_SIZES = (9, 15)
MAX_TRAINING_ROUNDS = 20
MODES = frozenset({
    "analysis", "analysis-custom", "analysis-preinstalled", "analysis-preinstalled-custom",
    "gomoku", "training", "contribution", "check", "metrics",
})


def safe_model_filename(filename, endings):
    return (isinstance(filename, str) and len(filename) <= 128 and not filename.startswith(".")
            and re.fullmatch(r"[\w.-]+", filename) is not None
            and filename.lower().endswith(endings))


def normalize_training_sizes(value):
    """Return the sizes of a mixed-training job, rejecting unknown or repeated entries."""
    if value is None:
        return TRAINING_SIZES
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= len(TRAINING_SIZES):
        raise ValueError("训练尺寸无效")
    sizes = []
    for size in value:
        if type(size) is not int or size not in TRAINING_SIZES or size in sizes:
            raise ValueError("训练尺寸无效")
        sizes.append(size)
    return tuple(sorted(sizes))


def mixed_training_supported(target):
    capabilities = getattr(target, "capabilities", None) or {}
    return capabilities.get("mixedTraining") is True


def continuous_training_supported(target):
    capabilities = getattr(target, "capabilities", None) or {}
    return capabilities.get("continuousTraining") is True


def normalize_builtin_round(value):
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= 99999:
        raise ValueError("起始模型轮次无效")
    return value


def normalize_simulation_visits(value):
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MAX_TRAINING_VISITS:
        raise ValueError("快速模拟搜索次数无效")
    return value


def validate_training_request(rounds, *, board_size=None, profile_id=None,
                              training_sizes=None, random_seed=None, target=None,
                              simulation_visits=None):
    """Validate the fields shared by both transports; return (sizes, random seed)."""
    if type(rounds) is not int or not 1 <= rounds <= MAX_TRAINING_ROUNDS:
        raise ValueError("训练轮数须为 1–20 的整数")
    if profile_id is None:
        if type(board_size) is not int or board_size not in PLAYABLE_SIZES:
            raise ValueError("训练棋盘尺寸须为 9 或 15")
        return None, None
    if profile_id not in (MIXED_PROFILE_ID, CONTINUOUS_PROFILE_ID):
        raise ValueError("训练方案无效，请更新棋习后重试")
    if profile_id == CONTINUOUS_PROFILE_ID and (
            rounds < CONTINUOUS_ROUNDS_MIN or rounds % CONTINUOUS_ROUNDS_STEP):
        raise ValueError(
            f"连续混训轮数须为 {CONTINUOUS_ROUNDS_STEP} 的倍数"
            f"（{CONTINUOUS_ROUNDS_MIN}–{MAX_TRAINING_ROUNDS}）")
    if target is not None:
        if profile_id == CONTINUOUS_PROFILE_ID and not continuous_training_supported(target):
            raise ValueError("远程工作端版本过旧，暂不支持连续混训，请更新 ~/qixi 后重试")
        if profile_id == MIXED_PROFILE_ID and not mixed_training_supported(target):
            raise ValueError("远程工作端版本过旧，暂不支持多路数混训，请更新 ~/qixi 后重试")
    normalize_simulation_visits(simulation_visits)
    sizes = normalize_training_sizes(training_sizes)
    if random_seed is None:
        random_seed = random.randrange(1 << 31)
    elif type(random_seed) is not int or not 0 <= random_seed < 2 ** 63:
        raise ValueError("训练随机种子无效")
    return sizes, random_seed


def training_payload(rounds, *, seed=None, seed_name=None, seed_rating=None, draft=False,
                     board_size=None, profile_id=None, training_sizes=None, random_seed=None,
                     simulation_visits=None, builtin_round=None):
    """Build a worker payload; mixed jobs carry the profile instead of a fixed board size."""
    simulation_visits = normalize_simulation_visits(simulation_visits)
    builtin_round = normalize_builtin_round(builtin_round)
    if seed is not None and builtin_round is not None:
        raise ValueError("起始模型来源无效")
    payload = {"rounds": rounds}
    if profile_id is None:
        payload["boardSize"] = 9 if board_size is None else board_size
    else:
        payload["profileId"] = profile_id
        payload["trainingSizes"] = list(training_sizes or TRAINING_SIZES)
        if random_seed is not None:
            payload["randomSeed"] = random_seed
        if simulation_visits is not None:
            payload["simulationVisits"] = simulation_visits
    if seed is not None:
        payload["seed"] = seed
        payload["seedName"] = seed_name
        payload["seedRating"] = seed_rating
    elif builtin_round is not None:
        payload["builtinSeed"] = builtin_round
        payload["seedName"] = seed_name
        payload["seedRating"] = seed_rating
    if draft:
        payload["draft"] = True
    return payload


def _send(process, payload):
    process.stdin.write((json.dumps(payload, ensure_ascii=True, allow_nan=False) + "\n").encode("ascii"))
    process.stdin.flush()


def stop_process(process, *, timeout=3):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout)


@dataclass(frozen=True)
class RemoteCompute:
    alias: str
    capabilities: dict | None = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.alias, str) or not ALIAS.fullmatch(self.alias):
            raise ValueError("请输入 SSH 主机别名，例如 qixi-gpu（用户名和端口写在 SSH 配置里）。")
        if self.capabilities is not None and not isinstance(self.capabilities, dict):
            raise ValueError("远程能力数据无效")

    def popen(self, mode, *, stderr=subprocess.DEVNULL, text=False):
        if mode not in MODES:
            raise ValueError("未知的远程算力模式")
        ssh = shutil.which("ssh")
        if not ssh:
            raise FileNotFoundError("未找到 OpenSSH 客户端 ssh")
        # Config aliases allow IdentityFile and ProxyJump. Refuse interactive, agent/X11,
        # known-host changes, and inherited port forwards without altering user config.
        return subprocess.Popen(
            [ssh, "-T", "-a", "-x", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
             "-o", "ClearAllForwardings=yes", "-o", "ControlPath=none", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10",
             "-o", "ServerAliveCountMax=2", self.alias, "python3", "-u", "~/qixi/tools/remote_worker.py", mode],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            text=text, encoding="utf-8" if text else None, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _job(self, mode, payload, *, stderr=subprocess.DEVNULL):
        process = self.popen(mode, stderr=stderr)
        try:
            _send(process, payload)
        except BaseException:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    def custom_analysis(self, filename, digest, *, stderr=subprocess.DEVNULL):
        if not safe_model_filename(filename, (".bin", ".bin.gz")) or not DIGEST.fullmatch(digest):
            raise ValueError("远程围棋权重标识无效")
        process = self.popen("analysis-custom", stderr=stderr, text=True)
        try:
            process.stdin.write(json.dumps({"file": filename, "sha256": digest}, ensure_ascii=True) + "\n")
            process.stdin.flush()
        except BaseException:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    def training(self, rounds, seed=None, seed_name=None, seed_rating=None, *, draft=False,
                 board_size=9, profile_id=None, training_sizes=None, random_seed=None,
                 simulation_visits=None, builtin_round=None):
        builtin_round = normalize_builtin_round(builtin_round)
        if seed is not None and builtin_round is None:
            raise ValueError("SSH 别名不支持上传权重")
        if builtin_round is not None:
            seed = None
        sizes, random_seed = validate_training_request(
            rounds, board_size=board_size, profile_id=profile_id,
            training_sizes=training_sizes, random_seed=random_seed, target=self,
            simulation_visits=simulation_visits)
        payload = training_payload(rounds, draft=draft, board_size=board_size,
                                   profile_id=profile_id, training_sizes=sizes,
                                   random_seed=random_seed,
                                   simulation_visits=simulation_visits,
                                   builtin_round=builtin_round,
                                   seed_name=seed_name, seed_rating=seed_rating)
        return self._job("training", payload)

    def contribution(self, config):
        if not isinstance(config, bytes) or not 1 <= len(config) <= 8192:
            raise ValueError("贡献配置大小无效")
        return self._job("contribution", {"config": base64.b64encode(config).decode("ascii")},
                         stderr=subprocess.STDOUT)

    def check(self):
        process = self.popen("check", stderr=subprocess.PIPE)
        try:
            output, _ = process.communicate(timeout=150)
        except subprocess.TimeoutExpired:
            stop_process(process)
            process.communicate()
            raise RuntimeError("远程算力连接超时，请检查 SSH 别名和主机网络") from None
        if process.returncode or len(output) > 4096:
            raise RuntimeError("无法连接远程 worker，请检查主机指纹、SSH 公钥、Python 和 ~/qixi 目录")
        try:
            result = json.loads(output)
            if (result.get("protocol") == 1
                    and all(type(result.get(k)) is bool
                            for k in ("analysis", "gomoku", "training", "contribution", "cuda"))
                    and type(result.get("mixedTraining", False)) is bool
                    and type(result.get("continuousTraining", False)) is bool):
                result.setdefault("mixedTraining", False)
                result.setdefault("continuousTraining", False)
                return result
        except (ValueError, AttributeError):
            pass
        raise RuntimeError("远程 worker 版本不兼容")


def _clean_learning(data, rounds, board, last, board_size=9):
    """Accept only bounded numeric diagnostic data, or omit optional telemetry."""
    cells = board_size * board_size

    def integer(value, lo, hi):
        return type(value) is int and lo <= value <= hi

    def real(value, lo, hi):
        return type(value) in (int, float) and lo <= value <= hi

    def clean_example(trace):
        """Keep the snapshot usable even when the worker counts plies differently."""
        if not isinstance(trace, dict):
            return None
        try:
            selected = trace.get("move")
            value, target, visits, candidates = (
                trace[key] for key in ("value", "target", "visits", "candidates"))
            if (not real(value, -1, 1)
                    or (target is not None and not integer(target, -1, 1))
                    or not integer(visits, 1, MAX_TRAINING_VISITS)
                    or not isinstance(candidates, list) or not 1 <= len(candidates) <= 5):
                return None
            ply = sum(point != 0 for point in board)
            if not integer(ply, 0 if selected is None else 1, cells):
                return None
            if selected is None:
                turn = trace.get("turn")
                if trace.get("kind") != "next" or turn not in (-1, 1) or target is not None:
                    return None
                seen, entries = set(), []
                for candidate in candidates:
                    if not isinstance(candidate, dict):
                        return None
                    move, prior, count = candidate["move"], candidate["prior"], candidate["visits"]
                    if (not integer(move, 0, cells - 1) or move in seen or board[move]
                            or not real(prior, 0, 1) or not integer(count, 0, visits)):
                        return None
                    seen.add(move)
                    entries.append({"move": move, "prior": prior, "visits": count})
                if sum(row["visits"] for row in entries) > visits:
                    return None
                return {"kind": "next", "move": None, "ply": ply, "turn": turn,
                        "value": value, "target": None, "visits": visits,
                        "candidates": entries}
            if not integer(selected, 0, cells - 1) or selected != last:
                return None
            turn = board[selected]
            if turn not in (-1, 1):
                return None
            seen, entries = set(), []
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    return None
                move, prior, count = candidate["move"], candidate["prior"], candidate["visits"]
                if (not integer(move, 0, cells - 1) or move in seen
                        or (move != selected and board[move])
                        or not real(prior, 0, 1) or not integer(count, 0, visits)):
                    return None
                seen.add(move)
                entries.append({"move": move, "prior": prior, "visits": count})
            if (not any(row["move"] == selected and row["visits"] > 0 for row in entries)
                    or sum(row["visits"] for row in entries) > visits):
                return None
            return {"move": selected, "ply": ply, "turn": turn, "value": value,
                    "target": target, "visits": visits, "candidates": entries}
        except (KeyError, TypeError, IndexError):
            return None

    def clean_evaluation(value):
        if not isinstance(value, dict):
            return None
        phase = value.get("phase")
        completed, total = value.get("completed"), value.get("total")
        wins, draws, losses = (value.get(key) for key in ("wins", "draws", "losses"))
        game = value.get("game")
        if (phase not in ("gate", "seed", "random", "reference")
                or not integer(completed, 0, MAX_TRAINING_GAMES)
                or not integer(total, 1, MAX_TRAINING_GAMES)
                or completed > total
                or not all(integer(count, 0, total) for count in (wins, draws, losses))
                or wins + draws + losses != completed
                or not isinstance(game, dict)):
            return None
        number, opening = game.get("number"), game.get("opening")
        side, turn = game.get("side"), game.get("turn")
        size = game.get("size")
        last = game.get("last")
        ply = game.get("ply")
        ended = game.get("ended")
        result = game.get("result")
        if (not integer(number, 1, total) or not integer(opening, 0, total)
                or side not in ("black", "white") or turn not in ("black", "white")
                or size != board_size or type(ended) is not bool
                or not integer(ply, 0, cells) or ply != sum(point != 0 for point in board)
                or (last is not None and (not integer(last, 0, cells - 1) or not board[last]))
                or (ended and result not in ("win", "draw", "loss"))
                or (not ended and result is not None)):
            return None
        return {
            "phase": phase,
            "completed": completed,
            "total": total,
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "game": {
                "number": number,
                "opening": opening,
                "side": side,
                "size": size,
                "last": last,
                "ply": ply,
                "turn": turn,
                "ended": ended,
                "result": result,
            },
        }

    def clean_contest(value):
        if not isinstance(value, dict):
            return None
        wdl = value.get("wdl")
        if (not isinstance(wdl, str) or not 1 <= len(wdl) <= MAX_TRAINING_GAMES * 2
                or any(char not in "WDL" for char in wdl)):
            return None
        result = {"wdl": wdl}
        for key in ("score", "low", "high"):
            if real(value.get(key), 0, 1):
                result[key] = value[key]
        return result

    def clean_wdl(value, limit):
        return (isinstance(value, str) and 1 <= len(value) <= limit
                and all(char in "WDL" for char in value))

    if not isinstance(data, dict):
        return None
    try:
        stage, index = data["stage"], data["round"]
        if (stage not in ("prepare", "openings", "selfplay", "samples", "review", "mix",
                          "update", "save", "evaluate", "blind", "complete")
                or not integer(index, 1, rounds)):
            return None
        cleaned = {"stage": stage, "round": index}
        if stage == "prepare":
            return cleaned
        game_total = data["gameTotal"]
        if not integer(game_total, 1, MAX_TRAINING_GAMES):
            return None
        games = data.get("games", 0)
        positions = data.get("positions", 0)
        batch = data.get("batch", 0)
        batches = data.get("batches", 0)
        if (not integer(games, 0, game_total)
                or not integer(positions, 0, game_total * max(TRAINING_SIZES) ** 2)
                or not integer(batch, 0, MAX_TRAINING_BATCHES)
                or not integer(batches, 0, MAX_TRAINING_BATCHES)
                or batch > batches):
            return None
        cleaned.update(games=games, gameTotal=game_total, positions=positions,
                       batch=batch, batches=batches)
        if not (0 <= cleaned["games"] <= cleaned["gameTotal"] and
                0 <= cleaned["batch"] <= cleaned["batches"]):
            return None
        epoch, epochs = data.get("epoch"), data.get("epochs")
        if (integer(epoch, 1, MAX_TRAINING_EPOCHS)
                and integer(epochs, 1, MAX_TRAINING_EPOCHS) and epoch <= epochs):
            cleaned["epoch"] = epoch
            cleaned["epochs"] = epochs
        round_batch, round_batches = data.get("roundBatch"), data.get("roundBatches")
        step_limit = MAX_TRAINING_BATCHES * MAX_TRAINING_EPOCHS
        if (integer(round_batch, 0, step_limit)
                and integer(round_batches, 1, step_limit) and round_batch <= round_batches):
            cleaned["roundBatch"] = round_batch
            cleaned["roundBatches"] = round_batches
        replay = data.get("replay")
        if integer(replay, 0, cleaned["positions"]):
            cleaned["replay"] = replay
        targets = data.get("targets")
        if (isinstance(targets, list) and len(targets) == 3
                and all(integer(x, 0, cleaned["positions"]) for x in targets)
                and sum(targets) == cleaned["positions"]):
            cleaned["targets"] = targets
        example = clean_example(data.get("example"))
        if example is not None:
            cleaned["example"] = example
        if data.get("evaluation") is not None:
            evaluation = clean_evaluation(data.get("evaluation"))
            if evaluation is None:
                return None
            cleaned["evaluation"] = evaluation
        by_size = data.get("gamesBySize")
        if isinstance(by_size, dict):
            normalized = {}
            for key, value in by_size.items():
                try:
                    size = int(key)
                except (TypeError, ValueError):
                    normalized = None
                    break
                if (str(size) != str(key) or size not in TRAINING_SIZES
                        or not integer(value, 0, game_total)):
                    normalized = None
                    break
                normalized[size] = value
            if normalized:
                cleaned["gamesBySize"] = normalized
        outcomes = data.get("outcomes")
        if (isinstance(outcomes, list) and len(outcomes) == 3
                and all(integer(value, 0, MAX_TRAINING_GAMES) for value in outcomes)
                and sum(outcomes) <= MAX_TRAINING_GAMES):
            cleaned["outcomes"] = outcomes
        for key in ("fit", "validation", "side", "historyRounds", "historySize",
                    "reviewed", "train"):
            value = data.get(key)
            if integer(value, 0, 20 if key == "historyRounds" else 10_000_000):
                cleaned[key] = value
        for key in ("lr", "scale", "peak"):
            if real(data.get(key), 0, 1):
                cleaned[key] = data[key]
        if integer(data.get("stale"), 0, 100):
            cleaned["stale"] = data["stale"]
        if integer(data.get("selected"), 1, MAX_TRAINING_EPOCHS):
            cleaned["selected"] = data["selected"]
        history = data.get("epochHistory")
        if isinstance(history, list) and len(history) <= MAX_TRAINING_EPOCHS:
            rows = []
            for row in history:
                if (not isinstance(row, list) or len(row) != 3
                        or not integer(row[0], 1, MAX_TRAINING_EPOCHS)
                        or not real(row[1], 0, 1e9) or not real(row[2], 0, 1e9)):
                    rows = None
                    break
                rows.append(row)
            if rows is not None and rows:
                cleaned["epochHistory"] = rows
        if data.get("contest") in ("gate", "confirm", "baseline", "blind"):
            cleaned["contest"] = data["contest"]
        results = data.get("results")
        if clean_wdl(results, MAX_TRAINING_GAMES * 2):
            cleaned["results"] = results
        if integer(data.get("totalGames"), 1, MAX_TRAINING_GAMES * 2):
            cleaned["totalGames"] = data["totalGames"]
        for key in ("gateResult", "blindResult"):
            result = clean_contest(data.get(key))
            if result is not None:
                cleaned[key] = result
        if integer(data.get("searchActors"), 0, 64):
            cleaned["searchActors"] = data["searchActors"]
        backend = data.get("inferenceBackend")
        if (isinstance(backend, str) and 0 < len(backend) <= 64
                and all(char.isalnum() or char in "-_." for char in backend)):
            cleaned["inferenceBackend"] = backend
        return cleaned
    except (TypeError, KeyError):
        return None


def _clean_learner(data, rounds, metrics, samples, board_size=9, capacity=None):
    """Old workers can omit optional learner telemetry without failing the run."""
    cells = board_size * board_size
    limit_cells = capacity or cells
    saved_rounds = len(metrics)
    expected_round = max((row["round"] for row in metrics if row.get("accepted") is not False), default=0)

    def integer(value, lo, hi):
        return type(value) is int and lo <= value <= hi

    def real(value, lo, hi):
        return type(value) in (int, float) and lo <= value <= hi

    if not isinstance(data, dict):
        return None
    try:
        quota = data.get("quota")
        if isinstance(quota, dict):
            cleaned = {}
            if data.get("device") not in ("cpu", "cuda", "mps"):
                return None
            cleaned["device"] = data["device"]
            normalized = {}
            for key, value in quota.items():
                try:
                    size = int(key)
                except (TypeError, ValueError):
                    return None
                if (str(size) != str(key) or size not in TRAINING_SIZES
                        or not integer(value, 0, MAX_TRAINING_GAMES)):
                    return None
                normalized[size] = value
            if set(normalized) != set(TRAINING_SIZES):
                return None
            cleaned["quota"] = normalized
            architecture = data.get("architecture")
            if (isinstance(architecture, dict)
                    and integer(architecture.get("width"), 1, 512)
                    and integer(architecture.get("blocks"), 0, 32)):
                cleaned["architecture"] = {
                    "width": architecture["width"], "blocks": architecture["blocks"]}
            if data.get("updatePrecision") == "fp32":
                cleaned["updatePrecision"] = "fp32"
            if real(data.get("valueWeight"), 0, 1):
                cleaned["valueWeight"] = data["valueWeight"]
            if integer(data.get("cpuThreads"), 1, 256):
                cleaned["cpuThreads"] = data["cpuThreads"]
            if integer(data.get("searchActors"), 0, 64):
                cleaned["searchActors"] = data["searchActors"]
            if data.get("inferenceBackend") in (
                    "cpu-fp32", "cpu-fp32-fused", "cuda-autocast", "cuda-fp16-fused",
                    "cuda-fp16-compile", "cuda-triton-graph",
                    "cuda-triton-bias-graph", "mps-fp32"):
                cleaned["inferenceBackend"] = data["inferenceBackend"]
            return cleaned
        architecture = data["architecture"]
        width, blocks, device = architecture["width"], architecture["blocks"], data["device"]
        lr, checkpoint_round, updates = data["learningRate"], data["checkpointRound"], data["updates"]
        generated, seconds, rate = data["generatedPositions"], data["selfPlaySeconds"], data["positionsPerSecond"]
        latest = data["latestBatch"]
        if (not integer(width, 1, 512) or not integer(blocks, 0, 32) or device not in ("cpu", "cuda", "mps")
                or not real(lr, 0, 1) or not integer(checkpoint_round, expected_round, expected_round)
                or not integer(updates, saved_rounds,
                               rounds * MAX_TRAINING_BATCHES * MAX_TRAINING_EPOCHS)
                or not integer(generated, samples, rounds * MAX_TRAINING_GAMES * limit_cells)
                or not real(seconds, 0, 7 * 86400)
                or (rate is not None and not (generated and seconds and real(rate, 0, 1e9)))):
            return None
        batch = None
        if latest is not None:
            index, step, policy, value = (latest[k] for k in ("round", "batch", "policy", "value"))
            if (not updates or not integer(index, max(1, saved_rounds), min(rounds, saved_rounds + 1))
                    or not integer(step, 1, MAX_TRAINING_BATCHES)
                    or not all(real(n, 0, 1e9) for n in (policy, value))):
                return None
            batch = {"round": index, "batch": step, "policy": policy, "value": value}
            for key in ("gradNorm", "maxGradNorm", "policyEntropy"):
                if real(latest.get(key), 0, 1e9):
                    batch[key] = latest[key]
            for key in ("epoch", "epochs"):
                if integer(latest.get(key), 1, MAX_TRAINING_EPOCHS):
                    batch[key] = latest[key]
        cleaned = {"architecture": {"width": width, "blocks": blocks}, "device": device, "learningRate": lr,
                **({"valueWeight": data["valueWeight"]} if real(data.get("valueWeight"), 0, 1) else {}),
                **({"learningRateSchedule": "exponential"}
                   if data.get("learningRateSchedule") == "exponential" else {}),
                **({"learningRateFloor": data["learningRateFloor"]}
                   if real(data.get("learningRateFloor"), 0, 1) else {}),
                "checkpointRound": checkpoint_round, "updates": updates, "generatedPositions": generated,
                "selfPlaySeconds": seconds, "positionsPerSecond": rate, "latestBatch": batch}
        if integer(data.get("searchActors"), 0, 64):
            cleaned["searchActors"] = data["searchActors"]
        if data.get("inferenceBackend") in (
                "cpu-fp32", "cpu-fp32-fused", "cuda-autocast", "cuda-fp16-fused",
                "cuda-fp16-compile", "cuda-triton-graph",
                "cuda-triton-bias-graph", "mps-fp32"):
            cleaned["inferenceBackend"] = data["inferenceBackend"]
        return cleaned
    except (KeyError, TypeError):
        return None


def _valid_sizes(value):
    return (isinstance(value, (list, tuple)) and 1 <= len(value) <= len(TRAINING_SIZES)
            and all(type(size) is int and size in TRAINING_SIZES for size in value)
            and len(set(value)) == len(value))


def _valid_game_id(value):
    return ((type(value) is int and 0 <= value <= 1_000_000)
            or (isinstance(value, str) and 1 <= len(value) <= 24
                and re.fullmatch(r"[A-Za-z0-9-]+", value) is not None))


def _clean_games_by_size(value, sizes, limit):
    if not isinstance(value, dict) or len(value) > len(sizes):
        raise ValueError()
    cleaned = {}
    for key, count in value.items():
        if type(key) not in (int, str):
            raise ValueError()
        try:
            size = int(key)
        except (TypeError, ValueError):
            raise ValueError() from None
        if (str(size) != str(key) or size not in sizes or size in cleaned
                or type(count) is not int or not 0 <= count <= limit):
            raise ValueError()
        cleaned[size] = count
    if sum(cleaned.values()) > limit:
        raise ValueError()
    return cleaned


def complete_training_snapshot(state, *, training_sizes=None):
    """Fill mixed-training fields for snapshots written before the profile existed."""
    data = dict(state)
    fallback = normalize_training_sizes(training_sizes) if training_sizes is not None else None
    size = data.get("boardSize")
    sizes = data.get("trainingSizes")
    if not _valid_sizes(sizes):
        sizes = fallback or ((size,) if size in TRAINING_SIZES else ())
    data["trainingSizes"] = sorted(sizes)
    profile = data.get("profileId")
    if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", profile):
        profile = None
    data["profileId"] = profile
    playable = data.get("playableSizes")
    data["playableSizes"] = (sorted(playable) if _valid_sizes(playable) and set(playable) == set(PLAYABLE_SIZES)
                             else list(PLAYABLE_SIZES))
    round_index = data.get("round")
    if type(round_index) is not int or round_index < 0:
        metrics = data.get("metrics")
        saved = [row.get("round") for row in metrics if isinstance(row, dict)] if isinstance(metrics, list) else []
        round_index = max((value for value in saved if type(value) is int), default=0)
    data["round"] = round_index
    completed = data.get("completedInRound")
    data["completedInRound"] = completed if type(completed) is int and completed >= 0 else 0
    if not _valid_game_id(data.get("gameId")):
        data["gameId"] = None
    ply = data.get("ply")
    if type(ply) is not int or ply < 0:
        board = data.get("board")
        ply = sum(1 for point in board if point) if isinstance(board, list) else 0
    data["ply"] = ply
    games = data.get("gamesBySize")
    normalized = {}
    if isinstance(games, dict):
        for key, count in games.items():
            try:
                size_key = int(key)
            except (TypeError, ValueError):
                normalized = None
                break
            if (str(size_key) != str(key) or size_key not in TRAINING_SIZES
                    or type(count) is not int or count < 0 or size_key in normalized):
                normalized = None
                break
            normalized[size_key] = count
    data["gamesBySize"] = normalized or {}
    return data


def _copy_continuous_metric(raw, row):
    round_index = row["round"]
    champion = raw.get("champion")
    if type(champion) is not int or not 0 <= champion <= round_index:
        raise ValueError()
    row["champion"] = champion
    if raw.get("device") in ("cpu", "cuda"):
        row["device"] = raw["device"]
    for key in ("seconds", "lr", "train", "validation", "reviewed", "selected", "epochCount",
                "validationLoss", "gateLow", "gateHigh", "baselineLow", "baselineHigh"):
        value = raw.get(key)
        if (type(value) in (int, float) and math.isfinite(value)
                and 0 <= value <= 1e9):
            row[key] = value
    if raw.get("rollback") is True:
        row["rollback"] = True
    for key, lengths in (("gateWdl", (100, 200)), ("baselineWdl", (200,)), ("blindWdl", (500,))):
        if key not in raw:
            continue
        value = raw.get(key)
        if (not isinstance(value, str) or len(value) not in lengths
                or any(char not in "WDL" for char in value)):
            raise ValueError()
        row[key] = value


def clean_training_snapshot(raw, rounds, board_size=None, training_sizes=None):
    """Validate worker output before publishing onto the local UI bridge."""
    from training import BOARD_SIZES, DEFAULT_BOARD_SIZE

    def integer(value, limit):
        return type(value) is int and 0 <= value <= limit

    if not raw or len(raw) > MAX_SNAPSHOT:
        raise ValueError("远程训练进度数据大小无效")
    try:
        state = json.loads(raw)
        if not isinstance(state, dict):
            raise ValueError()
        allowed = normalize_training_sizes(training_sizes) if training_sizes is not None else BOARD_SIZES
        profile = state.get("profileId")
        if profile is not None and (not isinstance(profile, str)
                                    or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", profile)):
            raise ValueError()
        frame_sizes = state.get("trainingSizes")
        if frame_sizes is not None:
            frame_sizes = normalize_training_sizes(frame_sizes)
            if training_sizes is not None and set(frame_sizes) != set(allowed):
                raise ValueError()
            allowed = frame_sizes
        legacy = training_sizes is None and frame_sizes is None and profile is None
        size = state.get("boardSize", DEFAULT_BOARD_SIZE)
        if type(size) is not int or size not in allowed:
            raise ValueError()
        if legacy and board_size is not None and size != board_size:
            raise ValueError()
        task_sizes = (size,) if legacy else allowed
        cells = size * size
        capacity = cells if legacy else max(allowed) ** 2
        phase, board, last, metrics = (state[k] for k in ("phase", "board", "last", "metrics"))
        games, samples, elapsed = (state[k] for k in ("games", "samples", "elapsed"))
        checkpoint = state.get("checkpoint", "")
        if (phase not in ("running", "stopping", "finished", "cancelled", "failed")
                or not integer(state["rounds"], MAX_TRAINING_ROUNDS) or state["rounds"] != rounds
                or not integer(games, rounds * MAX_TRAINING_GAMES)
                or not integer(samples, rounds * MAX_TRAINING_GAMES * capacity)
                or not integer(elapsed, 7 * 86400)
                or not isinstance(board, list) or len(board) != cells
                or any(type(point) is not int or point not in (-1, 0, 1) for point in board)
                or (last is not None and not integer(last, cells - 1))
                or not isinstance(metrics, list) or len(metrics) > rounds
                or not isinstance(checkpoint, str)):
            raise ValueError()
        playable = state.get("playableSizes")
        if playable is not None and (not _valid_sizes(playable) or set(playable) != set(PLAYABLE_SIZES)):
            raise ValueError()
        current_round = state.get("round", 0)
        if not integer(current_round, rounds):
            raise ValueError()
        completed = state.get("completedInRound", 0)
        if not integer(completed, MAX_TRAINING_GAMES):
            raise ValueError()
        game_id = state.get("gameId")
        if game_id is not None and not _valid_game_id(game_id):
            raise ValueError()
        ply = state.get("ply")
        if ply is not None and not integer(ply, cells):
            raise ValueError()
        games_by_size = state.get("gamesBySize")
        if games_by_size is not None:
            games_by_size = _clean_games_by_size(games_by_size, allowed, rounds * MAX_TRAINING_GAMES)
        cleaned = []
        for i, metric in enumerate(metrics, 1):
            if not isinstance(metric, dict) or type(metric.get("round")) is not int or metric["round"] != i:
                raise ValueError()
            policy, value = metric["policy"], metric["value"]
            if not all(type(x) in (int, float) and 0 <= x <= 1e9 and math.isfinite(x) for x in (policy, value)):
                raise ValueError()
            cleaned.append(metric)
        from training import rated_metrics
        rated = rated_metrics(cleaned)
        if profile == "gomoku-continuous-v1":
            for source, row in zip(cleaned, rated, strict=True):
                _copy_continuous_metric(source, row)
        cleaned = rated
        name = checkpoint.rsplit("/", 1)[-1]
        if name and not CHECKPOINT.fullmatch(name):
            raise ValueError()
        snapshot = {"phase": phase, "rounds": rounds, "boardSize": size,
                    "games": games, "samples": samples, "elapsed": elapsed,
                    "board": board, "last": last, "metrics": cleaned,
                    "learning": _clean_learning(state.get("learning"), rounds, board, last, size),
                    "learner": _clean_learner(state.get("learner"), rounds, cleaned, samples, size,
                                              capacity), "checkpoint":
                    ("远程：app/runs/local-training/" + name) if name else "",
                    "profileId": profile, "trainingSizes": list(task_sizes),
                    "playableSizes": sorted(playable) if playable is not None else list(PLAYABLE_SIZES),
                    "round": current_round, "completedInRound": completed,
                    "gameId": game_id, "ply": ply, "gamesBySize": games_by_size}
        return complete_training_snapshot(snapshot)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise ValueError("远程训练返回了无效的进度数据") from None


class RemoteGomoku:
    """Keep one encrypted session per model; search remotely in one round trip."""
    def __init__(self, remote, digest, filename):
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or not safe_model_filename(filename, (".pt",)):
            raise ValueError("远程五子棋权重标识无效")
        self.remote, self.digest, self.filename = remote, digest, filename
        self.process = None
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.ready = False

    def is_ready(self):
        return (self.ready and not self.stopping.is_set() and self.process is not None
                and self.process.poll() is None)

    def stop(self):
        # Do not acquire self.lock: a search may be blocked in a pipe read.
        self.stopping.set()
        process = self.process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def close(self):
        self.stop()
        with self.lock:
            self._close()

    def _close(self):
        process, self.process = self.process, None
        if process is not None:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()

    def _request(self, payload):
        with self.lock:
            try:
                if self.stopping.is_set():
                    raise RuntimeError("远程五子棋引擎已关闭")
                if self.process is None or self.process.poll() is not None:
                    self._close()
                    self.process = self.remote._job("gomoku", {"sha256": self.digest, "file": self.filename})
                if self.stopping.is_set():
                    raise RuntimeError("远程五子棋引擎已关闭")
                _send(self.process, payload)
                line = self.process.stdout.readline(MAX_FRAME + 1)
                if not line or len(line) > MAX_FRAME:
                    raise RuntimeError("远程五子棋引擎没有返回结果；请检查连接、运行环境和模型")
                result = json.loads(line)
                if result.get("error"):
                    raise RuntimeError("远程五子棋引擎拒绝了请求；请核对权重哈希与运行环境")
                return result
            except (OSError, ValueError, RuntimeError, AttributeError, RecursionError):
                self._close()
                raise

    def remote_search(self, positions, visits, *, max_time=0, exploration=1.5, cancelled=None):
        from az import Node
        from rules import normalize_forbidden

        if len(positions) > 64 or not 1 <= visits <= 100000:
            raise ValueError("远程五子棋搜索超出批量或访问数上限")
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        def decode(row, cells, depth=0):
            count, prior, value, children = row
            if (depth > 6 or type(count) is not int or not 0 <= count <= visits + 1
                    or not isinstance(children, dict) or len(children) > cells
                    or not math.isfinite(prior) or not 0 <= prior <= 1
                    or not math.isfinite(value) or not -1 <= value <= 1):
                raise ValueError("远程搜索返回无效节点")
            node = Node(prior=prior, count=count, total=value * count)
            for key, child in children.items():
                move = int(key)
                if not 0 <= move < cells:
                    raise ValueError("远程搜索返回无效坐标")
                node.children[move] = decode(child, cells, depth + 1)
            return node

        modes = [normalize_forbidden(getattr(p, "forbidden", False)) for p in positions]
        payload = {"type": "search", "positions": [[list(p.board), p.turn] for p in positions],
                   "visits": visits, "maxTime": max_time, "exploration": exploration,
                   "protocol": 2}
        if any(mode != "off" for mode in modes):
            # 旧的远端 worker 会忽略该字段；用回包确认对方已按禁手规则搜索。
            payload["forbidden"] = modes
        response = self._request(payload)
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        if "forbidden" in payload and not response.get("forbidden"):
            raise RuntimeError("远程程序不支持禁手规则，请更新远端棋习代码")
        if response.get("protocol") != 2 and (max_time or exploration != 1.5 or visits > 10000):
            raise RuntimeError("远程程序不支持当前搜索设置，请更新远程棋习代码")
        result = response.get("roots")
        if not isinstance(result, list) or len(result) != len(positions):
            raise ValueError("远程搜索返回无效结果")
        roots = [decode(row, len(position.board)) for row, position in zip(result, positions)]
        for root, position in zip(roots, positions):
            if position.size == 15 and set(root.children) != set(position.legal_moves):
                raise RuntimeError("远程程序未返回全部合法候选点，请更新远端棋习代码")
        return roots

    def parameters(self):
        # The proxy receives CPU arrays; the worker dispatches them to its actual device.
        import torch
        yield torch.empty(0)

    def __call__(self, planes):
        # Batch review uses direct network evaluation. Pack binary planes to keep the
        # SSH payload small. Keep 15x15 patch assembly unchanged on the local side.
        import numpy as np
        import torch
        if planes.ndim != 4 or tuple(planes.shape[1:]) != (3, 9, 9) or not 1 <= len(planes) <= 2048:
            raise ValueError("远程五子棋推理批量无效")
        packed = np.packbits(planes.cpu().numpy().astype(np.uint8).ravel())
        result = self._request({"type": "predict", "n": len(planes),
                                "bits": base64.b64encode(packed).decode("ascii")})
        logits = torch.as_tensor(result.get("logits"), dtype=torch.float32, device=planes.device)
        values = torch.as_tensor(result.get("values"), dtype=torch.float32, device=planes.device)
        if (tuple(logits.shape) != (len(planes), 81) or tuple(values.shape) != (len(planes),)
                or not torch.isfinite(logits).all() or not torch.isfinite(values).all()):
            raise ValueError("远程五子棋推理结果无效")
        return logits, values
