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


def _read_record(path, *, ignore_unrelated=False):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except RecursionError as exc:
        raise ValueError("棋谱内容层级过深") from exc
    if ignore_unrelated and (not isinstance(data, dict) or not {"moves", "game", "rules"}.intersection(data)):
        return None, None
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
        self.directory = Path(directory).absolute()
        self._cache = {}
        self._published = {}
        self.duplicate_count = 0

    @staticmethod
    def _path_info(path, kind):
        info = path.lstat()
        if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
            raise ValueError("棋谱路径类型无效")
        return info

    @staticmethod
    def _signature(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def read_local(self, path) -> dict:
        """读取由本目录直接管理的安全普通 JSON 文件，并校验棋谱内容。"""
        path = Path(path).absolute()
        if path.parent != self.directory or path.suffix.lower() != ".json":
            raise ValueError("棋谱路径无效")
        self._path_info(self.directory, stat.S_ISDIR)
        self._path_info(path, stat.S_ISREG)
        return read_record(path)

    def refresh(self) -> tuple[list[dict], int]:
        try:
            self._path_info(self.directory, stat.S_ISDIR)
            entries = list(self.directory.iterdir())
        except FileNotFoundError:
            self._cache.clear()
            self._published.clear()
            self.duplicate_count = 0
            return [], 0
        except (OSError, ValueError):
            self._cache.clear()
            self._published.clear()
            self.duplicate_count = 0
            return [], 1
        chosen, failures, duplicates, cache = {}, 0, 0, {}
        for path in entries:
            if path.suffix.lower() != ".json":
                continue
            try:
                info = self._path_info(path, stat.S_ISREG)
                signature = self._signature(info)
                cached = self._cache.get(path.name)
                if cached is None or cached[0] != signature:
                    record, position = _read_record(path, ignore_unrelated=not is_record_id(path.stem))
                    summary = summarize_record(record, position) if record else None
                    cached = (signature, summary)
            except (OSError, ValueError):
                failures += 1
                continue
            cache[path.name] = cached
            summary = cached[1]
            if summary is None:
                continue
            record_id = summary["id"]
            priority = (path.name.lower() == f"{record_id}.json", info.st_mtime_ns, path.name)
            if record_id in chosen:
                duplicates += 1
                if priority <= chosen[record_id][0]:
                    continue
            chosen[record_id] = (priority, signature, summary)
        self._cache = cache
        self.duplicate_count = duplicates
        found = sorted(chosen.values(), key=lambda item: item[0][1:], reverse=True)
        self._published = {summary["id"]: (name, signature) for (_, _, name), signature, summary in found}
        return [dict(summary, savedAt=mtime // 1_000_000) for (_, mtime, _), _, summary in found], failures

    def read_saved_entry(self, record_id: str) -> tuple[dict, Path]:
        if not is_record_id(record_id):
            raise ValueError("棋谱编号无效")
        name, signature = self._published.get(record_id, (f"{record_id}.json", None))
        path = self.directory / name
        info = self._path_info(path, stat.S_ISREG)
        if signature is not None and self._signature(info) != signature:
            raise ValueError("已索引棋谱已更改")
        record = read_record(path)
        if record["id"] != record_id:
            raise ValueError("棋谱编号不匹配")
        return record, path

    def read_saved(self, record_id: str) -> dict:
        return self.read_saved_entry(record_id)[0]
