"""残局练习题库引擎与核心判题逻辑。"""
import os
import json
import time
import re
import tempfile
from pathlib import Path

from sgf import _first, _parse_point, _parse_size, _parse_tree
from rules import (
    from_stones as _from_stones_base,
    replay_from,
    forbidden_reason,
    applies_forbidden,
    forbidden_mode,
    wins,
    PASS,
    RESUME,
    Position,
)

_PUZZLE_ID_PATTERN = re.compile(r"[A-Za-z0-9_\-]{1,64}\Z")


def from_stones(game, size, black_stones, white_stones, *, turn=1, forbidden=False) -> Position:
    """包装自 rules.from_stones，修正围棋 history 为 frozenset 兼容 play() 方法。"""
    if game == "gomoku" and isinstance(forbidden, str) and (
        forbidden.startswith("renju-") or forbidden.startswith("freestyle-")
    ):
        forbidden = forbidden_mode(forbidden)
    pos = _from_stones_base(game, size, black_stones, white_stones, turn=turn, forbidden=forbidden)
    if game == "go" and isinstance(pos.history, tuple):
        return Position(
            game=pos.game,
            board=pos.board,
            turn=pos.turn,
            passes=pos.passes,
            result=pos.result,
            winning=pos.winning,
            history=frozenset(pos.history),
            forbidden=pos.forbidden
        )
    return pos


def puzzle_threat_marks(state: Position, attacker: int = 1) -> list[int]:
    """计算五子棋未连五局面下攻方的后续杀点（即刻连五点及一步成活四/双冲四点）。"""
    if state.game != "gomoku" or state.winning:
        return []
    board = state.board
    size = state.size
    f_mode = state.forbidden
    restricted = applies_forbidden(f_mode, attacker)
    marks = set(wins(state, attacker))

    stones = [i for i, v in enumerate(board) if v != 0]
    if not stones:
        nearby = [i for i, v in enumerate(board) if v == 0]
    else:
        pts = set()
        for s in stones:
            sx, sy = s % size, s // size
            y0, y1 = max(0, sy - 2), min(size, sy + 3)
            x0, x1 = max(0, sx - 2), min(size, sx + 3)
            for y in range(y0, y1):
                row = y * size
                for x in range(x0, x1):
                    q = row + x
                    if board[q] == 0:
                        pts.add(q)
        nearby = sorted(pts)

    for p in nearby:
        if p in marks:
            continue
        if restricted and forbidden_reason(board, p, size, attacker) is not None:
            continue
        nxt = Position(
            "gomoku",
            tuple(attacker if idx == p else v for idx, v in enumerate(board)),
            -attacker,
            forbidden=f_mode,
        )
        if len(wins(nxt, attacker)) >= 2:
            marks.add(p)

    return sorted(marks)


_GO_RANK = re.compile(r"(?<![A-Za-z0-9])(?:[1-9][0-9]?K|[1-9]D)\+?(?![A-Za-z0-9])", re.IGNORECASE)


