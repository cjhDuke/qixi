"""交叉点从左上逐行编号。五子棋固定 9 路，围棋支持 19 路与 9 路。"""
from dataclasses import dataclass, field
from functools import cache, cached_property
from math import isqrt

import numpy as np

N = 9
CELLS = N * N
PASS = -1
RESUME = -2
RULES = {"gomoku": "freestyle-9", "go": "chinese-ogs"}
KOMI = 7.5
DIRECTIONS = ((1, 0), (0, 1), (1, 1), (1, -1))
GTP_COLUMNS = "ABCDEFGHJKLMNOPQRST"
_INITIAL_HISTORY = frozenset({(0,) * CELLS})


def _initial_history():
    return _INITIAL_HISTORY


def valid_komi(value):
    return type(value) in (int, float) and 0 <= value <= 100


@cache
def neighbors(size):
    return tuple(tuple(y * size + x for x, y in (
        (i % size - 1, i // size), (i % size + 1, i // size),
        (i % size, i // size - 1), (i % size, i // size + 1))
        if 0 <= x < size and 0 <= y < size) for i in range(size * size))


def label(point, size=N):
    if point == PASS:
        return "停着"
    return GTP_COLUMNS[point % size] + str(size - point // size)


def normalize_forbidden(forbidden):
    if forbidden in ("both", "renju-both"):
        return "both"
    if forbidden is True or forbidden in ("black", "renju"):
        return "black"
    return "off"


def rules_for(game, size, forbidden=False):
    if game == "gomoku":
        mode = normalize_forbidden(forbidden)
        if mode == "both":
            return f"renju-both-{size}"
        if mode == "black":
            return f"renju-{size}"
        return f"freestyle-{size}"
    return RULES[game]


def forbidden_mode(rules):
    if not isinstance(rules, str):
        return "off"
    if rules.startswith("renju-both-"):
        return "both"
    if rules.startswith("renju-"):
        return "black"
    return "off"


def is_forbidden_rules(rules):
    return forbidden_mode(rules) != "off"


def applies_forbidden(forbidden, color):
    mode = normalize_forbidden(forbidden)
    return mode == "both" or (mode == "black" and color == 1)


def _line_length(board, point, dx, dy, size, color):
    total = 1
    x0, y0 = point % size, point // size
    for sign in (-1, 1):
        x, y = x0 + sign * dx, y0 + sign * dy
        while 0 <= x < size and 0 <= y < size and board[y * size + x] == color:
            total += 1
            x += sign * dx
            y += sign * dy
    return total


def _dir_five_points(sim_board, point, dx, dy, size, color):
    """返回该方向上距离 point 不超过 4 格、落子后能恰好成五的所有空点及步进偏移。"""
    x0, y0 = point % size, point // size
    pts = []
    for step in range(-4, 5):
        if step == 0:
            continue
        x, y = x0 + step * dx, y0 + step * dy
        if 0 <= x < size and 0 <= y < size:
            q = y * size + x
            if sim_board[q] == 0:
                test = list(sim_board)
                test[q] = color
                if _line_length(test, q, dx, dy, size, color) == 5:
                    pts.append((step, q))
    return pts


def _is_open_four_pair(sim_board, point, dx, dy, size, color, five_pts):
    """判断两个成五点是否构成同一个标准活四（中间 4 格全为同色子且跨度恰好为 5）。"""
    if len(five_pts) != 2:
        return False
    (s1, _), (s2, _) = sorted(five_pts)
    if s2 - s1 != 5:
        return False
    x0, y0 = point % size, point // size
    for step in range(s1 + 1, s2):
        x, y = x0 + step * dx, y0 + step * dy
        if sim_board[y * size + x] != color:
            return False
    return True


def forbidden_reason(board, point, size=None, color=1):
    if size is None:
        size = isqrt(len(board))
    if board[point] != 0:
        return None

    pieces = list(board)
    pieces[point] = color
    sim_board = tuple(pieces)

    lengths = [_line_length(sim_board, point, dx, dy, size, color) for dx, dy in DIRECTIONS]
    if any(length == 5 for length in lengths):
        return None
    if any(length > 5 for length in lengths):
        return "长连禁手"

    four_count = 0
    for dx, dy in DIRECTIONS:
        five_pts = _dir_five_points(sim_board, point, dx, dy, size, color)
        if len(five_pts) == 1:
            four_count += 1
        elif len(five_pts) >= 2:
            if _is_open_four_pair(sim_board, point, dx, dy, size, color, five_pts):
                four_count += 1
            else:
                four_count += 2
    if four_count >= 2:
        return "四四禁手"

    three_count = 0
    x0, y0 = point % size, point // size
    for dx, dy in DIRECTIONS:
        has_true_three = False
        for step in range(-4, 5):
            if step == 0:
                continue
            x, y = x0 + step * dx, y0 + step * dy
            if not (0 <= x < size and 0 <= y < size):
                continue
            q = y * size + x
            if sim_board[q] != 0:
                continue
            test_pieces = list(sim_board)
            test_pieces[q] = color
            test_board = tuple(test_pieces)
            if _line_length(test_board, q, dx, dy, size, color) >= 5:
                continue
            five_pts = _dir_five_points(test_board, q, dx, dy, size, color)
            if _is_open_four_pair(test_board, q, dx, dy, size, color, five_pts):
                if forbidden_reason(sim_board, q, size, color) is None:
                    has_true_three = True
                    break
        if has_true_three:
            three_count += 1
    if three_count >= 2:
        return "三三禁手"

    return None


def line(board, point, color):
    size = isqrt(len(board))
    for dx, dy in DIRECTIONS:
        points = [point]
        for sign in (-1, 1):
            x, y = point % size + sign * dx, point // size + sign * dy
            while 0 <= x < size and 0 <= y < size and board[y * size + x] == color:
                points.append(y * size + x)
                x += sign * dx
                y += sign * dy
        if len(points) >= 5:
            return tuple(points)
    return ()


def _five_length(board, point, color):
    """Return the first direction's contiguous run length when it reaches five."""
    size = isqrt(len(board))
    x0, y0 = point % size, point // size
    for dx, dy in DIRECTIONS:
        count = 1
        for sign in (-1, 1):
            x, y = x0 + sign * dx, y0 + sign * dy
            while 0 <= x < size and 0 <= y < size and board[y * size + x] == color:
                count += 1
                x += sign * dx
                y += sign * dy
        if count >= 5:
            return count
    return 0


@cache
def five_windows(size):
    return np.array([[(y+i*dy)*size+x+i*dx for i in range(5)]
                     for dx, dy in DIRECTIONS for y in range(size) for x in range(size)
                     if 0 <= x+4*dx < size and 0 <= y+4*dy < size])


def wins(state, color):
    restricted = state.game == "gomoku" and applies_forbidden(state.forbidden, color)
    if state.size == 15 and not restricted:
        indices = five_windows(state.size)
        lines = np.asarray(state.board, dtype=np.int8)[indices]
        four = lines.sum(axis=1, dtype=np.int8) == 4 * color
        return np.unique(indices[four][lines[four] == 0]).tolist()
    res = [p for p in state.empty if line(state.board, p, color)]
    if restricted:
        res = [p for p in res if len(line(state.board, p, color)) == 5]
    return res


def group(board, point):
    color = board[point]
    stones, boundary, pending = {point}, set(), [point]
    adjacent = neighbors(isqrt(len(board)))
    while pending:
        for nb in adjacent[pending.pop()]:
            if board[nb] != color:
                boundary.add(nb)
            elif nb not in stones:
                stones.add(nb)
                pending.append(nb)
    return stones, boundary


def liberties(board, point):
    return {p for p in group(board, point)[1] if board[p] == 0}


@dataclass(frozen=True)
class Position:
    game: str = "gomoku"
    board: tuple = (0,) * CELLS
    turn: int = 1
    passes: int = 0
    result: int | None = None
    winning: tuple = ()
    history: frozenset = field(default_factory=_initial_history)
    forbidden: bool | str = False

    @property
    def size(self):
        return isqrt(len(self.board))

    @property
    def ended(self):
        return self.result is not None or self.passes >= 2

    def play(self, point, *, record_winning=True):
        if type(point) is not int:
            raise ValueError("落子坐标须为整数")
        if point == RESUME and self.game == "go" and self.passes == 2:
            return Position(self.game, self.board, self.turn, history=self.history, forbidden=self.forbidden)
        if self.ended:
            raise ValueError("对局已经结束")
        if point == PASS and self.game == "go":
            return Position(self.game, self.board, -self.turn, self.passes + 1, history=self.history, forbidden=self.forbidden)
        if not 0 <= point < len(self.board) or self.board[point]:
            raise ValueError("请在空交叉点落子")
        if self.game == "gomoku" and applies_forbidden(self.forbidden, self.turn):
            reason = forbidden_reason(self.board, point, self.size, self.turn)
            if reason is not None:
                side_name = "黑棋" if self.turn == 1 else "白棋"
                raise ValueError(f"此处为{side_name}{reason}，不能落子")
        pieces = list(self.board)
        pieces[point] = self.turn
        if self.game == "gomoku":
            board = tuple(pieces)
            winning_length = _five_length(board, point, self.turn)
            winning = (line(board, point, self.turn)
                       if winning_length and record_winning else ())
            is_overline = winning_length > 5
            if applies_forbidden(self.forbidden, self.turn) and is_overline:
                result = None
            else:
                result = self.turn if winning_length else (None if 0 in board else 0)
            return Position(self.game, board, -self.turn, result=result, winning=winning, forbidden=self.forbidden)
        for nb in neighbors(self.size)[point]:
            if pieces[nb] == -self.turn and not liberties(pieces, nb):
                for captured in group(pieces, nb)[0]:
                    pieces[captured] = 0
        if not liberties(pieces, point):
            raise ValueError("此处落子属于自杀")
        board = tuple(pieces)
        if board in self.history:
            raise ValueError("此处落子会重复历史局面")
        return Position(self.game, board, -self.turn, history=self.history | {board}, forbidden=self.forbidden)

    @cached_property
    def empty(self):
        return [i for i, value in enumerate(self.board) if value == 0]

    @cached_property
    def legal_moves(self):
        if self.game == "gomoku" and applies_forbidden(self.forbidden, self.turn):
            return [p for p in self.empty if forbidden_reason(self.board, p, self.size, self.turn) is None]
        return self.empty


def from_stones(game, size, black_stones, white_stones, *, turn=1, forbidden=False) -> Position:
    if game not in ("go", "gomoku"):
        raise ValueError("未知棋种")
    if turn not in (1, -1):
        raise ValueError("当前执子方必须为 1 或 -1")
    if not isinstance(size, int) or size <= 0:
        raise ValueError("棋盘尺寸必须为正整数")
    total_cells = size * size
    board = [0] * total_cells
    seen = set()
    for p in black_stones:
        if not isinstance(p, int) or not (0 <= p < total_cells):
            raise ValueError("棋子点位越界")
        if p in seen:
            raise ValueError("点位重复")
        seen.add(p)
        board[p] = 1
    for p in white_stones:
        if not isinstance(p, int) or not (0 <= p < total_cells):
            raise ValueError("棋子点位越界")
        if p in seen:
            raise ValueError("点位重复")
        seen.add(p)
        board[p] = -1
    board_tuple = tuple(board)
    forbidden_val = normalize_forbidden(forbidden) if game == "gomoku" else "off"
    return Position(
        game=game,
        board=board_tuple,
        turn=turn,
        passes=0,
        result=None,
        winning=(),
        history=frozenset({board_tuple}),
        forbidden=forbidden_val
    )


def replay_from(start: Position, moves) -> list[Position]:
    states = [start]
    for m in moves:
        if m == RESUME:
            states.append(states[-1])
        else:
            states.append(states[-1].play(m))
    return states


def replay(game, moves, size=None, forbidden=False):
    if game not in RULES:
        raise ValueError("未知棋种")
    if size is None:
        size = 19 if game == "go" else N
    if type(size) is not int or size not in ((9, 19) if game == "go" else (9, 15)):
        raise ValueError("不支持该棋种的棋盘尺寸")
    board = (0,) * (size * size)
    states = [Position(game, board, history=frozenset({board}), forbidden=forbidden)]
    for point in moves:
        states.append(states[-1].play(point))
    return states


def area_score(board, dead=(), komi=KOMI):
    pieces = list(board)
    for point in dead:
        pieces[point] = 0
    black, white = pieces.count(1), pieces.count(-1)
    visited = set()
    for point, color in enumerate(pieces):
        if color == 0 and point not in visited:
            region, boundary = group(pieces, point)
            visited.update(region)
            owners = {pieces[p] for p in boundary}
            if owners == {1}:
                black += len(region)
            elif owners == {-1}:
                white += len(region)
    return black, white + komi
