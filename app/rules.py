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


def rules_for(game, size):
    return f"freestyle-{size}" if game == "gomoku" else RULES[game]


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


@cache
def five_windows(size):
    return np.array([[(y+i*dy)*size+x+i*dx for i in range(5)]
                     for dx, dy in DIRECTIONS for y in range(size) for x in range(size)
                     if 0 <= x+4*dx < size and 0 <= y+4*dy < size])


def wins(state, color):
    if state.size == 15:
        indices = five_windows(state.size)
        lines = np.asarray(state.board, dtype=np.int8)[indices]
        four = lines.sum(axis=1, dtype=np.int8) == 4 * color
        return np.unique(indices[four][lines[four] == 0]).tolist()
    return [p for p in state.empty if line(state.board, p, color)]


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
    history: frozenset = field(default_factory=lambda: frozenset({(0,) * CELLS}))

    @property
    def size(self):
        return isqrt(len(self.board))

    @property
    def ended(self):
        return self.result is not None or self.passes >= 2

    def play(self, point):
        if type(point) is not int:
            raise ValueError("落子坐标须为整数")
        if point == RESUME and self.game == "go" and self.passes == 2:
            return Position(self.game, self.board, self.turn, history=self.history)
        if self.ended:
            raise ValueError("对局已经结束")
        if point == PASS and self.game == "go":
            return Position(self.game, self.board, -self.turn, self.passes + 1, history=self.history)
        if not 0 <= point < len(self.board) or self.board[point]:
            raise ValueError("请在空交叉点落子")
        pieces = list(self.board)
        pieces[point] = self.turn
        if self.game == "gomoku":
            board = tuple(pieces)
            winning = line(board, point, self.turn)
            result = self.turn if winning else (None if 0 in board else 0)
            return Position(self.game, board, -self.turn, result=result, winning=winning)
        for nb in neighbors(self.size)[point]:
            if pieces[nb] == -self.turn and not liberties(pieces, nb):
                for captured in group(pieces, nb)[0]:
                    pieces[captured] = 0
        if not liberties(pieces, point):
            raise ValueError("此处落子属于自杀")
        board = tuple(pieces)
        if board in self.history:
            raise ValueError("此处落子会重复历史局面")
        return Position(self.game, board, -self.turn, history=self.history | {board})

    @cached_property
    def empty(self):
        return [i for i, value in enumerate(self.board) if value == 0]


def replay(game, moves, size=None):
    if game not in RULES:
        raise ValueError("未知棋种")
    if size is None:
        size = 19 if game == "go" else N
    if type(size) is not int or size not in ((9, 19) if game == "go" else (9, 15)):
        raise ValueError("不支持该棋种的棋盘尺寸")
    board = (0,) * (size * size)
    states = [Position(game, board, history=frozenset({board}))]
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
