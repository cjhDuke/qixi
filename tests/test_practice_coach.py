import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from coach import practice_commentary, practice_reply
from rules import PASS, Position, replay


class NoSearch:
    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("战术应手不应调用搜索")


class GoEngine:
    def __init__(self, infos):
        self.infos, self.history = infos, None

    def analyze(self, history, visits, *, size):
        self.history = history
        return {"moveInfos": self.infos}


class PracticeCoachTests(unittest.TestCase):
    def test_white_immediate_win_and_both_sides_win_prefers_own_win(self):
        board = [0] * 81
        for point in (0, 1, 2, 3):
            board[point] = 1
        for point in (80, 79, 78, 77):
            board[point] = -1
        state = Position("gomoku", tuple(board), turn=-1, history=frozenset({tuple(board)}))
        # 轮到白方：黑方已有赢点 4，白方在 76 可成五。
        self.assertEqual(practice_reply(None, [], state, lambda: None), 76)

    def test_terminal_skips_search(self):
        state = replay("gomoku", [0, 10, 1, 11, 2, 12, 3, 13, 4])[-1]
        self.assertIsNone(practice_reply(None, [], state, lambda: None))

    def test_blocks_only_legal_immediate_win(self):
        state = Position()
        for point in (0, 80, 1, 79, 2, 78, 3):
            state = state.play(point)
        # 白方候选 4 堵住黑方立即连五；再提供 4 后应手不得仍走 4。
        after = state.play(4)
        reply = practice_reply(None, [0, 80, 1, 79, 2, 78, 3, 4], after, lambda: None)
        self.assertNotEqual(reply, 4)

    def test_go_filters_illegal_and_empty_candidates_and_preserves_pass_history(self):
        state = replay("go", [PASS, 40], size=9)[-1]
        engine = GoEngine([
            {"order": 0, "move": "E5"},  # 已占点，非法
            {"order": 1, "move": "not-a-point"},  # 格式错误
            {"order": 1, "move": "T9"},  # 19 路坐标不可折算到 9 路的下一行
            {"order": 2, "move": "A9"},
            {"order": 3, "move": "pass"},
        ])
        self.assertEqual(practice_reply(type("E", (), {"go": engine})(), [PASS, 40], state, lambda: None), 0)
        self.assertEqual(engine.history, [PASS, 40])
        self.assertIsNone(practice_reply(type("E", (), {"go": GoEngine([])})(), [], state, lambda: None))

    def test_commentary_identifies_missed_block(self):
        state = Position()
        for point in (0, 80, 1, 79, 2, 78, 3):
            state = state.play(point)
        text = practice_commentary(state, 10, 4)
        self.assertIn("漏挡", text)
        self.assertIn("E9", text)

    def test_commentary_reports_capture_count_and_point(self):
        # 9x9 围棋局面：黑棋 10 仅余 19 一气，白方应手 19 提子。
        board = [0] * 81
        for point in (1, 9, 11):
            board[point] = -1
        board[10] = 1
        start = Position("go", tuple(board), turn=1, history=frozenset({tuple(board)}))
        text = practice_commentary(start, 18, 19)
        self.assertIn("提走黑方 1 子", text)
        self.assertIn("B8", text)

    def test_winning_first_move_is_not_a_missed_block(self):
        state = replay("gomoku", [0, 80, 1, 79, 2, 78, 3, 77])[-1]
        text = practice_commentary(state, 4, None)
        self.assertIn("连五", text)
        self.assertNotIn("漏挡", text)

    def test_go_comparison_can_explain_the_available_capture(self):
        state = replay("go", [10, 1, 80, 9, 79, 11, 78], size=9)[-1]
        text = practice_commentary(state, 72, None, reference_move=19)
        self.assertIn("可在 B7 提走黑方 1 子", text)


if __name__ == "__main__":
    unittest.main()
