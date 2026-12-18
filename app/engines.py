"""本地引擎适配；调用侧在单一后台线程内串行查询。"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from az import cpu_inference_model, load_net
from remote_compute import RemoteGomoku
from rules import GTP_COLUMNS, N, PASS, RESUME, RULES, KOMI, label
from setup_katago import ASSETS, NETWORK, ROOT, VERSION

LEVELS = ("初级", "中级", "高级")
CHECKPOINTS = {
    "初级 · 第20轮": 20,
    "中级 · 第80轮": 80,
    "高级 · 第200轮": 200,
    "自训 · 第3轮": 3,
    "自训 · 第98轮": 98,
    "自训 · 第44轮": 44,
}
DEFAULT_GOMOKU_OPPONENT = "自训 · 第3轮"
LEGACY_OPPONENTS = {
    "初级实验 · 第1轮": "初级 · 第20轮",
    "中级实验 · 第30轮": "中级 · 第80轮",
    "高级实验 · 第100轮": "高级 · 第200轮",
    "初级 · 第50轮": "初级 · 第20轮",
    "中级 · 第125轮": "中级 · 第80轮",
}
GO_CUSTOM_PREFIX = "KataGo · "
GOMOKU_CUSTOM_PREFIX = "自选 · "
_CUSTOM_LABEL_CACHE = {}


class _LocalEngineFailure(RuntimeError):
    pass


def _nvidia_cuda_available():
    """Check the NVIDIA driver and at least one CUDA-capable device."""
    if os.name != "nt":
        return False
    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return False
    try:
        driver = win_dll("nvcuda.dll")
        if driver.cuInit(0) != 0:
            return False
        count = ctypes.c_int()
        if driver.cuDeviceGetCount(ctypes.byref(count)) != 0:
            return False
        return count.value > 0
    except (AttributeError, OSError, TypeError):
        return False


def _custom_training_label(filename):
    match = re.fullmatch(r"([a-f0-9]{12})-(?:latest|r(\d+))-[a-f0-9]{12}\.pt", filename, re.IGNORECASE)
    if not match:
        return None
    run_id, round_text = match.group(1), match.group(2)
    folder = ROOT / "runs" / "local-training"
    try:
        reports = sorted(folder.glob(f"*-{run_id}-result.json"))
        if not reports:
            return None
        path = reports[-1]
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size, round_text)
        if key in _CUSTOM_LABEL_CACHE:
            return _CUSTOM_LABEL_CACHE[key] or None
        if path.is_symlink() or path.stat().st_size > 1024 * 1024:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        requested = int(round_text) if round_text else None
        number = requested or data.get("checkpointRound") or data.get("completedRounds")
        metrics = data.get("metrics") if isinstance(data.get("metrics"), list) else []
        metric = metrics[number - 1] if type(number) is int and 1 <= number <= len(metrics) else {}
        rating = metric.get("rating", metric.get("elo")) if isinstance(metric, dict) else None
        from model_labels import trained_model_name
        label = trained_model_name(data.get("finishedAt"), rating, number)
        if len(_CUSTOM_LABEL_CACHE) >= 64:
            _CUSTOM_LABEL_CACHE.clear()
        _CUSTOM_LABEL_CACHE[key] = label
        return label
    except (OSError, ValueError, KeyError, TypeError):
        return None


def go_point(name, size=19):
    if name.lower() == "pass":
        return PASS
    return (size - int(name[1:])) * size + GTP_COLUMNS.index(name[0])


def warm_gomoku(net):
    """Complete a real inference before the network is considered available."""
    import torch
    device = next(net.parameters()).device
    with torch.inference_mode():
        policy, value = net(torch.zeros((1, 3, N, N), dtype=torch.float32, device=device))
    if tuple(policy.shape) != (1, N * N) or tuple(value.shape) != (1,):
        raise ValueError("五子棋权重的推理输出格式不兼容")


def _analysis_profile(remote):
    profile = getattr(remote, "analysis_profile", None) if remote is not None else None
    if (not isinstance(profile, dict) or not isinstance(profile.get("id"), str)
            or not re.fullmatch(r"[a-f0-9]{24}", profile["id"])
            or not isinstance(profile.get("version"), str)
            or not isinstance(profile.get("modelSha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", profile["modelSha256"])):
        return None
    return profile


class KataGo:
    def __init__(self, remote=None):
        self.remote = remote
        self.process = None
        self.serial = 0
        # 引擎输出是否已经是黑方视角；本机配置为 BLACK，预装远程镜像按行棋方报告。
        self.winrates_black = True
        self.log = None
        self.start_lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._active_query = None
        self.stopping = False
        self.model_key = None
        self.ready_model_key = None
        self.engine_path = None
        self.engine_backend = None
        self.force_cpu = False

    def start(self, model_path=None, *, cancelled=None):
        with self.start_lock:
            if self.stopping:
                raise RuntimeError("围棋引擎已关闭")
            if cancelled and cancelled():
                raise RuntimeError("模型任务已停止")
            self._start(model_path)
            if cancelled and cancelled():
                if self.process and self.process.poll() is None:
                    self.process.terminate()
                raise RuntimeError("模型任务已停止")

    def _start(self, model_path=None, *, allow_cuda=True):
        net = Path(model_path or ASSETS / NETWORK).resolve()
        # 预装镜像的 default_gtp.cfg 未指定胜率视角，KataGo 默认按行棋方报告。
        self.winrates_black = not (self.remote is not None and _analysis_profile(self.remote) is not None)
        if self.remote is not None:
            model_key = self._model_key(model_path)
            if self.process is not None and self.process.poll() is None and self.model_key == model_key:
                return
            self._close_process()
            ASSETS.mkdir(parents=True, exist_ok=True)
            if self.log:
                self.log.close()
            self.log = (ASSETS / "remote-engine.log").open("a", encoding="utf-8")
            if net == (ASSETS / NETWORK).resolve():
                self.process = self.remote.popen("analysis", stderr=self.log, text=True)
            else:
                with net.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                self.process = self.remote.custom_analysis(net.name, digest, stderr=self.log)
            self.engine_backend = "remote"
            self.model_key = model_key
            return
        if not net.is_file():
            raise FileNotFoundError(
                "缺少 KataGo 引擎或围棋模型，请运行 tools/check_env.py 查看安装入口，"
                "或执行 app/setup_katago.py 下载。"
            )
        if (self.process is not None and self.process.poll() is None
                and self.engine_path is not None and self.model_key == self._model_key(model_path)):
            return
        self._close_process()
        if self.log:
            self.log.close()
        self.log = (ASSETS / "engine.log").open("a", encoding="utf-8")
        candidates = self._local_engine_candidates(allow_cuda=allow_cuda)
        errors = []
        for backend, exe in candidates:
            if not exe.is_file():
                continue
            try:
                process = subprocess.Popen(
                    [str(exe), "analysis", "-config", str(ROOT / "go_analysis.cfg"),
                     "-model", str(net), "-override-config", "homeDataDir=cache"],
                    cwd=ASSETS, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=self.log, text=True, encoding="utf-8",
                    env=self._engine_environment(backend),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                errors.append(f"{backend}: {exc}")
                print(f"KataGo {backend} 启动失败，尝试回退：{exc}",
                      file=self.log, flush=True)
                continue
            self.process = process
            self.engine_path = exe
            self.engine_backend = backend
            self.model_key = self._model_key(model_path)
            if backend == "cuda":
                print("KataGo 本机使用 CUDA 后端；运行失败时会自动回退 CPU。",
                      file=self.log, flush=True)
            return
        detail = "；".join(errors)
        raise FileNotFoundError(
            "缺少可启动的 KataGo 引擎，请运行 tools/check_env.py 查看安装入口，"
            "或执行 app/setup_katago.py 下载。" + (f"（{detail}）" if detail else "")
        )

    def _local_engine_candidates(self, *, allow_cuda=True):
        cpu = ASSETS / "katago.exe"
        if self.force_cpu or os.environ.get("QIXI_KATAGO_BACKEND", "").strip().lower() == "cpu":
            return [("cpu", cpu)]
        candidates = []
        if allow_cuda and _nvidia_cuda_available():
            cuda = ASSETS / "katago-cuda.exe"
            if cuda.is_file():
                candidates.append(("cuda", cuda))
        candidates.append(("cpu", cpu))
        return candidates

    @staticmethod
    def _engine_environment(backend):
        env = os.environ.copy()
        if backend != "cuda":
            return env
        folders = [str(ASSETS)]
        for entry in sys.path:
            torch_lib = Path(entry) / "torch" / "lib"
            if torch_lib.is_dir():
                folders.append(str(torch_lib))
        existing = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(folders + ([existing] if existing else []))
        return env

    def analyze(self, history, visits, ownership=False, *, size=19, initial_stones=None, initial_player=None,
                max_time=0, policy_temperature=0, model_path=None, cancelled=None, progress=None):
        try:
            return self._analyze(
                history, visits, ownership, size=size, initial_stones=initial_stones,
                initial_player=initial_player, max_time=max_time,
                policy_temperature=policy_temperature, model_path=model_path,
                cancelled=cancelled, progress=progress)
        except (OSError, _LocalEngineFailure) as exc:
            if (self.remote is not None or self.engine_backend != "cuda"
                    or self.process is None or (cancelled and cancelled())):
                if cancelled and cancelled():
                    raise RuntimeError("模型任务已停止") from exc
                if isinstance(exc, _LocalEngineFailure):
                    raise RuntimeError(str(exc)) from exc
                raise
            self.force_cpu = True
            if self.log:
                print(f"KataGo CUDA 运行失败，自动回退 CPU：{exc}", file=self.log, flush=True)
            self._close_process()
            return self._analyze(
                history, visits, ownership, size=size, initial_stones=initial_stones,
                initial_player=initial_player, max_time=max_time,
                policy_temperature=policy_temperature, model_path=model_path,
                cancelled=cancelled, progress=progress)

    def _analyze(self, history, visits, ownership=False, *, size=19, initial_stones=None, initial_player=None,
                 max_time=0, policy_temperature=0, model_path=None, cancelled=None, progress=None):
        if cancelled is not None:
            self.start(model_path, cancelled=cancelled)
        elif model_path is None:
            self.start()
        else:
            self.start(model_path)
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        self.serial += 1
        turns = []
        if initial_player is not None:
            if initial_player in (1, -1):
                p_color = "B" if initial_player == 1 else "W"
            else:
                p_color = str(initial_player).upper()
            start_turn_idx = 0 if p_color == "B" else 1
        else:
            start_turn_idx = 0

        for point in history:
            if point == RESUME:
                # 恢复对弈不会换手；两次停着不改变棋面，送入引擎前去除。
                if len(turns) >= 2 and all(move[1] == "pass" for move in turns[-2:]):
                    del turns[-2:]
                continue
            color = "BW"[(start_turn_idx + len(turns)) % 2]
            turns.append([color, "pass" if point == PASS else label(point, size)])

        query = dict(id=str(self.serial), boardXSize=size, boardYSize=size, rules=RULES["go"],
                     komi=KOMI, moves=turns, maxVisits=visits, includeOwnership=ownership)
        if max_time:
            query["overrideSettings"] = {"maxTime": max_time}
        if progress is not None:
            query["reportDuringSearchEvery"] = 0.1
        if policy_temperature:
            query["rootPolicyTemperature"] = policy_temperature
        if initial_stones is not None:
            query["initialStones"] = [["B" if c == 1 else "W", "pass" if p == PASS else label(p, size)] for c, p in initial_stones]
        if initial_player is not None:
            if initial_player in (1, -1):
                query["initialPlayer"] = "B" if initial_player == 1 else "W"
            else:
                query["initialPlayer"] = str(initial_player).upper()
        process = self.process
        state = {"process": process, "id": query["id"], "terminated": False, "finished": False}
        with self._io_lock:
            self._active_query = state
            process.stdin.write(json.dumps(query) + "\n")
            process.stdin.flush()
        try:
            for raw in process.stdout:
                reply = json.loads(raw)
                if cancelled and cancelled():
                    if reply.get("id") == query["id"] and not reply.get("isDuringSearch"):
                        with self._io_lock:
                            state["finished"] = True
                            if self._active_query is state:
                                self._active_query = None
                        raise RuntimeError("模型任务已停止")
                    with self._io_lock:
                        self._terminate_locked(state)
                    # 等待原搜索的最终响应；后续搜索不会接收到旧局面结果。
                    continue
                if "error" in reply or "warning" in reply:
                    if self.remote is None and self.engine_backend == "cuda":
                        raise _LocalEngineFailure(str(reply))
                    raise RuntimeError(str(reply))
                if reply.get("id") == query["id"] and reply.get("isDuringSearch") and progress is not None:
                    root = reply.get("rootInfo") or {}
                    if reply.get("moveInfos") and root.get("visits", 0) > 0:
                        self.ready_model_key = self.model_key
                    progress(reply)
                if reply.get("id") == query["id"] and not reply.get("isDuringSearch"):
                    root = reply.get("rootInfo") or {}
                    self.ready_model_key = self.model_key if reply.get("moveInfos") and root.get("visits", 0) > 0 else None
                    with self._io_lock:
                        state["finished"] = True
                        if self._active_query is state:
                            self._active_query = None
                    return reply
        finally:
            with self._io_lock:
                if self._active_query is state:
                    self._active_query = None
        if self.remote is not None:
            raise RuntimeError(f"远程 KataGo 无响应，请核对 SSH 和远程引擎，日志位于 {ASSETS / 'remote-engine.log'}")
        if self.engine_backend == "cuda":
            raise _LocalEngineFailure(f"KataGo CUDA 引擎已退出，日志位于 {ASSETS / 'engine.log'}")
        raise RuntimeError(f"KataGo 已退出，日志位于 {ASSETS / 'engine.log'}")

    def cancel_current_search(self):
        """Immediately request termination of the active search without restarting KataGo."""
        with self._io_lock:
            state = self._active_query
            if state is not None:
                self._terminate_locked(state)

    def _terminate_locked(self, state):
        if state.get("terminated") or state.get("finished"):
            return
        process = state.get("process")
        if process is None:
            state["terminated"] = True
            return
        poll = getattr(process, "poll", None)
        if poll is not None and poll() is not None:
            state["terminated"] = True
            return
        try:
            command = {"id": "stop-" + state["id"], "action": "terminate", "terminateId": state["id"]}
            process.stdin.write(json.dumps(command) + "\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass
        state["terminated"] = True

    def _model_key(self, model_path=None):
        path = Path(model_path or ASSETS / NETWORK).resolve()
        profile = _analysis_profile(self.remote)
        remote_key = (("preinstalled", profile["id"], profile["version"], profile["modelSha256"])
                      if profile else ("managed",))
        if self.remote is not None and path == (ASSETS / NETWORK).resolve():
            return ("remote", self.remote.alias, "default", *remote_key)
        stat = path.stat()
        key = (path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if self.remote is not None:
            return ("remote", self.remote.alias, *remote_key, key)
        if self.engine_path is None:
            return key
        engine = self.engine_path
        try:
            engine_stat = engine.stat()
            engine_key = (str(engine), engine_stat.st_size, engine_stat.st_mtime_ns)
        except OSError:
            engine_key = (str(engine), None, None)
        return ("local", self.engine_backend or "cpu", engine_key, key)

    def is_ready(self, model_path=None):
        process, key = self.process, self.model_key
        if process is None or key is None or self.ready_model_key != key or process.poll() is not None:
            return False
        try:
            return key == self._model_key(model_path)
        except OSError:
            return False

    def stop(self):
        with self.start_lock:
            self.stopping = True
            with self._io_lock:
                self._active_query = None
            if self.process and self.process.poll() is None:
                self.process.terminate()

    def interrupt(self):
        """Stop the current search, allowing a later start with the same engine object."""
        with self.start_lock:
            # TerminateProcess may not have signalled exit yet. The next start
            # must reap this process instead of treating it as a reusable model.
            self.model_key = None
            self.ready_model_key = None
            with self._io_lock:
                self._active_query = None
            process = self.process
            if process and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass

    def _close_process(self):
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
            self.process.wait()
            self.process.stdout.close()
            self.process.stdin.close()
            self.process = None
        self.model_key = None
        self.ready_model_key = None
        with self._io_lock:
            self._active_query = None

    def close(self):
        self.stop()
        self._close_process()
        if self.log:
            self.log.close()
            self.log = None


class Engines:
    def __init__(self, folder=None):
        self.go = KataGo()
        self.folder = Path(folder or ROOT / "models" / "gomoku")
        self.checkpoints = ROOT / "models" / "gomoku-checkpoints"
        self.custom_go = ASSETS / "custom"
        self.custom_gomoku = ROOT / "models" / "gomoku-custom"
        self.cache = {}
        self.hash_cache = {}
        self.remote_cache = {}
        self.remote = None
        self.validation_go = None

    def file_hash(self, path):
        stat = path.stat()
        key = (path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if key not in self.hash_cache:
            with path.open("rb") as stream:
                self.hash_cache[key] = hashlib.file_digest(stream, "sha256").hexdigest()
        return self.hash_cache[key]

    def custom_models(self, game):
        if game == "go":
            folder, prefix, endings = self.custom_go, GO_CUSTOM_PREFIX, (".bin.gz", ".bin")
        elif game == "gomoku":
            folder, prefix, endings = self.custom_gomoku, GOMOKU_CUSTOM_PREFIX, (".pt",)
        else:
            raise ValueError("棋种无效")
        if not folder.is_dir():
            return []
        return [prefix + path.name for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold())
                if not path.is_symlink() and path.is_file() and path.name.lower().endswith(endings)]

    def custom_model_path(self, game, opponent):
        if opponent not in self.custom_models(game):
            raise ValueError("所选权重不可用")
        if game == "go":
            return self.custom_go / opponent[len(GO_CUSTOM_PREFIX):]
        return self.custom_gomoku / opponent[len(GOMOKU_CUSTOM_PREFIX):]

    def custom_model_label(self, opponent):
        if not isinstance(opponent, str) or not opponent.startswith(GOMOKU_CUSTOM_PREFIX):
            return opponent
        filename = opponent[len(GOMOKU_CUSTOM_PREFIX):]
        sidecar = self.custom_gomoku / (Path(filename).stem + ".json")
        try:
            if sidecar.is_file() and not sidecar.is_symlink() and sidecar.stat().st_size <= 4096:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                name = data.get("name") if isinstance(data, dict) else None
                if isinstance(name, str) and name.isprintable() and 1 <= len(name) <= 200:
                    return name
        except (OSError, ValueError):
            pass
        resolved = _custom_training_label(filename)
        if resolved:
            return resolved
        from model_labels import imported_model_name
        return imported_model_name(filename, None)

    def save_custom_model_label(self, game, opponent, name):
        if (game != "gomoku" or not isinstance(opponent, str)
                or not opponent.startswith(GOMOKU_CUSTOM_PREFIX)
                or not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 200):
            return
        filename = opponent[len(GOMOKU_CUSTOM_PREFIX):]
        if Path(filename).name != filename or not filename.lower().endswith(".pt"):
            return
        folder = self.custom_gomoku
        if not folder.is_dir() or folder.is_symlink():
            return
        target = folder / (Path(filename).stem + ".json")
        if target.is_symlink():
            return
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="label-",
                                             suffix=".tmp", dir=folder, delete=False) as tmp:
                temporary = Path(tmp.name)
                json.dump({"name": name}, tmp, ensure_ascii=False)
            temporary.replace(target)
        except OSError:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def go_model(self, opponent):
        if opponent == "KataGo":
            path, digest = ASSETS / NETWORK, None
        else:
            path = self.custom_model_path("go", opponent)
            digest = self.file_hash(path)
        profile = _analysis_profile(self.remote)
        if profile:
            model_digest = profile["modelSha256"] if digest is None else digest
            return path, f"KataGo/{profile['version']}/{model_digest[:12]}/preinstalled"
        if opponent == "KataGo":
            return path, f"{VERSION}/{NETWORK}"
        return path, f"{VERSION}/{path.name}/{digest}"

    def import_weight(self, game, source):
        """校验并复制用户选择的权重；已存在的文件不会覆盖。"""
        source = Path(source)
        name = source.name
        if not source.is_file():
            raise ValueError("找不到所选权重文件")
        if game == "go":
            if not name.lower().endswith((".bin.gz", ".bin")):
                raise ValueError("围棋权重须为 .bin.gz 或 .bin 文件")
            # Validate local imports locally, even when play uses a remote host.
            if self.remote is None:
                self.go.analyze([], 1, size=9, model_path=source.resolve())
            else:
                validation = self.validation_go = KataGo()
                try:
                    validation.analyze([], 1, size=9, model_path=source.resolve())
                finally:
                    validation.close()
                    self.validation_go = None
            folder, prefix = self.custom_go, GO_CUSTOM_PREFIX
            extension = ".bin.gz" if name.lower().endswith(".bin.gz") else ".bin"
        elif game == "gomoku":
            if not name.lower().endswith(".pt"):
                raise ValueError("五子棋权重须为棋习训练格式的 .pt 文件")
            net, _ = load_net(source)
            warm_gomoku(net)
            folder, prefix, extension = self.custom_gomoku, GOMOKU_CUSTOM_PREFIX, ".pt"
        else:
            raise ValueError("棋种无效")
        digest = self.file_hash(source)
        folder.mkdir(parents=True, exist_ok=True)
        for opponent in self.custom_models(game):
            path = self.custom_model_path(game, opponent)
            if self.file_hash(path) == digest:
                return opponent
        base = re.sub(r"[^\w.-]", "_", name[:-len(extension)])[:48].strip(". ") or "weight"
        target = folder / f"{base}-{digest[:12]}{extension}"
        if target.exists():
            raise ValueError("同名权重文件已存在，请更换文件名")
        with tempfile.NamedTemporaryFile(prefix="weight-", suffix=".tmp", dir=folder, delete=False) as tmp:
            temporary = Path(tmp.name)
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, tmp)
        if self.file_hash(temporary) != digest:
            raise ValueError("复制时源权重发生变化，请重新导入")
        temporary.rename(target)
        return prefix + target.name

    def set_remote(self, remote):
        if remote == self.remote:
            return
        self.close()
        self.remote = remote
        self.go = KataGo(remote)

    def stop(self):
        self.go.stop()
        validation = self.validation_go
        if validation is not None:
            validation.stop()
        for net in tuple(self.remote_cache.values()):
            net.stop()

    def interrupt_remote_gomoku(self):
        for net in tuple(self.remote_cache.values()):
            net.stop()

    def close(self):
        self.stop()
        self.go.close()
        for net in self.remote_cache.values():
            net.close()
        self.remote_cache.clear()

    def gomoku_metadata(self, level):
        if level.startswith(GOMOKU_CUSTOM_PREFIX):
            path = self.custom_model_path("gomoku", level)
            return path, {"sha256": self.file_hash(path)}
        folder = self.checkpoints if level in CHECKPOINTS else self.folder
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            raise FileNotFoundError("五子棋分档权重未就绪。可进行双人对局，或导入远端 export 生成的目录。")
        package = json.loads(manifest.read_text(encoding="utf-8"))
        if package["rules"] != RULES["gomoku"] or package["visits"] != 64:
            raise ValueError("导出包的棋规或搜索预算不匹配")
        record = package["levels"][level]
        if level in CHECKPOINTS and record["round"] != CHECKPOINTS[level]:
            raise ValueError("实验档位与 checkpoint 轮次不匹配")
        filename = f"round-{int(record['round']):05}.pt"
        if record["file"] != filename:
            raise ValueError("权重文件名与轮次不匹配")
        return folder / filename, record

    def gomoku(self, level):
        path, record = self.gomoku_metadata(level)
        key = (path, record["sha256"])
        if self.remote is not None:
            if key in self.remote_cache and self.remote_cache[key].stopping.is_set():
                self.remote_cache.pop(key).close()
            if key not in self.remote_cache:
                net = RemoteGomoku(self.remote, record["sha256"], path.name)
                self.remote_cache[key] = net
                try:
                    warm_gomoku(net)
                    net.ready = True
                except BaseException:
                    self.remote_cache.pop(key, None)
                    net.close()
                    raise
            return self.remote_cache[key], record
        if key not in self.cache:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != record["sha256"]:
                    raise ValueError("五子棋权重校验失败，请核对导出目录")
            net, _ = load_net(path)
            net = cpu_inference_model(net)
            warm_gomoku(net)
            self.cache[key] = net
        return self.cache[key], record

