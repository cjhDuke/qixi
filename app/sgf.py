"""棋习 SGF 编解码：围棋（GM[1]）与无禁手五子棋（GM[4]）。

同一套解析和导出逻辑同时服务两种棋，棋谱元数据（贴点、结果、姓名、
日期）会尽量保留。内部存档仍使用 JSON，SGF 只作为导入导出格式。
"""
import re
from datetime import date

from rules import KOMI, PASS, RESUME, area_score, replay, valid_komi


class InvalidKomi(ValueError):
    """可直接向导入者展示的贴点错误。"""


def decode_sgf(data) -> str:
    """把 SGF 字节解码为文本，优先 UTF-8，其次兼容常见中文编码。"""
    if isinstance(data, str):
        return data.lstrip("\ufeff")
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("SGF 内容必须是文本或字节。")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return bytes(data).decode("latin-1")


def _escape(value) -> str:
    if not value:
        return ""
    return str(value).replace("\\", "\\\\").replace("]", "\\]")


def _first(props, key) -> str:
    values = props.get(key) or ()
    return values[0] if values else ""


def _read_value(text, start):
    """读取以 ``[`` 开头的属性值，返回 (值, 下一位置)。"""
    i = start + 1
    buffer = []
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 1
            if i >= len(text):
                break
            escaped = text[i]
            if escaped == "\n":
                i += 1
            elif escaped == "\r":
                i += 1
                if i < len(text) and text[i] == "\n":
                    i += 1
            else:
                buffer.append(escaped)
                i += 1
            continue
        if char == "]":
            return "".join(buffer), i + 1
        buffer.append(char)
        i += 1
    raise ValueError("SGF 属性值缺少右方括号。")


def _parse_node(text, start):
    """解析一个 ``;`` 之后的节点，返回 (属性表, 下一位置)。"""
    props = {}
    i = start
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text) or text[i] in "(;)":
            break
        if not text[i].isalpha():
            i += 1
            continue
        begin = i
        while i < len(text) and text[i].isalpha():
            i += 1
        prop_id = text[begin:i].upper()
        values = []
        while True:
            probe = i
            while probe < len(text) and text[probe].isspace():
                probe += 1
            if probe < len(text) and text[probe] == "[":
                value, i = _read_value(text, probe)
                values.append(value)
            else:
                break
        if prop_id:
            props[prop_id] = values
    return props, i


def _parse_tree(text, start):
    """从 ``(`` 开始解析一棵棋谱树，返回 ((节点序列, 子变化), 下一位置)。"""
    i = start + 1
    nodes, children = [], []
    while i < len(text):
        char = text[i]
        if char.isspace():
            i += 1
        elif char == ";":
            i += 1
            props, i = _parse_node(text, i)
            nodes.append(props)
        elif char == "(":
            child, i = _parse_tree(text, i)
            children.append(child)
        elif char == ")":
            return (nodes, children), i + 1
        else:
            i += 1
    raise ValueError("SGF 缺少右括号。")


def _root_props(text):
    """解析集合中的第一棵棋谱树，返回 (根属性, 主线节点列表)。"""
    start = text.find("(")
    if start < 0:
        raise ValueError("SGF 内容不是有效的棋谱树。")
    tree, _ = _parse_tree(text, start)
    nodes = []
    while tree is not None:
        sequence, children = tree
        nodes.extend(sequence)
        tree = children[0] if children else None
    if not nodes:
        raise ValueError("SGF 缺少棋谱节点。")
    return nodes[0], nodes


def _parse_size(raw, game):
    text = (raw or "").strip()
    if not text:
        return 19 if game == "go" else 9
    if ":" in text:
        parts = [part.strip() for part in text.split(":", 1)]
        if len(parts) != 2 or parts[0] != parts[1]:
            raise ValueError("暂不支持长方形 SGF 棋盘。")
        text = parts[0]
    try:
        size = int(text)
    except ValueError as exc:
        raise ValueError("SGF 棋盘尺寸无效。") from exc
    allowed = (9, 19) if game == "go" else (9, 15)
    if size not in allowed:
        raise ValueError(f"{'围棋' if game == 'go' else '五子棋'} SGF 不支持 {size} 路棋盘。")
    return size


def _parse_point(value, size, game):
    coord = value.strip().lower()
    if not coord or coord == "tt":
        # 空值为 FF[4] 停着；tt 是 19 路旧式停着。五子棋没有停着。
        if game != "go":
            raise ValueError("五子棋 SGF 不能包含停着。")
        return PASS
    if len(coord) != 2 or not ("a" <= coord[0] <= "z" and "a" <= coord[1] <= "z"):
        raise ValueError(f"无法识别的 SGF 落子坐标：{value}")
    x, y = ord(coord[0]) - ord("a"), ord(coord[1]) - ord("a")
    if not (0 <= x < size and 0 <= y < size):
        raise ValueError(f"SGF 落子坐标越界：{value}")
    return y * size + x


