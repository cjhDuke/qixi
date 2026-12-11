"""安全读取、摘要和缓存本地棋谱。"""
import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
from pathlib import Path

from rules import RESUME, forbidden_mode, replay, rules_for

_ID_PATTERN = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}\Z")
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_REVISION_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def normalize_record_title(value) -> str:
    if not isinstance(value, str):
        raise ValueError("棋谱标题必须为字符串")
    if any(unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in value):
        raise ValueError("棋谱标题无效")
    value = value.strip()
    if len(value) > 80:
        raise ValueError("棋谱标题无效")
    return value


def is_record_revision(value):
    return isinstance(value, str) and _REVISION_PATTERN.fullmatch(value) is not None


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
    if "title" in data:
        try:
            data["title"] = normalize_record_title(data["title"])
        except ValueError:
            data.pop("title", None)
    required = ("id", "game", "rules", "moves", "branches", "dead", "player", "opponent")
    if any(key not in data for key in required):
        raise ValueError("棋谱缺少必要字段")
    if not is_record_id(data["id"]):
        raise ValueError("无法识别棋谱编号")
    if data["game"] not in ("go", "gomoku"):
        raise ValueError("未知棋种")
    size = data.setdefault("size", 9)  # 早期棋谱两种棋均为 9 路。
    forbidden = forbidden_mode(data["rules"])
    if not _integer(size) or data["rules"] != rules_for(data["game"], size, forbidden):
        raise ValueError("棋谱规则不匹配")
    moves = data["moves"]
    if not isinstance(moves, list):
        raise ValueError("棋谱着手列表无效")
    position = replay(data["game"], moves, size, forbidden=forbidden)[-1]
    branches = data["branches"]
    if not isinstance(branches, list):
        raise ValueError("重下分支列表无效")
    for branch in branches:
        if not isinstance(branch, dict) or not _integer(branch.get("ply")) or not isinstance(branch.get("moves"), list):
            raise ValueError("重下分支格式无效")
        if not 0 <= branch["ply"] <= len(moves):
            raise ValueError("重下分支的起点无效")
        replay(data["game"], moves[:branch["ply"]] + branch["moves"], size, forbidden=forbidden)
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
    if (komi := data.get("komi")) is not None:
        if type(komi) not in (int, float) or not 0 <= komi <= 100:
            raise ValueError("贴点字段无效")
    if (sgf_meta := data.get("sgf")) is not None:
        if not isinstance(sgf_meta, dict):
            raise ValueError("SGF 元数据字段无效")
        if any(not isinstance(value, str) for value in sgf_meta.values()):
            raise ValueError("SGF 元数据字段无效")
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
            "opponent": record.get("opponent"), "model": record.get("model"),
            "title": record.get("title", "")}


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

    def write_local(self, path, record, *, previous=None) -> None:
        path = Path(path).absolute()
        if path.parent != self.directory or path.suffix.lower() != ".json":
            raise ValueError("棋谱路径无效")
        if previous is None:
            self.directory.mkdir(exist_ok=True)
        self._path_info(self.directory, stat.S_ISDIR)
        try:
            self._path_info(path, stat.S_ISREG)
        except FileNotFoundError:
            pass
        else:
            if previous is None:
                raise FileExistsError(path)
            if self.read_local(path) != previous:
                raise OSError("棋谱内容已更改")
        if previous is not None and not path.exists():
            raise OSError("棋谱文件已删除")
        payload = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
        fd, temporary = tempfile.mkstemp(prefix=".qixi-", suffix=".tmp", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if previous is None:
                os.rename(temporary, path)
            else:
                self._path_info(path, stat.S_ISREG)
                if self.read_local(path) != previous:
                    raise OSError("棋谱内容已更改")
                Path(temporary).replace(path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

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
        return [dict(summary, savedAt=mtime // 1_000_000,
                     revision=hashlib.sha256(repr((name, signature)).encode("utf-8")).hexdigest())
                for (_, mtime, name), signature, summary in found], failures

    def read_managed(self, record_id: str, revision: str) -> tuple[dict, Path]:
        if not is_record_id(record_id) or not is_record_revision(revision):
            raise ValueError("棋谱编号或版本无效")
        published = self._published.get(record_id)
        if published is None:
            raise ValueError("棋谱尚未发布")
        name, signature = published
        expected = hashlib.sha256(repr((name, signature)).encode("utf-8")).hexdigest()
        if revision != expected:
            raise ValueError("棋谱版本已过期")
        path = self.directory / name
        self._path_info(self.directory, stat.S_ISDIR)
        info = self._path_info(path, stat.S_ISREG)
        if self._signature(info) != signature:
            raise ValueError("已索引棋谱已更改")
        record = read_record(path)
        if record["id"] != record_id:
            raise ValueError("棋谱编号不匹配")
        if self._signature(self._path_info(path, stat.S_ISREG)) != signature:
            raise ValueError("已索引棋谱已更改")
        return record, path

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
