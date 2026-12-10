import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import load_net
from training import Training


class TrainingTests(unittest.TestCase):
    def until_terminal(self, service):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            state = service.snapshot()
            if state["phase"] not in ("running", "stopping"):
                return state
            time.sleep(0.015)
        self.fail("Training did not reach a terminal phase")

    def test_complete_round_and_load_checkpoint(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.GAMES", 1), patch("training.VISITS", 2):
                service.start(1)
                state = self.until_terminal(service)
            self.assertEqual(state["phase"], "finished")
            self.assertEqual(state["games"], 1)
            self.assertGreater(state["samples"], 0)
            self.assertEqual([m["round"] for m in state["metrics"]], [1])
            self.assertGreater(state["metrics"][0]["policy"], 0)
            self.assertEqual(len(state["board"]), 81)
            self.assertIsNotNone(state["last"])
            paths = list(Path(output).glob("*.pt"))
            self.assertEqual(len(paths), 1)
            _, checkpoint_round = load_net(paths[0])
            self.assertEqual(checkpoint_round, 1)
            self.assertFalse(list(Path(output).glob("*.tmp")))

    def test_remote_snapshots_flow_into_training_view(self):
        payload = {"phase": "finished", "rounds": 1, "metrics": [{"round": 1, "policy": 2.0, "value": 0.5}],
                   "games": 4, "samples": 40, "elapsed": 3, "board": [0] * 81, "last": None, "checkpoint": ""}
        process = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(json.dumps(payload).encode() + b"\n"),
                                  poll=lambda: 0, wait=lambda **kw: 0)
        service = Training()
        self.addCleanup(service.close)
        service.set_remote(SimpleNamespace(alias="training-gpu", training=lambda rounds: process))
        service.start(1)
        final = self.until_terminal(service)
        self.assertEqual((final["phase"], final["compute"], final["samples"]), ("finished", "training-gpu", 40))
        self.assertTrue(process.stdout.closed)

    def test_stop_and_no_overlapping_runs(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)

            def wait_for_cancel(*args):
                service.cancel.wait(10)
                return None

            with patch.object(service, "_round_data", side_effect=wait_for_cancel):
                service.start(1)
                with self.assertRaises(ValueError):
                    service.start(1)
                service.stop()
                state = self.until_terminal(service)
            self.assertEqual(state["phase"], "cancelled")
            self.assertFalse(state["metrics"])
            self.assertFalse(list(Path(output).iterdir()))

    def test_round_limit_and_closed_state(self):
        service = Training()
        for invalid in (False, 0, 21, 1.5, "2"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.start(invalid)
        service.close()
        with self.assertRaises(ValueError):
            service.start(1)
