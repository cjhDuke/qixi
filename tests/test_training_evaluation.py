import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import Network
from rules import RULES
from training_evaluation import BASELINE, TrainingEvaluation, trained_checkpoint


RUN_ID = "abcdef012345"


class EvaluationTests(unittest.TestCase):
    def setup_service(self, folder, **report_fields):
        output = Path(folder)
        candidate = output / f"{RUN_ID}-latest.pt"
        model = Network(width=8, blocks=1)
        torch.save({"rules": RULES["gomoku"], "config": model.config, "weights": model.state_dict(), "round": 1},
                   candidate)
        report = {"id": RUN_ID, "location": "local", "completedRounds": 1, "status": "finished",
                  "checkpoint": f"app/runs/local-training/{candidate.name}", **report_fields}
        training = SimpleNamespace(output=output, reports=lambda: [report], snapshot=lambda: {"phase": "finished"})
        evaluation = TrainingEvaluation(training)
        self.addCleanup(evaluation.close)
        return evaluation

    def terminal(self, service):
        end = time.monotonic() + 45
        while time.monotonic() < end:
            state = service.snapshot(RUN_ID)
            if state["status"] not in ("running", "stopping"):
                return state
            time.sleep(0.02)
        self.fail("evaluation did not finish")

    def test_real_inference_color_swap_and_durable_result(self):
        self.assertTrue(BASELINE.is_file())
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder)
            self.assertEqual(evaluation.snapshot(RUN_ID)["status"], "idle")
            with patch("training_evaluation.OPENINGS", ((40, 41, 31, 49),)), patch("training_evaluation.VISITS", 1):
                self.assertEqual(evaluation.start(RUN_ID)["status"], "running")
                result = self.terminal(evaluation)
                self.assertEqual(result["status"], "finished", result["error"])
                self.assertTrue(result["saved"])
                self.assertEqual(result["games"], 2)
                self.assertEqual([row["side"] for row in result["results"]], ["black", "white"])
                self.assertEqual(result["wins"] + result["draws"] + result["losses"], 2)
                self.assertEqual(result["scoreRate"], (result["wins"] + result["draws"] / 2) / 2)
                saved = Path(folder) / f"{RUN_ID}-evaluation.json"
                self.assertTrue(saved.is_file())
                restarted = TrainingEvaluation(evaluation.training)
                self.assertEqual(restarted.snapshot(RUN_ID), result)
                payload = json.loads(saved.read_text(encoding="utf-8"))
                payload["results"][0]["side"] = "white"
                saved.write_text(json.dumps(payload), encoding="utf-8")
                self.assertEqual(restarted.snapshot(RUN_ID)["status"], "idle")

    def test_invalid_remote_and_busy_do_not_load_any_weight(self):
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder, location="remote")
            with self.assertRaises(ValueError):
                evaluation.start("../sensitive")
            with self.assertRaisesRegex(ValueError, "SSH"):
                evaluation.start(RUN_ID)
            evaluation.training.snapshot = lambda: {"phase": "running"}
            with self.assertRaisesRegex(ValueError, "先结束"):
                evaluation.start(RUN_ID)
            self.assertEqual(evaluation.snapshot()["status"], "idle")

    def test_checkpoint_lookup_allows_stopped_round_not_failed_or_outside_path(self):
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder, status="cancelled")
            report, path = trained_checkpoint(evaluation.training, RUN_ID)
            self.assertEqual(report["status"], "cancelled")
            self.assertEqual(path.name, f"{RUN_ID}-latest.pt")
            report["status"] = "failed"
            with self.assertRaises(ValueError):
                trained_checkpoint(evaluation.training, RUN_ID)
            report["status"] = "finished"
            report["checkpoint"] = f"../{path.name}"
            with self.assertRaises(ValueError):
                trained_checkpoint(evaluation.training, RUN_ID)

    def test_stop_releases_evaluation_without_writing_partial_result(self):
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder)
            entered = threading.Event()

            def wait(*args):
                entered.set()
                evaluation.cancelled.wait(5)
                return []

            with patch("training_evaluation.load_net", side_effect=[(object(), 1), (object(), 200)]), \
                    patch.object(evaluation, "_matches", side_effect=wait):
                evaluation.start(RUN_ID)
                self.assertTrue(entered.wait(3))
                with self.assertRaises(ValueError):
                    evaluation.start(RUN_ID)
                evaluation.stop(RUN_ID)
                self.assertEqual(self.terminal(evaluation)["status"], "cancelled")
            self.assertFalse(list(Path(folder).glob("*-evaluation.json")))

