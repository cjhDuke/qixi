"""AI 对弈、提示和复盘的统一开关。"""
import gc
import sys
import tempfile
import threading
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from coach import Lesson, practice_reply
from rules import replay
from web_desk import WebDesk


class ModelAnalysisToggleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root)
        self.addCleanup(self.close_web)

    def close_web(self):
        web = self.web
        web.close()
        self.web = self.root = None
        del web
        gc.collect()

    def apply(self, **changes):
        analysis = dict(self.web.model_analysis_enabled)
        analysis.update(changes)
        self.web.dispatch("setModelDebug", {"settings": deepcopy(self.web.model_debug_settings),
                                            "analysis": analysis})

    def publish(self):
        result = self.web.results.get(timeout=8)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def test_invalid_switch_rejects_entire_update(self):
        before = self.web.snapshot()["modelDebug"]
        settings = deepcopy(before["settings"])
        settings["go"]["visits"] = 100
        for value in ({"go": False}, {"go": 0, "gomoku": True}, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.web.dispatch("setModelDebug", {"settings": settings, "analysis": value})
        after = self.web.snapshot()["modelDebug"]
        self.assertEqual(after["settings"], before["settings"])
        self.assertEqual(after["analysisEnabled"], before["analysisEnabled"])

    def test_go_off_stops_hint_review_and_automatic_play(self):
        self.apply(go=False)
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "KataGo"})
        with patch.object(self.web.engines.go, "analyze") as analyze:
            self.web.dispatch("hint", {})
            self.publish()
            self.assertIn("模型分析已关闭", self.web.snapshot()["notes"])
            self.web.dispatch("place", {"point": 0})
            self.assertFalse(self.web.active)
            self.assertEqual(self.web.history(), [0])
            self.assertEqual(self.web.snapshot()["curve"], [])
            self.web.dispatch("analyze", {})
            self.publish()
            analyze.assert_not_called()
            self.assertIn("模型分析已关闭", self.web.snapshot()["status"])

    def test_gomoku_off_retains_rule_hints_without_loading_model(self):
        self.apply(gomoku=False)
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": "本地双人"})
        with patch.object(self.web.engines, "gomoku", side_effect=AssertionError("unexpected model")) as model:
            for point in (0, 80, 1, 79, 2, 78, 3):
                self.web.dispatch("place", {"point": point})
            self.web.dispatch("hint", {})
            self.publish()
            self.assertEqual(self.web.card.pv, [4])
            self.assertIn("对手", self.web.snapshot()["notes"])
            self.web.dispatch("place", {"point": 70})  # Miss the unique block.
            self.web.dispatch("analyze", {})
            self.publish()
            self.assertTrue(any(card.pv == [4] for card in self.web.cards))
            self.assertEqual(self.web.snapshot()["curve"], [])
            self.assertEqual(self.web.snapshot()["candidates"], [])
            model.assert_not_called()
        self.assertTrue(self.web.model_analysis_enabled["go"])

    def test_disabling_clears_old_analysis_but_keeps_moves(self):
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": "本地双人"})
        self.web.dispatch("place", {"point": 40})
        old_moves = self.web.history()
        self.web.cards = [Lesson(0, 1, "old", (), [41], "old")]
        self.web.card = self.web.cards[0]
        self.web.stage, self.web.lesson_index = 2, 0
        self.web.review_curve = [{"ply": 1, "winrate": 0.7}]
        self.web.review_candidates = {0: [{"point": 41, "weight": 0.7}]}
        self.apply(gomoku=False)
        snapshot = self.web.snapshot()
        self.assertEqual(self.web.history(), old_moves)
        self.assertEqual((snapshot["lessons"], snapshot["curve"], snapshot["candidates"]), ([], [], []))
        self.assertIsNone(self.web.card)

    def test_queued_old_move_is_discarded_and_new_weight_resumes_same_game(self):
        from pathlib import Path
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "KataGo"})
        game_id = self.web.record["id"]
        selected = desk.GO_CUSTOM_PREFIX + "fixture.bin"
        model_path = Path("fixture.bin")
        reply = {"rootInfo": {"visits": 4, "winrate": 0.6},
                 "moveInfos": [{"order": 0, "move": "D4", "visits": 4, "winrate": 0.5}]}
        with patch.object(self.web.engines.go, "analyze", return_value=reply) as analyze, \
             patch.object(self.web.engines.go, "interrupt") as interrupt, \
             patch.object(self.web.engines, "custom_models", side_effect=lambda game: [selected] if game == "go" else []), \
             patch.object(self.web.engines, "go_model", return_value=(model_path, "new-version")):
            self.web.dispatch("place", {"point": 0})
            queued = self.web.results.get(timeout=8)
            cancelled = analyze.call_args.kwargs["cancelled"]
            self.web.dispatch("toggleModelAnalysis", {})
            self.assertTrue(cancelled())
            interrupt.assert_called_once()
            self.assertFalse(self.web.active)
            self.web.results.put(queued)
            self.root.after_cancel(self.web.poll_id)
            self.web.poll()
            self.assertEqual(self.web.history(), [0])
            weights = dict(self.web.model_debug_weights, go=selected)
            self.web.dispatch("setModelDebug", {"settings": self.web.model_debug_settings, "weights": weights})
            self.assertFalse(self.web.active)
            self.assertEqual(self.web.record["id"], game_id)
            self.web.dispatch("toggleModelAnalysis", {})
            self.publish()
            self.assertEqual(analyze.call_args.kwargs["model_path"], model_path)
            self.assertEqual(self.web.record["id"], game_id)
            self.assertEqual(self.web.history(), [0, desk.go_point("D4", 9)])
            self.assertEqual((self.web.record["opponent"], self.web.record["model"]), (selected, "new-version"))
            with patch.object(desk, "lessons", return_value=[]) as hint:
                self.web.dispatch("hint", {})
                self.publish()
                self.assertEqual(hint.call_args.kwargs["go_model_path"], model_path)

    def test_can_stop_analysis_while_worker_is_busy(self):
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "本地双人"})
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def wait_for_release(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("测试任务未释放")
            self.assertTrue(args[6]())  # Captured ticket has been invalidated.
            return []

        with patch.object(desk, "lessons", side_effect=wait_for_release):
            self.web.dispatch("hint", {})
            self.assertTrue(started.wait(5))
            self.apply(gomoku=False)
            self.assertTrue(self.web.active)
            self.apply(go=False)
            self.assertFalse(self.web.active)
            self.assertFalse(self.web.model_analysis_enabled["go"])
            release.set()
            self.publish()
        self.assertIsNone(self.web.snapshot()["modelDebug"]["analysisBusyGame"])

    def test_rule_only_practice_does_not_call_model(self):
        state = replay("gomoku", [0, 80, 1, 79, 2, 78, 3], 9)[-1]
        self.assertEqual(practice_reply(None, [], state, lambda: self.fail("model used"), use_model=False), 4)
        go = replay("go", [], 9)[-1]
        self.assertIsNone(practice_reply(None, [], go, lambda: None, use_model=False))


class TkModelAnalysisControlsTests(unittest.TestCase):
    def test_native_dialog_applies_both_switches(self):
        gc.collect()
        with tempfile.TemporaryDirectory(dir=PROJECT / "tests") as folder, \
             patch.object(desk, "SAVES", Path(folder) / "games"), \
             patch.object(desk.messagebox, "showerror") as error:
            root = desk.tk.Tk()
            root.withdraw()
            app = desk.Desk(root)
            try:
                root.update_idletasks()
                app.show_model_debug()

                def children(widget):
                    yield widget
                    for child in widget.winfo_children():
                        yield from children(child)

                widgets = list(children(app.model_debug_dialog))
                toggles = [widget for widget in widgets if isinstance(widget, desk.ttk.Checkbutton)]
                self.assertEqual({widget.cget("text") for widget in toggles},
                                 {"围棋启用 AI", "五子棋启用 AI"})
                for toggle in toggles:
                    toggle.invoke()
                apply_button = next(widget for widget in widgets if isinstance(widget, desk.ttk.Button)
                                    and widget.cget("text") == "应用")
                apply_button.invoke()
                error.assert_not_called()
                self.assertEqual(app.model_analysis_enabled, {"go": False, "gomoku": False})
                root.update_idletasks()
            finally:
                app.close()
        gc.collect()


if __name__ == "__main__":
    unittest.main()
