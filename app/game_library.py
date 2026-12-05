"""安全读取、摘要和缓存本地棋谱。"""
import json
import re
import stat
from pathlib import Path

from rules import RESUME, replay, rules_for

_ID_PATTERN = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}\Z")
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def is_record_id(value):
    return isinstance(value, str) and _ID_PATTERN.fullmatch(value) is not None


def _integer(value):
    return type(value) is int


def read_record(path: Path) -> dict:
    """读取并验证棋谱结构及所有线路，不触碰任何 AI 权重。"""
    return _read_record(path)[0]


def _read_record(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except RecursionError as exc:
        raise ValueError("棋谱内容层级过深") from exc
    if not isinstance(data, dict):
        raise ValueError("棋谱内容必须为对象")
    required = ("id", "game", "rules", "moves", "branches", "dead", "player", "opponent")
    if any(key not in data for key in required):
        raise ValueError("棋谱缺少必要字段")
    if not is_record_id(data["id"]):
        raise ValueError("无法识别棋谱编号")
    if data["game"] not in ("go", "gomoku"):
        raise ValueError("未知棋种")
    size = data.setdefault("size", 9)  # 早期棋谱两种棋均为 9 路。
    if not _integer(size) or data["rules"] != rules_for(data["game"], size):
        raise ValueError("棋谱规则不匹配")
    moves = data["moves"]
    if not isinstance(moves, list):
        raise ValueError("棋谱着手列表无效")
    position = replay(data["game"], moves, size)[-1]
    branches = data["branches"]
    if not isinstance(branches, list):
        raise ValueError("重下分支列表无效")
    for branch in branches:
        if not isinstance(branch, dict) or not _integer(branch.get("ply")) or not isinstance(branch.get("moves"), list):
            raise ValueError("重下分支格式无效")
        if not 0 <= branch["ply"] <= len(moves):
            raise ValueError("重下分支的起点无效")
        replay(data["game"], moves[:branch["ply"]] + branch["moves"], size)
    dead = data["dead"]
    if not isinstance(dead, list) or any(not _integer(p) or not 0 <= p < size * size for p in dead):
        raise ValueError("死子坐标无效")
    if type(data.setdefault("scored", False)) is not bool:
        raise ValueError("计分状态无效")
    if not _integer(data["player"]) or data["player"] not in (-1, 1):
        raise ValueError("执子字段无效")
    if not isinstance(data["opponent"], str) or not data["opponent"].strip():
        raise ValueError("陪练对手字段无效")
    if (model := data.setdefault("model", None)) is not None and not isinstance(model, str):
        raise ValueError("陪练权重字段无效")
    return data, position


def summarize_record(record: dict, position=None) -> dict:
    game, size, moves = record["game"], record.get("size", 9), record["moves"]
    state = position if position is not None else replay(game, moves, size)[-1]
    if game == "go":
        status = "finished" if state.passes == 2 and record.get("scored", False) else (
            "scoring" if state.passes == 2 else "playing")
    else:
        status = "finished" if state.result is not None else "playing"
    return {"id": record["id"], "game": game, "size": size,
            "moves": sum(point != RESUME for point in moves), "status": status,
            "opponent": record.get("opponent"), "model": record.get("model")}


class RecordLibrary:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._cache = {}

    @staticmethod
    def _path_info(path, kind):
        info = path.lstat()
        if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
            raise ValueError("棋谱路径类型无效")
        return info

    @staticmethod
    def _read_entry(path):
        record, position = _read_record(path)
        if record["id"] != path.stem:
            raise ValueError("文件名与棋谱编号不一致")
        return record, position

    def refresh(self) -> tuple[list[dict], int]:
        try:
            self._path_info(self.directory, stat.S_ISDIR)
            entries = list(self.directory.iterdir())
        except FileNotFoundError:
            self._cache.clear()
            return [], 0
        except (OSError, ValueError):
            self._cache.clear()
            return [], 1
        found, failures, cache = [], 0, {}
        for path in entries:
            if path.suffix != ".json" or not is_record_id(path.stem):
                continue
            try:
                info = self._path_info(path, stat.S_ISREG)
                signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                cached = self._cache.get(path.stem)
                if cached is None or cached[0] != signature:
                    record, position = self._read_entry(path)
                    cached = (signature, summarize_record(record, position))
            except (OSError, ValueError):
                failures += 1
                continue
            cache[path.stem] = cached
            found.append((info.st_mtime_ns, path.stem, cached[1]))
        self._cache = cache
        found.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [summary for _, _, summary in found], failures

    def read_saved(self, record_id: str) -> dict:
        if not is_record_id(record_id):
            raise ValueError("棋谱编号无效")
        self._path_info(self.directory, stat.S_ISDIR)
        path = self.directory / f"{record_id}.json"
        self._path_info(path, stat.S_ISREG)
        return self._read_entry(path)[0]
