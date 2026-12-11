"""复盘候选变化和对局提示的回归测试。"""
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import coach
import desk
from az import Node
from coach import Lesson, position_variations, variation_preview
from rules import PASS, replay
from web_desk import WebDesk


class VariationAnalysisTests(unittest.TestCase):
    def test_go_candidates_keep_separate_lines_and_current_player_winrates(self):
        state = replay("go", [40], 9)[-1]
        engines = Mock()
        engines.go.analyze.return_value = {"moveInfos": [
            {"order": 0, "move": "A9", "winrate": 0.7, "pv": ["A9", "B9", "pass", "A8"]},
            {"order": 1, "move": "C9", "winrate": 0.4, "pv": ["C9", "D9"]},
        ]}
        options = position_variations(engines, state, [40])
        self.assertEqual([item["point"] for item in options], [0, 2])
        self.assertEqual([item["winrate"] for item in options], [0.3, 0.6])
        self.assertEqual(options[0]["pv"], [0, 1, PASS, 9])
        self.assertEqual(options[1]["pv"], [2, 3])
        self.assertEqual(state.board[0], 0)

    def test_gomoku_candidates_use_each_child_search_value(self):
        state = replay("gomoku", [], 9)[-1]
        root = Node()
        root.children[40] = Node(prior=0.7, count=8)
        root.children[41] = Node(prior=0.3, count=2)
        first = Node(count=10, total=4)
        first.children[30] = Node(count=1)
        second = Node(count=10, total=-2)
        second.children[31] = Node(count=1)
        with patch.object(coach, "searches", side_effect=[[root], [first, second], [Node(), Node()]]):
            options = position_variations(Mock(), state, [], net=object(), top_k=2)
        self.assertEqual([item["point"] for item in options], [41, 40])
        self.assertEqual([item["winrate"] for item in options], [0.6, 0.3])
        self.assertEqual([item["pv"] for item in options], [[41, 31], [40, 30]])

    def test_preview_applies_captures_and_counts_passes(self):
        state = replay("go", [1, 0], 9)[-1]
        preview = variation_preview(state, [9, 18])
        self.assertEqual(preview["board"][0], 0)
        self.assertEqual(preview["movePoints"], [9, 18])
        self.assertEqual(state.board[0], -1)
        passed = variation_preview(state, [PASS, 9])
        self.assertEqual(passed["movePoints"], [None, 9])
        self.assertEqual(passed["sequence"], ["停着", "A8"])

    def test_forced_gomoku_move_still_compares_other_legal_choices(self):
        state = replay("gomoku", [112, 0, 113, 1, 114, 2, 115, 3], 15)[-1]
        root = Node()
        root.children[116] = Node(prior=1, count=20)
        alternative = Node(count=10, total=8)
        alternative.children[4] = Node(count=1)
        with patch.object(coach, "searches", side_effect=[[root], [alternative]]), \
             patch.object(coach, "eval_gomoku_policy", return_value=[{"point": 116}, {"point": 100}]) as policy:
            options = position_variations(Mock(), state, [], net=object(), top_k=2)
        self.assertEqual([item["point"] for item in options], [116, 100])
        self.assertEqual([item["winrate"] for item in options], [1.0, 0.1])
        self.assertEqual(options[1]["pv"], [100, 4])
        self.assertFalse(policy.call_args.kwargs["tactical"])

    def test_gomoku_review_streams_curve_in_chunks(self):
        moves = [0, 80, 2, 78, 4, 76, 6, 74, 8, 72]
        events = []
        with patch.object(coach, "gomoku_lesson", return_value=None), \
             patch.object(coach, "_batch_gomoku_winrates",
                          side_effect=lambda net, states, cancelled=None:
                          [0.1 + 0.01 * i for i in range(len(states))]):
            cards, curve, candidates = coach.analyze_review(
                Mock(), "gomoku", moves, 0, trial=object(), progress=events.append)
        self.assertEqual(cards, [])
        self.assertEqual(candidates, {})
        self.assertEqual([len(event) for event in events], [8, 3])
        flattened = [point for event in events for point in event]
        self.assertEqual([point["ply"] for point in flattened], list(range(11)))
        self.assertEqual(curve, flattened)

    def test_go_review_reports_curve_while_lessons_are_analyzed(self):
        moves = [40, 41, 42, 43]
        events = []

        def fake_lesson(engine, states, recorded, ply, actual, cache, model_path=None, cancelled=None):
            cache.setdefault(ply, {"rootInfo": {"winrate": 0.4 + ply * 0.05}, "moveInfos": []})
            if ply + 1 < len(states):
                cache.setdefault(ply + 1, {"rootInfo": {"winrate": 0.4 + (ply + 1) * 0.05},
                                           "moveInfos": []})
            return None

        with patch.object(coach, "go_lesson", side_effect=fake_lesson):
            cards, curve, _ = coach.analyze_review(Mock(), "go", moves, 0, progress=events.append)
        self.assertEqual(cards, [])
        self.assertGreaterEqual(len(events), 2)
        self.assertEqual([point["ply"] for point in curve], [0, 1, 2, 3, 4])
        self.assertAlmostEqual(curve[-1]["winrate"], 0.6)


class WebVariationTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.root = desk.tk.Tk()
        self.published = []
        self.web = WebDesk(self.root, lambda: self.published.append(self.web.snapshot()))
        self.addCleanup(self.web.close)
        self.web.record.update(game="gomoku", size=15, rules="freestyle-15", opponent=desk.HUMAN,
                               moves=[112, 113, 127])
        self.web.dispatch("review", {})
        self.options = [
            {"point": 32, "winrate": 0.64, "pv": [32, 23]},
            {"point": 22, "winrate": 0.51, "pv": [22, 21]},
        ]

    def finish_job(self):
        result = self.web.results.get(timeout=5)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def start_analysis(self):
        with patch.object(self.web, "analysis_override", return_value=object()), \
             patch.object(coach, "position_variations", return_value=self.options):
            self.web.dispatch("analyzeVariations", {})
            self.finish_job()

    def test_switching_variations_only_changes_preview(self):
        original = deepcopy(self.web.record)
        original_board = self.web.snapshot()["board"]
        self.start_analysis()
        data = self.web.snapshot()["variationReview"]
        self.assertEqual([item["winrate"] for item in data["options"]], [0.64, 0.51])
        # 白方行棋时引擎给出的是白方胜率，棋盘和列表统一换算成黑方胜率。
        self.assertEqual(data["color"], -1)
        self.assertEqual([item["blackWinrate"] for item in data["options"]], [0.36, 0.49])
        self.assertIsNone(data["preview"])
        self.web.dispatch("selectVariation", {"index": 0})
        first = self.web.snapshot()["variationReview"]["preview"]
        self.assertEqual(first["movePoints"], [32, 23])
        self.assertEqual(first["board"][32], -1)
        self.web.dispatch("selectVariation", {"index": 1})
        second = self.web.snapshot()["variationReview"]["preview"]
        self.assertEqual(second["movePoints"], [22, 21])
        self.assertEqual(second["board"][32], 0)
        self.assertEqual(self.web.snapshot()["board"], original_board)
        self.assertEqual(self.web.record, original)
        self.web.dispatch("selectVariation", {"index": None})
        self.assertIsNone(self.web.snapshot()["variationReview"]["preview"])
        with self.assertRaises(ValueError):
            self.web.dispatch("selectVariation", {"index": 99})

    def test_navigation_discards_late_analysis_and_old_choices(self):
        with patch.object(self.web, "analysis_override", return_value=object()), \
             patch.object(coach, "position_variations", return_value=self.options):
            self.web.dispatch("analyzeVariations", {})
            result = self.web.results.get(timeout=5)
        self.web.dispatch("previous", {})
        self.web.results.put(result)
        self.finish_job()
        self.assertEqual(self.web.snapshot()["variationReview"]["options"], [])
        with self.assertRaises(ValueError):
            self.web.dispatch("selectVariation", {"index": 0})

    def test_returning_to_same_position_does_not_reopen_preview(self):
        self.start_analysis()
        self.web.dispatch("selectVariation", {"index": 0})
        self.web.dispatch("previous", {})
        self.web.dispatch("next", {})
        data = self.web.snapshot()["variationReview"]
        self.assertEqual(len(data["options"]), 2)
        self.assertIsNone(data["selected"])
        self.assertIsNone(data["preview"])

    def test_options_include_cached_previews_and_respect_the_display_count(self):
        original = deepcopy(self.web.record)
        self.start_analysis()
        data = self.web.snapshot()["variationReview"]
        self.assertEqual(data["count"], 6)
        self.assertEqual([item["preview"]["movePoints"] for item in data["options"]], [[32, 23], [22, 21]])
        self.assertIs(self.web.snapshot()["variationReview"]["options"][0]["preview"],
                      self.web.snapshot()["variationReview"]["options"][0]["preview"])
        self.web.dispatch("selectVariation", {"index": 1})
        self.web.dispatch("setVariationCount", {"count": 1})
        data = self.web.snapshot()["variationReview"]
        self.assertEqual([item["point"] for item in data["options"]], [32])
        self.assertIsNone(data["selected"])
        self.assertIsNone(data["preview"])
        self.web.dispatch("setVariationCount", {"count": 6})
        self.assertEqual(len(self.web.snapshot()["variationReview"]["options"]), 2)
        for invalid in (0, 7, True, 2.0, "2"):
            with self.assertRaises(ValueError):
                self.web.dispatch("setVariationCount", {"count": invalid})
        self.assertEqual(self.web.record, original)

    def test_tk_count_clears_hover_and_survives_position_changes(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.record.update(game="gomoku", size=9, rules="freestyle-9", opponent=desk.HUMAN,
                          moves=[40, 41])
        app.mode, app.cursor = "review", 2
        app.update_board()
        app.variation_key = app.current_variation_key()
        app.variation_options = [{"point": 30, "winrate": 0.6, "pv": [30, 31]},
                                 {"point": 32, "winrate": 0.5, "pv": [32, 33]}]
        app.select_variation(1)
        app.variation_hover = 1
        app.set_variation_count(1)
        self.assertEqual(app.variation_count, 1)
        self.assertIsNone(app.variation_selected)
        self.assertIsNone(app.variation_hover)
        self.assertEqual(len(app.variation_snapshot()["options"]), 1)
        app.set_variation_count(2)
        app.select_variation(1)
        app.navigate(-1)
        self.assertIsNone(app.variation_selected)
        self.assertEqual(app.variation_count, 2)

    def test_immersive_tk_hides_the_side_panel_and_restores_outside_play(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.record.update(game="gomoku", size=9, rules="freestyle-9", opponent=desk.HUMAN,
                          moves=[40, 41])
        app.mode, app.cursor = "play", 2
        app.update_board()
        app.toggle_immersive()
        self.assertTrue(app.immersive)
        self.assertEqual(app.side_panel.winfo_manager(), "")
        app.mode = "review"
        app.update_board()
        self.assertFalse(app.immersive)
        self.assertEqual(app.side_panel.winfo_manager(), "grid")

    def test_disabled_model_does_not_start_variation_analysis(self):
        self.web.model_analysis_enabled["gomoku"] = False
        self.assertFalse(self.web.snapshot()["variationReview"]["canAnalyze"])
        with self.assertRaises(ValueError):
            self.web.dispatch("analyzeVariations", {})

    def test_disabling_and_reenabling_discards_old_variations(self):
        self.start_analysis()
        self.assertEqual(len(self.web.snapshot()["variationReview"]["options"]), 2)
        switches = dict(self.web.model_analysis_enabled)
        switches["gomoku"] = False
        self.web.dispatch("setModelDebug", {"settings": deepcopy(self.web.model_debug_settings), "analysis": switches})
        switches["gomoku"] = True
        self.web.dispatch("setModelDebug", {"settings": deepcopy(self.web.model_debug_settings), "analysis": switches})
        self.assertEqual(self.web.snapshot()["variationReview"]["options"], [])

    def test_live_coach_only_marks_and_describes_the_current_move(self):
        self.web.dispatch("play", {})
        self.web.card = Lesson(3, 0, "观察局面。", (30, 31), [30, 31], "建议")
        self.web.stage = 2
        self.web.dispatch("hint", {})
        state = self.web.snapshot()
        self.assertEqual(state["pv"], [30])
        self.assertIn(30, state["marks"])
        self.assertNotIn(31, state["marks"])
        self.assertIn("推荐落点：A13", state["notes"])
        self.assertNotIn("B13", state["notes"])

    def test_branch_coach_only_shows_the_current_move(self):
        self.web.record["branches"] = [{"ply": 2, "moves": [129]}]
        self.web.mode, self.web.branch = "branch", 0
        self.web.update_board()
        self.web.card = Lesson(3, 0, "观察局面。", (30, 31), [30, 31], "建议")
        self.web.stage = 2
        self.web.dispatch("hint", {})
        state = self.web.snapshot()
        self.assertEqual(state["pv"], [30])
        self.assertIn(30, state["marks"])
        self.assertNotIn(31, state["marks"])
        self.assertNotIn("B13", state["notes"])


class TkVariationTests(unittest.TestCase):
    def test_progress_points_merge_into_curve_and_ignore_stale_ticket(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.review_curve = [{"ply": 1, "winrate": 0.5}]
        app.ticket = 7
        app.progress.put((7, [{"ply": 3, "winrate": 0.9123}, {"ply": 2, "winrate": 0.1}]))
        app.progress.put((6, [{"ply": 4, "winrate": 0.3}]))
        revision = app.progress_revision
        app.poll()
        self.assertEqual(app.review_curve,
                         [{"ply": 1, "winrate": 0.5}, {"ply": 2, "winrate": 0.1},
                          {"ply": 3, "winrate": 0.912}])
        self.assertEqual(app.progress_revision, revision + 1)

    def test_hover_temporarily_shows_a_candidates_line_and_click_fixes_it(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.record.update(game="gomoku", size=9, rules="freestyle-9", opponent=desk.HUMAN,
                          moves=[40, 41])
        app.mode, app.cursor = "review", 2
        app.update_board()
        app.variation_key = app.current_variation_key()
        app.variation_options = [{"point": 30, "winrate": 0.6, "pv": [30, 31]},
                                 {"point": 32, "winrate": 0.5, "pv": [32, 33]}]
        app.select_variation(0)
        root.update()
        app.hover(type("Event", (), {
            "x": app.x0 + 32 % app.state.size * app.step,
            "y": app.y0 + 32 // app.state.size * app.step})())
        self.assertEqual(app.variation_hover, 1)
        app.draw()
        self.assertEqual(app.canvas.find_withtag("variation-candidate"), ())
        numbered = [item for item in app.canvas.find_all() if app.canvas.type(item) == "text"
                    and app.canvas.itemcget(item, "text") == "1"]
        expected = (app.x0 + 32 % app.state.size * app.step,
                    app.y0 + 32 // app.state.size * app.step)
        self.assertTrue(any(abs(app.canvas.coords(item)[0] - expected[0]) < .01
                            and abs(app.canvas.coords(item)[1] - expected[1]) < .01 for item in numbered))
        app.leave_board()
        self.assertIsNone(app.variation_hover)
        self.assertEqual(app.variation_selected, 0)
        self.assertNotEqual(app.canvas.find_withtag("variation-candidate"), ())

    def test_clicking_a_candidate_on_the_board_selects_it(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.record.update(game="gomoku", size=9, rules="freestyle-9", opponent=desk.HUMAN,
                          moves=[40, 41])
        app.mode, app.cursor = "review", 2
        app.update_board()
        app.variation_key = app.current_variation_key()
        app.variation_options = [{"point": 30, "winrate": 0.6, "pv": [30, 31]},
                                 {"point": 32, "winrate": 0.5, "pv": [32, 33]}]
        root.update()
        app.click(type("Event", (), {
            "x": app.x0 + 32 % app.state.size * app.step,
            "y": app.y0 + 32 // app.state.size * app.step})())
        self.assertEqual(app.variation_selected, 1)
        self.assertEqual(app.variation_snapshot()["preview"]["movePoints"], [32, 33])

    def test_preview_draws_numbered_moves_without_changing_record(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        root = desk.tk.Tk()
        root.withdraw()
        app = desk.Desk(root, game="五子棋（9路）")
        self.addCleanup(app.close)
        app.record.update(game="gomoku", size=9, rules="freestyle-9", opponent=desk.HUMAN,
                          moves=[40, 41])
        app.mode, app.cursor = "review", 2
        app.update_board()
        original = deepcopy(app.record)
        app.variation_key = app.current_variation_key()
        app.variation_options = [{"point": 30, "winrate": 0.6, "pv": [30, 31]}]
        app.select_variation(0)
        preview = app.variation_snapshot()["preview"]
        self.assertEqual(preview["movePoints"], [30, 31])
        self.assertEqual(app.record, original)
        x = app.x0 + 30 % app.state.size * app.step
        y = app.y0 + 30 // app.state.size * app.step
        numbered = [item for item in app.canvas.find_all() if app.canvas.type(item) == "text"
                    and app.canvas.itemcget(item, "text") == "1"]
        self.assertTrue(any(abs(app.canvas.coords(item)[0] - x) < 0.01
                            and abs(app.canvas.coords(item)[1] - y) < 0.01 for item in numbered))
        app.mode = "play"
        app.card = Lesson(2, 0, "观察局面。", (30, 31), [30, 31], "建议")
        app.stage = 3
        app.draw()
        marks = [app.canvas.coords(item) for item in app.canvas.find_all()
                 if app.canvas.type(item) == "rectangle" and app.canvas.itemcget(item, "outline") == "#bf5824"]
        self.assertEqual(len(marks), 1)
        self.assertAlmostEqual((marks[0][0] + marks[0][2]) / 2, x)
        self.assertAlmostEqual((marks[0][1] + marks[0][3]) / 2, y)


if __name__ == "__main__":
    unittest.main()
