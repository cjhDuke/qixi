"""本地引擎适配；调用侧在单一后台线程内串行查询。"""
import json
import subprocess
import threading
from pathlib import Path

from az import load_net
from remote_compute import RemoteGomoku
from rules import GTP_COLUMNS, PASS, RESUME, RULES, KOMI, label
from setup_katago import ASSETS, NETWORK, ROOT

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


def go_point(name, size=19):
    if name.lower() == "pass":
        return PASS
    return (size - int(name[1:])) * size + GTP_COLUMNS.index(name[0])


class KataGo:
    def __init__(self, remote=None):
        self.remote = remote
        self.process = None
        self.serial = 0
        self.log = None
        self.start_lock = threading.Lock()
        self.stopping = False

    def start(self):
        with self.start_lock:
            if self.stopping:
                raise RuntimeError("围棋引擎已关闭")
            self._start()

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        if self.remote is not None:
            ASSETS.mkdir(parents=True, exist_ok=True)
            if self.log:
                self.log.close()
            self.log = (ASSETS / "remote-engine.log").open("a", encoding="utf-8")
            self.process = self.remote.popen("analysis", stderr=self.log, text=True)
            return
        exe, net = ASSETS / "katago.exe", ASSETS / NETWORK
        if not exe.is_file() or not net.is_file():
            raise FileNotFoundError("请运行 python setup_katago.py 下载围棋引擎和权重")
        if self.log:
            self.log.close()
        self.log = (ASSETS / "engine.log").open("a", encoding="utf-8")
        self.process = subprocess.Popen(
            [str(exe), "analysis", "-config", str(ROOT / "go_analysis.cfg"), "-model", str(net),
             "-override-config", "homeDataDir=cache"], cwd=ASSETS, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.log, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def analyze(self, history, visits, ownership=False, *, size=19):
        self.start()
        self.serial += 1
        turns = []
        for point in history:
            if point != RESUME:
                turns.append(["BW"[len(turns) % 2], "pass" if point == PASS else label(point, size)])
        query = dict(id=str(self.serial), boardXSize=size, boardYSize=size, rules=RULES["go"],
                     komi=KOMI, moves=turns, maxVisits=visits, includeOwnership=ownership)
        process = self.process
        process.stdin.write(json.dumps(query) + "\n")
        process.stdin.flush()
        for raw in process.stdout:
            reply = json.loads(raw)
            if "error" in reply or "warning" in reply:
                raise RuntimeError(str(reply))
            if reply["id"] == query["id"] and not reply.get("isDuringSearch"):
                return reply
        if self.remote is not None:
            raise RuntimeError(f"远程 KataGo 无响应，请核对 SSH 和远程引擎，日志位于 {ASSETS / 'remote-engine.log'}")
        raise RuntimeError(f"KataGo 已退出，日志位于 {ASSETS / 'engine.log'}")

    def stop(self):
        with self.start_lock:
            self.stopping = True
            if self.process and self.process.poll() is None:
                self.process.terminate()

    def close(self):
        self.stop()
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
            self.process.wait()
            self.process.stdout.close()
            self.process.stdin.close()
            self.process = None
        if self.log:
            self.log.close()
            self.log = None


class Engines:
    def __init__(self, folder=None):
        self.go = KataGo()
        self.folder = Path(folder or ROOT / "models" / "gomoku")
        self.checkpoints = ROOT / "models" / "gomoku-checkpoints"
        self.cache = {}
        self.remote_cache = {}
        self.remote = None

    def set_remote(self, remote):
        if remote == self.remote:
            return
        self.close()
        self.remote = remote
        self.go = KataGo(remote)

    def stop(self):
        self.go.stop()
        for net in tuple(self.remote_cache.values()):
            net.stop()

    def close(self):
        self.stop()
        self.go.close()
        for net in self.remote_cache.values():
            net.close()
        self.remote_cache.clear()

    def gomoku_metadata(self, level):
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
            if key not in self.remote_cache:
                self.remote_cache[key] = RemoteGomoku(self.remote, record["sha256"], path.name)
            return self.remote_cache[key], record
        if key not in self.cache:
            import hashlib
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != record["sha256"]:
                    raise ValueError("五子棋权重校验失败，请核对导出目录")
            self.cache[key] = load_net(path)[0]
        return self.cache[key], record

