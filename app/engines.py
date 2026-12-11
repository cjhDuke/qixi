"""本地引擎适配；调用侧在单一后台线程内串行查询。"""
import json
import subprocess
import threading
from pathlib import Path

from az import load_net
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
    def __init__(self):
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

    def analyze(self, history, visits, ownership=False, *, size=19, initial_stones=None, initial_player=None):
        self.start()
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

        for idx, point in enumerate(history):
            if point != RESUME:
                color = "BW"[(start_turn_idx + idx) % 2]
                turns.append([color, "pass" if point == PASS else label(point, size)])

        query = dict(id=str(self.serial), boardXSize=size, boardYSize=size, rules=RULES["go"],
                     komi=KOMI, moves=turns, maxVisits=visits, includeOwnership=ownership)
        if initial_stones is not None:
            query["initialStones"] = [["B" if c == 1 else "W", "pass" if p == PASS else label(p, size)] for c, p in initial_stones]
        if initial_player is not None:
            if initial_player in (1, -1):
                query["initialPlayer"] = "B" if initial_player == 1 else "W"
            else:
                query["initialPlayer"] = str(initial_player).upper()

        process = self.process
        process.stdin.write(json.dumps(query) + "\n")
        process.stdin.flush()
        for raw in process.stdout:
            reply = json.loads(raw)
            if "error" in reply or "warning" in reply:
                raise RuntimeError(str(reply))
            if reply["id"] == query["id"] and not reply.get("isDuringSearch"):
                return reply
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
        if key not in self.cache:
            import hashlib
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != record["sha256"]:
                    raise ValueError("五子棋权重校验失败，请核对导出目录")
            self.cache[key] = load_net(path)[0]
        return self.cache[key], record

