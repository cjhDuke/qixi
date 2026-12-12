"""Training, round archives and local uploads through the report service."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import load_net
from remote_compute import clean_training_snapshot
from training import (
    BUILTINS, BUILTIN_RANDOM_RESULTS, BUILTIN_RESULTS, RATING_ANCHOR, Training,
    benchmark_games, builtin_models, performance, random_benchmark_games,
    random_sanity_adjustment, rated_metrics,
)
from training_evaluation import BASELINE, TrainingEvaluation, custom_checkpoint, trained_checkpoint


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
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            state = service.snapshot()
            if state.get("phase", state.get("status")) not in ("running", "stopping"):
                return state
            time.sleep(.02)
        self.fail("Worker did not finish")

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
        with patch("training.GAMES", 1), patch("training.VISITS", 2):
            self.training.start(1, BASELINE, "内置第 200 轮")
            self.assertEqual(self.finish(self.training)["phase"], "finished")
        report, = TrainingEvaluation(Training(self.root)).reports()
        self.assertEqual(report["seedName"], "内置第 200 轮")
        self.assertEqual(report["seedRating"], 1500)
        metric, = report["metrics"]
        self.assertEqual(metric["startRating"], 1500)
        self.assertEqual(metric["elo"], report["weights"][0]["rating"])
        self.assertEqual(metric["delta"], metric["elo"] - 1500)
        self.assertEqual(metric["ratingVersion"], 2)
        self.assertEqual(len(metric["random"]), 12)
        self.assertEqual(metric["vsSeed"], metric["match"])

    def test_round_archive_evaluation_restart_and_seed(self):
        with patch("training.GAMES", 1), patch("training.VISITS", 2):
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
                self.assertEqual(len(row["match"]), 4)
                self.assertEqual(len(row["vsSeed"]), 4)
                self.assertEqual(row["ratingVersion"], 2)
                self.assertEqual(len(row["random"]), 12)
                self.assertEqual(row["randomScoreRate"],
                                 (row["random"].count("W") + row["random"].count("D") / 2)
                                 / len(row["random"]))
                self.assertGreaterEqual(row["elo"], 1000)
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
            self.assertTrue((self.root / f"{run}-r1-rating-v2.json").is_file())
            seed = trained_checkpoint(self.training, run, 1)[1]
            original = seed.read_bytes()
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
        self.assertEqual(restarted.snapshot(run)["ratingVersion"], 2)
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

    def test_stop_during_comparison_preserves_checkpoint_without_score(self):
        def stop(*args):
            self.training.stop()
            return []
        with patch("training.paired_games", stop), patch("training.VISITS", 1):
            run = self.training.start(1)["runId"]
            self.assertEqual(self.finish(self.training)["phase"], "cancelled")
        report, path = trained_checkpoint(self.training, run)
        self.assertNotIn("elo", report["metrics"][0])
        self.assertEqual(load_net(path)[1], 1)

    def test_custom_catalog_and_v2_evaluation_does_not_overwrite_legacy_file(self):
        custom = self.root / "custom"
        custom.mkdir()
        name = "manual-checkpoint.pt"
        (custom / name).write_bytes(BASELINE.read_bytes())
        with patch("training_evaluation.CUSTOM_ROOT", custom):
            self.assertEqual(custom_checkpoint(name), custom / name)
            uploaded = self.training.upload(BASELINE)
            legacy = self.root / f"{uploaded['id']}-rating.json"
            legacy.write_text('{"version":1}', encoding="utf-8")
            before = legacy.read_bytes()
            with patch("training_evaluation.VISITS", 1):
                self.evaluation.start(uploaded["id"])
                self.assertTrue(self.finish(self.evaluation)["saved"])
            self.assertEqual(legacy.read_bytes(), before)
            catalog = self.evaluation.models()
            custom_item, = [model for model in catalog if model["kind"] == "custom"]
            self.assertEqual((custom_item["file"], custom_item["rating"]), (name, None))
            with self.assertRaises(ValueError):
                custom_checkpoint("../outside.pt")