def parse_sgf(text: str) -> dict:
    """解析 SGF 主线，返回棋习导入需要的棋种、尺寸、着手与元数据。"""
    if not isinstance(text, str):
        raise ValueError("SGF 内容必须是文本。")
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError("SGF 文件内容为空。")

    root, nodes = _root_props(text)
    try:
        gm = int((_first(root, "GM") or "1").strip())
    except ValueError as exc:
        raise ValueError("SGF 棋种字段无效。") from exc
    if gm == 1:
        game = "go"
    elif gm == 4:
        game = "gomoku"
    elif gm == 40:
        raise ValueError("当前版本仅支持无禁手五子棋（GM[4]），不支持连珠禁手 SGF（GM[40]）。")
    else:
        raise ValueError(f"不支持的 SGF 棋种（GM[{gm}]）。")
    size = _parse_size(_first(root, "SZ"), game)

    for props in nodes:
        if any(value.strip() for value in props.get("AB", ())) or any(
                value.strip() for value in props.get("AW", ())):
            raise ValueError("暂不支持含摆子（AB/AW）的 SGF 棋谱。")

    moves = []
    expected = "B"
    for props in nodes:
        for color in ("B", "W"):
            if color not in props:
                continue
            values = props[color]
            if len(values) != 1:
                raise ValueError(f"SGF {color} 属性必须只有一个着手。")
            if color != expected:
                raise ValueError("SGF 着手颜色顺序不符，可能包含让子或摆子。")
            expected = "W" if color == "B" else "B"
            moves.append(_parse_point(values[0], size, game))

    black, white = _first(root, "PB").strip(), _first(root, "PW").strip()
    title = _first(root, "GN").strip() or _first(root, "EV").strip()
    if not title:
        title = f"{black} vs {white}" if black and white else black

    komi = None
    if game == "go":
        raw_komi = _first(root, "KM").strip()
        if raw_komi:
            try:
                komi = float(raw_komi)
            except ValueError as exc:
                raise InvalidKomi("SGF 贴点字段无效。") from exc
            if not valid_komi(komi):
                raise InvalidKomi("SGF 贴点必须是 0 到 100 之间的数值。")

    return {
        "game": game,
        "size": size,
        "moves": moves,
        "title": title,
        "black": black,
        "white": white,
        "komi": komi,
        "result": _first(root, "RE").strip(),
        "date": _first(root, "DT").strip(),
    }


def to_record_moves(game, size, moves) -> list:
    """把连续 SGF 着手转换为棋习内部着手，必要时插入恢复对弈标记。"""
    output, states = [], replay(game, [], size)
    for move in moves:
        if game == "go" and states[-1].passes >= 2:
            output.append(RESUME)
            states.append(states[-1].play(RESUME))
        output.append(move)
        states.append(states[-1].play(move))
    return output


def _record_date(record) -> str:
    record_id = record.get("id")
    if isinstance(record_id, str) and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", record_id):
        return f"{record_id[:4]}-{record_id[4:6]}-{record_id[6:8]}"
    return date.today().isoformat()


def _record_result(record, game, size) -> str:
    meta = record.get("sgf")
    if isinstance(meta, dict) and isinstance(meta.get("result"), str) and meta["result"].strip():
        return meta["result"].strip()
    try:
        final = replay(game, record.get("moves", ()), size)[-1]
    except (TypeError, ValueError):
        return ""
    if game == "gomoku":
        if final.result is None:
            return ""
        return "0" if final.result == 0 else ("B+R" if final.result == 1 else "W+R")
    if not record.get("scored") or final.passes < 2:
        return ""
    komi = record.get("komi", KOMI)
    try:
        black, white = area_score(final.board, record.get("dead", ()), komi)
    except (TypeError, ValueError):
        return ""
    if black == white:
        return "0"
    return f"{'B' if black > white else 'W'}+{abs(black - white):g}"


def export_sgf(record) -> str:
    """把棋习棋谱的主线导出为 SGF；围棋 GM[1]，五子棋 GM[4]。"""
    if not isinstance(record, dict):
        raise ValueError("棋谱内容必须是对象。")
    game = record.get("game")
    if game not in ("go", "gomoku"):
        raise ValueError("仅支持导出围棋或五子棋棋谱为 SGF。")
    size = record.get("size", 19 if game == "go" else 9)
    allowed = (9, 19) if game == "go" else (9, 15)
    if type(size) is not int or size not in allowed:
        raise ValueError(f"不支持导出 {size} 路{'围棋' if game == 'go' else '五子棋'} SGF。")

    meta = record.get("sgf")
    meta = meta if isinstance(meta, dict) else {}
    player = record.get("player", 1)
    opponent = str(record.get("opponent") or "AI")
    if player == 1:
        black_name, white_name = "棋手", opponent
    else:
        black_name, white_name = opponent, "棋手"
    black_name = meta.get("black") or black_name
    white_name = meta.get("white") or white_name
    title = record.get("title") or f"棋习{'围棋' if game == 'go' else '五子棋'}（{size}路）"
    saved_date = meta.get("date") or _record_date(record)
    result = _record_result(record, game, size)

    parts = [
        f"(;FF[4]GM[{1 if game == 'go' else 4}]CA[UTF-8]AP[棋习]SZ[{size}]",
        f"RU[{'Chinese' if game == 'go' else 'Freestyle'}]",
    ]
    if game == "go":
        komi = record.get("komi", KOMI)
        if type(komi) not in (int, float):
            komi = KOMI
        parts.append(f"KM[{komi:g}]")
    parts.extend([
        f"PB[{_escape(black_name)}]",
        f"PW[{_escape(white_name)}]",
        f"GN[{_escape(title)}]",
        f"DT[{_escape(saved_date)}]",
    ])
    if result:
        parts.append(f"RE[{_escape(result)}]")

    turn = 1
    for move in record.get("moves", ()):
        if move == RESUME:
            continue
        color = "B" if turn == 1 else "W"
        turn = -turn
        if move == PASS:
            if game != "go":
                raise ValueError("五子棋棋谱不能包含停着。")
            parts.append(f";{color}[]")
        elif type(move) is int and 0 <= move < size * size:
            parts.append(f";{color}[{chr(ord('a') + move % size)}{chr(ord('a') + move // size)}]")
        else:
            raise ValueError(f"棋谱包含无效落子坐标：{move}")
    parts.append(")")
    return "".join(parts)
