"""15 路五子棋在 Tk 备用界面的开局、棋谱及 AI 回归。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from tk_cleanup import close_tk


class DesktopGomoku15Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)

    def setUp(self):
        saves = tempfile.TemporaryDirectory(dir=PROJECT / "tests")
        self.addCleanup(saves.cleanup)
        self.saves = Path(saves.name)
        patcher = patch.object(desk, "SAVES", self.saves)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = desk.tk.Tk()
        self.root.withdraw()
        self.desk = desk.Desk(self.root, game="五子棋")
        self.addCleanup(close_tk, self, "desk", "root")
        self.root.update_idletasks()

    def test_15_line_record_reopens_and_replays_after_switching_to_9(self):
        app = self.desk
        app.opponent.set(desk.HUMAN)
        app.new_game()
        self.assertEqual((app.state.size, app.record["rules"]), (15, "freestyle-15"))
        app.place(224)
        app.place(210)
        saved = self.saves / (app.record["id"] + ".json")

        app.game_var.set("五子棋（9路）")
        app.new_game()
        self.assertEqual((app.state.size, app.record["rules"]), (9, "freestyle-9"))
        with patch.object(desk.filedialog, "askopenfilename", return_value=str(saved)):
            app.open_game()
        self.assertEqual(app.game_var.get(), "五子棋")
        self.assertEqual(app.state.size, 15)
        self.assertEqual(app.history(), [224, 210])

        app.navigate(-1)
        app.retry()
        app.place(209)
        self.assertEqual(app.history(), [224, 209])
        app.original()
        self.assertEqual(app.history(), [224, 210])

    def test_ai_opens_from_full_15_line_search_when_player_chooses_white(self):
        app = self.desk
        roots = []
        search = desk.searches

        def capture_search(*args, **kwargs):
            result = search(*args, **kwargs)
            roots.extend(result)
            return result

        self.enterContext(patch.object(desk, "searches", side_effect=capture_search))
        app.opponent.set("高级 · 第200轮")
        app.side.set("执白")
        app.new_game()
        deadline = time.monotonic() + 6
        while app.active and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(app.active)
        self.assertEqual(app.state.size, 15)
        self.assertEqual(len(roots), 1)
        self.assertEqual(set(roots[0].children), set(range(225)))
        self.assertEqual(app.history(), [desk.best(roots[0])])
        self.assertEqual(app.state.board[app.history()[0]], 1)
        self.assertEqual(app.state.turn, -1)


if __name__ == "__main__":
    unittest.main()
