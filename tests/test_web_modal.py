"""WebDesk 的原生文件框应使用临时 Tk owner，并在结束后释放。"""
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
import web_desk


class _Owner:
    def __init__(self, root):
        self.root = root
        self.calls = []

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
        return call


class WebModalTests(unittest.TestCase):
    def setUp(self):
        self.web = object.__new__(web_desk.WebDesk)
        self.web.root = object()
        self.web.remote_compute = dict.fromkeys(("play", "training", "contribution"), None)
        self.web.cloud_training = SimpleNamespace(snapshot=lambda: {"phase": "idle"})
        self.owner = _Owner(self.web.root)

    def test_remote_compute_routes_each_workload_and_resets(self):
        configured, training, contributions = [], [], []
        self.web.main_thread = threading.get_ident()
        self.web.active = False
        self.web._sync = lambda: None
        self.web.engines = SimpleNamespace(set_remote=configured.append)
        self.web.refresh_recent_records = lambda **kwargs: None
        self.web.training = SimpleNamespace(set_remote=training.append)
        self.web.cloud_training = SimpleNamespace(start=lambda *args, **kwargs: contributions.append(kwargs["remote"]))
        with self.assertRaisesRegex(ValueError, "AutoDL"):
            self.web.dispatch("setRemoteCompute", {"play": "other", "training": "", "contribution": ""})
        self.web.remote_sessions = SimpleNamespace(
            get=lambda token: SimpleNamespace(alias=token, kind="password"), discard=lambda token: None)
        for role, name in zip(self.web.remote_compute, ("play-gpu", "train-gpu", "go-gpu")):
            self.web.dispatch("setRemotePasswordCompute", {"sessionId": name,
                              "roles": {key: key == role for key in self.web.remote_compute}})
        self.web.dispatch("startCloudTraining", {"username": "placeholder", "password": "placeholder", "games": 1})
        self.assertEqual([entry[-1].alias for entry in (configured, training, contributions)],
                         ["play-gpu", "train-gpu", "go-gpu"])
        self.web.active = True
        with self.assertRaises(ValueError):
            self.web.dispatch("setRemoteCompute", {"play": "", "training": "", "contribution": ""})
        self.web.active = False
        self.web.dispatch("setRemoteCompute", {"play": "", "training": "", "contribution": ""})
        self.assertIsNone(configured[-1])
        self.assertIsNone(training[-1])

    def test_local_and_remote_contribution_use_independent_devices(self):
        self.web.main_thread = threading.get_ident()
        self.web._sync = lambda: None
        calls = []
        self.web.cloud_training = SimpleNamespace(start=lambda *args, **kw: calls.append(args[3:]))
        params = dict(username="user", password="placeholder", games=1, backend="opencl", device=2)
        self.web.dispatch("startCloudTraining", params)
        self.web.remote_compute["contribution"] = SimpleNamespace(alias="instance")
        self.web.dispatch("startCloudTraining", dict(params, device=0))
        self.web.remote_compute["contribution"] = None
        self.web.dispatch("startCloudTraining", params)
        self.assertEqual(calls, [("opencl", 2), ("cuda", 0), ("opencl", 2)])

    def test_password_session_applies_only_selected_roles(self):
        configured, training, discarded = [], [], []
        target = SimpleNamespace(alias="tester@example.com:2222", kind="password", password="test-only-secret")
        self.web.main_thread = threading.get_ident()
        self.web.active = False
        self.web._sync = lambda: None
        self.web.engines = SimpleNamespace(set_remote=configured.append)
        self.web.refresh_recent_records = lambda **kwargs: None
        self.web.training = SimpleNamespace(set_remote=training.append)
        self.web.remote_sessions = SimpleNamespace(get=lambda token: target, discard=discarded.append)
        self.web.dispatch("setRemotePasswordCompute", {"sessionId": "prepared", "roles":
                          {"play": True, "training": False, "contribution": True}})
        self.assertIs(configured[-1], target)
        self.assertIsNone(training[-1])
        self.assertIs(self.web.remote_compute["contribution"], target)
        self.assertEqual(discarded, ["prepared"])
        self.web.active = True
        with self.assertRaises(ValueError):
            self.web.dispatch("setRemotePasswordCompute", {"sessionId": "prepared", "roles":
                              {"play": True, "training": False, "contribution": False}})
        self.assertEqual(discarded, ["prepared"])

    def test_password_session_rejects_unchecked_or_failed_tasks(self):
        checks = {"analysis": False, "gomoku": False, "training": True, "contribution": False}
        target = SimpleNamespace(alias="tester@example.com:2222", kind="password", checks=checks,
                                 capabilities={"checked": checks, "training": False})
        self.web.main_thread = threading.get_ident()
        self.web.active = False
        self.web._sync = lambda: None
        self.web.engines = SimpleNamespace(set_remote=lambda value: None)
        self.web.training = SimpleNamespace(set_remote=lambda value: None)
        self.web.remote_sessions = SimpleNamespace(get=lambda token: target, discard=lambda token: None)
        args = {"sessionId": "prepared", "roles": {"play": False, "training": True, "contribution": False}}
        with self.assertRaisesRegex(ValueError, "尚未全部通过检查"):
            self.web.dispatch("setRemotePasswordCompute", args)
        self.assertIsNone(self.web.remote_compute["training"])
        target.capabilities["training"] = True
        self.web.dispatch("setRemotePasswordCompute", args)
        self.assertIs(self.web.remote_compute["training"], target)

    def test_dialog_uses_mapped_temporary_owner_and_releases_it(self):
        def open_dialog(**kwargs):
            self.assertEqual(kwargs["parent"], self.owner)
            names = [name for name, _ in self.owner.calls]
            self.assertIn("deiconify", names)
            self.assertIn(("attributes", ("-topmost", True)), self.owner.calls)
            self.assertLess(names.index("update_idletasks"), names.index("update"))
            return "chosen.json"

        with patch.object(web_desk.tk, "Toplevel", return_value=self.owner), \
             patch.object(desk.filedialog, "askopenfilename", side_effect=open_dialog) as dialog:
            result = self.web.select_record_file()

        self.assertEqual(result, "chosen.json")
        dialog.assert_called_once_with(
            title="打开棋谱", initialdir=desk.SAVES,
            filetypes=[("棋习棋谱与 SGF", "*.json *.sgf"),
                       ("棋习 JSON 棋谱", "*.json"),
                       ("SGF 棋谱", "*.sgf"),
                       ("所有文件", "*.*")],
            parent=self.owner)
        names = [name for name, _ in self.owner.calls]
        self.assertLess(names.index("update_idletasks"), names.index("update"))
        self.assertIn(("attributes", ("-topmost", False)), self.owner.calls)
        self.assertEqual(names[-1], "destroy")

    def test_owner_is_released_when_dialog_raises(self):
        with patch.object(web_desk.tk, "Toplevel", return_value=self.owner), \
             patch.object(desk.filedialog, "askopenfilename", side_effect=OSError("dialog failed")):
            with self.assertRaisesRegex(OSError, "dialog failed"):
                self.web.select_record_file()

        names = [name for name, _ in self.owner.calls]
        self.assertIn(("attributes", ("-topmost", False)), self.owner.calls)
        self.assertEqual(names[-1], "destroy")

    def test_cloud_engine_dialog_uses_visible_temporary_owner(self):
        self.web.main_thread = threading.get_ident()
        selected = []
        self.web.cloud_training = SimpleNamespace(select_engine=selected.append)
        self.web._sync = lambda: None
        with patch.object(web_desk.tk, "Toplevel", return_value=self.owner), \
             patch.object(desk.filedialog, "askopenfilename", return_value="katago.exe") as dialog:
            self.web.dispatch("selectCloudEngine", {})
        self.assertEqual(selected, ["katago.exe"])
        self.assertIs(dialog.call_args.kwargs["parent"], self.owner)
        names = [name for name, _ in self.owner.calls]
        self.assertIn("deiconify", names)
        self.assertLess(names.index("update_idletasks"), names.index("update"))
        self.assertEqual(names[-1], "destroy")

    def test_snapshot_keeps_nine_and_fifteen_line_gomoku_api_entries(self):
        self.web.history = lambda: []
        self.web.record = {"moves": [], "dead": [], "opponent": "本地双人",
                           "player": 1, "branches": []}
        self.web.mode, self.web.cursor, self.web.branch = "play", 0, None
        self.web.branch_revision = 0
        self.web.stage, self.web.card, self.web.active, self.web.cards = 0, None, False, []
        self.web.status = SimpleNamespace(get=lambda: "")
        self.web.notes = SimpleNamespace(get=lambda: "")
        self.web.recent_records = []
        self.web.continue_record_id = None
        self.web.review_curve = []
        self.web.recent_records_warning = self.web.recent_record_error = ""
        self.web.opponent_choices = lambda game: ["本地双人"]
        self.web.remote_compute["training"] = SimpleNamespace(alias="tester@example.com:22", kind="password", password="private-test-secret")
        for size, api_game in ((9, "gomoku"), (15, "gomoku15")):
            self.web.state = SimpleNamespace(
                game="gomoku", size=size, board=[0] * (size * size), mode="play",
                turn=1, ended=False, passes=0, winning=[])
            snapshot = self.web.snapshot()
            self.assertEqual((snapshot["game"], snapshot["size"]), (api_game, size))
            self.assertEqual(snapshot["opponents"]["gomoku"], ["本地双人"])
            self.assertEqual(snapshot["opponents"]["gomoku15"], ["本地双人"])
            self.assertEqual(snapshot["remoteComputeType"]["training"], "password")
            self.assertNotIn("private-test-secret", str(snapshot))
        self.assertEqual(web_desk._GAME_NAMES["gomoku"], "五子棋（9路）")
        self.assertEqual(web_desk._GAME_NAMES["gomoku15"], "五子棋")

        # 处于残局练习且缺少 mistake_book / puzzle_bank 时 snapshot() 不报错
        self.web.mode = "practice"
        self.web.practice = desk.Practice(
            start=SimpleNamespace(game="gomoku", size=9, board=[0] * 81, turn=1, ended=False, passes=0, winning=[]),
            reference=(40,),
            puzzle_id="gomoku_9_1",
        )
        puzzle_snap = self.web.snapshot()
        self.assertFalse(puzzle_snap["practice"]["puzzleInMistakes"])
        self.assertTrue(puzzle_snap["practice"]["canCollectPuzzle"])


if __name__ == "__main__":
    unittest.main()
