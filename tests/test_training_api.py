import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))

from remote_compute import (CONTINUOUS_PROFILE_ID, MIXED_PROFILE_ID, RemoteCompute,
                            clean_training_snapshot, complete_training_snapshot,
                            training_payload)
from ssh_password import PasswordRemoteCompute, SSHAddress
import web_host


class TrainingStartTests(unittest.TestCase):
    def test_simulation_changes_only_self_play_and_keeps_start_rating(self):
        with patch("web_host.Training") as mock:
            service = mock.return_value
            web_host.begin_training(service, 3, None, "样例", 1234, None,
                                    MIXED_PROFILE_ID, simulation=True)
            service.start.assert_called_once_with(3, None, "样例 · 快速模拟", 1234, None,
                                                  profile_id=MIXED_PROFILE_ID, simulation_visits=8)
            for invalid in (1, None, "true"):
                with self.assertRaises(ValueError):
                    web_host.begin_training(service, 3, None, "样例", 1234, None,
                                            MIXED_PROFILE_ID, simulation=invalid)

    def test_new_start_uses_continuous_profile_without_board_size(self):
        profile, board_size = web_host.training_start_options(
            {"action": "start", "rounds": 3, "profileId": MIXED_PROFILE_ID})
        self.assertEqual(profile, CONTINUOUS_PROFILE_ID)
        self.assertIsNone(board_size)
        profile, board_size = web_host.training_start_options({"action": "start", "rounds": 3})
        self.assertEqual(profile, CONTINUOUS_PROFILE_ID)
        self.assertIsNone(board_size)

    def test_legacy_board_size_is_still_parsed(self):
        profile, board_size = web_host.training_start_options(
            {"action": "start", "rounds": 3, "boardSize": 15})
        self.assertEqual(profile, CONTINUOUS_PROFILE_ID)
        self.assertEqual(board_size, 15)
        with self.assertRaisesRegex(ValueError, "9 或 15"):
            web_host.training_start_options({"action": "start", "rounds": 3, "boardSize": 13})

    def test_unknown_profile_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "训练方案"):
            web_host.training_start_options(
                {"action": "start", "rounds": 3, "profileId": "gomoku-mixed-v2"})

    def test_start_whitelist_allows_profile_only_as_an_extra_field(self):
        body = {"action": "start", "rounds": 3, "profileId": MIXED_PROFILE_ID, "builtin": 20}
        self.assertIn(set(body) - {"boardSize", "profileId"}, web_host.TRAINING_START_KEYS)
        unknown = {"action": "start", "rounds": 3, "profileId": MIXED_PROFILE_ID, "surprise": 1}
        self.assertNotIn(set(unknown) - {"boardSize", "profileId"}, web_host.TRAINING_START_KEYS)


class SnapshotPaddingTests(unittest.TestCase):
    def test_old_snapshot_gets_mixed_defaults(self):
        padded = web_host.training_snapshot({
            "phase": "running", "rounds": 3, "games": 2, "samples": 10, "elapsed": 1,
            "boardSize": 15, "board": [1] + [0] * 224, "last": 0, "checkpoint": "",
            "metrics": [{"round": 1, "policy": 1.0, "value": 0.5}]})
        self.assertIsNone(padded["profileId"])
        self.assertEqual(padded["trainingSizes"], [15])
        self.assertEqual(padded["playableSizes"], [9, 15])
        self.assertEqual(padded["round"], 1)
        self.assertEqual(padded["completedInRound"], 0)
        self.assertIsNone(padded["gameId"])
        self.assertEqual(padded["ply"], 1)
        self.assertEqual(padded["gamesBySize"], {})

    def test_mixed_snapshot_fields_pass_through(self):
        mixed = {
            "phase": "running", "rounds": 3, "games": 37, "samples": 100, "elapsed": 2,
            "boardSize": 15, "board": [0] * 225, "last": None, "checkpoint": "", "metrics": [],
            "profileId": MIXED_PROFILE_ID, "trainingSizes": [9, 15], "playableSizes": [9, 15],
            "round": 2, "completedInRound": 37, "gameId": "2-37", "ply": 40,
            "gamesBySize": {"9": 12, "15": 25}}
        padded = web_host.training_snapshot(mixed)
        for key in ("profileId", "trainingSizes", "playableSizes", "round",
                    "completedInRound", "gameId", "ply"):
            with self.subTest(key=key):
                self.assertEqual(padded[key], mixed[key])
        self.assertEqual(padded["gamesBySize"], {9: 12, 15: 25})

    def test_plain_snapshot_is_not_mutated(self):
        source = {"phase": "idle", "rounds": 0, "boardSize": 0, "board": []}
        complete_training_snapshot(source)
        self.assertNotIn("trainingSizes", source)


