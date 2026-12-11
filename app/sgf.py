"""零依赖围棋 SGF 导出与解析模块（支持 9 路与 19 路）。"""
import re
from datetime import date

from rules import KOMI, PASS, RESUME


def _escape(value):
    if not value:
        return ""
    return str(value).replace("\\", "\\\\").replace("]", "\\]")


def _unescape(value):
    return value.replace("\\\\", "\x00").replace("\\]", "]").replace("\x00", "\\")


def export_sgf(record) -> str:
    """将棋习围棋棋谱字典导出为标准 SGF 文本。"""
    if not isinstance(record, dict) or record.get("game") != "go":
        raise ValueError("仅支持导出围棋棋谱为 SGF。")

    size = int(record.get("size", 19))
    if size not in (9, 19):
        raise ValueError(f"仅支持导出 9 路或 19 路围棋 SGF，当前为 {size} 路。")

    player = record.get("player", 1)
    opponent = record.get("opponent") or "AI"
    black_name = "棋手" if player == 1 else opponent
    white_name = opponent if player == 1 else "棋手"
    title = record.get("title") or f"棋习围棋（{size}路）"
    komi = record.get("komi", KOMI)
    saved_date = str(record.get("date") or date.today().isoformat())

    parts = [
        f"(;FF[4]GM[1]CA[UTF-8]AP[棋习]SZ[{size}]KM[{komi}]",
        f"PB[{_escape(black_name)}]PW[{_escape(white_name)}]",
        f"GN[{_escape(title)}]DT[{_escape(saved_date)}]",
    ]
    if record.get("result"):
        parts.append(f"RE[{_escape(record['result'])}]")

    turn = 1
    for move in record.get("moves", ()):
        if move == RESUME:
            continue
        color = "B" if turn == 1 else "W"
        turn = -turn
        if move == PASS:
            parts.append(f";{color}[]")
        elif isinstance(move, int) and 0 <= move < size * size:
            x, y = move % size, move // size
            parts.append(f";{color}[{chr(ord('a') + x)}{chr(ord('a') + y)}]")
        else:
            raise ValueError(f"棋谱包含无效落子坐标：{move}")

    parts.append(")")
    return "".join(parts)


def parse_sgf(text: str) -> dict:
    """解析标准围棋 SGF 主线，返回可供 Desk 导入的字典。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("SGF 文件内容为空。")

    gm_match = re.search(r"GM\s*\[\s*(\d+)\s*\]", text, re.IGNORECASE)
    if gm_match and gm_match.group(1) != "1":
        raise ValueError("所选 SGF 不是围棋棋谱（GM 不为 1）。")

    sz_match = re.search(r"SZ\s*\[\s*(\d+)\s*\]", text, re.IGNORECASE)
    size = int(sz_match.group(1)) if sz_match else 19
    if size not in (9, 19):
        raise ValueError(f"当前仅支持导入 9 路或 19 路围棋 SGF，文件尺寸为 {size} 路。")

    root_props = {}
    moves = []
    i, n = 0, len(text)
    depth = 0
    seen_branch_at_depth = {}
    in_main_line = True
    root_captured = False

    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
            count = seen_branch_at_depth.get(depth, 0) + 1
            seen_branch_at_depth[depth] = count
            if count > 1:
                in_main_line = False
            i += 1
        elif ch == ")":
            seen_branch_at_depth.pop(depth + 1, None)
            if depth > 0:
                depth -= 1
            if depth == 0:
                break
            if seen_branch_at_depth.get(depth, 0) == 1:
                in_main_line = True
            i += 1
        elif ch == ";":
            i += 1
            node_props = {}
            while i < n:
                while i < n and text[i].isspace():
                    i += 1
                if i >= n or text[i] in "(;)":
                    break
                start = i
                while i < n and text[i].isalpha():
                    i += 1
                prop_id = text[start:i].upper()
                values = []
                while i < n and text[i].isspace():
                    i += 1
                while i < n and text[i] == "[":
                    i += 1
                    val_start = i
                    escaped = False
                    while i < n:
                        if escaped:
                            escaped = False
                            i += 1
                            continue
                        if text[i] == "\\":
                            escaped = True
                            i += 1
                            continue
                        if text[i] == "]":
                            break
                        i += 1
                    values.append(_unescape(text[val_start:i]))
                    if i < n and text[i] == "]":
                        i += 1
                    while i < n and text[i].isspace():
                        i += 1
                if prop_id:
                    node_props[prop_id] = values

            if in_main_line:
                if not root_captured:
                    root_props = node_props
                    root_captured = True
                for key in ("B", "W"):
                    if key in node_props:
                        for raw in node_props[key]:
                            coord = raw.strip().lower()
                            if not coord or (size == 19 and coord == "tt"):
                                moves.append(PASS)
                            elif len(coord) == 2 and "a" <= coord[0] <= "z" and "a" <= coord[1] <= "z":
                                x = ord(coord[0]) - ord("a")
                                y = ord(coord[1]) - ord("a")
                                if 0 <= x < size and 0 <= y < size:
                                    moves.append(y * size + x)
                                else:
                                    raise ValueError(f"SGF 包含越界坐标：{raw}")
                            else:
                                raise ValueError(f"无法识别的 SGF 落子坐标：{raw}")
        else:
            i += 1

    title = ""
    for key in ("GN", "EV", "PB"):
        if key in root_props and root_props[key] and root_props[key][0].strip():
            title = root_props[key][0].strip()
            if key == "PB" and "PW" in root_props and root_props["PW"] and root_props["PW"][0].strip():
                title = f"{title} vs {root_props['PW'][0].strip()}"
            break

    return {
        "game": "go",
        "size": size,
        "moves": moves,
        "title": title[:80],
    }
