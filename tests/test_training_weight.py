"""Open a local training checkpoint through the same actions used by Edge."""
import gc
import json
from pathlib import Path
import sys
import tempfile
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from az import Network
from engines import CHECKPOINTS, GOMOKU_CUSTOM_PREFIX
from rules import RULES
from training import Training
from web_desk import WebDesk


RUN = "012345abcdef"


class TrainingWeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", self.folder / "games"))
        self.training = Training(output=self.folder / "training")
        self.root = desk.tk.Tk()
        self.web = WebDesk(self.root, training=self.training)
        self.web.engines.custom_gomoku = self.folder / "custom"
        self.addCleanup(self.finish)

    def finish(self):
        self.training.close()
        self.web.close()
        self.web = self.root = None
        gc.collect()

    def write_run(self, *, remote=False, status="finished", corrupt=False):
        self.training.output.mkdir(exist_ok=True)
        file = self.training.output / f"{RUN}-latest.pt"
        if corrupt:
            file.write_bytes(b"not a compatible checkpoint")
        else:
            net = Network(width=32, blocks=2)
            torch.save({"rules": RULES["gomoku"], "config": net.config,
                        "weights": net.state_dict(), "round": 1}, file)
        data = {"id": RUN, "startedAt": "2026-12-11T03:00:00Z", "finishedAt": "2026-12-11T03:00:10Z",
                "status": status, "rounds": 1, "games": 4, "samples": 80, "elapsed": 10,
                "location": "remote" if remote else "local", "compute": "gpu-remote" if remote else "本机",
                "metrics": [{"round": 1, "policy": 3.8, "value": 0.8}],
                "checkpoint": f"app/runs/local-training/{file.name}"}
        report = self.training.output / f"20261211030010-{RUN}-result.json"
        report.write_text(json.dumps(data), encoding="utf-8")
        return file

    def test_import_then_explicit_setup_uses_exact_weight_and_preserves_old_game(self):
        self.web.dispatch("newGame", {"game": "gomoku", "side": "执黑", "opponent": desk.HUMAN})
        self.web.dispatch("place", {"point": 40})
        self.web.model_debug_weights = {"go": "KataGo", "gomoku": next(iter(CHECKPOINTS))}
        original = deepcopy(self.web.record)
        original_weights = dict(self.web.model_debug_weights)
        source = self.write_run()

        response = self.web.dispatch("importTrainingWeight", {"runId": RUN})
        opponent = response["trainingWeight"]
        self.assertTrue(opponent.startswith(GOMOKU_CUSTOM_PREFIX), response)
        self.assertEqual(self.web.record, original)
        self.assertEqual(self.web.model_debug_weights, original_weights)
        self.assertEqual(self.web.engines.custom_model_path("gomoku", opponent).read_bytes(), source.read_bytes())
        self.assertEqual(self.web.dispatch("importTrainingWeight", {"runId": RUN})["trainingWeight"], opponent)

        self.web.dispatch("newGame", {"game": "gomoku15", "side": "执黑", "opponent": opponent, "followChosen": True})
        self.assertEqual(self.web.selected_model("gomoku"), opponent)
        self.assertEqual(self.web.record["opponent"], opponent)
        self.assertEqual(self.web.record["size"], 15)
        self.assertEqual(self.web.snapshot()["modelLabel"], "自训 2026-12-11 11:00 · 待评级")
        self.assertNotEqual(self.web.record["id"], original["id"])
        self.assertEqual(self.web.model_debug_weights, {"go": "KataGo", "gomoku": desk.FOLLOW_OPPONENT})
        saved = self.folder / "games" / (original["id"] + ".json")
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), original)
        # A real AI reply must persist the imported model identity, not the
        # pre-existing Gomoku debug override.
        self.web.model_debug_settings["gomoku"]["visits"] = 2
        self.web.dispatch("place", {"point": 112})
        payload = self.web.results.get(timeout=15)
        self.web.results.put(payload)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()
        self.assertEqual(len(self.web.record["moves"]), 2)
        self.assertEqual(self.web.record["model"], self.web.engines.file_hash(source))

    def test_not_writing_for_unsafe_missing_or_remote_report(self):
        for run in ("../prefix", RUN, None):
            result = self.web.dispatch("importTrainingWeight", {"runId": run})
            self.assertIsNone(result["trainingWeight"])
            self.assertTrue(result["trainingWeightError"])
        self.write_run(remote=True)
        result = self.web.dispatch("importTrainingWeight", {"runId": RUN})
        self.assertIsNone(result["trainingWeight"])
        self.assertIn("SSH", result["trainingWeightError"])
        self.assertFalse(self.web.engines.custom_gomoku.exists())

    def test_active_or_unsupported_remote_play_does_not_try_to_import(self):
        self.write_run()
        with patch.object(self.web.engines, "import_weight") as importer:
            with patch.object(self.web, "active", True):
                result = self.web.dispatch("importTrainingWeight", {"runId": RUN})
                self.assertIn("等", result["trainingWeightError"])
            with patch.object(self.web.engines, "remote", object()):
                result = self.web.dispatch("importTrainingWeight", {"runId": RUN})
                self.assertIn("改为本机", result["trainingWeightError"])
            importer.assert_not_called()
        with patch.object(self.web.engines, "remote", SimpleNamespace(kind="password")), \
                patch.object(self.web.engines, "import_weight", return_value="自选 · test.pt") as importer:
            result = self.web.dispatch("importTrainingWeight", {"runId": RUN})
            self.assertEqual(result["trainingWeight"], "自选 · test.pt")
            self.assertNotIn("trainingWeightError", result)
            importer.assert_called_once()

    def test_invalid_checkpoint_returns_clean_message_and_never_selects(self):
        self.write_run(corrupt=True)
        result = self.web.dispatch("importTrainingWeight", {"runId": RUN})
        self.assertIsNone(result["trainingWeight"])
        self.assertNotIn(str(self.folder), result["trainingWeightError"])
        self.assertFalse(self.web.engines.custom_gomoku.exists())

    def test_new_game_rejects_invalid_follow_and_undoes_override_if_save_fails(self):
        args = {"game": "gomoku", "side": "执黑", "opponent": desk.HUMAN}
        for follow in (True, 1, "true"):
            with self.assertRaises(ValueError):
                self.web.dispatch("newGame", {**args, "followChosen": follow})
        self.write_run()
        opponent = self.web.dispatch("importTrainingWeight", {"runId": RUN})["trainingWeight"]
        self.web.model_debug_weights = {"go": "KataGo", "gomoku": next(iter(CHECKPOINTS))}
        original = self.web.record
        original_weights = dict(self.web.model_debug_weights)
        with patch.object(self.web, "save", side_effect=OSError("save failed")):
            with self.assertRaisesRegex(OSError, "save failed"):
                self.web.dispatch("newGame", {**args, "opponent": opponent, "followChosen": True})
        self.assertIs(self.web.record, original)
        self.assertEqual(self.web.model_debug_weights, original_weights)


if __name__ == "__main__":
    unittest.main()