class BeginTrainingTests(unittest.TestCase):
    def test_legacy_start_keeps_the_old_signature(self):
        received = {}

        class OldTraining:
            def start(self, rounds, seed=None, seed_name=None, seed_rating=None, board_size=None):
                received.update(rounds=rounds, seed=seed, seed_name=seed_name,
                                seed_rating=seed_rating, board_size=board_size)
                return "snapshot"

        self.assertEqual(web_host.begin_training(OldTraining(), 2, None, "内置", 1000, 9), "snapshot")
        self.assertEqual(received, {"rounds": 2, "seed": None, "seed_name": "内置",
                                    "seed_rating": 1000, "board_size": 9})

    def test_mixed_start_forwards_the_profile(self):
        class MixedTraining:
            def start(self, rounds, seed=None, seed_name=None, seed_rating=None, board_size=None, *,
                      profile_id=None):
                return profile_id, board_size

        self.assertEqual(web_host.begin_training(MixedTraining(), 2, None, "内置", 1500, None,
                                                 MIXED_PROFILE_ID),
                         (MIXED_PROFILE_ID, None))

    def test_old_remote_is_rejected_before_the_worker_starts(self):
        class LocalTraining:
            remote = None

        class OldRemoteTraining:
            remote = RemoteCompute("qixi-gpu")

        class NewRemoteTraining:
            remote = RemoteCompute("qixi-gpu", capabilities={
                "mixedTraining": True, "continuousTraining": True})

        self.assertIsNone(web_host.training_remote_error(LocalTraining(), MIXED_PROFILE_ID))
        self.assertIsNone(web_host.training_remote_error(NewRemoteTraining(), MIXED_PROFILE_ID))
        self.assertIsNone(web_host.training_remote_error(OldRemoteTraining(), None))
        self.assertIn("过旧", web_host.training_remote_error(OldRemoteTraining(), MIXED_PROFILE_ID))
        self.assertIsNone(web_host.training_remote_error(
            NewRemoteTraining(), CONTINUOUS_PROFILE_ID))
        self.assertIn("过旧", web_host.training_remote_error(
            OldRemoteTraining(), CONTINUOUS_PROFILE_ID))


