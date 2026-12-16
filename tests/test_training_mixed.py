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
import training
from training import Training
import training_profile
import training_selfplay


class MixedTrainingTests(unittest.TestCase):
    def test_rated_gate_diagnostics_follow_36_and_48_games(self):
        metric = {"round": 1, "policy": 1.0, "value": 0.0,
                  "accepted": True, "diagnostics": {}}
        first = training.rated_metrics_v2(
            [{**metric, "match": "W" * 36}], 1500, 1500)[0]
        extra = training.rated_metrics_v2(
            [{**metric, "match": "W" * 48}], 1500, 1500)[0]
        self.assertEqual(first["diagnostics"]["gateBySize"],
                         {"9": "W" * 12, "15": "W" * 24})
        self.assertEqual(extra["diagnostics"]["gateBySize"],
                         {"9": "W" * 16, "15": "W" * 32})

    def test_elapsed_continues_during_evaluation_and_freezes_after_finish(self):
        service = Training()
        self.addCleanup(service.close)
        service.local_started = 100
        service._update(phase="running", learning={"stage": "evaluate"}, elapsed=12)
        with patch("training.time.monotonic", return_value=124):
            self.assertEqual(service.snapshot()["elapsed"], 24)
            service._update(phase="finished", elapsed=23)
            self.assertEqual(service.snapshot()["elapsed"], 23)

    def test_evaluation_publishes_live_board_counts_without_persisting_board_twice(self):
        service = Training()
        self.addCleanup(service.close)
        board = [0] * 81
        board[40] = 1
        board[32] = -1
        service._publish_evaluation("gate", {
            "completed": 3, "total": 24, "wins": 2, "draws": 0, "losses": 1,
            "game": {
                "number": 4, "opening": 2, "side": "white", "size": 9,
                "board": board, "last": 32, "ply": 2, "turn": "black",
                "ended": False, "result": None,
            },
        })
        state = service.snapshot()
        self.assertEqual(state["board"], board)
        self.assertEqual((state["boardSize"], state["ply"], state["last"], state["gameId"]),
                         (9, 2, 32, "gate-4"))
        self.assertEqual(state["learning"]["stage"], "evaluate")
        evaluation = state["learning"]["evaluation"]
        self.assertEqual((evaluation["phase"], evaluation["completed"], evaluation["total"]),
                         ("gate", 3, 24))
        self.assertEqual((evaluation["wins"], evaluation["draws"], evaluation["losses"]),
                         (2, 0, 1))
        self.assertEqual(evaluation["game"]["side"], "white")
        self.assertNotIn("board", evaluation["game"])

        service._learning(stage="complete")
        self.assertEqual(service.snapshot()["learning"]["evaluation"]["completed"], 3)
        service._learning(stage="selfplay")
        self.assertNotIn("evaluation", service.snapshot()["learning"])

    def test_mid_round_validation_restores_best_epoch_before_gate(self):
        samples = []
        for marker, value in zip(range(5), (-1.0, 0.0, 1.0, 1.0, -1.0)):
            planes = np.zeros((3, 9, 9), np.float32)
            planes[0].reshape(-1)[marker] = 1
            policy = np.zeros(81, np.float32)
            policy[marker] = 1
            samples.append((planes, policy, value))
        validation_weights = []
        gate_weights = []
        losses = iter((0.2, 0.8))

        def validation(net, data, **kwargs):
            validation_weights.append(next(net.parameters()).detach().cpu().clone())
            return next(losses), sum(len(items) for items in data.values())

        def compare(candidate, incumbent, cancel, *args, **kwargs):
            gate_weights.append(next(candidate.parameters()).detach().cpu().clone())
            return "W" * 36

        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.TRAIN_EPOCHS", 4), \
                    patch.object(service, "_round_data", return_value=({9: samples}, {}, {9: 5})), \
                    patch("training_update.validation_loss", side_effect=validation), \
                    patch("training.gate_match", side_effect=compare), \
                    patch("training.random_benchmark_games", return_value=""), \
                    patch("training.benchmark_games", return_value=""), \
                    patch("training.training_rating.mixed_games", return_value=None):
                service.start(1)
                state = self.until_terminal(service)
        self.assertEqual(state["phase"], "finished", state.get("error"))
        diagnostics = state["metrics"][0]["diagnostics"]
        self.assertEqual(diagnostics["trainEpochs"], 4)
        self.assertEqual(diagnostics["selectedEpoch"], 2)
        self.assertAlmostEqual(diagnostics["validationLoss"], 0.2)
        self.assertEqual(len(validation_weights), 2)
        self.assertTrue(torch.equal(validation_weights[0], gate_weights[0]))
        self.assertFalse(torch.equal(validation_weights[1], gate_weights[0]))

    def test_cpu_training_raises_threads_temporarily_and_restores(self):
        previous = torch.get_num_threads()
        self.addCleanup(torch.set_num_threads, previous)
        torch.set_num_threads(1)
        service = Training()
        self.addCleanup(service.close)
        seen = {}

        def stop_round(*_args):
            seen["threads"] = torch.get_num_threads()
            service.cancel.set()
            return None

        with patch("training.CPU_TRAIN_THREADS", 4), \
                patch("training.os.cpu_count", return_value=12), \
                patch.object(service, "_round_data", side_effect=stop_round):
            service.start(1)
            state = self.until_terminal(service)
        self.assertEqual(state["phase"], "cancelled")
        self.assertEqual(seen["threads"], 4)
        self.assertEqual(torch.get_num_threads(), 1)

    def test_cpu_thread_override_is_applied_and_restored(self):
        previous = torch.get_num_threads()
        self.addCleanup(torch.set_num_threads, previous)
        torch.set_num_threads(1)
        with patch.dict("os.environ", {"QIXI_CPU_THREADS": "2"}):
            with training._cpu_training_threads(torch.device("cpu")) as threads:
                self.assertEqual(threads, 2)
                self.assertEqual(torch.get_num_threads(), 2)
        self.assertEqual(torch.get_num_threads(), 1)

    def until_terminal(self, service):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = service.snapshot()
            if state["phase"] not in ("running", "stopping"):
                return state
            time.sleep(0.01)
        self.fail("Mixed training did not reach a terminal phase")

    def test_plan_round_keeps_size_and_seed_per_game(self):
        plan = training_selfplay.plan_round(
            np.random.default_rng(3), 4, count=3, reserve_count=2
        )
        self.assertEqual([task["gameId"] for task in plan],
                         ["4-0", "4-1", "4-2", "4-3", "4-4"])
        self.assertEqual(len(plan), 5)
        first_counts = {size: sum(task["size"] == size for task in plan[:3])
                        for size in training_profile.TRAINING_SIZES}
        reserve_counts = {size: sum(task["size"] == size for task in plan[3:])
                          for size in training_profile.TRAINING_SIZES}
        self.assertEqual(first_counts, training_profile.quota_sizes(3))
        self.assertEqual(reserve_counts, training_profile.quota_sizes(2))
        self.assertTrue(all(set(task) == {"gameId", "size", "openingSeed", "moveSeed"}
                            for task in plan))
        self.assertTrue(all(0 <= task["openingSeed"] < 2 ** 31 - 1 for task in plan))
        self.assertTrue(all(0 <= task["moveSeed"] < 2 ** 31 - 1 for task in plan))

    def test_v2_checkpoint_and_report_record_mixed_sizes(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.GAMES", 2), patch("training.VISITS", 1), \
                    patch("training.gate_match", return_value="W" * 36), \
                    patch("training.benchmark_games", return_value="D" * 12), \
                    patch("training.random_benchmark_games", return_value="W" * 12), \
                    patch("training.training_rating.mixed_games", return_value=None):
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
            row = report["metrics"][0]
            diag = row["diagnostics"]
            self.assertEqual(diag["policySource"], "mcts-visits")
            self.assertNotIn("tacticalSamples", diag)
            self.assertNotIn("assisted", row["selfPlay"])
            self.assertEqual(diag["gateBySize"], {
                "9": "WWWWWWWWWWWW", "15": "WWWWWWWWWWWWWWWWWWWWWWWW",
            })
            self.assertGreater(diag["gradNorm"], 0)
            self.assertGreater(diag["policyEntropy"], 0)
            self.assertEqual(sum(item["positions"] for item in row["selfPlay"]["bySize"].values()),
                             state["samples"])
            self.assertGreaterEqual(diag["roundSeconds"], diag["selfPlaySeconds"])

    def test_failure_exposes_round_and_actual_cause(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch.object(service, "_round_data", side_effect=RuntimeError("测试中断")):
                service.start(1)
                state = self.until_terminal(service)
            self.assertEqual(state["phase"], "failed")
            self.assertIn("第 1 轮 · 自对弈失败", state["error"])
            self.assertIn("RuntimeError: 测试中断", state["error"])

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
