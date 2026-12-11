"""个人错题本的数据存储与管理层。"""
import os
import json
import time
import re
import tempfile
from pathlib import Path

from puzzles import is_puzzle_id

_ID_PATTERN = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}\Z")


def is_mistake_id(value) -> bool:
    """校验错题 ID：非空字符串，仅允许字母数字和连字符，长度 <= 64。"""
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9\-]+\Z", value))


def _integer(value):
    return type(value) is int


def _float(value):
    return type(value) in (int, float) and not isinstance(value, bool)


def _validate_mistake_entry(item: dict) -> bool:
    """严格校验错题条目结构。"""
    if not isinstance(item, dict):
        return False
    if not is_mistake_id(item.get("id")):
        return False
    kind = item.get("kind", "review")
    if kind not in ("review", "puzzle"):
        return False
    if kind == "puzzle":
        pid = item.get("puzzleId")
        if not isinstance(pid, str) or not pid or len(pid) > 64:
            return False
    if item.get("source") not in ("auto", "manual"):
        return False
    if not isinstance(item.get("sourceRecordId"), str):
        return False
    if not isinstance(item.get("sourceTitle"), str) or len(item["sourceTitle"]) > 80:
        return False
    if not _integer(item.get("ply")) or item["ply"] < 0:
        return False
    if item.get("game") not in ("go", "gomoku"):
        return False
    if item.get("size") not in (9, 15, 19):
        return False
    if not isinstance(item.get("rules"), str):
        return False
    if item.get("player") not in (-1, 1):
        return False
    if not isinstance(item.get("movesPrefix"), list) or any(not _integer(m) for m in item["movesPrefix"]):
        return False
    if (bad := item.get("badMove")) is not None and not _integer(bad):
        return False
    if (best := item.get("bestMove")) is not None and not _integer(best):
        return False
    if not isinstance(item.get("pv"), list) or any(not _integer(m) for m in item["pv"]):
        return False
    if not _float(item.get("priority")):
        return False
    if not isinstance(item.get("hint"), str) or not isinstance(item.get("detail"), str):
        return False
    if not _integer(item.get("createdAt")) or item["createdAt"] < 0:
        return False
    if not _integer(item.get("updatedAt")) or item["updatedAt"] < 0:
        return False
    if not _integer(item.get("attempts")) or item["attempts"] < 0:
        return False
    if not _integer(item.get("correctCount")) or item["correctCount"] < 0:
        return False
    if not _integer(item.get("streak")) or item["streak"] < 0:
        return False
    if item.get("status") not in ("unmastered", "reviewing", "mastered"):
        return False
    if (lpa := item.get("lastPracticedAt")) is not None and (not _integer(lpa) or lpa < 0):
        return False
    return True


