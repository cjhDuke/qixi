"""Web 复盘应从手动选择和分析结果进入关键手。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from coach import Lesson
from web_desk import WebDesk


class WebReviewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(WebDesk, "save"))
        self.root = desk.tk.Tk()
        self.published = []
        self.web = WebDesk(self.root, lambda: self.published.append(self.web.snapshot()))
        self.addCleanup(self.web.close)
        self.web.record.update(game="gomoku", size=15, rules="freestyle-15",
                               opponent=desk.HUMAN, moves=[112, 113, 127])
        self.web.dispatch("review", {})
        self.lesson = Lesson(2, 1.0, "先观察黑棋的连线。", (112,), [128], "参考变化")

    def test_selecting_a_key_move_replays_the_position_before_it(self):
        self.web.cards = [self.lesson]
        self.web.dispatch("lesson", {"index": 0})

        state = self.published[-1]
        self.assertEqual((state["moves"], state["total"], state["selectedLesson"]), (2, 3, 0))
        self.assertEqual(state["board"][127], 0)
        self.assertEqual(state["notes"], "先观察黑棋的连线。")

    def test_completed_analysis_publishes_the_first_key_move(self):
        with patch.object(desk, "lessons", return_value=[self.lesson]):
            self.web.dispatch("analyze", {})
            result = self.web.results.get(timeout=5)
            self.web.results.put(result)

        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

        state = self.published[-1]
        self.assertFalse(state["busy"])
        self.assertEqual(state["lessons"], [{"index": 0, "ply": 3, "position": "H7"}])
        self.assertEqual((state["moves"], state["selectedLesson"]), (2, 0))
