"""Ordinary review branches share turn-taking with live games without editing the main line."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from rules import PASS, rules_for
from web_desk import WebDesk
from tk_cleanup import close_tk


MODEL = "a" * 64
LEVEL = next(iter(desk.CHECKPOINTS))


class BranchAITests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root)
        self.addCleanup(close_tk, self, "web", "root")
        self.version = self.enterContext(patch.object(self.web, "saved_model_version", return_value=MODEL))
        self.engine = self.enterContext(patch.object(self.web.engines, "gomoku", return_value=(object(), {"sha256": MODEL})))
        self.search = self.enterContext(patch.object(desk, "searches", return_value=[3]))
        self.enterContext(patch.object(desk, "best", side_effect=lambda result: result))

    def review(self, *branches, **changes):
        record = dict(game="gomoku", size=15, rules=rules_for("gomoku", 15), opponent=LEVEL,
                      player=1, moves=[0, 1], model=MODEL, branches=list(branches))
        record.update(changes)
        self.web.record.update(record)
        self.web.dispatch("review", {})

    def select_branch(self, index):
        self.web.dispatch("branch", {"index": index})

    def take_reply(self):
        return self.web.results.get(timeout=5)

    def publish_reply(self, reply):
        self.web.results.put(reply)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def saved(self):
        return desk.read_record(desk.SAVES / (self.web.record["id"] + ".json"))

    def test_existing_branch_ai_uses_its_own_history_and_cannot_be_played_for(self):
        self.review({"ply": 1, "moves": [15, 30]})
        self.select_branch(0)
        self.assertTrue(self.web.snapshot()["busy"])
        queued = self.take_reply()
        self.web.dispatch("place", {"point": 4})
        self.assertEqual(self.web.history(), [0, 15, 30])
        self.publish_reply(queued)
        self.search.assert_called_once()
        searched = self.search.call_args.args[1][0]
        self.assertEqual([searched.board[p] for p in (0, 1, 15, 30)], [1, 0, -1, 1])
        self.assertEqual(self.web.history(), [0, 15, 30, 3])
        saved = self.saved()
        self.assertEqual(saved["branches"], [{"ply": 1, "moves": [15, 30, 3]}])
        self.assertEqual((saved["moves"], saved["model"]), ([0, 1], MODEL))

    def test_new_branch_answers_human_move_without_assigning_original_model(self):
        self.review(model=None)
        self.web.dispatch("restart", {})
        self.assertEqual(self.web.mode, "branch")
        self.assertFalse(self.web.active)
        self.web.dispatch("place", {"point": 2})
        self.assertTrue(self.web.active)
        self.publish_reply(self.take_reply())
        saved = self.saved()
        self.assertEqual(saved["branches"], [{"ply": 2, "moves": [2, 3]}])
        self.assertEqual(saved["moves"], [0, 1])
        self.assertIsNone(saved["model"])

    def test_late_reply_is_discarded_on_compare_switch_and_return_to_original(self):
        for action, args, expected_mode in (("compare", {}, "review"),
                                            ("branch", {"index": 1}, "branch"),
                                            ("play", {}, "play")):
            with self.subTest(action=action):
                branches = [{"ply": 1, "moves": []}, {"ply": 2, "moves": []}]
                self.review(*branches)
                self.select_branch(0)
                queued = self.take_reply()
                self.web.dispatch(action, args)
                self.publish_reply(queued)
                self.assertEqual(self.web.mode, expected_mode)
                self.assertEqual(self.web.record["moves"], [0, 1])
                self.assertEqual(self.web.record["branches"], [{"ply": 1, "moves": []}, {"ply": 2, "moves": []}])
                self.assertFalse(self.web.active)

    def test_delete_active_branch_cancels_ai_and_preserves_other_lines(self):
        remaining = {"ply": 2, "moves": [15]}
        self.review({"ply": 1, "moves": []}, remaining)
        self.select_branch(0)
        queued = self.take_reply()
        args = {"index": 0, "revision": self.web.snapshot()["branchRevision"]}
        self.assertFalse(self.web.dispatch("deleteBranch", args)["branchDeleteError"])
        self.publish_reply(queued)
        self.assertEqual((self.web.mode, self.web.history()), ("review", [0]))
        self.assertFalse(self.web.active)
        self.assertEqual(self.saved()["moves"], [0, 1])
        self.assertEqual(self.saved()["branches"], [remaining])
        self.assertTrue(self.web.dispatch("deleteBranch", args)["branchDeleteError"])
        self.assertEqual(self.saved()["branches"], [remaining])

    def test_failed_branch_delete_leaves_active_branch_and_its_reply(self):
        self.review({"ply": 1, "moves": []})
        self.select_branch(0)
        queued = self.take_reply()
        args = {"index": 0, "revision": self.web.snapshot()["branchRevision"]}
        with patch.object(self.web, "save", side_effect=OSError):
            self.assertTrue(self.web.dispatch("deleteBranch", args)["branchDeleteError"])
        self.assertEqual((self.web.mode, self.web.branch, self.web.active), ("branch", 0, True))
        self.publish_reply(queued)
        self.assertEqual(self.saved()["branches"], [{"ply": 1, "moves": [3]}])

    def test_ai_white_pass_ends_go_branch_without_touching_original_score(self):
        version = f"{desk.VERSION}/{desk.NETWORK}"
        self.version.return_value = version
        self.review({"ply": 1, "moves": []}, game="go", size=9, rules=rules_for("go", 9), opponent="KataGo",
                    moves=[PASS, 40, PASS, PASS], model=version, scored=True, dead=[40])
        with patch.object(self.web.engines.go, "analyze", return_value={"moveInfos": [{"order": 0, "move": "pass"}]}) as analyze:
            self.select_branch(0)
            self.assertFalse(self.web.snapshot()["canPass"])
            with self.assertRaises(ValueError):
                self.web.dispatch("pass", {})
            self.publish_reply(self.take_reply())
            analyze.assert_called_once()
        self.assertEqual(analyze.call_args.args, ([PASS], 48))
        self.assertEqual(analyze.call_args.kwargs["size"], 9)
        self.assertTrue(callable(analyze.call_args.kwargs["cancelled"]))
        self.assertTrue(self.web.snapshot()["ended"])
        self.assertFalse(self.web.snapshot()["canPass"])
        self.assertFalse(self.web.active)
        saved = self.saved()
        self.assertEqual(saved["branches"], [{"ply": 1, "moves": [PASS]}])
        self.assertEqual((saved["moves"], saved["dead"], saved["scored"]), ([PASS, 40, PASS, PASS], [40], True))

    def test_local_two_player_branch_allows_both_sides(self):
        self.review(opponent=desk.HUMAN, model=None)
        self.web.dispatch("restart", {})
        self.web.dispatch("place", {"point": 2})
        self.web.dispatch("place", {"point": 3})
        self.assertEqual(self.saved()["branches"], [{"ply": 2, "moves": [2, 3]}])
        self.search.assert_not_called()

    def test_wrong_model_version_cannot_add_an_ai_move(self):
        self.review({"ply": 1, "moves": []}, model="b" * 64)
        self.select_branch(0)
        if self.web.active:
            self.publish_reply(self.take_reply())
        snapshot = self.web.snapshot()
        self.assertEqual(snapshot["mode"], "branch")
        self.assertIn("版本", snapshot["status"])
        self.assertEqual(self.web.history(), [0])

    def test_ai_save_failure_keeps_branch_retryable(self):
        self.review({"ply": 1, "moves": []})
        self.web.save()
        self.select_branch(0)
        queued = self.take_reply()
        with patch.object(self.web, "save", side_effect=PermissionError):
            self.publish_reply(queued)
        self.assertFalse(self.web.active)
        self.assertIn("保存", self.web.snapshot()["status"])
        self.assertEqual(self.web.history(), [0])
        self.assertEqual(self.saved()["branches"], [{"ply": 1, "moves": []}])
        self.select_branch(0)
        self.publish_reply(self.take_reply())
        self.assertEqual(self.saved()["branches"], [{"ply": 1, "moves": [3]}])

    def test_branch_creation_save_failure_preserves_review(self):
        self.review()
        with patch.object(self.web, "save", side_effect=PermissionError):
            self.web.dispatch("restart", {})
        self.assertEqual(self.web.mode, "review")
        self.assertEqual(self.web.history(), [0, 1])
        self.assertEqual(self.web.record["branches"], [])
        self.assertIn("保存", self.web.snapshot()["status"])
