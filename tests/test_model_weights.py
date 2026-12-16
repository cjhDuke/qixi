"""调试面板权重选择、导入和棋谱兼容性回归。"""
import gc
import io
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock, patch

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
import engines
from engines import CHECKPOINTS, GO_CUSTOM_PREFIX, GOMOKU_CUSTOM_PREFIX, Engines, KataGo
from web_desk import WebDesk


class ModelWeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()  # Release earlier Tk roots on the main thread before worker inference.
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", self.folder / "games"))
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root)
        self.addCleanup(self.close_web)
        self.web.engines.custom_go = self.folder / "go-custom"
        self.web.engines.custom_gomoku = self.folder / "gomoku-custom"

    def close_web(self):
        web = self.web
        web.close()
        self.web = self.root = None
        del web
        gc.collect()

    def publish(self):
        result = self.web.results.get(timeout=10)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def import_gomoku(self, round_number=20):
        source = PROJECT / f"app/models/gomoku-checkpoints/round-{round_number:05}.pt"
        return self.web.engines.import_weight("gomoku", source)

    def preferences(self, **values):
        weights = dict(desk.MODEL_WEIGHT_DEFAULTS)
        weights.update(values)
        return {"settings": deepcopy(desk.MODEL_DEBUG_DEFAULTS), "weights": weights}

    def test_import_real_checkpoint_loads_and_deduplicates(self):
        opponent = self.import_gomoku()
        self.assertTrue(opponent.startswith(GOMOKU_CUSTOM_PREFIX))
        path, meta = self.web.engines.gomoku_metadata(opponent)
        first_stat = path.stat().st_mtime_ns
        self.assertEqual(self.import_gomoku(), opponent)
        self.assertEqual(path.stat().st_mtime_ns, first_stat)
        net, loaded = self.web.engines.gomoku(opponent)
        self.assertEqual(loaded["sha256"], meta["sha256"])
        self.assertEqual(net.config, {"arch": "fcn", "width": 128, "blocks": 8})
        self.assertFalse(any(isinstance(module, torch.nn.BatchNorm2d)
                             for module in net.modules()))
        self.assertIn(opponent, self.web.snapshot()["modelDebug"]["weightOptions"]["gomoku"])

    def test_invalid_file_and_wrong_game_are_rejected(self):
        wrong = self.folder / "invalid.pt"
        wrong.write_bytes(b"not a checkpoint")
        with self.assertRaises(Exception):
            self.web.engines.import_weight("gomoku", wrong)
        with self.assertRaises(ValueError):
            self.web.engines.import_weight("go", wrong)
        self.assertEqual(self.web.engines.custom_models("gomoku"), [])

    def test_go_import_validates_engine_and_keeps_source(self):
        source = self.folder / "my-model.bin.gz"
        source.write_bytes(b"test model bytes")
        with patch.object(self.web.engines.go, "analyze") as analyze:
            opponent = self.web.engines.import_weight("go", source)
        analyze.assert_called_once_with([], 1, size=9, model_path=source.resolve())
        self.assertTrue(opponent.startswith(GO_CUSTOM_PREFIX))
        copied = self.web.engines.custom_model_path("go", opponent)
        self.assertEqual(copied.read_bytes(), source.read_bytes())
        with patch.object(self.web.engines.go, "analyze"):
            self.assertEqual(self.web.engines.import_weight("go", source), opponent)

    def test_go_engine_rejection_does_not_register_file(self):
        source = self.folder / "invalid.bin.gz"
        source.write_bytes(b"invalid")
        with patch.object(self.web.engines.go, "analyze", side_effect=RuntimeError("invalid model")):
            with self.assertRaisesRegex(RuntimeError, "invalid model"):
                self.web.engines.import_weight("go", source)
        self.assertEqual(self.web.engines.custom_models("go"), [])
        self.assertTrue(source.exists())

    def test_invalid_preference_rejects_all_changes(self):
        original = self.web.snapshot()["modelDebug"]
        values = self.preferences(gomoku="不存在的权重")
        values["settings"]["go"]["visits"] = 200
        with self.assertRaises(ValueError):
            self.web.dispatch("setModelDebug", values)
        snapshot = self.web.snapshot()["modelDebug"]
        self.assertEqual(snapshot["settings"], original["settings"])
        self.assertEqual(snapshot["weights"], original["weights"])
        with self.assertRaises(ValueError):
            self.web.dispatch("setModelDebug", {"settings": values["settings"], "weights": None})

    def test_next_game_preference_does_not_change_current_record(self):
        high = list(CHECKPOINTS)[-1]
        before = deepcopy(self.web.record)
        self.web.dispatch("setModelDebug", self.preferences(gomoku=high))
        self.assertEqual(self.web.record, before)
        self.web.game_var.set("五子棋（9路）")
        self.web.side.set("执黑")
        self.web.new_game(prefer_debug=True)
        self.assertEqual(self.web.record["opponent"], high)
        other = list(CHECKPOINTS)[0]
        self.web.opponent.set(other)
        self.web.new_game()  # Explicit selection in setup still wins.
        self.assertEqual(self.web.record["opponent"], other)

    def _save_custom_go_game(self):
        self.enterContext(patch.object(desk, "ASSETS", self.folder))
        custom = self.web.engines.custom_go
        custom.mkdir()
        (custom / "selected.bin.gz").write_bytes(b"test go model")
        opponent = GO_CUSTOM_PREFIX + "selected.bin.gz"
        self.web.dispatch("setModelDebug", self.preferences(go=opponent))
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": opponent})
        reply = {"rootInfo": {"visits": 4}, "moveInfos": [{"order": 0, "move": "D4"}]}
        with patch.object(self.web.engines.go, "analyze", return_value=reply) as analyze:
            self.web.dispatch("place", {"point": 0})
            self.publish()
        expected_path, expected_version = self.web.engines.go_model(opponent)
        self.assertEqual(analyze.call_args.kwargs["model_path"], expected_path)
        self.assertEqual(self.web.record["model"], expected_version)
        mismatch = dict(self.web.record, model="另一个模型版本")
        self.assertEqual(self.web.record_availability(mismatch, expected_version), "missing")
        record_id = self.web.record["id"]
        self.web.dispatch("setModelDebug", self.preferences(go="KataGo"))
        self.web.dispatch("newGame", {"game": "go9", "side": "执黑", "opponent": "本地双人"})
        return record_id, opponent, expected_version

    def test_custom_go_is_used_and_saved_game_keeps_its_weight(self):
        record_id, opponent, expected_version = self._save_custom_go_game()
        # 分析已用模拟结果代替，续下检查只需要引擎文件存在。
        (self.folder / "katago.exe").touch()
        self.web.dispatch("openRecentRecord", {"id": record_id})
        self.assertEqual(self.web.mode, "play")
        self.assertEqual((self.web.record["opponent"], self.web.record["model"]), (opponent, expected_version))

    def test_custom_go_without_engine_only_opens_for_review(self):
        record_id, _, _ = self._save_custom_go_game()
        self.web.dispatch("openRecentRecord", {"id": record_id})
        self.assertEqual(self.web.record["id"], record_id)
        self.assertEqual(self.web.mode, "review")

    def test_selected_gomoku_checkpoint_really_plays_and_is_saved(self):
        opponent = self.import_gomoku(80)
        values = self.preferences(gomoku=opponent)
        values["settings"]["gomoku"]["visits"] = 2
        self.web.dispatch("setModelDebug", values)
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": opponent})
        self.web.dispatch("place", {"point": 40})
        self.publish()
        self.assertEqual(len(self.web.history()), 2)
        _, meta = self.web.engines.gomoku_metadata(opponent)
        self.assertEqual(self.web.record["model"], meta["sha256"])
        self.assertEqual(self.web.snapshot()["modelDebug"]["last"]["opponent"], opponent)

    def test_import_action_publishes_result_to_debug_panel(self):
        source = PROJECT / "app/models/gomoku-checkpoints/round-00020.pt"
        with patch.object(self.web, "select_model_weight_file", return_value=str(source)):
            self.web.dispatch("importModelWeight", {"game": "gomoku"})
        self.assertTrue(self.web.snapshot()["busy"])
        self.publish()
        debug = self.web.snapshot()["modelDebug"]
        self.assertIn("导入成功", debug["importMessage"])
        self.assertTrue(any(value.startswith(GOMOKU_CUSTOM_PREFIX) for value in debug["weightOptions"]["gomoku"]))

    def test_import_rejects_busy_state_before_opening_picker(self):
        self.web.active = True
        with patch.object(self.web, "select_model_weight_file") as picker:
            with self.assertRaises(ValueError):
                self.web.dispatch("importModelWeight", {"game": "go"})
        picker.assert_not_called()
        self.assertTrue(self.web.active)
        self.web.active = False


class KataGoWeightSwitchTests(unittest.TestCase):
    def test_engine_restarts_for_a_different_model(self):
        with tempfile.TemporaryDirectory(dir=PROJECT / "tests") as folder:
            assets = Path(folder)
            (assets / "katago.exe").write_bytes(b"exe")
            first = assets / "first.bin"
            second = assets / "second.bin"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            processes = []

            def popen(*args, **kwargs):
                process = MagicMock()
                process.poll.return_value = None
                process.terminate.side_effect = lambda: setattr(process.poll, "return_value", 0)
                process.stdin, process.stdout = io.StringIO(), io.StringIO()
                processes.append(process)
                return process

            with patch.object(engines, "ASSETS", assets), patch.object(engines.subprocess, "Popen", side_effect=popen) as start:
                engine = KataGo()
                engine.start(first)
                engine.start(first)
                self.assertEqual(start.call_count, 1)
                engine.start(second)
                self.assertEqual(start.call_count, 2)
                processes[0].terminate.assert_called_once()
                self.assertEqual(start.call_args.args[0][start.call_args.args[0].index("-model") + 1], str(second.resolve()))
                engine.close()
                processes[1].terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
