"""Web 复盘应从手动选择和分析结果进入关键手。"""
import sys
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from coach import Lesson
from rules import PASS, replay
from web_desk import WebDesk
from tk_cleanup import close_tk


class WebReviewTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.enterContext(patch.object(desk, "TRAINING", folder / "training"))
        self.root = desk.tk.Tk()
        self.published = []
        self.web = WebDesk(self.root, lambda: self.published.append(self.web.snapshot()))
        self.addCleanup(close_tk, self, "web", "root")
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
        self.assertEqual(state["lessons"], [{"index": 0, "ply": 3}])
        self.assertEqual((state["moves"], state["selectedLesson"]), (2, 0))

    def start_practice(self):
        self.web.cards = [self.lesson]
        self.web.dispatch("lesson", {"index": 0})
        self.web.dispatch("hint", {})  # 练习入口应清除已经显示的提示。
        self.web.dispatch("restart", {})
        self.assertEqual(self.web.mode, "practice")

    def publish_reply(self):
        result = self.web.results.get(timeout=5)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def test_practice_accepts_one_legal_move_without_revealing_or_saving(self):
        self.start_practice()
        state = self.published[-1]
        self.assertEqual((state["moves"], state["selectedLesson"]), (2, 0))
        self.assertEqual(state["marks"], [])
        self.assertEqual(state["board"][127], 0)
        self.assertEqual(state["branches"], [])
        self.assertTrue(state["practice"]["awaitingMove"])
        self.assertTrue(state["hintDisabled"])
        self.assertNotIn(self.lesson.hint, state["notes"])
        self.web.dispatch("place", {"point": 112})
        self.assertTrue(self.published[-1]["practice"]["awaitingMove"])
        self.web.dispatch("place", {"point": 129})
        self.web.dispatch("place", {"point": 130})
        self.assertEqual(self.web.history(), [112, 113, 129])
        self.assertFalse(self.published[-1]["practice"]["awaitingMove"])
        self.web.dispatch("practiceExit", {})
        self.assertEqual(self.web.history(), [112, 113])
        self.assertEqual(self.published[-1]["selectedLesson"], 0)
        self.assertEqual(self.web.record["branches"], [])

    def test_practice_lines_keep_separate_histories_and_save_only_the_trial(self):
        self.start_practice()
        self.web.dispatch("place", {"point": 129})
        with patch.object(desk, "practice_reply", create=True, return_value=130) as reply:
            self.web.dispatch("practiceStep", {})
            with self.assertRaises(ValueError):
                self.web.dispatch("practiceStep", {})
            self.publish_reply()
        self.assertEqual(reply.call_args.args[1], [112, 113, 129])
        self.assertEqual(self.web.history(), [112, 113, 129, 130])
        self.web.dispatch("compare", {})
        self.assertEqual(self.web.history(), [112, 113, 127])
        with patch.object(desk, "practice_reply", create=True, return_value=131) as reply:
            self.web.dispatch("practiceStep", {})
            self.publish_reply()
        self.assertEqual(reply.call_args.args[1], [112, 113, 127])
        self.assertEqual(self.web.history(), [112, 113, 127, 131])
        self.web.dispatch("practiceLine", {"line": "reference"})
        self.assertEqual(self.web.history(), [112, 113])
        self.web.dispatch("practiceStep", {})
        self.assertEqual(self.web.history(), [112, 113, 128])
        self.web.dispatch("practiceSave", {})
        with self.assertRaises(ValueError):
            self.web.dispatch("practiceSave", {})
        record = desk.read_record(desk.SAVES / (self.web.record["id"] + ".json"))
        self.assertEqual(record["moves"], [112, 113, 127])
        self.assertEqual(record["branches"], [{"ply": 2, "moves": [129, 130]}])
        self.web.dispatch("practiceLine", {"line": "trial"})
        self.assertEqual(self.web.history(), [112, 113, 129, 130])

    def test_selecting_another_key_move_discards_a_queued_reply(self):
        self.start_practice()
        self.web.cards.append(Lesson(1, 1.0, "观察白棋。", (), [114], ""))
        self.web.dispatch("place", {"point": 129})
        with patch.object(desk, "practice_reply", create=True, return_value=130):
            self.web.dispatch("practiceStep", {})
            result = self.web.results.get(timeout=5)
        self.web.dispatch("lesson", {"index": 1})
        self.web.dispatch("restart", {})
        self.web.results.put(result)
        self.publish_reply()
        self.assertEqual(self.web.history(), [112])
        self.assertTrue(self.published[-1]["practice"]["awaitingMove"])
        self.assertEqual(self.web.record["branches"], [])

    def test_actual_comparison_shows_the_recorded_reply_when_available(self):
        self.web.record["moves"].append(131)
        self.start_practice()
        self.web.dispatch("place", {"point": 129})
        with patch.object(desk, "practice_reply", return_value=130) as reply:
            self.web.dispatch("practiceStep", {})
            self.publish_reply()
            self.web.dispatch("compare", {})
            self.web.dispatch("practiceStep", {})
        self.assertEqual(self.web.history(), [112, 113, 127, 131])
        self.assertIn("实战应手", self.published[-1]["status"])
        reply.assert_called_once()

    def test_practice_pass_can_end_go_and_still_allow_comparison(self):
        self.web.record.update(game="go", size=9, rules="chinese-ogs", moves=[PASS, 40])
        self.web.dispatch("review", {})
        self.lesson = Lesson(1, 1.0, "观察局面。", (), [41], "")
        self.start_practice()
        self.assertTrue(self.published[-1]["canPass"])
        self.web.dispatch("pass", {})
        self.assertEqual(self.web.history(), [PASS, PASS])
        self.assertTrue(self.published[-1]["ended"])
        self.assertFalse(self.published[-1]["canPass"])
        self.assertTrue(self.published[-1]["practice"]["canCompare"])
        self.web.dispatch("practiceReset", {})
        self.assertEqual(self.web.history(), [PASS])
        self.assertTrue(self.published[-1]["canPass"])

    def test_missing_engine_keeps_the_trial_available_for_comparison(self):
        self.start_practice()
        self.web.dispatch("place", {"point": 129})
        with patch.object(desk, "practice_reply", create=True, side_effect=FileNotFoundError):
            self.web.dispatch("practiceStep", {})
            self.publish_reply()
        self.assertEqual(self.web.history(), [112, 113, 129])
        self.assertTrue(self.published[-1]["practice"]["canCompare"])
        self.assertIn("暂时无法", self.published[-1]["status"])

    def test_snapshot_pv_and_move_points(self):
        self.web.record.update(game="go", size=9, moves=[10, PASS, 20])
        self.web.dispatch("review", {})
        state = self.published[-1]
        self.assertEqual(state["movePoints"], [10, None, 20])
        self.assertEqual(state["pv"], [])
        self.web.card = Lesson(2, 1.0, "测", (), [30, 40], "")
        self.web.stage = 3
        state2 = self.web.snapshot()
        self.assertEqual(state2["pv"], [30, 40])

    def test_jump_action_and_curve(self):
        self.web.record.update(game="gomoku", size=15, moves=[112, 113, 127])
        self.web.cards = [Lesson(2, 1.0, "测", (), [128], "", ({"point": 128, "weight": 0.65},))]
        self.web.dispatch("review", {})
        self.web.dispatch("jump", {"ply": 1})
        self.assertEqual(self.published[-1]["moves"], 1)
        # Can jump forward past current cursor to total moves and auto-select matching key move
        self.web.dispatch("jump", {"ply": 2})
        state = self.published[-1]
        self.assertEqual(state["moves"], 2)
        self.assertEqual(state["selectedLesson"], 0)
        self.assertEqual(state["candidates"], [{"point": 128, "weight": 0.65}])
        self.assertIn("curve", state)
        with self.assertRaises(ValueError):
            self.web.dispatch("jump", {"ply": 99})

    def test_loading_midgame_gomoku_backfills_full_winrate_curve(self):
        import coach as _coach
        saved = dict(self.web.record)
        saved.update(id="20261208-120000-abcdef01", game="gomoku", size=15, opponent="本地双人", player=1,
                     moves=[112, 113, 127, 128], branches=[], dead=[], scored=False)
        with patch.object(self.web, "_gomoku_eval_net", return_value=object()), \
             patch.object(_coach, "_batch_gomoku_winrates",
                          side_effect=lambda net, states: [0.55 + 0.05 * i for i in range(len(states))]):
            self.assertTrue(self.web.load_record(saved, notify=False))
            snap = self.web.snapshot()
            self.assertEqual([pt["ply"] for pt in snap["curve"]], [1, 2, 3, 4])
            # Placing a 5th move appends ply 5 without losing ply 1..4
            self.web.dispatch("place", {"point": 142})
            snap2 = self.web.snapshot()
            self.assertEqual([pt["ply"] for pt in snap2["curve"]], [1, 2, 3, 4, 5])

    def test_gomoku_live_candidates_and_key_move_priority(self):
        import coach as _coach
        self.web.record.update(game="gomoku", size=15, moves=[112, 113])
        self.web.mode = "play"
        self.web.card = None
        mock_net = object()
        with patch.object(self.web, "_gomoku_eval_net", return_value=mock_net) as eval_net_mock, \
             patch.object(_coach, "eval_gomoku_policy", return_value=[{"point": 127, "weight": 0.88}]) as policy_mock:
            # 1. First call computes and caches
            self.web._policy_cache = (None, [])
            cands1 = self.web.gomoku_live_candidates()
            self.assertEqual(cands1, [{"point": 127, "weight": 0.88}])
            policy_mock.assert_called_once_with(mock_net, self.web.state)

            # 2. Second call hits cache without calling policy again
            cands2 = self.web.gomoku_live_candidates()
            self.assertEqual(cands2, [{"point": 127, "weight": 0.88}])
            policy_mock.assert_called_once()

            # 3. In play mode, snapshot()["candidates"] is [] (live candidates are review/branch only)
            self.assertEqual(self.web.snapshot()["candidates"], [])

            # Switch to review mode
            self.web.mode = "review"

            # 4. Snapshot includes live candidates when no card
            snap = self.web.snapshot()
            self.assertEqual(snap["candidates"], [{"point": 127, "weight": 0.88}])

            # 5. When web.card has candidates, snapshot prioritizes card candidates
            self.web.card = Lesson(2, 1.0, "测", (), [128], "", ({"point": 128, "weight": 0.95},))
            snap_card = self.web.snapshot()
            self.assertEqual(snap_card["candidates"], [{"point": 128, "weight": 0.95}])

            # 6. When ended or in practice mode, live candidates are ignored or empty
            self.web.card = None
            self.web.state = replace(self.web.state, result=1)
            self.assertEqual(self.web.snapshot()["candidates"], [])

    def test_go_review_candidates_from_cached_analysis(self):
        self.web.record.update(game="go", size=9, moves=[10, 11, 12])
        self.web.mode = "review"
        self.web.cursor = 2
        self.web.state = replay("go", [10, 11, 12], 9)[-1]
        with patch.object(self.web, "history", return_value=[10, 11, 12]):
            with patch.object(self.web, "gomoku_live_candidates", return_value=[]):
                self.web.review_candidates = {2: [{"point": 40, "weight": 0.72}]}
                snap = self.web.snapshot()
                self.assertEqual(snap["candidates"], [{"point": 40, "weight": 0.72}])

                # Switch to play mode -> returns []
                self.web.mode = "play"
                self.assertEqual(self.web.snapshot()["candidates"], [])

    def test_new_game_clears_previous_curve_and_candidates(self):
        self.web.review_curve = [{"ply": 1, "winrate": 0.5}]
        self.web.review_candidates = {1: [{"point": 10, "weight": 1.0}]}
        self.web._policy_cache = (("gomoku", 15, "KataGo", (), 1), [{"point": 0, "weight": 1.0}])
        self.web.new_game()
        snap = self.web.snapshot()
        self.assertEqual(snap["curve"], [])
        self.assertEqual(self.web.review_candidates, {})
        self.assertEqual(self.web._policy_cache, (None, []))

    def test_go_play_updates_live_winrate_curve_from_katago(self):
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "KataGo"})
        fake_reply = {
            "rootInfo": {"currentPlayer": "W", "winrate": 0.54},
            "moveInfos": [{"order": 0, "move": "D4", "winrate": 0.48, "visits": 48, "prior": 0.6}],
        }
        with patch.object(self.web.engines.go, "analyze", return_value=fake_reply):
            self.web.dispatch("place", {"point": 40})
            self.publish_reply()
        snap = self.published[-1]
        # go_analysis.cfg 已要求 KataGo 直接按黑方视角返回胜率。
        self.assertEqual(snap["curve"], [{"ply": 1, "winrate": 0.54}, {"ply": 2, "winrate": 0.48}])
        self.assertTrue(self.web.review_candidates.get(1))
