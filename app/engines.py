"""本地引擎适配；调用侧在单一后台线程内串行查询。"""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from az import load_net
from rules import GTP_COLUMNS, N, PASS, RESUME, RULES, KOMI, label
from setup_katago import ASSETS, NETWORK, ROOT, VERSION

LEVELS = ("初级", "中级", "高级")
CHECKPOINTS = {
    "初级 · 第50轮": 50,
    "中级 · 第125轮": 125,
    "高级 · 第200轮": 200,
}
LEGACY_OPPONENTS = {
    "初级实验 · 第1轮": "初级 · 第50轮",
    "中级实验 · 第30轮": "中级 · 第125轮",
    "高级实验 · 第100轮": "高级 · 第200轮",
}
GO_CUSTOM_PREFIX = "KataGo · "
GOMOKU_CUSTOM_PREFIX = "自选 · "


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


class KataGo:
    def __init__(self):
        self.process = None
        self.serial = 0
        self.log = None
        self.start_lock = threading.Lock()
        self.stopping = False
        self.model_key = None
        self.ready_model_key = None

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

    def _start(self, model_path=None):
        exe, net = ASSETS / "katago.exe", Path(model_path or ASSETS / NETWORK).resolve()
        if not exe.is_file() or not net.is_file():
            raise FileNotFoundError("请运行 python setup_katago.py 下载围棋引擎和权重")
        stat = net.stat()
        model_key = (net, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if self.process is not None and self.process.poll() is None and self.model_key == model_key:
            return
        self._close_process()
        if self.log:
            self.log.close()
        self.log = (ASSETS / "engine.log").open("a", encoding="utf-8")
        self.process = subprocess.Popen(
            [str(exe), "analysis", "-config", str(ROOT / "go_analysis.cfg"), "-model", str(net),
             "-override-config", "homeDataDir=cache"], cwd=ASSETS, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.log, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.model_key = model_key

    def analyze(self, history, visits, ownership=False, *, size=19, max_time=0, policy_temperature=0,
                model_path=None, cancelled=None):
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
        for point in history:
            if point != RESUME:
                turns.append(["BW"[len(turns) % 2], "pass" if point == PASS else label(point, size)])
        query = dict(id=str(self.serial), boardXSize=size, boardYSize=size, rules=RULES["go"],
                     komi=KOMI, moves=turns, maxVisits=visits, includeOwnership=ownership)
        if max_time:
            query["overrideSettings"] = {"maxTime": max_time}
        if policy_temperature:
            query["rootPolicyTemperature"] = policy_temperature
        process = self.process
        process.stdin.write(json.dumps(query) + "\n")
        process.stdin.flush()
        for raw in process.stdout:
            if cancelled and cancelled():
                raise RuntimeError("模型任务已停止")
            reply = json.loads(raw)
            if "error" in reply or "warning" in reply:
                raise RuntimeError(str(reply))
            if reply["id"] == query["id"] and not reply.get("isDuringSearch"):
                root = reply.get("rootInfo") or {}
                self.ready_model_key = self.model_key if reply.get("moveInfos") and root.get("visits", 0) > 0 else None
                return reply
        raise RuntimeError(f"KataGo 已退出，日志位于 {ASSETS / 'engine.log'}")

    def is_ready(self, model_path=None):
        process, key = self.process, self.model_key
        if process is None or key is None or self.ready_model_key != key or process.poll() is not None:
            return False
        try:
            path = Path(model_path or ASSETS / NETWORK).resolve()
            stat = path.stat()
            return key == (path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            return False

    def stop(self):
        with self.start_lock:
            self.stopping = True
            if self.process and self.process.poll() is None:
                self.process.terminate()

    def interrupt(self):
        """Stop the current search, allowing a later start with the same engine object."""
        with self.start_lock:
            # TerminateProcess may not have signalled exit yet. The next start
            # must reap this process instead of treating it as a reusable model.
            self.model_key = None
            self.ready_model_key = None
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

    def go_model(self, opponent):
        if opponent == "KataGo":
            return ASSETS / NETWORK, f"{VERSION}/{NETWORK}"
        path = self.custom_model_path("go", opponent)
        return path, f"{VERSION}/{path.name}/{self.file_hash(path)}"

    def import_weight(self, game, source):
        """校验并复制用户选择的权重；已存在的文件不会覆盖。"""
        source = Path(source)
        name = source.name
        if not source.is_file():
            raise ValueError("找不到所选权重文件")
        if game == "go":
            if not name.lower().endswith((".bin.gz", ".bin")):
                raise ValueError("围棋权重须为 .bin.gz 或 .bin 文件")
            # Reuse the worker's engine so application shutdown can interrupt validation.
            self.go.analyze([], 1, size=9, model_path=source.resolve())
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
        if key not in self.cache:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != record["sha256"]:
                    raise ValueError("五子棋权重校验失败，请核对导出目录")
            net, _ = load_net(path)
            warm_gomoku(net)
            self.cache[key] = net
        return self.cache[key], record