class RemoteTrainingPayloadTests(unittest.TestCase):
    def test_mixed_payload_carries_profile_sizes_and_seed(self):
        target = RemoteCompute("qixi-gpu", capabilities={"mixedTraining": True})
        with patch.object(RemoteCompute, "_job") as job:
            target.training(2, profile_id=MIXED_PROFILE_ID, training_sizes=[9, 15], random_seed=11)
        self.assertEqual(job.call_args.args[0], "training")
        self.assertEqual(job.call_args.args[1],
                         {"rounds": 2, "profileId": MIXED_PROFILE_ID,
                          "trainingSizes": [9, 15], "randomSeed": 11})

    def test_continuous_payload_carries_builtin_seed_and_simulation_budget(self):
        target = RemoteCompute("qixi-gpu", capabilities={
            "mixedTraining": True, "continuousTraining": True})
        with patch.object(RemoteCompute, "_job") as job:
            target.training(
                5, seed_name="自训 · 第44轮", seed_rating=1854, profile_id=CONTINUOUS_PROFILE_ID,
                training_sizes=[9, 15], random_seed=11, simulation_visits=8, builtin_round=44)
        self.assertEqual(job.call_args.args[1], {
            "rounds": 5, "profileId": CONTINUOUS_PROFILE_ID,
            "trainingSizes": [9, 15], "randomSeed": 11, "simulationVisits": 8,
            "builtinSeed": 44, "seedName": "自训 · 第44轮", "seedRating": 1854,
        })

    def test_continuous_rounds_must_be_five_round_steps(self):
        target = RemoteCompute("qixi-gpu", capabilities={
            "mixedTraining": True, "continuousTraining": True})
        for invalid in (1, 2, 3, 4, 6, 7, 9, 19):
            with self.subTest(invalid=invalid), \
                    self.assertRaisesRegex(ValueError, "5 的倍数"):
                target.training(invalid, profile_id=CONTINUOUS_PROFILE_ID,
                                builtin_round=44)
        with patch.object(RemoteCompute, "_job") as job:
            target.training(15, profile_id=CONTINUOUS_PROFILE_ID, builtin_round=44)
        self.assertEqual(job.call_args.args[1]["rounds"], 15)

    def test_mixed_payload_generates_a_seed_when_missing(self):
        payload = training_payload(1, profile_id=MIXED_PROFILE_ID, training_sizes=(9,))
        self.assertNotIn("randomSeed", payload)
        target = RemoteCompute("qixi-gpu", capabilities={"mixedTraining": True})
        with patch.object(RemoteCompute, "_job") as job:
            target.training(1, profile_id=MIXED_PROFILE_ID)
        self.assertIs(type(job.call_args.args[1]["randomSeed"]), int)
        self.assertEqual(job.call_args.args[1]["trainingSizes"], [9, 10, 11, 12, 13, 14, 15])

    def test_legacy_payload_keeps_board_size(self):
        with patch.object(RemoteCompute, "_job") as job:
            RemoteCompute("qixi-gpu").training(2, board_size=15)
        self.assertEqual(job.call_args.args[1], {"rounds": 2, "boardSize": 15})

    def test_old_worker_refuses_mixed_training(self):
        for capabilities in (None, {}, {"mixedTraining": False}):
            with self.subTest(capabilities=capabilities), \
                    self.assertRaisesRegex(ValueError, "过旧"):
                RemoteCompute("qixi-gpu", capabilities=capabilities).training(
                    1, profile_id=MIXED_PROFILE_ID, training_sizes=[9])

    def test_old_worker_refuses_continuous_training(self):
        for capabilities in (None, {}, {"mixedTraining": True, "continuousTraining": False}):
            with self.subTest(capabilities=capabilities), \
                    self.assertRaisesRegex(ValueError, "连续混训"):
                RemoteCompute("qixi-gpu", capabilities=capabilities).training(
                    5, profile_id=CONTINUOUS_PROFILE_ID, training_sizes=[9],
                    builtin_round=44)

    def test_invalid_profile_sizes_and_seed(self):
        target = RemoteCompute("qixi-gpu", capabilities={"mixedTraining": True})
        with self.assertRaisesRegex(ValueError, "训练方案"):
            target.training(1, profile_id="other-profile")
        for sizes in ([8, 9], [9, 9], [], [16]):
            with self.subTest(sizes=sizes), self.assertRaisesRegex(ValueError, "训练尺寸"):
                target.training(1, profile_id=MIXED_PROFILE_ID, training_sizes=sizes)
        with self.assertRaisesRegex(ValueError, "随机种子"):
            target.training(1, profile_id=MIXED_PROFILE_ID, random_seed="seed")

    def test_password_transport_matches_the_same_rules(self):
        address = SSHAddress("127.0.0.1", 22, "tester")
        target = PasswordRemoteCompute(address, "test-only-password", "SHA256:" + "a" * 43, "/root")
        with self.assertRaisesRegex(ValueError, "过旧"):
            target.training(1, profile_id=MIXED_PROFILE_ID, training_sizes=[9])