class MistakeBook:
    """个人错题本管理类，支持原子写入和强容错校验。"""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.mistakes_path = self.directory / "mistakes.json"
        self.settings_path = self.directory / "settings.json"
        self.warning = ""
        self._data = self._load_mistakes()
        self._settings = self._load_settings()

    def _atomic_write(self, path: Path, data: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile_path = tempfile.mkstemp(dir=str(path.parent), text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, path)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    def _load_settings(self) -> dict:
        default_settings = {"autoCollect": True}
        if not self.settings_path.exists():
            return default_settings
        try:
            content = self.settings_path.read_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, dict) and "autoCollect" in data and isinstance(data["autoCollect"], bool):
                return {"autoCollect": data["autoCollect"]}
        except Exception:
            pass
        return default_settings

    def _load_mistakes(self) -> dict:
        default_data = {"version": 1, "items": [], "dismissedAutoKeys": []}
        if not self.mistakes_path.exists():
            return default_data
        try:
            content = self.mistakes_path.read_text(encoding="utf-8")
            data = json.loads(content)
            if not isinstance(data, dict):
                self.warning = "错题文件格式无效：根节点必须为对象"
                return default_data
            if data.get("version") != 1:
                # 兼容升级或重置
                pass
            items_raw = data.get("items", [])
            dismissed_raw = data.get("dismissedAutoKeys", [])
            
            valid_items = []
            if isinstance(items_raw, list):
                for item in items_raw:
                    if isinstance(item, dict):
                        if "kind" not in item:
                            item["kind"] = "review"
                        if "puzzleId" not in item:
                            item["puzzleId"] = None
                    if _validate_mistake_entry(item):
                        valid_items.append(item)
                    else:
                        self.warning = f"检测到部分错题条目结构异常已被过滤"

            valid_dismissed = []
            if isinstance(dismissed_raw, list):
                for k in dismissed_raw:
                    if isinstance(k, str) and k:
                        valid_dismissed.append(k)

            return {
                "version": 1,
                "items": valid_items,
                "dismissedAutoKeys": valid_dismissed
            }
        except Exception as exc:
            self.warning = f"读取错题文件失败或内容损坏: {exc}"
            return default_data

    def _save(self):
        self._atomic_write(self.mistakes_path, self._data)

    def _save_settings(self):
        self._atomic_write(self.settings_path, self._settings)

    def get_settings(self) -> dict:
        return dict(self._settings)

    def set_auto_collect(self, enabled: bool) -> dict:
        self._settings["autoCollect"] = bool(enabled)
        self._save_settings()
        return self.get_settings()

    def list_mistakes(self) -> list[dict]:
        # 返回按 updatedAt 降序的深拷贝列表，确保包含 kind 与 puzzleId
        items = []
        for item in self._data["items"]:
            d = dict(item)
            if "kind" not in d:
                d["kind"] = "review"
            if "puzzleId" not in d:
                d["puzzleId"] = None
            items.append(d)
        items.sort(key=lambda x: x.get("updatedAt", 0), reverse=True)
        return items

    def get_mistake(self, mistake_id: str) -> dict | None:
        for item in self._data["items"]:
            if item.get("id") == mistake_id:
                d = dict(item)
                if "kind" not in d:
                    d["kind"] = "review"
                if "puzzleId" not in d:
                    d["puzzleId"] = None
                return d
        return None

    def summary(self) -> dict:
        items = self._data["items"]
        total = len(items)
        unmastered = sum(1 for it in items if it.get("status") == "unmastered")
        reviewing = sum(1 for it in items if it.get("status") == "reviewing")
        mastered = sum(1 for it in items if it.get("status") == "mastered")
        puzzle_count = sum(1 for it in items if it.get("kind") == "puzzle")
        mastery_rate = int(round(mastered * 100 / total)) if total > 0 else 0
        return {
            "total": total,
            "unmastered": unmastered,
            "reviewing": reviewing,
            "mastered": mastered,
            "autoCollect": self._settings.get("autoCollect", True),
            "puzzleCount": puzzle_count,
            "masteryRate": mastery_rate
        }

    def collected_plies_for_record(self, record_id: str) -> list[int]:
        if not isinstance(record_id, str) or not record_id:
            return []
        plies = set()
        for it in self._data["items"]:
            if it.get("sourceRecordId") == record_id:
                plies.add(it["ply"])
        return sorted(list(plies))

    def add_auto_mistakes(self, candidates: list[dict]) -> int:
        if not self._settings.get("autoCollect", True):
            return 0
        if not isinstance(candidates, list):
            return 0

        added_count = 0
        existing_keys = {
            f"{it['sourceRecordId']}:{it['ply']}" 
            for it in self._data["items"] 
            if it.get("sourceRecordId")
        }
        dismissed_keys = set(self._data["dismissedAutoKeys"])

        now = int(time.time() * 1000)
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            rec_id = cand.get("sourceRecordId", "")
            ply = cand.get("ply")
            if not _integer(ply) or ply < 0:
                continue
            
            key = f"{rec_id}:{ply}" if rec_id else None
            if key and (key in existing_keys or key in dismissed_keys):
                continue

            # 构造完整条目
            # 自动生成 id 如果 cand 没有
            mistake_id = cand.get("id")
            if not is_mistake_id(mistake_id):
                # 默认生成 YYYYMMDD-HHMMSS-<8位hex>
                import datetime, secrets
                t_str = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                hex_str = secrets.token_hex(4)
                mistake_id = f"{t_str}-{hex_str}"

            entry = {
                "id": mistake_id,
                "kind": "review",
                "puzzleId": None,
                "source": "auto",
                "sourceRecordId": rec_id,
                "sourceTitle": cand.get("sourceTitle", ""),
                "ply": ply,
                "game": cand.get("game", "go"),
                "size": cand.get("size", 9),
                "rules": cand.get("rules", ""),
                "player": cand.get("player", 1),
                "movesPrefix": cand.get("movesPrefix", []),
                "badMove": cand.get("badMove"),
                "bestMove": cand.get("bestMove"),
                "pv": cand.get("pv", []),
                "priority": float(cand.get("priority", 1.0)),
                "hint": cand.get("hint", ""),
                "detail": cand.get("detail", ""),
                "createdAt": cand.get("createdAt", now),
                "updatedAt": cand.get("updatedAt", now),
                "attempts": 0,
                "correctCount": 0,
                "streak": 0,
                "status": "unmastered",
                "lastPracticedAt": None
            }

            if _validate_mistake_entry(entry):
                self._data["items"].append(entry)
                if key:
                    existing_keys.add(key)
                added_count += 1

        if added_count > 0:
            self._save()
        return added_count

    def add_manual_mistake(self, entry: dict) -> tuple[dict, bool]:
        if not isinstance(entry, dict):
            raise ValueError("错题条目必须为对象")
        
        rec_id = entry.get("sourceRecordId", "")
        ply = entry.get("ply")
        if not _integer(ply) or ply < 0:
            raise ValueError("ply 无效")

        now = int(time.time() * 1000)

        # 查找是否存在相同 (sourceRecordId, ply) 且 rec_id 非空
        existing_item = None
        if rec_id:
            for it in self._data["items"]:
                if it.get("sourceRecordId") == rec_id and it.get("ply") == ply:
                    existing_item = it
                    break

        if existing_item is not None:
            # 更新字段，保留原 attempts / correctCount / streak / status
            existing_item["bestMove"] = entry.get("bestMove", existing_item.get("bestMove"))
            existing_item["pv"] = entry.get("pv", existing_item.get("pv"))
            existing_item["hint"] = entry.get("hint", existing_item.get("hint"))
            existing_item["detail"] = entry.get("detail", existing_item.get("detail"))
            existing_item["badMove"] = entry.get("badMove", existing_item.get("badMove"))
            existing_item["sourceTitle"] = entry.get("sourceTitle", existing_item.get("sourceTitle"))
            existing_item["updatedAt"] = now
            self._save()
            return dict(existing_item), False
        else:
            mistake_id = entry.get("id")
            if not is_mistake_id(mistake_id):
                import datetime, secrets
                t_str = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                hex_str = secrets.token_hex(4)
                mistake_id = f"{t_str}-{hex_str}"

            new_entry = {
                "id": mistake_id,
                "kind": "review",
                "puzzleId": None,
                "source": "manual",
                "sourceRecordId": rec_id,
                "sourceTitle": entry.get("sourceTitle", ""),
                "ply": ply,
                "game": entry.get("game", "go"),
                "size": entry.get("size", 9),
                "rules": entry.get("rules", ""),
                "player": entry.get("player", 1),
                "movesPrefix": entry.get("movesPrefix", []),
                "badMove": entry.get("badMove"),
                "bestMove": entry.get("bestMove"),
                "pv": entry.get("pv", []),
                "priority": float(entry.get("priority", 1.0)),
                "hint": entry.get("hint", ""),
                "detail": entry.get("detail", ""),
                "createdAt": entry.get("createdAt", now),
                "updatedAt": now,
                "attempts": 0,
                "correctCount": 0,
                "streak": 0,
                "status": "unmastered",
                "lastPracticedAt": None
            }

            if not _validate_mistake_entry(new_entry):
                raise ValueError("新建错题条目验证失败")

            # 若其键在 dismissedAutoKeys 中则移除之
            if rec_id:
                key = f"{rec_id}:{ply}"
                if key in self._data["dismissedAutoKeys"]:
                    self._data["dismissedAutoKeys"].remove(key)

            self._data["items"].append(new_entry)
            self._save()
            return dict(new_entry), True

    def delete_mistake(self, mistake_id: str) -> bool:
        target_item = None
        idx = -1
        for i, it in enumerate(self._data["items"]):
            if it.get("id") == mistake_id:
                target_item = it
                idx = i
                break
        
        if idx == -1:
            return False

        self._data["items"].pop(idx)

        if target_item.get("kind") == "puzzle" and target_item.get("puzzleId"):
            pid = target_item["puzzleId"]
            key = f"puzzle:{pid}"
            if key not in self._data["dismissedAutoKeys"]:
                self._data["dismissedAutoKeys"].append(key)
        elif target_item.get("source") == "auto" and (rec_id := target_item.get("sourceRecordId")):
            key = f"{rec_id}:{target_item['ply']}"
            if key not in self._data["dismissedAutoKeys"]:
                self._data["dismissedAutoKeys"].append(key)
        
        if len(self._data["dismissedAutoKeys"]) > 500:
            self._data["dismissedAutoKeys"] = self._data["dismissedAutoKeys"][-500:]

        self._save()
        return True

    def record_attempt(self, mistake_id: str, passed: bool) -> dict | None:
        target_item = None
        for it in self._data["items"]:
            if it.get("id") == mistake_id:
                target_item = it
                break

        if not target_item:
            return None

        now = int(time.time() * 1000)
        target_item["attempts"] += 1
        target_item["lastPracticedAt"] = now
        target_item["updatedAt"] = now

        if passed:
            target_item["correctCount"] += 1
            target_item["streak"] += 1
            if target_item["streak"] >= 2:
                target_item["status"] = "mastered"
            else:
                target_item["status"] = "reviewing"
        else:
            target_item["streak"] = 0
            target_item["status"] = "unmastered"

        self._save()
        return dict(target_item)

    def reset_mistake(self, mistake_id: str) -> dict | None:
        target_item = None
        for it in self._data["items"]:
            if it.get("id") == mistake_id:
                target_item = it
                break

        if not target_item:
            return None

        now = int(time.time() * 1000)
        target_item["streak"] = 0
        target_item["status"] = "unmastered"
        target_item["updatedAt"] = now

        self._save()
        return dict(target_item)

    def has_puzzle_mistake(self, puzzle_id: str) -> bool:
        if not isinstance(puzzle_id, str) or not puzzle_id:
            return False
        for it in self._data["items"]:
            if it.get("kind") == "puzzle" and it.get("puzzleId") == puzzle_id:
                return True
        return False

    def get_puzzle_mistake_id(self, puzzle_id: str) -> str | None:
        if not isinstance(puzzle_id, str) or not puzzle_id:
            return None
        for it in self._data["items"]:
            if it.get("kind") == "puzzle" and it.get("puzzleId") == puzzle_id:
                return it.get("id")
        return None

    def add_puzzle_mistake(self, puzzle: dict, *, source: str = "auto", bad_move: int | None = None) -> tuple[bool, str | dict]:
        if source not in ("auto", "manual"):
            raise ValueError("source 仅允许 auto 或 manual")
        if not isinstance(puzzle, dict) or not is_puzzle_id(puzzle.get("id")):
            return (False, "残局题目结构或 ID 无效")

        pid = puzzle["id"]
        auto_key = f"puzzle:{pid}"
        now = int(time.time() * 1000)

        if source == "auto":
            if not self._settings.get("autoCollect", True):
                return (False, "未开启自动收录")
            if auto_key in self._data.get("dismissedAutoKeys", []):
                return (False, "该残局错题已被忽略")

        # 查重：是否存在 kind == "puzzle" 且 puzzleId == pid 的条目
        existing_item = None
        for it in self._data["items"]:
            if it.get("kind") == "puzzle" and it.get("puzzleId") == pid:
                existing_item = it
                break

        if existing_item is not None:
            if source == "manual":
                return (False, "该残局已在错题本中")
            else:
                # 自动收录更新
                existing_item["updatedAt"] = now
                if bad_move is not None and _integer(bad_move):
                    existing_item["badMove"] = bad_move
                self._save()
                return (False, "该残局已在错题本中")

        # 新建条目
        import datetime, secrets
        t_str = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        hex_str = secrets.token_hex(4)
        mistake_id = f"{t_str}-{hex_str}"

        sols = puzzle.get("solutions", [])
        best_move = sols[0]["moves"][0] if sols and sols[0].get("moves") else None
        pv = list(sols[0]["moves"]) if sols and sols[0].get("moves") else []

        entry = {
            "id": mistake_id,
            "kind": "puzzle",
            "puzzleId": pid,
            "source": source,
            "sourceRecordId": auto_key,
            "sourceTitle": str(puzzle.get("title", "残局练习"))[:80],
            "ply": 0,
            "game": puzzle["game"],
            "size": puzzle["size"],
            "rules": puzzle["rules"],
            "player": puzzle["turn"],
            "movesPrefix": [],
            "badMove": bad_move,
            "bestMove": best_move,
            "pv": pv,
            "priority": 1.0,
            "hint": str(puzzle.get("hint", "")),
            "detail": str(puzzle.get("goal", "")),
            "createdAt": now,
            "updatedAt": now,
            "attempts": 0,
            "correctCount": 0,
            "streak": 0,
            "status": "unmastered",
            "lastPracticedAt": None
        }

        if not _validate_mistake_entry(entry):
            return (False, "构建残局错题校验失败")

        if source == "manual" and auto_key in self._data["dismissedAutoKeys"]:
            self._data["dismissedAutoKeys"].remove(auto_key)

        self._data["items"].append(entry)
        self._save()
        return (True, dict(entry))
