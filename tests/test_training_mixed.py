"""Mixed-size training plan, v2 checkpoints and report compatibility."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import load_net
from training import Training
import training_profile
import training_selfplay


class MixedTrainingTests(unittest.TestCase):
    def until_terminal(self, service):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = service.snapshot()
            if state["phase"] not in ("running", "stopping"):
                return state
            time.sleep(0.01)
        self.fail("Mixed training did not reach a terminal phase")

    def test_plan_round_keeps_size_and_seed_per_game(self):
        with patch.object(training_profile, "sample_sizes", return_value=[9, 15, 12]):
            plan = training_selfplay.plan_round(np.random.default_rng(3), 4, count=3)
        self.assertEqual([task["gameId"] for task in plan], ["4-0", "4-1", "4-2"])
        self.assertEqual([task["size"] for task in plan], [9, 15, 12])
        self.assertTrue(all(set(task) == {"gameId", "size", "openingSeed", "moveSeed"}
                            for task in plan))
        self.assertTrue(all(0 <= task["openingSeed"] < 2 ** 31 - 1 for task in plan))
        self.assertTrue(all(0 <= task["moveSeed"] < 2 ** 31 - 1 for task in plan))

    def test_v2_checkpoint_and_report_record_mixed_sizes(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.GAMES", 2), patch("training.VISITS", 1), \
                    patch.object(training_profile, "sample_sizes", return_value=[9, 15]), \
                    patch("training.gate_match", return_value="W" * 12), \
                    patch("training.benchmark_games", return_value="D" * 12), \
                    patch("training.random_benchmark_games", return_value="W" * 12):
                service.start(1, board_size=15)
                state = self.until_terminal(service)
            self.assertEqual(state["phase"], "finished")
            self.assertEqual(state["profileId"], "gomoku-mixed-v1")
            self.assertEqual(state["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(state["playableSizes"], [9, 15])
            self.assertEqual(state["games"], 2)
            self.assertEqual(state["completedInRound"], 2)
            self.assertEqual(state["gamesBySize"][9], 1)
            self.assertEqual(state["gamesBySize"][15], 1)
            self.assertIn(state["boardSize"], (9, 15))
            self.assertEqual(len(state["board"]), state["boardSize"] ** 2)
            self.assertTrue(state["gameId"].startswith("1-"))
            self.assertGreaterEqual(state["ply"], 0)
            self.assertIsNone(state["learning"].get("example"))

            path = Path(output) / f"{state['runId']}-latest.pt"
            payload = torch.load(path, weights_only=True)
            self.assertEqual(payload["formatVersion"], 2)
            self.assertEqual(payload["rules"], "freestyle")
            self.assertEqual(payload["profileId"], "gomoku-mixed-v1")
            self.assertEqual(payload["trainedSizes"], [9, 15])
            self.assertEqual(payload["gamesBySize"]["9"], 1)
            self.assertEqual(payload["gamesBySize"]["15"], 1)
            self.assertEqual(payload["config"]["arch"], "fcn")
            self.assertNotIn("boardSize", payload)
            saved, checkpoint_round = load_net(path)
            self.assertEqual(checkpoint_round, 1)
            self.assertIsNone(saved.board_size)

            report, = Training(Path(output)).reports()
            self.assertEqual(report["profileId"], "gomoku-mixed-v1")
            self.assertEqual(report["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(report["gamesBySize"],
                             {"9": 1, "10": 0, "11": 0, "12": 0, "13": 0, "14": 0, "15": 1})
            self.assertNotIn("boardSize", report)
            self.assertEqual(report["metrics"], state["metrics"])

    def test_legacy_report_without_mixed_fields_reads_as_nine(self):
        run = "012345abcdef"
        name = "20261213120000-012345abcdef-result.json"
        report = {
            "id": run, "startedAt": "2026-12-13T11:58:00Z",
            "finishedAt": "2026-12-13T12:00:00Z", "status": "finished",
            "rounds": 1, "games": 1, "samples": 20, "elapsed": 2,
            "compute": "本机", "location": "local", "checkpoint": "",
            "boardSize": 9, "metrics": [{"round": 1, "policy": 1.0, "value": 0.5}],
        }
        with tempfile.TemporaryDirectory() as output:
            directory = Path(output)
            (directory / name).write_text(json.dumps(report), encoding="utf-8")
            restored, = Training(directory).reports()
        self.assertEqual(restored["boardSize"], 9)
        self.assertEqual(restored["trainingSizes"], [9])
        self.assertEqual(restored["gamesBySize"], {"9": 1})
        self.assertNotIn("profileId", restored)


if __name__ == "__main__":
    unittest.main()
