import http.client
import io
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from az import encode, load_net
from remote_compute import clean_training_snapshot
from rules import Position
from training import REPORT_LIMIT, TRAIN_EPOCHS, Training
from training_evaluation import TrainingEvaluation
import training_profile
import web_host


class TrainingTests(unittest.TestCase):
    def until_terminal(self, service):
        deadline = time.monotonic() + 90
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
            with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                    patch("training.GATE_MIN_RATE", 0), \
                    patch.object(
                        training_profile,
                        "quota_sizes",
                        side_effect=lambda count: {
                            size: count if size == 9 else 0
                            for size in training_profile.TRAINING_SIZES
                        },
                    ):
                service.start(1)
                state = self.until_terminal(service)
            self.assertEqual(state["phase"], "finished")
            self.assertEqual(state["games"], 1)
            self.assertGreater(state["samples"], 0)
            self.assertEqual([m["round"] for m in state["metrics"]], [1])
            self.assertGreater(state["metrics"][0]["policy"], 0)
            self.assertIn(state["boardSize"], (9, 15))
            self.assertEqual(len(state["board"]), state["boardSize"] ** 2)
            self.assertIsNotNone(state["last"])
            self.assertTrue(state["gameId"] == "1-0"
                            or state["gameId"].startswith(("gate-", "seed-", "random-", "reference-")))
            self.assertGreater(state["ply"], 0)
            self.assertEqual(state["round"], 1)
            self.assertEqual(state["completedInRound"], 1)
            self.assertEqual(state["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(state["gamesBySize"][9], 1)
            learning = state["learning"]
            self.assertEqual((learning["stage"], learning["round"], learning["games"]), ("complete", 1, 1))
            self.assertEqual(learning["epochs"], TRAIN_EPOCHS)
            self.assertEqual(learning["batch"], learning["batches"])
            self.assertEqual(learning["roundBatches"], learning["batches"] * TRAIN_EPOCHS)
            self.assertEqual(learning["roundBatch"], learning["roundBatches"])
            self.assertEqual(learning["positions"], state["samples"])
            self.assertEqual(sum(learning["targets"]), state["samples"])
            self.assertIn(learning["evaluation"]["phase"],
                          ("gate", "seed", "random", "reference"))
            self.assertEqual(learning["evaluation"]["game"]["size"], state["boardSize"])
            learner = state["learner"]
            self.assertEqual(learner["architecture"], {"arch": "fcn", "width": 32, "blocks": 2})
            self.assertEqual(learner["device"], "cpu")
            self.assertEqual(learner["learningRate"], 0.002)
            self.assertEqual(learner["learningRateSchedule"], "exponential")
            self.assertEqual(learner["learningRateFloor"], 0.00025)
            self.assertEqual(learner["checkpointRound"], 1)
            self.assertEqual(learner["updates"], learning["batches"] * learning["epochs"])
            self.assertEqual(learner["generatedPositions"], state["samples"])
            self.assertGreater(learner["selfPlaySeconds"], 0)
            self.assertAlmostEqual(learner["positionsPerSecond"],
                                   learner["generatedPositions"] / learner["selfPlaySeconds"])
            self.assertEqual(learner["latestBatch"]["epoch"], learning["epochs"])
            self.assertEqual(learner["latestBatch"]["epochs"], learning["epochs"])
            self.assertEqual(learner["latestBatch"]["batch"], learning["batches"])
            self.assertGreater(learner["latestBatch"]["policy"], 0)
            self.assertEqual(state["metrics"][0]["diagnostics"]["trainEpochs"],
                             TRAIN_EPOCHS)
            self.assertEqual(state["metrics"][0]["diagnostics"]["learningRate"], 0.002)
            paths = list(Path(output).glob("*.pt"))
            self.assertEqual(len(paths), 1)
            saved, checkpoint_round = load_net(paths[0])
            self.assertEqual(checkpoint_round, 1)
            self.assertIsNone(saved.board_size)
            payload = torch.load(paths[0], weights_only=True)
            self.assertEqual(payload["formatVersion"], 2)
            self.assertEqual(payload["rules"], "freestyle")
            self.assertEqual(payload["profileId"], "gomoku-mixed-v1")
            self.assertEqual(payload["config"]["arch"], "fcn")
            self.assertEqual(payload["trainedSizes"], [9])
            self.assertEqual(payload["gamesBySize"]["9"], 1)
            self.assertNotIn("boardSize", payload)
            self.assertFalse(list(Path(output).glob("*.tmp")))
            restored = Training(Path(output)).reports()
            self.assertEqual(len(restored), 1)
            report = restored[0]
            self.assertEqual(report["id"], state["runId"])
            self.assertEqual(report["status"], "finished")
            self.assertEqual(report["completedRounds"], 1)
            self.assertEqual(report["metrics"], state["metrics"])
            self.assertEqual(report["checkpoint"], state["checkpoint"])
            self.assertEqual(report["location"], "local")
            self.assertEqual(report["profileId"], "gomoku-mixed-v1")
            self.assertEqual(report["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(report["gamesBySize"]["9"], 1)
            self.assertNotIn("boardSize", report)
            self.assertTrue((Path(output) / Path(report["manifest"]).name).is_file())

    def test_generated_positions_include_final_side_samples(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with service.lock:
                service.state["learning"] = {"stage": "selfplay", "positions": 0}
                service.state["learner"] = {
                    "generatedPositions": 4, "selfPlaySeconds": 1.0,
                    "positionsPerSecond": 4.0,
                }

            def fake_play_round(_net, _plan, _rng, _cancel, publish, **_kwargs):
                publish({
                    "board": [0] * 81, "boardSize": 9, "gameId": "1-0", "ply": 1,
                    "learning": {"positions": 14, "gamesBySize": {9: 0}},
                    "gamesBySize": {9: 0},
                })
                return {
                    "samples": {9: [([], [], 1.0)] * 15},
                    "health": {}, "gamesBySize": {9: 1},
                }

            with patch("training.GAMES", 1), patch("training.VISITS", 2), \
                    patch.object(
                        training_profile,
                        "quota_sizes",
                        side_effect=lambda count: {
                            size: count if size == 9 else 0
                            for size in training_profile.TRAINING_SIZES
                        },
                    ), patch("training.training_selfplay.play_round",
                             side_effect=fake_play_round):
                samples, _health, counts = service._round_data(
                    object(), np.random.default_rng(1), time.monotonic(), 1)
            self.assertEqual(sum(len(items) for items in samples.values()), 15)
            self.assertEqual(counts, {9: 1})
            state = service.snapshot()
            self.assertEqual(state["learning"]["positions"], 15)
            self.assertEqual(state["learner"]["generatedPositions"], 19)
            self.assertAlmostEqual(
                state["learner"]["positionsPerSecond"],
                state["learner"]["generatedPositions"] / state["learner"]["selfPlaySeconds"],
            )

    def test_remote_snapshots_flow_into_training_view(self):
        payload = {"phase": "finished", "rounds": 1, "metrics": [{"round": 1, "policy": 2.0, "value": 0.5}],
                   "games": 4, "samples": 40, "elapsed": 3, "board": [0] * 81, "last": None,
                   "checkpoint": "app/runs/local-training/1234567890ab-latest.pt"}
        process = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(json.dumps(payload).encode() + b"\n"),
                                  poll=lambda: 0, wait=lambda **kw: 0)
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            service.set_remote(SimpleNamespace(alias="training-gpu",
                                               training=lambda rounds, **kwargs: process))
            service.start(1)
            final = self.until_terminal(service)
            self.assertEqual((final["phase"], final["compute"], final["samples"]), ("finished", "training-gpu", 40))
            self.assertTrue(process.stdout.closed)
            self.assertIsNone(final["learning"])  # Older workers keep working.
            self.assertIsNone(final["learner"])
            report, = Training(Path(output)).reports()
            self.assertEqual(report["id"], final["runId"])
            self.assertEqual(report["location"], "remote")
            self.assertEqual(report["checkpoint"], payload["checkpoint"])
            self.assertEqual(report["elapsed"], 3)
            self.assertFalse(list(Path(output).glob("*.pt")))

    def test_fifteen_board_training_and_report(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                    patch("training.gate_match", return_value="W" * 12), \
                    patch("training.benchmark_games", return_value="D" * 12), \
                    patch("training.random_benchmark_games", return_value="W" * 12), \
                    patch.object(
                        training_profile,
                        "quota_sizes",
                        side_effect=lambda count: {
                            size: count if size == 15 else 0
                            for size in training_profile.TRAINING_SIZES
                        },
                    ):
                service.start(1, board_size=15)
                state = self.until_terminal(service)
            self.assertEqual((state["phase"], state["boardSize"]), ("finished", 15))
            self.assertEqual(len(state["board"]), 225)
            self.assertTrue(all(point in (-1, 0, 1) for point in state["board"]))
            checkpoint = Path(output) / f"{state['runId']}-latest.pt"
            saved, checkpoint_round = load_net(checkpoint)
            self.assertEqual(checkpoint_round, 1)
            payload = torch.load(checkpoint, weights_only=True)
            self.assertEqual((saved.board_size, payload["rules"]), (None, "freestyle"))
            self.assertEqual(payload["formatVersion"], 2)
            self.assertNotIn("boardSize", payload)
            report, = Training(Path(output)).reports()
            self.assertNotIn("boardSize", report)
            self.assertEqual(report["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])
            self.assertEqual(report["gamesBySize"]["15"], 1)
            self.assertEqual(report["architecture"]["arch"], "fcn")
            evaluation = TrainingEvaluation(service)
            self.addCleanup(evaluation.close)
            model = next(item for item in evaluation.models() if item.get("runId") == report["id"])
            self.assertEqual((model["boardSize"], tuple(model["sizes"])), (9, (9, 15)))

    def test_optional_remote_learning_validation(self):
        payload = {"phase": "running", "rounds": 1, "games": 0, "samples": 0,
                   "elapsed": 2, "board": [1] + [0] * 80, "last": 0, "metrics": []}
        example = {"move": 0, "turn": 1, "ply": 1, "value": 0.4, "target": None, "visits": 8,
                   "candidates": [{"move": 0, "prior": 0.2, "visits": 4},
                                  {"move": 1, "prior": 0.19, "visits": 4}]}
        learning = {"stage": "selfplay", "round": 1, "games": 0, "gameTotal": 4,
                    "positions": 4, "batch": 0, "batches": 0, "replay": 4, "example": example}
        payload["learning"] = learning

        def cleaned():
            return clean_training_snapshot(json.dumps(payload).encode(), 1)

        self.assertEqual(cleaned()["learning"], learning)
        example["visits"] = 320
        self.assertEqual(cleaned()["learning"], learning)
        example["ply"] = 5
        example["turn"] = -1
        result = cleaned()["learning"]
        self.assertEqual((result["example"]["ply"], result["example"]["turn"]), (1, 1))
        example["ply"] = 1
        example["turn"] = 1
        for invalid_visits in (True, 0, 513):
            example["visits"] = invalid_visits
            result = cleaned()["learning"]
            self.assertIsNotNone(result)
            self.assertNotIn("example", result)
        example["visits"] = 8
        example["candidates"][0]["prior"] = float("nan")
        result = cleaned()
        self.assertEqual(result["board"], payload["board"])
        self.assertNotIn("example", result["learning"])
        example["candidates"][0]["prior"] = 0.2
        learning["replay"] = -1
        learning["targets"] = [1, 1, 1]
        result = cleaned()["learning"]
        self.assertIsNotNone(result)
        self.assertNotIn("replay", result)
        self.assertNotIn("targets", result)
        learning.update(epoch=12, epochs=32, roundBatch=2740, roundBatches=7776)
        result = cleaned()["learning"]
        self.assertEqual((result["epoch"], result["epochs"]), (12, 32))
        self.assertEqual((result["roundBatch"], result["roundBatches"]), (2740, 7776))
        learning["epoch"] = 33
        result = cleaned()["learning"]
        self.assertNotIn("epoch", result)
        self.assertNotIn("epochs", result)
        learning["epoch"] = 12
        learning["roundBatch"] = 9000
        result = cleaned()["learning"]
        self.assertNotIn("roundBatch", result)
        self.assertNotIn("roundBatches", result)

    def test_next_move_preview_validation(self):
        board = [1] + [0] * 80
        payload = {"phase": "running", "rounds": 1, "games": 0, "samples": 0,
                   "elapsed": 2, "board": board, "last": 0, "metrics": []}
        example = {"kind": "next", "move": None, "turn": -1, "ply": 1, "value": -0.2,
                   "target": None, "visits": 8,
                   "candidates": [{"move": 1, "prior": 0.3, "visits": 4},
                                  {"move": 2, "prior": 0.2, "visits": 0}]}
        payload["learning"] = {"stage": "selfplay", "round": 1, "games": 0, "gameTotal": 4,
                               "positions": 4, "batch": 0, "batches": 0, "example": example}

        def cleaned():
            return clean_training_snapshot(json.dumps(payload).encode(), 1)["learning"]

        result = cleaned()["example"]
        self.assertEqual(result["kind"], "next")
        self.assertIsNone(result["move"])
        self.assertEqual((result["ply"], result["turn"]), (1, -1))
        self.assertIsNone(result["target"])

        example["candidates"] = [{"move": 0, "prior": 0.3, "visits": 4}]
        self.assertNotIn("example", cleaned())
        example["candidates"] = [{"move": 1, "prior": 0.3, "visits": 4}]
        example["turn"] = 0
        self.assertNotIn("example", cleaned())
        example["turn"] = -1
        example["target"] = 1
        self.assertNotIn("example", cleaned())
        example["target"] = None
        example["kind"] = ""
        self.assertNotIn("example", cleaned())

    def test_remote_learner_uses_only_optional_valid_fields(self):
        learner = {"architecture": {"width": 32, "blocks": 2}, "device": "cuda", "learningRate": 0.002,
                   "learningRateSchedule": "exponential", "learningRateFloor": 0.00025,
                   "checkpointRound": 1, "updates": 2, "generatedPositions": 100, "selfPlaySeconds": 2.0,
                   "positionsPerSecond": 50.0, "latestBatch": {"round": 1, "batch": 2, "policy": 1.0, "value": 0.4}}
        state = {"phase": "finished", "rounds": 1, "games": 4, "samples": 100, "elapsed": 2,
                 "board": [0] * 81, "last": None, "metrics": [{"round": 1, "policy": 1.1, "value": 0.5}],
                 "learner": learner}

        def read():
            return clean_training_snapshot(json.dumps(state).encode(), 1)

        self.assertEqual(read()["learner"], learner)
        learner["valueWeight"] = 0.15
        learner["latestBatch"].update(gradNorm=1.5, maxGradNorm=2.2, policyEntropy=2.0)
        self.assertEqual(read()["learner"], learner)
        learner["latestBatch"]["gradNorm"] = float("nan")
        self.assertNotIn("gradNorm", read()["learner"]["latestBatch"])
        learner["architecture"]["privatePath"] = "not exposed"
        self.assertNotIn("privatePath", read()["learner"]["architecture"])
        learner["positionsPerSecond"] = float("inf")
        self.assertIsNone(read()["learner"])
        self.assertEqual(read()["metrics"], state["metrics"])

    def test_remote_learner_accepts_multi_epoch_update_counts(self):
        learner = {"architecture": {"width": 32, "blocks": 2}, "device": "cuda",
                   "learningRate": 0.0001, "checkpointRound": 1, "updates": 7776,
                   "generatedPositions": 10000, "selfPlaySeconds": 10.0, "positionsPerSecond": 1000.0,
                   "latestBatch": {"round": 1, "epoch": 32, "epochs": 32, "batch": 243,
                                   "policy": 1.2, "value": 0.5, "gradNorm": 1.5, "maxGradNorm": 2.0,
                                   "policyEntropy": 2.1}}
        state = {"phase": "running", "rounds": 2, "games": 200, "samples": 10000, "elapsed": 20,
                 "board": [0] * 81, "last": None,
                 "metrics": [{"round": 1, "policy": 1.2, "value": 0.5}],
                 "learning": {"stage": "update", "round": 2, "games": 200, "gameTotal": 200,
                              "positions": 10000, "batch": 243, "batches": 243,
                              "epoch": 32, "epochs": 32, "roundBatch": 7776, "roundBatches": 7776},
                 "learner": learner}
        cleaned = clean_training_snapshot(json.dumps(state).encode(), 2)
        self.assertEqual(cleaned["learning"]["epoch"], 32)
        self.assertEqual(cleaned["learning"]["epochs"], 32)
        self.assertEqual(cleaned["learning"]["roundBatch"], 7776)
        self.assertEqual(cleaned["learning"]["roundBatches"], 7776)
        self.assertEqual(cleaned["learner"]["updates"], 7776)
        self.assertEqual(cleaned["learner"]["latestBatch"]["epoch"], 32)
        self.assertEqual(cleaned["learner"]["latestBatch"]["epochs"], 32)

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
            self.assertFalse(list(Path(output).glob("*.pt")))
            report, = service.reports()
            self.assertEqual((report["status"], report["completedRounds"]), ("cancelled", 0))
            self.assertFalse(report["checkpoint"])

    def test_reports_are_bounded_and_do_not_display_untrusted_paths(self):
        with tempfile.TemporaryDirectory() as output:
            directory = Path(output)
            for index in range(35):
                run_id = f"{index:012x}"
                name = f"20261211120000-{run_id}-result.json"
                report = {"id": run_id, "startedAt": "2026-12-11T11:58:00Z", "finishedAt": "2026-12-11T12:00:00Z",
                          "status": "finished", "rounds": 1, "games": 4, "samples": 100, "elapsed": 120,
                          "compute": "本机", "location": "local", "metrics": [{"round": 1, "policy": 0, "value": 0}],
                          "checkpoint": "C:/outside/secret.pt" if index == 34 else
                          f"app/runs/local-training/{run_id}-latest.pt", "manifest": "C:/outside/secret.json",
                          "privateField": "secret"}
                (directory / name).write_text(json.dumps(report), encoding="utf-8")
            (directory / "20261211120000-ffffffffffff-result.json").write_bytes(b"x" * 20000)
            (directory / "unrelated.json").write_bytes(b'{"secret":true}')
            reports = Training(directory).reports()
            self.assertEqual(len(reports), REPORT_LIMIT)
            self.assertEqual(reports[0]["id"], f"{33:012x}")
            self.assertTrue(reports[0]["manifest"].startswith("app/runs/local-training/"))
            self.assertNotIn("secret", json.dumps(reports))
            self.assertNotIn("privateField", reports[0])

    def test_reports_http_requires_session_and_rejects_cross_origin(self):
        with tempfile.TemporaryDirectory() as output:
            base = {}
            close = {}
            root = SimpleNamespace(
                after=lambda *args: None, deiconify=lambda: None,
                protocol=lambda key, *value: close.setdefault(key, value[0]) if value else None)
            fake_desk = SimpleNamespace(snapshot=lambda: {}, close=lambda: None)

            def fake_spawn(args, **kwargs):
                base["authority"] = args[1].split("://", 1)[1].strip("/")
                return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

            def get(path, headers=None):
                conn = http.client.HTTPConnection(base["authority"], timeout=3)
                try:
                    conn.request("GET", path, headers=headers or {})
                    response = conn.getresponse()
                    return response.status, response.read()
                finally:
                    conn.close()

            with patch.object(web_host, "_find_edge", return_value="edge"), \
                    patch.object(web_host, "WebDesk", return_value=fake_desk), \
                    patch.object(web_host, "Training", return_value=Training(Path(output))), \
                    patch.object(web_host.subprocess, "Popen", side_effect=fake_spawn):
                self.assertTrue(web_host.launch(root))
                try:
                    page_status, body = get("/")
                    self.assertEqual(page_status, 200)
                    session = re.search(rb'name="qixi-session" content="([^"]+)"', body)[1].decode()
                    self.assertEqual(get("/api/training-reports")[0], 403)
                    self.assertEqual(get("/api/training-reports",
                                         {"X-Qixi-Session": session, "Origin": "https://example.com"})[0], 403)
                    status, body = get("/api/training-reports", {"X-Qixi-Session": session})
                    self.assertEqual(status, 200)
                    self.assertEqual(json.loads(body), {"runs": []})
                    status, body = get("/api/training", {"X-Qixi-Session": session})
                    self.assertEqual(status, 200)
                    catalog = json.loads(body)
                    self.assertEqual(catalog["ratingAnchor"], 1000)
                    self.assertEqual(catalog["models"][0]["kind"], "anchor")
                    self.assertEqual([model["round"] for model in catalog["models"]
                                      if model["kind"] == "builtin"], [3, 20, 44, 80, 98, 200])
                    self.assertEqual(get("/api/training-reports/arbitrary.json", {"X-Qixi-Session": session})[0], 404)
                finally:
                    close["WM_DELETE_WINDOW"]()

    def test_training_state_snapshot_restores_weights_and_moments(self):
        from training import _restore_training_state, _snapshot_training_state
        net = torch.nn.Linear(2, 2)
        optimizer = torch.optim.AdamW(net.parameters(), lr=0.01)
        inputs = torch.tensor([[1.0, 2.0]])
        for _ in range(2):
            optimizer.zero_grad()
            net(inputs).sum().backward()
            optimizer.step()
        snapshot = _snapshot_training_state(net, optimizer)
        weights = {key: value.clone() for key, value in net.state_dict().items()}
        moments = {key: {name: value.clone() for name, value in values.items()}
                   for key, values in optimizer.state_dict()["state"].items()}
        self.assertTrue(moments)
        for _ in range(2):
            optimizer.zero_grad()
            net(inputs).sum().backward()
            optimizer.step()
        self.assertFalse(all(torch.equal(net.state_dict()[key], value)
                             for key, value in weights.items()))
        _restore_training_state(net, optimizer, snapshot)
        for key, value in weights.items():
            self.assertTrue(torch.equal(net.state_dict()[key], value))
        restored = optimizer.state_dict()["state"]
        self.assertEqual(set(restored), set(moments))
        for key, values in moments.items():
            for name, value in values.items():
                self.assertTrue(torch.equal(restored[key][name], value))

    def test_rejected_rounds_restart_from_accepted_weights(self):
        sample = (encode(Position(board=(0,) * 81)), np.full(81, 1 / 81, dtype=np.float32), 1.0)
        seen = []

        def reject(candidate, previous, cancel, board_size=9, on_update=None):
            seen.append((
                {key: value.detach().cpu().clone()
                 for key, value in candidate.state_dict().items()},
                {key: value.detach().cpu().clone()
                 for key, value in previous.state_dict().items()},
            ))
            return "L" * 12

        def identity(boards, policies, rng):
            return np.stack(boards), np.stack(policies).reshape(len(boards), -1)

        with tempfile.TemporaryDirectory() as output:
            service = Training(Path(output))
            self.addCleanup(service.close)
            with patch("training.GAMES", 1), patch("training.VISITS", 1), \
                    patch.object(Training, "_round_data",
                                 return_value=([sample], {"blackWins": 1, "whiteWins": 0,
                                                          "draws": 0, "averagePlies": 20.0})), \
                    patch("training.replay_sample", return_value=([sample], 0)), \
                    patch("training.augment_batch", side_effect=identity), \
                    patch("training.gate_match", side_effect=reject):
                service.start(2)
                state = self.until_terminal(service)
            self.assertEqual([row["accepted"] for row in state["metrics"]], [False, False])
            self.assertEqual(len(seen), 2)
            first_candidate, first_incumbent = seen[0]
            second_candidate, second_incumbent = seen[1]
            for key in first_incumbent:
                self.assertTrue(torch.equal(first_incumbent[key], second_incumbent[key]))
            self.assertFalse(all(torch.equal(first_candidate[key], second_candidate[key])
                                 for key in first_candidate))

    def test_full_local_history_is_readable_after_restart(self):
        with tempfile.TemporaryDirectory() as output:
            service = Training(output)
            self.addCleanup(service.close)
            with patch.object(service, "_run"):
                service.start(100)
                service.worker.join()
            metrics = [{"round": i, "policy": 1.2, "value": 0.6, "accepted": True,
                        "ratingVersion": 3, "startRating": 1500, "referenceRating": 1500,
                        "match": "WD" * 12, "diagnostics": {"device": "cuda"},
                        "selfPlay": {"positions": list(range(400))}} for i in range(1, 101)]
            with service.lock:
                service._finish_locked("finished", metrics=metrics, games=20000)
            restored = Training(output)
            self.addCleanup(restored.close)
            report, = restored.reports()
            self.assertEqual(report["completedRounds"], 100)
            self.assertEqual(report["metrics"][-1]["round"], 100)
            self.assertGreater((Path(output) / Path(report["manifest"]).name).stat().st_size, 128 * 1024)
            evaluation = TrainingEvaluation(restored)
            self.assertEqual(evaluation._archive_index(report["id"], 99), 99)
            with self.assertRaises(ValueError):
                evaluation._archive_index(report["id"], 101)

    def test_round_limit_and_closed_state(self):
        service = Training()
        for invalid in (False, 0, 101, 1.5, "2"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.start(invalid)
        service.set_remote(SimpleNamespace(alias="test"))
        with self.assertRaisesRegex(ValueError, "远程训练最多支持 20 轮"):
            service.start(21)
        service.set_remote(None)
        service.close()
        with self.assertRaises(ValueError):
            service.start(1)
