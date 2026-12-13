"""五子棋可选禁手规则（三三、四四、长连、仅黑棋/双方禁手）单元测试。"""
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import desk as desk_module
from rules import Position, forbidden_mode, forbidden_reason, replay, rules_for
from web_desk import WebDesk
from tk_cleanup import close_tk


def make_board(size, blacks=(), whites=()):
    board = [0] * (size * size)
    for x, y in blacks:
        board[y * size + x] = 1
    for x, y in whites:
        board[y * size + x] = -1
    return tuple(board)


class GomokuRenjuTests(unittest.TestCase):
    def test_overline_forbidden_and_exact_five_priority(self):
        # 横向 5 子中留一空形成 6 连 -> 长连禁手
        board = make_board(15, blacks=[(4, 7), (5, 7), (6, 7), (8, 7), (9, 7)])
        self.assertEqual(forbidden_reason(board, 7 * 15 + 7, 15, 1), "长连禁手")

        # 横向长连但纵向恰好成五 -> 成五优先于禁手
        board_five = make_board(
            15,
            blacks=[(4, 7), (5, 7), (6, 7), (8, 7), (9, 7),
                    (7, 3), (7, 4), (7, 5), (7, 6)],
        )
        self.assertIsNone(forbidden_reason(board_five, 7 * 15 + 7, 15, 1))

    def test_double_four_forbidden(self):
        # 落 (7,7) 同时构成横向四和纵向四 -> 四四禁手
        board = make_board(
            15,
            blacks=[(4, 7), (5, 7), (6, 7), (7, 4), (7, 5), (7, 6)],
        )
        self.assertEqual(forbidden_reason(board, 7 * 15 + 7, 15, 1), "四四禁手")

        # 同一条线上的双四: ● _ ● [●] ● _ ●（落中间点形成两个独立恰好成五点）
        line_double_four = make_board(
            15,
            blacks=[(4, 7), (6, 7), (8, 7), (10, 7)],
        )
        self.assertEqual(forbidden_reason(line_double_four, 7 * 15 + 7, 15, 1), "四四禁手")

    def test_double_three_forbidden_and_false_three(self):
        # 落 (7,7) 同时构成横向活三与纵向活三 -> 三三禁手
        board = make_board(
            15,
            blacks=[(5, 7), (6, 7), (7, 5), (7, 6)],
        )
        self.assertEqual(forbidden_reason(board, 7 * 15 + 7, 15, 1), "三三禁手")

        # 一端被白子堵死（眠三而非活三）-> 非禁手
        blocked = make_board(
            15,
            blacks=[(5, 7), (6, 7), (7, 5), (7, 6)],
            whites=[(4, 7)],
        )
        self.assertIsNone(forbidden_reason(blocked, 7 * 15 + 7, 15, 1))

    def test_black_only_vs_both_sides_forbidden(self):
        # 白棋双三局面
        board = make_board(15, whites=[(5, 7), (6, 7), (7, 5), (7, 6)])
        pos_black_only = Position("gomoku", board, turn=-1, forbidden="black")
        # 仅黑棋禁手模式下，白棋可自由落子
        nxt = pos_black_only.play(7 * 15 + 7)
        self.assertEqual(nxt.board[7 * 15 + 7], -1)

        # 双方禁手模式下，白棋同样触发三三禁手拦截
        pos_both = Position("gomoku", board, turn=-1, forbidden="both")
        with self.assertRaises(ValueError) as ctx:
            pos_both.play(7 * 15 + 7)
        self.assertIn("白棋三三禁手", str(ctx.exception))
        self.assertNotIn(7 * 15 + 7, pos_both.legal_moves)

    def test_rules_naming_and_web_desk_roundtrip(self):
        self.assertEqual(rules_for("gomoku", 15, "off"), "freestyle-15")
        self.assertEqual(rules_for("gomoku", 15, "black"), "renju-15")
        self.assertEqual(rules_for("gomoku", 15, "both"), "renju-both-15")
        self.assertEqual(forbidden_mode("renju-both-15"), "both")
        self.assertEqual(forbidden_mode("renju-9"), "black")
        self.assertEqual(forbidden_mode("freestyle-15"), "off")

        with tempfile.TemporaryDirectory() as tmp:
            saves = Path(tmp) / "games"
            saves.mkdir()
            root = tk.Tk()
            self.root, self.app = root, None
            app = None
            try:
                with mock.patch.object(desk_module, "SAVES", saves):
                    app = WebDesk(root)
                    self.app = app
                    app.dispatch("newGame", {
                        "game": "gomoku15", "side": "执黑",
                        "opponent": "本地双人", "forbidden": "both",
                    })
                    self.assertEqual(app.record["rules"], "renju-both-15")
                    self.assertEqual(app.snapshot()["forbidden"], "both")

                    # 黑棋构双三并尝试落入禁手点 (7,7)
                    seq = [
                        5 * 15 + 7, 0,
                        6 * 15 + 7, 1,
                        7 * 15 + 5, 2,
                        7 * 15 + 6, 3,
                    ]
                    for pt in seq:
                        app.dispatch("place", {"point": pt})
                    before_len = len(app.record["moves"])
                    app.dispatch("place", {"point": 7 * 15 + 7})
                    self.assertEqual(len(app.record["moves"]), before_len)
                    self.assertIn("三三禁手", app.snapshot()["status"])
            finally:
                close_tk(self, "app", "root")

    def test_undo_limit_and_remaining_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            saves = Path(tmp) / "games"
            saves.mkdir()
            root = tk.Tk()
            self.root, self.app = root, None
            app = None
            try:
                with mock.patch.object(desk_module, "SAVES", saves):
                    app = WebDesk(root)
                    self.app = app
                    # 不允许悔棋
                    app.dispatch("newGame", {
                        "game": "gomoku15", "side": "执黑",
                        "opponent": "本地双人", "forbidden": "off", "undoLimit": 0,
                    })
                    app.dispatch("place", {"point": 7 * 15 + 7})
                    self.assertEqual(app.snapshot()["undoLimit"], 0)
                    self.assertFalse(app.snapshot()["canUndo"])
                    with self.assertRaises(ValueError):
                        app.dispatch("undo", {})

                    # 允许每局 3 次悔棋（本地双人每次撤 1 手）
                    app.dispatch("newGame", {
                        "game": "gomoku15", "side": "执黑",
                        "opponent": "本地双人", "forbidden": "off", "undoLimit": 3,
                    })
                    for i in range(4):
                        app.dispatch("place", {"point": i})
                    self.assertEqual(app.snapshot()["undoRemaining"], 3)
                    self.assertTrue(app.snapshot()["canUndo"])
                    for expected_rem in (2, 1, 0):
                        app.dispatch("undo", {})
                        snap = app.snapshot()
                        self.assertEqual(snap["undoRemaining"], expected_rem)
                    self.assertFalse(app.snapshot()["canUndo"])
                    with self.assertRaises(ValueError):
                        app.dispatch("undo", {})
            finally:
                close_tk(self, "app", "root")


if __name__ == "__main__":
    unittest.main()
