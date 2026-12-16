"""模型调试参数、任务快照和实际搜索预算的回归。"""
import io
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from az import Network, Node, best, searches
from engines import KataGo
from rules import replay
from web_desk import WebDesk
from tk_cleanup import close_tk


class ModelDebugTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root)
        self.addCleanup(close_tk, self, "web", "root")

    def settings(self):
        values = deepcopy(desk.MODEL_DEBUG_DEFAULTS)
        values["go"].update(visits=321, maxTime=0.5, policyTemperature=1.3)
        values["gomoku"].update(visits=123, maxTime=0.25, exploration=2.0)
        return values

    def publish(self, result):
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def test_validation_is_atomic_and_rejects_bad_values(self):
        original = deepcopy(self.web.snapshot()["modelDebug"]["settings"])
        for game, key, value in (("go", "visits", True), ("go", "visits", 0), ("go", "visits", 1),
                                 ("go", "maxTime", float("nan")), ("go", "maxTime", 10**1000),
                                 ("go", "policyTemperature", 0.001),
                                 ("gomoku", "exploration", 0), ("gomoku", "maxTime", 601)):
            with self.subTest(game=game, key=key, value=str(value)[:20]):
                values = self.settings()
                values[game][key] = value
                with self.assertRaises(ValueError):
                    self.web.dispatch("setModelDebug", {"settings": values})
                self.assertEqual(self.web.snapshot()["modelDebug"]["settings"], original)
        with self.assertRaises(ValueError):
            self.web.dispatch("setModelDebug", {"settings": {"go": {}}})
        values = self.settings()
        values["go"]["visits"], values["gomoku"]["visits"] = 2, 1
        self.web.dispatch("setModelDebug", {"settings": values})
        self.assertEqual(self.web.snapshot()["modelDebug"]["settings"], values)

    def test_go_uses_snapshot_while_later_setting_changes_and_reports_result(self):
        values = self.settings()
        self.web.dispatch("setModelDebug", {"settings": values})
        reply = {"rootInfo": {"visits": 19}, "moveInfos": [{"order": 0, "move": "D4"}]}
        with patch.object(self.web.engines.go, "analyze", return_value=reply) as analyze:
            self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "KataGo"})
            self.web.dispatch("place", {"point": 0})
            result = self.web.results.get(timeout=5)
            newer = self.settings()
            newer["go"]["visits"] = 77
            self.web.dispatch("setModelDebug", {"settings": newer})
            self.publish(result)
        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.args, ([0], 321))
        self.assertEqual({k: v for k, v in analyze.call_args.kwargs.items() if k != "cancelled"},
                         {"size": 9, "max_time": 0.5, "policy_temperature": 1.3})
        debug = self.web.snapshot()["modelDebug"]
        self.assertEqual(debug["settings"]["go"]["visits"], 77)
        self.assertEqual(debug["last"]["settings"], values["go"])
        self.assertEqual((debug["last"]["visits"], debug["last"]["move"]), (19, "D4"))
        self.assertEqual(len(self.web.history()), 2)

    def test_gomoku_passes_limits_and_reports_actual_visits(self):
        self.web.dispatch("setModelDebug", {"settings": self.settings()})
        model = SimpleNamespace(count=8)
        level = next(iter(desk.CHECKPOINTS))
        with patch.object(self.web.engines, "gomoku", return_value=(object(), {"sha256": "a" * 64})), \
             patch.object(desk, "searches", return_value=[model]) as search, \
             patch.object(desk, "best", return_value=10):
            self.web.dispatch("newGame", {"game": "gomoku15", "side": "执黑", "opponent": level})
            self.web.dispatch("place", {"point": 0})
            self.publish(self.web.results.get(timeout=5))
        self.assertEqual(search.call_args.args[2], 123)
        self.assertTrue(callable(search.call_args.kwargs["cancelled"]))
        self.assertEqual({k: v for k, v in search.call_args.kwargs.items() if k != "cancelled"},
                         {"max_time": 0.25, "exploration": 2.0})
        last = self.web.snapshot()["modelDebug"]["last"]
        self.assertEqual((last["game"], last["visits"], last["settings"]["exploration"]), ("gomoku", 7, 2.0))

    def test_discarded_ai_result_does_not_publish_debug_info(self):
        reply = {"rootInfo": {"visits": 4}, "moveInfos": [{"order": 0, "move": "D4"}]}
        with patch.object(self.web.engines.go, "analyze", return_value=reply):
            self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "KataGo"})
            self.web.dispatch("place", {"point": 0})
            old = self.web.results.get(timeout=5)
            self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "本地双人"})
            self.publish(old)
        self.assertIsNone(self.web.snapshot()["modelDebug"]["last"])


class ModelSearchTests(unittest.TestCase):
    def test_gomoku_default_visits_match_training_and_gate(self):
        import training_profile
        import training_rating

        budget = training_profile.GAMEPLAY_VISITS
        self.assertEqual(budget, 64)
        self.assertEqual(desk.MODEL_DEBUG_DEFAULTS["gomoku"]["visits"], budget)
        self.assertEqual(training_profile.CPU_VISITS, budget)
        self.assertEqual(set(training_profile.GPU_VISITS.values()), {budget})
        self.assertEqual(training_rating.GATE_VISITS, budget)

    def test_katago_request_uses_supported_settings(self):
        engine = KataGo()
        engine.process = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO('{"id":"1","moveInfos":[]}\n'))
        with patch.object(engine, "start"):
            engine.analyze([], 321, size=9, max_time=0.5, policy_temperature=1.3)
        query = json.loads(engine.process.stdin.getvalue())
        self.assertEqual(query["maxVisits"], 321)
        self.assertEqual(query["overrideSettings"], {"maxTime": 0.5})
        self.assertEqual(query["rootPolicyTemperature"], 1.3)

    def test_gomoku_time_limit_stops_after_at_least_one_child_visit(self):
        previous = torch.get_num_threads()
        self.addCleanup(torch.set_num_threads, previous)
        torch.set_num_threads(1)
        net = Network(width=8, blocks=1).eval()
        for size in (9, 15):
            with self.subTest(size=size):
                state = replay("gomoku", [], size)[-1]
                with patch("az.time.monotonic", side_effect=[10.0, 12.0]):
                    root = searches(net, [state], 100, max_time=1, exploration=2.0)[0]
                self.assertEqual(root.count, 2)
                self.assertIn(best(root), state.empty)
                self.assertEqual(sum(child.count for child in root.children.values()), 1)

    def test_exploration_changes_selection(self):
        root = Node(count=10, expansion=([0, 1], [0.95, 0.05]))
        root.children[0].count, root.children[0].total = 1, 0.5
        root.children[1].count, root.children[1].total = 1, -0.5
        self.assertEqual(root.select(0.1)[0], 1)
        self.assertEqual(root.select(2.0)[0], 0)


if __name__ == "__main__":
    unittest.main()