def _sgf_problem(tree, default_title):
    nodes, _ = tree
    if not nodes or _first(nodes[0], "GM") not in ("", "1"):
        raise ValueError("请导入围棋 SGF 题目")
    root = nodes[0]
    size = _parse_size(_first(root, "SZ"), "go")
    title = _first(root, "GN").strip() or default_title
    description = []
    for node in nodes:
        if "B" in node or "W" in node:
            break
        description.extend(node.get("C", []))
    goal = " ".join(description).strip() or "完成死活题训练。"
    rank = _GO_RANK.search(" ".join([_first(root, "GR"), title, goal, default_title]))
    player = _first(root, "PL").upper()
    if player not in ("", "B", "W"):
        raise ValueError("SGF 的 PL 应标注 B 或 W")
    solutions = []
    marked = []

    def collect(branch, prefix, positive=False):
        nonlocal player
        sequence, children = branch
        moves = prefix.copy()
        for node in sequence:
            comment = _first(node, "C").strip()
            if "BM" in node or "DO" in node or re.match(
                    r"^(?:wrong\b|incorrect\b|失败|错误|误着|错解)", comment, re.I):
                return
            positive |= "TE" in node or bool(re.match(
                r"^(?:(?:also )?correct\b|right\b|正解|正确)", comment, re.I))
            color = "B" if "B" in node else "W" if "W" in node else None
            if not color:
                continue
            if not player:
                player = color
            expected = player if len(moves) % 2 == 0 else ("W" if player == "B" else "B")
            if color != expected or len(node[color]) != 1 or ("B" in node and "W" in node):
                raise ValueError("SGF 解法行棋顺序错误")
            moves.append(_parse_point(_first(node, color), size, "go"))
        if children:
            for child in children:
                collect(child, moves, positive)
        elif moves and sequence:
            target = marked if positive else solutions
            target.append({"moves": moves, "comment": _first(sequence[-1], "C") or "SGF 导入正解。"})

    collect(tree, [])
    if marked:
        solutions = marked
    if not solutions:
        raise ValueError("SGF 中未找到解法")
    source = _first(root, "SO").strip()
    if not source and re.search(r"101\s*(?:围棋|weiqi)", f"{title} {default_title} {goal}", re.I):
        source = "101 围棋"
    return {
        "title": title[:40], "game": "go", "size": size, "rules": "chinese-ogs",
        "difficulty": rank.group().upper() if rank else "unrated",
        "category": "自定义死活", "goal": goal[:120], "turn": 1 if player == "B" else -1,
        "black": [_parse_point(pt, size, "go") for pt in root.get("AB", [])],
        "white": [_parse_point(pt, size, "go") for pt in root.get("AW", [])],
        "source": source, "hint": "", "solutions": solutions,
    }


def is_puzzle_id(value) -> bool:
    """校验残局 ID：非空字符串，仅允许字母、数字、连字符、下划线，长度 1..64。"""
    if not isinstance(value, str) or not value:
        return False
    return bool(_PUZZLE_ID_PATTERN.fullmatch(value))


def _integer(value):
    return type(value) is int


def _validate_puzzle_entry(item: dict) -> bool:
    """严格校验单道残局题目结构的合法性。"""
    if not isinstance(item, dict):
        return False
    if not is_puzzle_id(item.get("id")):
        return False
    title = item.get("title")
    if not isinstance(title, str) or not title or len(title) > 40:
        return False
    if item.get("game") not in ("gomoku", "go"):
        return False
    size = item.get("size")
    if size not in (9, 15, 19):
        return False
    rules = item.get("rules")
    if not isinstance(rules, str):
        return False
    difficulty = item.get("difficulty")
    if difficulty not in ("beginner", "intermediate", "advanced", "unrated"):
        if item["game"] != "go" or not isinstance(difficulty, str) or not _GO_RANK.fullmatch(difficulty):
            return False
    if not isinstance(item.get("category"), str) or not item["category"]:
        return False
    if not isinstance(item.get("goal"), str) or not item["goal"]:
        return False
    turn = item.get("turn")
    if turn not in (-1, 1):
        return False
    black = item.get("black")
    white = item.get("white")
    if not isinstance(black, list) or any(not _integer(p) or p < 0 or p >= size * size for p in black):
        return False
    if not isinstance(white, list) or any(not _integer(p) or p < 0 or p >= size * size for p in white):
        return False
    if set(black) & set(white):
        return False
    if not isinstance(item.get("hint"), str):
        return False
    solutions = item.get("solutions")
    if not isinstance(solutions, list) or not solutions:
        return False
    for sol in solutions:
        if not isinstance(sol, dict):
            return False
        moves = sol.get("moves")
        if not isinstance(moves, list) or not moves or any(not _integer(m) or m < 0 or m >= size * size for m in moves):
            return False
        if not isinstance(sol.get("comment"), str):
            return False
        try:
            state = from_stones(item["game"], size, black, white, turn=turn, forbidden=rules)
            for m in moves:
                states = replay_from(state, [m])
                state = states[-1] if states else None
                if state is None:
                    return False
        except Exception:
            return False

    refutations = item.get("refutations")
    if refutations is not None:
        if not isinstance(refutations, dict):
            return False
        for k, ref in refutations.items():
            if not isinstance(k, str) or not k.isdigit():
                return False
            pt = int(k)
            if pt < 0 or pt >= size * size:
                return False
            if not isinstance(ref, dict):
                return False
            reply = ref.get("reply")
            if reply is not None and (not _integer(reply) or reply < 0 or reply >= size * size):
                return False
            if not isinstance(ref.get("comment"), str):
                return False
            try:
                state = from_stones(item["game"], size, black, white, turn=turn, forbidden=rules)
                s2_list = replay_from(state, [pt])
                s2 = s2_list[-1] if s2_list else None
                if s2 is not None and reply is not None:
                    replay_from(s2, [reply])
            except Exception:
                return False

    return True