class WorkerCapabilityTests(unittest.TestCase):
    class FakeProcess:
        returncode = 0

        def __init__(self, payload):
            self.payload = payload

        def communicate(self, timeout=None):
            return json.dumps(self.payload).encode(), b""

    def check(self, payload):
        with patch.object(RemoteCompute, "popen", return_value=self.FakeProcess(payload)):
            return RemoteCompute("qixi-gpu").check()

    def test_old_worker_without_marker_is_still_compatible(self):
        status = self.check({"protocol": 1, "analysis": True, "gomoku": True,
                             "training": True, "contribution": False, "cuda": False})
        self.assertFalse(status["mixedTraining"])
        self.assertFalse(status["continuousTraining"])

    def test_marker_is_read_only_when_boolean(self):
        status = self.check({"protocol": 1, "analysis": True, "gomoku": True, "training": True,
                             "contribution": False, "cuda": False, "mixedTraining": True,
                             "continuousTraining": True})
        self.assertTrue(status["mixedTraining"])
        self.assertTrue(status["continuousTraining"])
        with self.assertRaisesRegex(RuntimeError, "不兼容"):
            self.check({"protocol": 1, "analysis": True, "gomoku": True, "training": True,
                        "contribution": False, "cuda": False, "mixedTraining": "yes"})
        with self.assertRaisesRegex(RuntimeError, "不兼容"):
            self.check({"protocol": 1, "analysis": True, "gomoku": True, "training": True,
                        "contribution": False, "cuda": False, "continuousTraining": "yes"})


