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
import training_evaluation
from az import Network
from rules import RULES
from training_evaluation import BASELINE, TrainingEvaluation, trained_checkpoint


RUN_ID = "abcdef012345"
PAIR_SIZES = (9, 9, 15, 15, 15, 15)


def mixed_results(outcome="win"):
    rows = []
    for pair, size in enumerate(PAIR_SIZES):
        for side in ("black", "white"):
            rows.append({"opening": pair + 1, "side": side, "result": outcome,
                         "plies": 12, "size": size})
    return rows


def legacy_results():
    return [{"opening": i // 2 + 1, "side": "black" if i % 2 == 0 else "white",
             "result": "win", "plies": 12} for i in range(12)]


class FakeRating:
    def __init__(self):
        self.pairs = [(size, (40, 41, 31, 49)) for size in PAIR_SIZES]
        self.mixed_calls = []
        self.random_calls = []

    def gate_openings(self):
        return self.pairs, []

    def evaluation_openings(self):
        return self.pairs

    def mixed_games(self, candidate, baseline, pairs, visits, cancel, on_update=None):
        self.mixed_calls.append(pairs)
        return mixed_results()

    def random_games(self, net, cancel, on_update=None):
        self.random_calls.append(net)
        return mixed_results("win")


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

    def test_mixed_evaluation_writes_v3_and_reloads(self):
        self.assertTrue(BASELINE.is_file())
        rating = FakeRating()
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder)
            self.assertEqual(evaluation.snapshot(RUN_ID)["status"], "idle")
            with patch.dict(sys.modules, {"training_rating": rating}), \
                    patch("training_evaluation.VISITS", 1):
                self.assertEqual(evaluation.start(RUN_ID)["status"], "running")
                result = self.terminal(evaluation)
            self.assertEqual(result["status"], "finished", result["error"])
            self.assertTrue(result["saved"])
            self.assertEqual(result["games"], 12)
            self.assertEqual(result["totalGames"], 24)
            self.assertEqual(result["ratingVersion"], 3)
            self.assertEqual(result["trainingSizes"], [9, 15])
            self.assertIsNone(result["boardSize"])
            self.assertEqual(sum(row["size"] == 9 for row in result["results"]), 4)
            self.assertEqual(sum(row["size"] == 15 for row in result["results"]), 8)
            self.assertEqual([row["side"] for row in result["results"][:2]], ["black", "white"])
            self.assertEqual(len(rating.mixed_calls), 1)
            self.assertEqual([size for size, _ in rating.mixed_calls[0]], list(PAIR_SIZES))
            self.assertEqual(len(rating.random_calls), 1)
            saved = Path(folder) / f"{RUN_ID}-rating-v3.json"
            self.assertTrue(saved.is_file())
            payload = json.loads(saved.read_text(encoding="utf-8"))
            self.assertEqual(payload["version"], 3)
            self.assertEqual(payload["trainingSizes"], [9, 15])
            self.assertNotIn("boardSize", payload)
            restarted = TrainingEvaluation(evaluation.training)
            self.assertEqual(restarted.snapshot(RUN_ID), result)
            payload["results"][0]["size"] = 15
            saved.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(restarted.snapshot(RUN_ID)["status"], "idle")

    def test_legacy_v2_result_is_still_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder)
            payload = {"version": 2, "runId": RUN_ID, "rounds": 1, "boardSize": 9,
                       "elapsed": 1.0, "visitsPerMove": 16,
                       "results": legacy_results(), "randomResults": legacy_results()}
            (Path(folder) / f"{RUN_ID}-rating-v2.json").write_text(
                json.dumps(payload), encoding="utf-8")
            state = TrainingEvaluation(evaluation.training).snapshot(RUN_ID)
            self.assertEqual(state["status"], "finished")
            self.assertEqual(state["boardSize"], 9)
            self.assertEqual(state["trainingSizes"], [9])
            self.assertEqual(state["ratingVersion"], 2)
            self.assertNotIn("size", state["results"][0])

    def test_clean_v3_results_requires_mixed_sizes_and_bounds(self):
        clean = TrainingEvaluation._clean_v3_results
        self.assertEqual(len(clean(mixed_results())), 12)
        self.assertIsNotNone(clean(mixed_results())[0]["size"])
        self.assertIsNone(clean(mixed_results()[:11]))
        wrong_sizes = mixed_results()
        wrong_sizes[0]["size"] = 15
        self.assertIsNone(clean(wrong_sizes))
        too_long = mixed_results()
        too_long[2]["plies"] = 15 * 15 + 1
        self.assertIsNone(clean(too_long))
        bad_side = mixed_results()
        bad_side[1]["side"] = "black"
        self.assertIsNone(clean(bad_side))

    def test_models_dedupe_by_sha256_and_drop_size_suffix(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as custom:
            output = Path(folder)
            weight = output / f"{RUN_ID}-latest.pt"
            weight.write_bytes(b"shared-weights")
            (Path(custom) / "copy.pt").write_bytes(b"shared-weights")
            (Path(custom) / "other.pt").write_bytes(b"other-weights")
            reports = [
                {"id": RUN_ID, "location": "local", "completedRounds": 1, "status": "finished",
                 "kind": "upload", "label": "导入模型 · 9 路", "metrics": [],
                 "checkpoint": f"app/runs/local-training/{weight.name}"},
                {"id": "abcdef012346", "location": "local", "completedRounds": 1, "status": "finished",
                 "kind": "training", "metrics": [{"round": 1, "policy": 0.1, "value": 0.9,
                                                  "rating": 1600, "ratingVersion": 3}],
                 "trainingSizes": [9, 10, 11, 12, 13, 14, 15],
                 "checkpoint": "app/runs/local-training/abcdef012346-latest.pt"},
            ]
            (output / "abcdef012346-latest.pt").write_bytes(b"shared-weights")
            training = SimpleNamespace(output=output, reports=lambda: list(reports),
                                       snapshot=lambda: {"phase": "finished"})
            evaluation = TrainingEvaluation(training)
            self.addCleanup(evaluation.close)
            with patch.object(training_evaluation, "CUSTOM_ROOT", Path(custom)), \
                    patch.object(training_evaluation, "builtin_models", lambda: []):
                models = evaluation.models()
            shared = [model for model in models if model.get("sources")]
            merged = next(model for model in shared if len(model["sources"]) == 3)
            self.assertEqual(merged["id"], "abcdef012346:1")
            self.assertEqual(merged["rating"], 1600)
            self.assertEqual(merged["name"], "自训 第 1 轮 · 1600 Elo")
            self.assertEqual(merged["sizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertIn("导入模型 · 待评级", [source["name"] for source in merged["sources"]])
            self.assertFalse(any("9 路" in model.get("name", "") for model in models))
            self.assertEqual(len([m for m in models if m.get("kind") == "custom"]), 1)
            self.assertEqual(len(shared), 2)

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
            self.assertFalse(list(Path(folder).glob("*-rating-v3.json")))
            self.assertFalse(list(Path(folder).glob("*-evaluation.json")))

    def test_live_progress_exposes_counts_board_and_stage_before_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            evaluation = self.setup_service(folder)
            published = threading.Event()
            release = threading.Event()
            self.addCleanup(release.set)

            class StreamingRating(FakeRating):
                def mixed_games(self, candidate, baseline, pairs, visits, cancel, on_update=None):
                    results = mixed_results()[:2]
                    board = [0] * 81
                    board[40] = 1
                    board[41] = -1
                    if on_update:
                        on_update({
                            "results": results,
                            "game": {
                                "number": 1, "opening": 1, "side": "black", "size": 9,
                                "board": board, "last": 41, "ply": 4, "turn": "black",
                                "ended": False, "result": None,
                            },
                        })
                    published.set()
                    release.wait(5)
                    return mixed_results()

            with patch.dict(sys.modules, {"training_rating": StreamingRating()}), \
                    patch("training_evaluation.VISITS", 1):
                evaluation.start(RUN_ID)
                self.assertTrue(published.wait(3))
                live = evaluation.snapshot(RUN_ID)
                self.assertEqual(live["status"], "running")
                self.assertEqual(live["evaluationStage"], "baseline")
                self.assertEqual(live["games"], 2)
                self.assertEqual(live["wins"], 2)
                self.assertEqual(live["completedGames"], 2)
                self.assertEqual(live["totalGames"], 24)
                self.assertEqual(live["currentGame"]["size"], 9)
                self.assertEqual(live["currentGame"]["ply"], 4)
                self.assertEqual(len(live["currentGame"]["board"]), 81)
                release.set()
                final = self.terminal(evaluation)
            self.assertEqual(final["status"], "finished", final["error"])
            self.assertEqual(final["evaluationStage"], "")
            self.assertIsNone(final["currentGame"])
            self.assertEqual(final["completedGames"], 24)