class PuzzleBank:
    """残局题库与进度管理类。"""

    def __init__(self, puzzles_dir: Path, progress_dir: Path, *, collections=()):
        self.puzzles_dir = Path(puzzles_dir)
        self.collections = tuple(collections)
        self.progress_dir = Path(progress_dir)
        self.progress_path = self.progress_dir / "puzzle_progress.json"
        self.custom_path = self.progress_dir / "custom_puzzles.json"
        self.warning = ""
        self._puzzles = []
        self._puzzle_map = {}
        self._progress = self._load_progress()
        self._load_puzzles()

    def _atomic_write(self, path: Path, data: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=str(path.parent), text=True)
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

    def _load_progress(self) -> dict:
        default_progress = {"version": 1, "progress": {}}
        if not self.progress_path.exists():
            return default_progress
        try:
            content = self.progress_path.read_text(encoding="utf-8")
            data = json.loads(content)
            if not isinstance(data, dict):
                self.warning = "进度文件格式无效"
                return default_progress
            prog_map = data.get("progress", {})
            valid_map = {}
            if isinstance(prog_map, dict):
                for pid, pinfo in prog_map.items():
                    if is_puzzle_id(pid) and isinstance(pinfo, dict):
                        status = pinfo.get("status")
                        if status not in ("unsolved", "attempted", "solved"):
                            status = "unsolved"
                        attempts = pinfo.get("attempts", 0)
                        if not _integer(attempts) or attempts < 0:
                            attempts = 0
                        solved_at = pinfo.get("solvedAt")
                        if solved_at is not None and (not _integer(solved_at) or solved_at < 0):
                            solved_at = None
                        last_at = pinfo.get("lastAttemptAt")
                        if last_at is not None and (not _integer(last_at) or last_at < 0):
                            last_at = None
                        valid_map[pid] = {
                            "status": status,
                            "attempts": attempts,
                            "solvedAt": solved_at,
                            "lastAttemptAt": last_at,
                        }
            return {"version": 1, "progress": valid_map}
        except Exception as exc:
            self.warning = f"读取残局进度失败或损坏: {exc}"
            return default_progress

    def _save_progress(self):
        self._atomic_write(self.progress_path, self._progress)

    def _load_puzzles(self):
        self._puzzles = []
        self._puzzle_map = {}
        seen_ids = set()

        # 1. 加载内置题库
        if self.puzzles_dir.exists():
            json_files = sorted(self.puzzles_dir.glob("*.json")) + list(self.collections)
            for jf in json_files:
                try:
                    content = jf.read_text(encoding="utf-8")
                    data = json.loads(content)
                    items = []
                    if isinstance(data, dict):
                        if isinstance(data.get("puzzles"), list):
                            items = data["puzzles"]
                        elif "id" in data:
                            items = [data]
                    elif isinstance(data, list):
                        items = data

                    for item in items:
                        if not _validate_puzzle_entry(item):
                            self.warning = f"题库文件 {jf.name} 中存在校验失败的残局题目"
                            continue
                        pid = item["id"]
                        if pid in seen_ids:
                            self.warning = f"残局 ID 重复: {pid}"
                            continue
                        seen_ids.add(pid)
                        item_copy = dict(item)
                        if jf in self.collections and isinstance(data, dict):
                            item_copy["attribution"] = {
                                key: data[key] for key in ("author", "source", "license", "changes")
                                if key in data
                            }
                        item_copy["builtin"] = True
                        self._puzzle_map[pid] = item_copy
                        self._puzzles.append(item_copy)
                except Exception as exc:
                    self.warning = f"加载题库文件 {jf.name} 异常: {exc}"

        # 2. 加载自定义题库 custom_puzzles.json
        if self.custom_path.exists():
            try:
                content = self.custom_path.read_text(encoding="utf-8")
                data = json.loads(content)
                items = []
                if isinstance(data, dict):
                    if isinstance(data.get("puzzles"), list):
                        items = data["puzzles"]
                    elif "id" in data:
                        items = [data]
                elif isinstance(data, list):
                    items = data

                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if not _validate_puzzle_entry(item):
                        self.warning = "自定义题库中存在校验失败的题目已被忽略"
                        continue
                    pid = item["id"]
                    if pid in seen_ids:
                        self.warning = f"自定义残局 ID 与内置题冲突: {pid}"
                        continue
                    seen_ids.add(pid)
                    item_copy = dict(item)
                    item_copy["builtin"] = False
                    self._puzzle_map[pid] = item_copy
                    self._puzzles.append(item_copy)
            except Exception as exc:
                self.warning = f"读取自定义题库 custom_puzzles.json 失败或损坏: {exc}"

    def list_puzzles(self) -> list[dict]:
        result = []
        for p in self._puzzles:
            pid = p["id"]
            d = dict(p)
            prog = self._progress["progress"].get(pid, {"status": "unsolved", "attempts": 0, "solvedAt": None, "lastAttemptAt": None})
            d["status"] = prog["status"]
            d["attempts"] = prog["attempts"]
            d["solvedAt"] = prog["solvedAt"]
            d["lastAttemptAt"] = prog["lastAttemptAt"]
            result.append(d)
        return result

    def get_puzzle(self, puzzle_id: str) -> dict | None:
        p = self._puzzle_map.get(puzzle_id)
        if not p:
            return None
        d = dict(p)
        prog = self._progress["progress"].get(puzzle_id, {"status": "unsolved", "attempts": 0, "solvedAt": None, "lastAttemptAt": None})
        d["status"] = prog["status"]
        d["attempts"] = prog["attempts"]
        d["solvedAt"] = prog["solvedAt"]
        d["lastAttemptAt"] = prog["lastAttemptAt"]
        return d

    def next_puzzle_id(self, current_id: str) -> str | None:
        if not self._puzzles:
            return None
        curr_p = self._puzzle_map.get(current_id)
        if not curr_p:
            return self._puzzles[0]["id"]
        
        game = curr_p["game"]
        same_game = [p for p in self._puzzles if p["game"] == game]
        curr_idx = -1
        for i, p in enumerate(same_game):
            if p["id"] == current_id:
                curr_idx = i
                break
        
        if curr_idx != -1:
            for i in range(curr_idx + 1, len(same_game)):
                pid = same_game[i]["id"]
                st = self._progress["progress"].get(pid, {}).get("status", "unsolved")
                if st != "solved":
                    return pid
            for i in range(0, curr_idx):
                pid = same_game[i]["id"]
                st = self._progress["progress"].get(pid, {}).get("status", "unsolved")
                if st != "solved":
                    return pid

        if curr_idx != -1 and len(same_game) > 1:
            next_same = same_game[(curr_idx + 1) % len(same_game)]["id"]
            if next_same != current_id:
                return next_same

        full_list = self._puzzles
        full_idx = -1
        for i, p in enumerate(full_list):
            if p["id"] == current_id:
                full_idx = i
                break
        if full_idx != -1:
            for i in range(full_idx + 1, len(full_list)):
                pid = full_list[i]["id"]
                st = self._progress["progress"].get(pid, {}).get("status", "unsolved")
                if st != "solved":
                    return pid
            for i in range(0, full_idx):
                pid = full_list[i]["id"]
                st = self._progress["progress"].get(pid, {}).get("status", "unsolved")
                if st != "solved":
                    return pid

        return None

    def record_attempt(self, puzzle_id: str, solved: bool) -> dict | None:
        if puzzle_id not in self._puzzle_map:
            return None
        now = int(time.time())
        prog_map = self._progress["progress"]
        if puzzle_id not in prog_map:
            prog_map[puzzle_id] = {
                "status": "unsolved",
                "attempts": 0,
                "solvedAt": None,
                "lastAttemptAt": None
            }
        pinfo = prog_map[puzzle_id]
        pinfo["attempts"] += 1
        pinfo["lastAttemptAt"] = now

        old_status = pinfo["status"]
        if solved:
            pinfo["status"] = "solved"
            if pinfo["solvedAt"] is None:
                pinfo["solvedAt"] = now
        else:
            if old_status == "unsolved":
                pinfo["status"] = "attempted"

        self._save_progress()
        return dict(pinfo)

    def summary(self) -> dict:
        total = len(self._puzzles)
        solved = 0
        attempted = 0
        custom_count = 0
        by_game = {
            "gomoku_9": {"total": 0, "solved": 0},
            "gomoku_15": {"total": 0, "solved": 0},
            "go_9": {"total": 0, "solved": 0},
            "go_19": {"total": 0, "solved": 0},
        }

        for p in self._puzzles:
            pid = p["id"]
            if not p.get("builtin", True):
                custom_count += 1
            game = p.get("game")
            size = p.get("size")
            key = f"{game}_{size}"
            if key in by_game:
                by_game[key]["total"] += 1

            st = self._progress["progress"].get(pid, {}).get("status", "unsolved")
            if st == "solved":
                solved += 1
                if key in by_game:
                    by_game[key]["solved"] += 1
            elif st == "attempted":
                attempted += 1

        solve_rate = int(round(solved * 100 / total)) if total > 0 else 0
        return {
            "total": total,
            "solved": solved,
            "attempted": attempted,
            "unsolved": total - solved - attempted,
            "customCount": custom_count,
            "solveRate": solve_rate,
            "byGame": by_game
        }

    @staticmethod
    def evaluate_move(puzzle: dict, current_moves: list[int], point: int) -> dict:
        game = puzzle["game"]
        size = puzzle["size"]
        rules = puzzle["rules"]
        black = puzzle["black"]
        white = puzzle["white"]
        turn = puzzle["turn"]

        try:
            state = from_stones(game, size, black, white, turn=turn, forbidden=rules)
            for m in current_moves:
                states = replay_from(state, [m])
                state = states[-1] if states else None
                if state is None:
                    return {"outcome": "wrong", "reply": None, "comment": "非法落子或状态异常。"}
            next_states = replay_from(state, [point])
            next_state = next_states[-1] if next_states else None
            if next_state is None:
                return {"outcome": "wrong", "reply": None, "comment": "非法落子。"}
        except Exception:
            return {"outcome": "wrong", "reply": None, "comment": "落子校验错误。"}

        target_prefix = current_moves + [point]
        matching_sols = []
        for sol in puzzle.get("solutions", []):
            moves = sol["moves"]
            if len(moves) >= len(target_prefix) and moves[:len(target_prefix)] == target_prefix:
                matching_sols.append(sol)

        if matching_sols:
            for sol in matching_sols:
                if len(sol["moves"]) == len(target_prefix):
                    return {
                        "outcome": "solved",
                        "reply": None,
                        "comment": sol.get("comment", "恭喜，解答正确！")
                    }
            sol = matching_sols[0]
            reply = sol["moves"][len(target_prefix)]
            if len(sol["moves"]) == len(target_prefix) + 1:
                return {"outcome": "solved", "reply": reply, "comment": sol["comment"]}
            return {
                "outcome": "continue",
                "reply": reply,
                "comment": ""
            }

        if game == "gomoku":
            if next_state.winning and next_state.result == turn:
                return {
                    "outcome": "solved",
                    "reply": None,
                    "comment": "直接连五获胜！"
                }

        if current_moves == []:
            refutations = puzzle.get("refutations", {})
            if str(point) in refutations:
                ref = refutations[str(point)]
                return {
                    "outcome": "refuted",
                    "reply": ref.get("reply"),
                    "comment": ref.get("comment", "这一手被对手反击。")
                }

        return {"outcome": "wrong", "reply": None, "comment": ""}

    def export_json_text(self, *, custom_only: bool = False) -> str:
        """导出题库为标准 JSON 题包文本。"""
        items = []
        for p in self._puzzles:
            if custom_only and p.get("builtin", True):
                continue
            # 去除运行时动态字段 status, attempts, solvedAt, lastAttemptAt, builtin
            d = dict(p)
            for k in ("status", "attempts", "solvedAt", "lastAttemptAt", "builtin"):
                d.pop(k, None)
            items.append(d)
        payload = {"version": 1, "puzzles": items}
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def delete_custom_puzzle(self, puzzle_id: str) -> bool:
        p = self._puzzle_map.get(puzzle_id)
        if not p or p.get("builtin", True):
            return False
        
        # 从内存移除
        self._puzzles = [item for item in self._puzzles if item["id"] != puzzle_id]
        self._puzzle_map.pop(puzzle_id, None)

        # 保存到 custom_puzzles.json
        custom_items = []
        for item in self._puzzles:
            if not item.get("builtin", True):
                d = dict(item)
                d.pop("builtin", None)
                custom_items.append(d)
        
        self._atomic_write(self.custom_path, {"version": 1, "puzzles": custom_items})
        return True

    def import_json_text(self, text: str) -> dict:
        if not isinstance(text, str):
            raise ValueError("导入文本必须为字符串")
        try:
            data = json.loads(text)
        except Exception as exc:
            raise ValueError(f"JSON 语法无效: {exc}")

        items = []
        if isinstance(data, dict):
            if isinstance(data.get("puzzles"), list):
                items = data["puzzles"]
            elif "id" in data:
                items = [data]
            else:
                raise ValueError("JSON 对象缺少 puzzles 或 id 字段")
        elif isinstance(data, list):
            items = data
        else:
            raise ValueError("JSON 根结构必须为对象或列表")

        if not items:
            raise ValueError("没有任何题目可供导入")

        imported_count = 0
        skipped_count = 0
        imported_ids = []

        existing_ids = set(self._puzzle_map.keys())

        # 旧题库无法读取时禁止用本次导入覆盖。
        custom_items = []
        if self.custom_path.exists():
            try:
                cdata = json.loads(self.custom_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ValueError("无法读取已有自定义题库，已取消导入") from exc
            if not isinstance(cdata, dict) or not isinstance(cdata.get("puzzles"), list):
                raise ValueError("已有自定义题库格式异常，已取消导入")
            custom_items = cdata["puzzles"]

        additions = []
        for item in items:
            if not isinstance(item, dict):
                skipped_count += 1
                continue
            
            # 校验并生成唯一安全 ID
            pid = item.get("id")
            if not is_puzzle_id(pid) or pid in existing_ids:
                import datetime, secrets
                base_id = pid if (isinstance(pid, str) and pid) else "puzzle"
                t_str = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
                rand_hex = secrets.token_hex(3)
                pid = f"custom_{base_id}_{t_str}_{rand_hex}"
                # 再次截断确保 <= 64
                pid = pid[:64]
                item = dict(item)
                item["id"] = pid

            if pid in existing_ids:
                skipped_count += 1
                continue

            if not _validate_puzzle_entry(item):
                skipped_count += 1
                continue

            existing_ids.add(pid)
            item_copy = dict(item)
            item_copy["builtin"] = False
            additions.append(item_copy)

            d_clean = dict(item)
            d_clean.pop("builtin", None)
            custom_items.append(d_clean)
            imported_count += 1
            imported_ids.append(pid)

        if imported_count == 0:
            raise ValueError("没有合法的题目通过校验导入")

        self._atomic_write(self.custom_path, {"version": 1, "puzzles": custom_items})
        self._puzzles.extend(additions)
        self._puzzle_map.update((item["id"], item) for item in additions)
        return {
            "imported": imported_count,
            "skipped": skipped_count,
            "ids": imported_ids
        }

    def import_sgf_text(self, text: str, default_title: str = "导入死活题") -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("SGF 文本为空")
        
        text = text.lstrip("\ufeff")
        items = []
        pos = 0
        while pos < len(text):
            if text[pos].isspace():
                pos += 1
                continue
            if text[pos] != "(":
                raise ValueError("无法识别 SGF 题包")
            tree, pos = _parse_tree(text, pos)
            items.append(_sgf_problem(tree, default_title))
        return self.import_json_text(json.dumps(items, ensure_ascii=False))