class FrameValidationTests(unittest.TestCase):
    @staticmethod
    def frame(size, **overrides):
        cells = size * size
        state = {"phase": "running", "rounds": 1, "boardSize": size, "board": [0] * cells,
                 "last": None, "metrics": [], "games": 0, "samples": 0,
                 "elapsed": 1, "checkpoint": ""}
        state.update(overrides)
        return json.dumps(state).encode()

    def test_each_frame_uses_its_own_board_size(self):
        for size in (9, 13, 15):
            with self.subTest(size=size):
                cleaned = clean_training_snapshot(self.frame(size), 1, training_sizes=[9, 13, 15])
                self.assertEqual(cleaned["boardSize"], size)

    def test_board_and_last_must_match_the_frame_size(self):
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(15, board=[0] * 81), 1, training_sizes=[9, 15])
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(9, last=81), 1, training_sizes=[9, 15])
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(15), 1, training_sizes=[9, 13])

    def test_legacy_equality_still_applies_without_training_sizes(self):
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(15), 1, board_size=9)
        self.assertEqual(clean_training_snapshot(self.frame(15), 1, board_size=15)["boardSize"], 15)

    def test_mixed_sample_bound_uses_the_largest_training_size(self):
        cleaned = clean_training_snapshot(self.frame(9, samples=50_000), 1, training_sizes=[9, 15])
        self.assertEqual(cleaned["samples"], 50_000)
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(9, samples=70_000), 1, training_sizes=[9, 15])

    def test_candidates_are_checked_against_the_frame_size(self):
        board = [0] * 169
        board[168] = 1
        learning = {
            "stage": "selfplay", "round": 1, "gameTotal": 100, "games": 3,
            "positions": 3 * 169, "batch": 0, "batches": 0,
            "example": {"move": 168, "value": 0.1, "target": None, "visits": 4,
                        "candidates": [{"move": 168, "prior": 0.6, "visits": 4},
                                       {"move": 167, "prior": 0.4, "visits": 0}]}}
        cleaned = clean_training_snapshot(self.frame(13, board=board, last=168, learning=learning),
                                          1, training_sizes=[13])
        self.assertEqual(cleaned["learning"]["example"]["move"], 168)
        self.assertEqual(cleaned["learning"]["example"]["candidates"][1]["move"], 167)

        outside = {**learning, "example": {**learning["example"],
                                           "candidates": [{"move": 169, "prior": 1.0, "visits": 4}]}}
        cleaned = clean_training_snapshot(self.frame(13, board=board, last=168, learning=outside),
                                          1, training_sizes=[13])
        self.assertNotIn("example", cleaned["learning"])

    def test_mixed_snapshot_fields_are_cleaned(self):
        cleaned = clean_training_snapshot(
            self.frame(9, profileId=MIXED_PROFILE_ID, trainingSizes=[9, 15],
                       playableSizes=[9, 15], round=1, completedInRound=4,
                       gameId="1-4", ply=2, gamesBySize={"9": 3, "15": 1}),
            1, training_sizes=[9, 15])
        self.assertEqual(cleaned["profileId"], MIXED_PROFILE_ID)
        self.assertEqual(cleaned["trainingSizes"], [9, 15])
        self.assertEqual(cleaned["gamesBySize"], {9: 3, 15: 1})
        self.assertEqual(cleaned["gameId"], "1-4")
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(9, trainingSizes=[9, 15], round=2),
                                    1, training_sizes=[9, 15])
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(9, trainingSizes=[9], playableSizes=[9]),
                                    1, training_sizes=[9, 15])
        with self.assertRaises(ValueError):
            clean_training_snapshot(self.frame(9, trainingSizes=[9, 15],
                                               gamesBySize={"9": 1, "13": 1}),
                                    1, training_sizes=[9, 15])

    def test_mixed_snapshot_accepts_the_200_game_training_round(self):
        cleaned = clean_training_snapshot(
            self.frame(
                9,
                profileId=MIXED_PROFILE_ID,
                trainingSizes=[9, 15],
                completedInRound=200,
                learning={"stage": "samples", "round": 1, "games": 200,
                          "gameTotal": 200, "positions": 4000,
                          "batch": 0, "batches": 0},
            ),
            1,
            training_sizes=[9, 15],
        )
        self.assertEqual(cleaned["completedInRound"], 200)
        self.assertEqual(cleaned["learning"]["gameTotal"], 200)

    def test_continuous_snapshot_keeps_learning_and_learner_telemetry(self):
        quota = {9: 45, 10: 6, 11: 8, 12: 10, 13: 14, 14: 22, 15: 195}
        cleaned = clean_training_snapshot(
            self.frame(
                15,
                profileId=CONTINUOUS_PROFILE_ID,
                trainingSizes=list(range(9, 16)),
                completedInRound=300,
                gamesBySize={str(size): count for size, count in quota.items()},
                learning={"stage": "mix", "round": 1, "games": 300, "gameTotal": 300,
                          "positions": 6000, "outcomes": [130, 20, 150],
                          "gamesBySize": quota,
                          "fit": 5400, "validation": 600, "historyRounds": 0,
                          "reviewed": 128, "train": 8100, "lr": 5e-5, "scale": 1,
                          "stale": 0, "peak": .5, "inferenceBackend": "cpu-fp32"},
                learner={"device": "cpu", "quota": quota, "valueWeight": .5,
                         "updatePrecision": "fp32", "cpuThreads": 8,
                         "architecture": {"width": 128, "blocks": 8}},
            ),
            1,
            training_sizes=list(range(9, 16)),
        )
        self.assertEqual(cleaned["learning"]["stage"], "mix")
        self.assertEqual(cleaned["learning"]["outcomes"], [130, 20, 150])
        self.assertEqual(cleaned["learning"]["gamesBySize"][15], 195)
        self.assertEqual(cleaned["learning"]["train"], 8100)
        self.assertEqual(cleaned["learner"]["device"], "cpu")
        self.assertEqual(cleaned["learner"]["quota"][15], 195)
        self.assertEqual(cleaned["learner"]["cpuThreads"], 8)


if __name__ == "__main__":
    unittest.main()
