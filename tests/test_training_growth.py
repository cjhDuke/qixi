"""Training, round archives and local uploads through the report service."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import load_net, searches
from rules import Position, from_stones
from remote_compute import clean_training_snapshot
from training import (
    BUILTINS, BUILTIN_RANDOM_RESULTS, BUILTIN_RESULTS, FINE_TUNE_LR, FINE_TUNE_MIN_LR,
    RATING_ANCHOR, SCRATCH_LR, SCRATCH_MIN_LR, Training,
    benchmark_games, best_round, builtin_models, freeze_batch_norm, performance, random_benchmark_games,
    random_sanity_adjustment, rated_metrics, gate_match, replay_sample, scheduled_learning_rate, elo_update,
    augment_batch,
)
from az import FCNNetwork, Network
import torch.nn as nn
from training_evaluation import BASELINE, TrainingEvaluation, custom_checkpoint, trained_checkpoint
import training_profile


class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(1)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.training = Training(self.root)
        self.addCleanup(self.training.close)
        self.evaluation = TrainingEvaluation(self.training)
        self.addCleanup(self.evaluation.close)

    def finish(self, service):
        # Four update epochs and the held-out evaluation runs after self-play.
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            state = service.snapshot()
            if state.get("phase", state.get("status")) not in ("running", "stopping"):
                return state
            time.sleep(.02)
        self.fail("Worker did not finish")

    def test_submit_exposes_only_promoted_weights(self):
        service = Training(self.root, manual_submit=True)
        self.addCleanup(service.close)
        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch("training.gate_match", side_effect=["W" * 36, "L" * 12]), \
                patch("training.benchmark_games", return_value="D" * 12), \
                patch("training.random_benchmark_games", return_value="W" * 12):
            run = service.start(2)["runId"]
            state = self.finish(service)
        self.assertTrue(state["pending"])
        self.assertFalse(service.reports())
        self.assertFalse(list(self.root.glob("*.pt")))
        with self.assertRaises(ValueError):
            service.start(1)
        with self.assertRaises(ValueError):
            service.resolve_draft("wrong", True)
        service.resolve_draft(run, True)
        with self.assertRaises(ValueError):
            service.resolve_draft(run, True)
        report, = self.evaluation.reports()
        self.assertEqual(report["completedRounds"], 2)
        self.assertEqual([item["round"] for item in report["weights"]], [1])
        self.assertEqual(load_net(trained_checkpoint(service, run, 1)[1])[1], 1)
        with self.assertRaises(ValueError):
            trained_checkpoint(service, run, 2)

    def test_only_strongest_checkpoint_survives_submit_and_restart(self):
        service = Training(self.root, manual_submit=True)
        self.addCleanup(service.close)
        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch("training.gate_match", side_effect=["W" * 12, "L" * 12]), \
                patch("training.benchmark_games", side_effect=["D" * 12, "W" * 12, "L" * 12]), \
                patch("training.random_benchmark_games", return_value="W" * 12) as random_games:
            run = service.start(2, seed_rating=1500)["runId"]
            state = self.finish(service)
        self.assertTrue(state["metrics"][0]["accepted"])
        self.assertFalse(state["metrics"][1]["accepted"])
        self.assertEqual(state["metrics"][0]["elo"], state["metrics"][1]["elo"])
        self.assertEqual(random_games.call_count, 2)
        self.assertEqual(state["checkpointRound"], 1)
        service.resolve_draft(run, True)
        self.assertEqual(len(list(self.root.glob("*.pt"))), 1)
        report, = self.evaluation.reports()
        self.assertEqual(len(report["metrics"]), 2)
        self.assertEqual([weight["round"] for weight in report["weights"]], [1])
        self.assertEqual(load_net(trained_checkpoint(self.training, run)[1])[1], 1)
        with self.assertRaises(ValueError):
            trained_checkpoint(self.training, run, 2)

    def test_discard_keeps_history_empty(self):
        service = Training(self.root, manual_submit=True)
        self.addCleanup(service.close)
        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch("training.gate_match", return_value="L" * 12):
            run = service.start(1)["runId"]
            self.assertTrue(self.finish(service)["pending"])
        self.assertEqual(service.resolve_draft(run, False)["phase"], "idle")
        self.assertFalse(list(self.root.iterdir()))

    def test_recycle_legacy_model_preserves_other_round_and_history(self):
        service = Training(self.root)
        self.addCleanup(service.close)
        evaluation = TrainingEvaluation(service)
        self.addCleanup(evaluation.close)
        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch("training.gate_match", return_value="W" * 12), \
                patch("training.benchmark_games", return_value="D" * 12), \
                patch("training.random_benchmark_games", return_value="W" * 12):
            run = service.start(2)["runId"]
            self.assertEqual(self.finish(service)["phase"], "finished")
        recycle = self.root / "recycled"
        self.assertEqual(len(evaluation.reports(best_only=True)[0]["weights"]), 1)
        recycle.mkdir()
        for suffix in ("-r1", ""):
            (self.root / f"{run}{suffix}-rating-v2.json").write_text("{}")
        with patch("training_evaluation.recycle_file", side_effect=lambda path: path.rename(recycle / path.name)):
            for invalid in (True, -1, 3, "1"):
                with self.assertRaises(ValueError):
                    evaluation.recycle(run, invalid)
            with self.assertRaises(ValueError):
                evaluation.recycle("../" + run)
            self.assertFalse(list(recycle.iterdir()))
            evaluation.recycle(run, 2)
            self.assertTrue((recycle / f"{run}-rating-v2.json").is_file())
            self.assertTrue((recycle / f"{run}-latest.pt").is_file())
            report, = evaluation.reports()
            self.assertEqual(len(report["metrics"]), 2)
            self.assertEqual([weight["round"] for weight in report["weights"]], [1])
            self.assertTrue(trained_checkpoint(service, run, 1)[1].is_file())
            with self.assertRaises(ValueError):
                evaluation.recycle(run, 2)
            evaluation.recycle(run)
            self.assertFalse(evaluation.reports())
            self.assertEqual(len(list(recycle.iterdir())), 5)

    def test_recycle_import_does_not_touch_source_or_builtins(self):
        run = self.training.upload(BASELINE)["id"]
        with patch("training_evaluation.recycle_file") as recycle:
            self.evaluation.state["status"] = "running"
            with self.assertRaises(ValueError):
                self.evaluation.recycle(run, 1)
            self.evaluation.state["status"] = "idle"
            with self.assertRaises(ValueError):
                self.evaluation.recycle("builtin:200", 1)
            recycle.assert_not_called()
            self.evaluation.recycle(run, 1)
            self.assertEqual(recycle.call_count, 2)
            for call in recycle.call_args_list:
                self.assertEqual(call.args[0].parent, self.root.resolve())
                self.assertIn(run, call.args[0].name)

    def test_builtin_calibration_and_performance(self):
        reference = load_net(BASELINE)[0]
        for index, results in BUILTIN_RESULTS.items():
            model = load_net(BUILTINS / f"round-{index:05}.pt")[0]
            self.assertEqual(benchmark_games(model, reference, threading.Event()), results)
            self.assertEqual(random_benchmark_games(model, threading.Event()),
                             BUILTIN_RANDOM_RESULTS[index])
        self.assertEqual(performance(BUILTIN_RESULTS[200]), 1500)
        self.assertEqual(performance("D" * 12), 1500)
        self.assertGreater(performance("W" * 12), 1500)
        self.assertLess(performance("L" * 12), 1500)
        self.assertEqual(performance("D" * 12, RATING_ANCHOR), RATING_ANCHOR)
        self.assertEqual(random_sanity_adjustment(941, "W" * 12)[0], 184)
        self.assertEqual(random_sanity_adjustment(985, "WWWWWWWWLLLL")[0], 15)
        self.assertLess(random_sanity_adjustment(1500, "L" * 12)[0], 0)
        with self.assertRaises(ValueError):
            performance("LLLL")

    def test_builtin_start_name_and_rating_survive_restart(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                patch("training.GATE_MIN_RATE", 0), \
                patch("training_rating.GATE_VISITS", 1), \
                patch("training_rating.RATING_VISITS", 1):
            self.training.start(1, BASELINE, "内置第 200 轮")
            state = self.finish(self.training)
            self.assertEqual(state["phase"], "finished")
            self.assertEqual(state["learner"]["learningRate"], FINE_TUNE_LR)
            self.assertEqual(state["learner"]["backboneLearningRate"], 1e-5)
        report, = TrainingEvaluation(Training(self.root)).reports()
        self.assertEqual(report["seedName"], "内置第 200 轮")
        self.assertEqual(report["seedRating"], 1500)
        metric, = report["metrics"]
        self.assertEqual(metric["startRating"], 1500)
        self.assertEqual(metric["elo"], report["weights"][0]["rating"])
        self.assertEqual(metric["delta"], metric["elo"] - 1500)
        self.assertEqual(metric["ratingVersion"], 3)
        self.assertEqual(len(metric["random"]), 12)
        self.assertIn(len(metric["match"]), (24, 36, 48))
        self.assertEqual(metric["vsSeed"], metric["reference"])
        self.assertEqual(len(metric["vsSeed"]), 12)

    def test_round_archive_evaluation_restart_and_seed(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                patch("training.GATE_MIN_RATE", 0), \
                patch.object(training_profile, "sample_sizes", return_value=[9]):
            run = self.training.start(3)["runId"]
            state = self.finish(self.training)
            self.assertEqual(state["phase"], "finished")
            report, = self.evaluation.reports()
            self.assertEqual([w["round"] for w in report["weights"]], [1, 2, 3])
            self.assertEqual(report["metrics"], state["metrics"])
            for i in range(1, 4):
                _, path = trained_checkpoint(self.training, run, i)
                self.assertEqual(load_net(path)[1], i)
                row = report["metrics"][i - 1]
                self.assertIn(len(row["match"]), (24, 36, 48))
                self.assertEqual(len(row["vsSeed"]), 12)
                self.assertEqual(row["ratingVersion"], 3)
                self.assertEqual(len(row["random"]), 12)
                self.assertEqual(row["randomScoreRate"],
                                 (row["random"].count("W") + row["random"].count("D") / 2)
                                 / len(row["random"]))
                previous = report["metrics"][i - 2]["elo"] if i > 1 else RATING_ANCHOR
                self.assertEqual(row["ratingAnchor"], RATING_ANCHOR)
                self.assertEqual(row["elo"], previous + row["delta"])
                self.assertEqual(row["delta"], sum(item["delta"] for item in row["ratingAdjustments"]))
                if row["randomScoreRate"] > .5:
                    self.assertGreaterEqual(row["elo"], RATING_ANCHOR)
                elif row["randomScoreRate"] <= .25:
                    self.assertLessEqual(row["elo"], 900)
            for bad in (True, 0, 4, "../"):
                with self.assertRaises(ValueError):
                    trained_checkpoint(self.training, run, bad)
            with patch("training_evaluation.VISITS", 1):
                self.evaluation.start(run, 1)
                self.assertTrue(self.finish(self.evaluation)["saved"])
            restored = TrainingEvaluation(Training(self.root))
            self.assertTrue(restored.snapshot(run, 1)["saved"])
            self.assertEqual(restored.snapshot(run, 3)["status"], "idle")
            weights = restored.reports()[0]["weights"]
            self.assertIn("benchmark", weights[0])
            self.assertIn("randomWins", weights[0]["benchmark"])
            self.assertNotIn("benchmark", weights[-1])
            self.assertTrue((self.root / f"{run}-r1-rating-v3.json").is_file())
            seed = trained_checkpoint(self.training, run, 1)[1]
            original = seed.read_bytes()
            with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                    patch("training.GATE_MIN_RATE", 0):
                self.training.start(1, seed)
                child = self.finish(self.training)
            self.assertEqual(child["phase"], "finished")
            self.assertEqual(child["seed"], seed.name)
            self.assertEqual(original, seed.read_bytes())
            self.assertEqual(len(restored.reports()), 2)

    def test_uploaded_high_round_no_fake_loss_and_saved_benchmark(self):
        uploaded = self.training.upload(BASELINE)
        run = uploaded["id"]
        report, = self.evaluation.reports()
        self.assertEqual(report["sourceRound"], 200)
        self.assertEqual(report["metrics"], [])
        self.assertEqual(trained_checkpoint(self.training, run)[1].read_bytes(), BASELINE.read_bytes())
        with patch("training_evaluation.VISITS", 1):
            self.evaluation.start(run)
            self.assertTrue(self.finish(self.evaluation)["saved"])
        restarted = TrainingEvaluation(Training(self.root))
        self.assertEqual(restarted.snapshot(run)["rounds"], 200)
        self.assertEqual(restarted.reports()[0]["weights"][0]["benchmark"]["scoreRate"], .5)
        self.assertEqual(restarted.snapshot(run)["ratingVersion"], 3)
        self.assertEqual(len(restarted.snapshot(run)["randomResults"]), 12)
        self.assertIsNotNone(restarted.snapshot(run)["rating"])
        with patch("training_evaluation.VISITS", 1):
            catalog = restarted.models()
        self.assertEqual(catalog[0]["kind"], "anchor")
        self.assertEqual(catalog[0]["rating"], RATING_ANCHOR)
        self.assertEqual(len({model["id"] for model in catalog}), len(catalog))
        uploaded_model, = [model for model in catalog if model["kind"] == "upload"]
        self.assertEqual(uploaded_model["rating"], restarted.snapshot(run)["rating"])
        self.assertEqual(uploaded_model["ratingSource"], "evaluation")
        self.assertTrue(all(model["kind"] != "builtin" or "rating" in model
                            for model in catalog))
        invalid = self.root / "invalid.pt"
        invalid.write_bytes(b"invalid")
        with self.assertRaises(Exception):
            self.training.upload(invalid)
        self.assertEqual(len(self.training.reports()), 1)

    def test_ratings_recomputed_from_raw_outcomes(self):
        rows = [{"policy": 1, "value": 1, "round": i, "match": result, "elo": 9999}
                for i, result in enumerate(("WWDD", "LLLL", "DDDD"), 1)]
        rated = rated_metrics(rows)
        self.assertEqual([row["elo"] for row in rated], [1532, 1468, 1468])
        self.assertEqual(rated[0]["winRate"], .5)
        self.assertEqual(rated[0]["scoreRate"], .75)
        payload = dict(rounds=3, phase="finished", metrics=rows, games=12, samples=80,
                       board=[0] * 81, last=None, elapsed=5)
        self.assertEqual(clean_training_snapshot(json.dumps(payload).encode(), 3)["metrics"], rated)
        rows[1].pop("match")
        self.assertNotIn("elo", rated_metrics(rows)[2])
        rows[0]["match"] = "WW"
        with self.assertRaises(ValueError):
            rated_metrics(rows)

    def test_ratings_accept_expanded_first_gate(self):
        row = {"round": 1, "policy": 1, "value": 0.5, "match": "W" * 24,
               "accepted": True}
        rated, = rated_metrics([row])
        self.assertEqual(rated["match"], "W" * 24)
        self.assertEqual(rated["scoreRate"], 1.0)
        self.assertGreater(rated["elo"], RATING_ANCHOR)

    def test_reference_is_diagnostic_when_promotion_gate_exists(self):
        for first in ("DWDDWLLWWLLL", "LWWDWLWWWLWL"):
            match = first + "WL" * 12
            row = dict(round=1, policy=1.0, value=0.5, ratingVersion=3, startRating=1500,
                       referenceRating=1500, accepted=True, match=match, reference=first)
            expected = 1500 + elo_update(1500, match, 1500)
            result = rated_metrics([row])[0]
            self.assertEqual(result["elo"], expected)
            self.assertEqual(result["reference"], first)
            self.assertEqual(rated_metrics([result]), [result])
            row["reference"] = "W" * 12
            self.assertEqual(rated_metrics([row])[0]["elo"], expected)

    def test_reference_is_the_fallback_without_a_promotion_gate(self):
        row = dict(round=1, policy=1.0, value=0.5, ratingVersion=3, startRating=1500,
                   referenceRating=1500, accepted=True, reference="W" * 12)
        result = rated_metrics([row])[0]
        self.assertEqual(result["elo"], 1500 + elo_update(1500, "W" * 12, 1500))

    def test_v2_metrics_keep_promoted_round_after_rating_version_bump(self):
        rows = [
            {"round": 1, "policy": 1.0, "value": 0.5, "match": "W" * 12,
             "accepted": True, "ratingVersion": 2, "startRating": 1500, "referenceRating": 1500},
            {"round": 2, "policy": 1.0, "value": 0.5, "match": "L" * 12,
             "accepted": False, "ratingVersion": 2},
        ]
        rated = rated_metrics(rows)
        self.assertEqual([row.get("accepted") for row in rated], [True, False])
        self.assertTrue(all(isinstance(row.get("elo"), int) for row in rated))
        self.assertEqual(best_round(rated), 1)

    def test_stop_during_comparison_preserves_checkpoint_without_score(self):
        def stop(*args, **kwargs):
            self.training.stop()
            return None
        with patch("training.gate_match", stop), patch("training.GAMES", 1), \
                patch("training.VISITS", 1), \
                patch.object(training_profile, "sample_sizes", return_value=[9]):
            run = self.training.start(1)["runId"]
            self.assertEqual(self.finish(self.training)["phase"], "cancelled")
        report, path = trained_checkpoint(self.training, run)
        self.assertNotIn("elo", report["metrics"][0])
        self.assertEqual(load_net(path)[1], 1)

    def test_gate_rejects_degraded_candidate_and_rolls_back(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch.object(training_profile, "sample_sizes", return_value=[9]), \
                patch("training.gate_match", return_value="L" * 12):
            run = self.training.start(1)["runId"]
            state = self.finish(self.training)
        self.assertEqual(state["phase"], "finished")
        metric, = state["metrics"]
        self.assertFalse(metric["accepted"])
        self.assertEqual(metric["elo"], RATING_ANCHOR)
        self.assertEqual(metric["delta"], 0)
        self.assertEqual(state["learner"]["checkpointRound"], 0)
        self.assertEqual(state["checkpoint"], "")
        self.assertFalse(list(self.root.glob("*.pt")))
        report, = self.training.reports()
        self.assertEqual((report["id"], report["checkpoint"], report["metrics"][0]["accepted"]),
                         (run, "", False))

    def test_close_gate_uses_new_openings_without_tripling_elo(self):
        def games(wins, losses):
            return [{"result": result} for result in ["win"] * wins + ["loss"] * losses]

        with patch("training.paired_games", side_effect=[games(5, 7), games(13, 11)]) as play:
            result = gate_match(None, None, threading.Event())
        self.assertEqual((len(result), result.count("W")), (36, 18))
        openings = [opening for call in play.call_args_list for opening in call.args[2]]
        self.assertEqual(len(set(openings)), 18)
        self.assertEqual(elo_update(1500, "W" * 21 + "L" * 15, 1500), 24)
        for points in (4, 8):
            with self.subTest(points=points), patch("training.paired_games", side_effect=[
                    games(points, 12 - points), games(12, 12)]):
                self.assertEqual(len(gate_match(None, None, threading.Event())), 36)
        with patch("training.paired_games", return_value=games(3, 9)) as play:
            self.assertEqual(len(gate_match(None, None, threading.Event())), 12)
            play.assert_called_once()

    def test_replay_samples_whole_window(self):
        history = [[index] * 4200 for index in range(8)]
        samples, count = replay_sample([-1] * 4500, history, np.random.default_rng(42))
        self.assertEqual(count, 4500)
        self.assertEqual(set(samples[4500:]), set(range(8)))

    def test_self_play_search_has_no_forced_moves(self):
        net = Network(width=4, blocks=1).eval()
        rng = np.random.default_rng(42)
        states = [Position(), Position().play(40),
                  from_stones("gomoku", 9, [37, 38, 39, 40], [36, 1, 2, 3]),
                  from_stones("gomoku", 9, [36, 1, 2, 3], [37, 38, 39, 40])]
        with patch("az.tactical_move", side_effect=AssertionError), patch("az.wins", side_effect=AssertionError):
            for state, root in zip(states, searches(net, states, 3, rng)):
                self.assertEqual(set(root.children), set(state.legal_moves))
                self.assertEqual(sum(child.count for child in root.children.values()), 3)

    def test_batch_symmetries_keep_policy_aligned(self):
        board = np.zeros((3, 9, 9), np.float32)
        board[0, 1, 2] = 1
        planes, policies = augment_batch([board] * 64, [board[0].flatten()] * 64,
                                         np.random.default_rng(42))
        np.testing.assert_array_equal(planes[:, 0].reshape(64, 81), policies)
        self.assertEqual(len(set(policies.argmax(axis=1))), 8)

    def test_learning_rate_schedule_applies_to_scratch_and_fine_tune(self):
        for base, floor in ((SCRATCH_LR, SCRATCH_MIN_LR),
                            (FINE_TUNE_LR, FINE_TUNE_MIN_LR)):
            first = scheduled_learning_rate(base, floor, 1)
            second = scheduled_learning_rate(base, floor, 2)
            self.assertEqual(first, base)
            self.assertLess(second, first)
            self.assertGreaterEqual(scheduled_learning_rate(base, floor, 100), floor)
        with self.assertRaises(ValueError):
            scheduled_learning_rate(SCRATCH_LR, SCRATCH_MIN_LR, 0)

    def test_exploration_stops_after_opening(self):
        from training import TEMPERATURE_PLIES, move_temperature

        self.training._update(learner={"generatedPositions": 0, "selfPlaySeconds": 0},
                              learning={})
        rng = np.random.default_rng(7)
        with patch("training.GAMES", 2), patch("training.VISITS", 2), \
                patch.object(
                    training_profile,
                    "quota_sizes",
                    side_effect=lambda count: {
                        size: count if size == 9 else 0
                        for size in training_profile.TRAINING_SIZES
                    },
                ), \
                patch("training_selfplay.searches", wraps=searches) as search:
            samples, health, counts = self.training._round_data(
                FCNNetwork(width=4, blocks=1).eval(), rng, time.monotonic(), 1)
        self.assertTrue(search.call_args_list)
        for call in search.call_args_list:
            if call.args[3] is None:
                continue  # 探索期结束后不再向根先验注入噪声。
            self.assertIs(call.args[3], rng)
        for size, items in samples.items():
            for board, policy, result in items:
                self.assertEqual(size, 9)
                self.assertAlmostEqual(float(policy.sum()), 1)
                self.assertFalse(np.any(policy * board[:2].sum(axis=0).flatten()))
                self.assertGreaterEqual(result, -1)
                self.assertLessEqual(result, 1)
        self.assertEqual(sum(health[key] for key in ("blackWins", "whiteWins", "draws")), 2)
        self.assertEqual(counts[9], 2)
        for size, limit in TEMPERATURE_PLIES.items():
            self.assertEqual(move_temperature(0, size), 0.75)
            self.assertEqual(move_temperature(limit, size), 0.15)
            self.assertGreater(move_temperature(1, size), move_temperature(limit - 1, size))

    def test_rejection_restores_learner_and_optimizer_but_not_candidate_for_play(self):
        learners, incumbents, optimizers = [], [], []
        adam = torch.optim.AdamW

        def create_optimizer(*args, **kwargs):
            optimizer = adam(*args, **kwargs)
            optimizers.append(optimizer)
            return optimizer

        def compare(candidate, incumbent, cancel, board_size=9, on_update=None):
            learners.append(next(candidate.parameters()).detach().clone())
            incumbents.append(next(incumbent.parameters()).detach().clone())
            return "L" * 12

        with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                patch("training.gate_match", side_effect=compare), \
                patch("training.torch.optim.AdamW", side_effect=create_optimizer):
            self.training.start(2)
            state = self.finish(self.training)
        self.assertEqual(state["phase"], "finished")
        self.assertEqual(len(optimizers), 1)
        self.assertGreater(state["learner"]["updates"], 0)
        self.assertFalse(optimizers[0].state)
        self.assertTrue(torch.equal(*incumbents))
        self.assertFalse(torch.equal(*learners))
        self.assertEqual(state["checkpoint"], "")

    def test_replay_keeps_incumbent_data_after_rollback(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                patch.object(training_profile, "sample_sizes", return_value=[9]), \
                patch("training.gate_match", return_value="L" * 12):
            self.training.start(2)
            state = self.finish(self.training)
        self.assertEqual(state["phase"], "finished")
        self.assertFalse(state["metrics"][0]["accepted"])
        self.assertGreater(state["metrics"][1]["replay"], 0)
        self.assertEqual(state["checkpoint"], "")

    def test_replay_mixes_accepted_rounds(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                patch("training.GATE_MIN_RATE", 0), \
                patch("training.random_benchmark_games", return_value="D" * 12), \
                patch("training.benchmark_games", return_value="D" * 12):
            self.training.start(2)
            state = self.finish(self.training)
        self.assertEqual(state["phase"], "finished")
        rows = state["metrics"]
        self.assertEqual(rows[0]["replay"], 0)
        self.assertGreater(rows[1]["replay"], 0)

    def test_freeze_batch_norm_keeps_running_statistics(self):
        net = Network(width=4, blocks=1)
        net.train()
        freeze_batch_norm(net)
        norms = [module for module in net.modules() if isinstance(module, nn.BatchNorm2d)]
        self.assertTrue(norms)
        self.assertTrue(all(not module.training for module in norms))

    def test_custom_catalog_and_v2_evaluation_does_not_overwrite_legacy_file(self):
        custom = self.root / "custom"
        custom.mkdir()
        name = "manual-checkpoint.pt"
        (custom / name).write_bytes(BASELINE.read_bytes())
        with patch("training_evaluation.CUSTOM_ROOT", custom):
            self.assertEqual(custom_checkpoint(name), (custom / name).resolve(strict=True))
            uploaded = self.training.upload(BASELINE)
            legacy = self.root / f"{uploaded['id']}-rating.json"
            legacy.write_text('{"version":1}', encoding="utf-8")
            before = legacy.read_bytes()
            with patch("training_evaluation.VISITS", 1):
                self.evaluation.start(uploaded["id"])
                self.assertTrue(self.finish(self.evaluation)["saved"])
            self.assertEqual(legacy.read_bytes(), before)
            catalog = self.evaluation.models()
            merged, = [model for model in catalog
                       if any(source.get("kind") == "custom"
                              for source in model.get("sources", []))]
            custom_source, = [source for source in merged["sources"]
                              if source.get("kind") == "custom"]
            self.assertEqual(custom_source["file"], name)
            self.assertEqual({source["kind"] for source in merged["sources"]},
                             {"builtin", "upload", "custom"})
            self.assertEqual(merged["rating"],
                             self.evaluation.snapshot(uploaded["id"])["rating"])
            with self.assertRaises(ValueError):
                custom_checkpoint("../outside.pt")
