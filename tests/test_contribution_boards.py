"""Exercise actual-shape KataGo stdout without connecting or uploading."""
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from cloud_training import CloudTraining, MAX_SESSIONS, _config
from contribution_boards import ContributionBoards, MAX_REPLAY_MOVES

GAME = "aabbccddeeff0012"


def frame(game=GAME, moves=(), move=("B", "B1"), setup=(("B", "A2"), ("W", "A1")), **extra):
    return json.dumps({"gameId": game, "boardXSize": 5, "boardYSize": 4,
                       "turnNumber": len(moves), "initialStones": [list(x) for x in setup],
                       "moves": [list(x) for x in moves], "move": list(move),
                       "rootInfo": {"winrate": 0.52346, "private": "never exposed"},
                       "blackPlayer": "never exposed", **extra})


class ContributionBoardTests(unittest.TestCase):
    def test_capture_pass_and_out_of_order(self):
        viewer = ContributionBoards()
        viewer.accept(frame())
        first = viewer.snapshot()[0]
        self.assertEqual(first["board"][15:17], [0, 1])
        self.assertEqual(first["last"], 16)
        self.assertEqual(first["setupStones"], 2)
        self.assertEqual(first["openingPoints"], [10])
        self.assertEqual(first["blackCaptures"], 1)
        self.assertEqual(first["blackStones"], 2)
        self.assertEqual(first["whiteStones"], 0)
        self.assertAlmostEqual(first["blackWinrate"], 0.5235)
        self.assertNotIn("never exposed", str(first))
        viewer.accept(frame(moves=(("B", "B1"),), move=("W", "pass")))
        viewer.accept(frame())  # An older frame must not overwrite the new one.
        current = viewer.snapshot()[0]
        self.assertEqual(current["moveNumber"], 2)
        self.assertEqual(current["passes"], 1)
        self.assertEqual(current["blackCaptures"], 1)
        self.assertIsNone(current["last"])
        self.assertEqual(current["board"], first["board"])

    def test_actual_candidate_stats_keep_the_played_point_and_ignore_private_fields(self):
        viewer = ContributionBoards()
        candidates = [{"move": point, "prior": 0.08, "visits": 100-i, "edgeVisits": 10-i,
                       "pv": ["never exposed"]} for i, point in enumerate(["A4", "B4", "C4", "D4", "E4", "B1"])]
        candidates += [{"move": "I4", "prior": 0.9, "visits": 900},
                       {"move": "pass", "prior": float("inf"), "visits": 90},
                       {"move": "A3", "prior": 0.8, "visits": True}]
        viewer.accept(frame(moveInfos=candidates))
        replay = viewer.snapshot()[0]["replay"]
        self.assertEqual(replay[0]["candidates"], [[0, .08, 10], [1, .08, 9], [2, .08, 8], [3, .08, 7], [16, .08, 5]])
        self.assertEqual(replay[0]["removed"], [[15, -1, True]])
        self.assertNotIn("never exposed", str(replay))
        viewer.accept(frame(moves=(("B", "B1"),), move=("W", "pass")))
        replay = viewer.snapshot()[0]["replay"]
        self.assertEqual([entry["moveNumber"] for entry in replay], [1, 2])
        self.assertEqual(replay[1]["candidates"], [])
        self.assertEqual(replay[1]["removed"], [])

    def test_replay_is_bounded_and_missing_frames_are_not_imputed(self):
        viewer = ContributionBoards()
        moves = []
        for i in range(MAX_REPLAY_MOVES + 2):
            move = ("B" if i % 2 == 0 else "W", "pass")
            viewer.accept(frame(moves=moves, move=move, setup=(), initialTurnNumber=35))
            moves.append(move)
        replay = viewer.snapshot()[0]["replay"]
        self.assertEqual(len(replay), MAX_REPLAY_MOVES)
        self.assertEqual((replay[0]["moveNumber"], replay[-1]["moveNumber"]), (38, 53))
        viewer.accept(frame(moves=[*moves, ("B", "pass")], move=("W", "pass"), setup=(), initialTurnNumber=35))
        self.assertEqual([entry["moveNumber"] for entry in viewer.snapshot()[0]["replay"]], [55])

    def test_official_offset_and_setup_are_distinct_from_move_and_board_counts(self):
        viewer = ContributionBoards()
        setup = (("B", "A2"), ("W", "A1"))
        viewer.accept(frame(initialTurnNumber=37, setup=setup,
                            rootInfo={"winrate": 0.6, "scoreLead": -1.36, "visits": 80}))
        at_38 = viewer.snapshot()[0]
        self.assertEqual(at_38["moveNumber"], 38)
        self.assertEqual(at_38["movesSinceStart"], 1)
        self.assertEqual(at_38["initialTurnNumber"], 37)
        self.assertEqual(at_38["setupStones"], 2)
        self.assertEqual((at_38["blackLead"], at_38["visits"]), (-1.4, 80))
        viewer.accept(frame(initialTurnNumber=37, setup=setup, moves=(("B", "B1"),), move=("W", "E4"),
                            rootInfo={"winrate": 0.56, "scoreLead": 1.1, "visits": 112}))
        at_39 = viewer.snapshot()[0]
        self.assertEqual(at_39["moveNumber"], 39)
        self.assertEqual(at_39["winrates"], [[38, 0.6], [39, 0.56]])
        self.assertEqual(at_38["winrates"], [[38, 0.6]])

    def test_invalid_frames_do_not_replace_a_valid_board(self):
        viewer = ContributionBoards()
        viewer.accept(frame())
        before = viewer.snapshot()
        for line in ("{", frame(game="../secret"), frame(boardXSize=999),
                     frame(moves=(("B", "B1"),), move=("W", "B1")), frame(game="abc", move=("B", "I1")),
                     frame(game="bad", initialTurnNumber=True), frame(game="bad", initialTurnNumber=-12),
                     frame(game="bad", turnNumber=False)):
            viewer.accept(line)
        self.assertEqual(viewer.snapshot(), before)

    def test_mixed_stdout_connects_board_to_upload_and_keeps_unconfirmed_distinct(self):
        manager = CloudTraining(Path(__file__).parent / "nonexistent-boards-test")
        wire = '\n'.join([
            "Connected to https://katagotraining.org/",
            "Downloaded 200 / 1000 bytes for model: https://katagotraining.org/model.bin.gz",
            "Testing loaded net",
            "Maybe predownloading model...",
            "Testing loaded net okay",
            "Starting game 10 (training) (testmodel)",
            "Starting game 11 (training) (testmodel)",
            "Starting game 12 (rating) (testmodel vs kata1-b28-new)",
            "Performance: in the last 75.0 seconds, played 12 moves (0.2/sec) and 201 nn evals (2.680000/sec)",
            frame(), frame(game="aabb", move=("B", "C1")),
            f"Finished game 10 (training), uploaded sgf C:/example/{GAME}.sgf and training data misc (46 rows)",
            "Finished game 11 (training), skipping uploading sgf C:/example/aabb.sgf since it's an empty game",
            frame(game="aa11", move=("B", "D1")),
            frame(game="aa22", move=("B", "D3")),
            "Finished game 12 (rating), uploaded sgf C:/example/aa22.sgf",
        ])
        process = SimpleNamespace(stdout=io.BytesIO(wire.encode()), stdin=io.BytesIO(), wait=lambda: 0)
        manager.process, manager.phase = process, "starting"
        manager._read(process, "fixtureuser", "fixturepass")
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["uploaded"], 2)
        self.assertEqual((snapshot["started"], snapshot["completed"]), (3, 3))
        self.assertEqual((snapshot["trainingUploads"], snapshot["ratingUploads"], snapshot["trainingRows"]), (1, 1, 46))
        boards = {game["id"]: game for game in snapshot["boards"]}
        self.assertEqual(boards[GAME]["trainingRows"], 46)
        self.assertEqual(boards["aa22"]["taskKind"], "rating")
        self.assertIsNone(boards["aa22"]["trainingRows"])
        self.assertEqual(snapshot["performance"]["nnEvalsPerSecond"], 2.68)
        self.assertEqual(snapshot["modelName"], "testmodel vs kata1-b28-new")
        self.assertIsNone(snapshot["download"])
        self.assertEqual({g["id"]: g["status"] for g in snapshot["boards"]},
                         {GAME: "uploaded", "aabb": "finished", "aa11": "ended", "aa22": "uploaded"})
        self.assertNotIn("gameId", str(snapshot["logs"]))
        self.assertIn(b"logGamesAsJson = true\n", _config("user", "password", 2))

    def test_model_label_uses_only_redacted_official_start_line(self):
        with tempfile.TemporaryDirectory() as root:
            manager = CloudTraining(root)
            wire = b"Starting game 99 (training) (please-not-these-credentials)\n"
            process = SimpleNamespace(stdout=io.BytesIO(wire), stdin=io.BytesIO(), wait=lambda: 0)
            manager.process = process
            manager._read(process, "testuser", "not-these")
            snapshot = manager.snapshot()
            self.assertEqual(snapshot["started"], 1)
            self.assertIsNone(snapshot["modelName"])
            self.assertNotIn("not-these", str(snapshot))

    def test_remote_process_can_start_without_local_engine_and_uses_same_parser(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        manager = CloudTraining(temporary.name)
        wire = ('Connected to https://katagotraining.org/\n' + frame() + '\n').encode()
        process = SimpleNamespace(stdout=io.BytesIO(wire), stdin=io.BytesIO(), wait=lambda: 0)
        requested = []
        remote = SimpleNamespace(contribution=lambda config: requested.append(config) or process)
        with patch("cloud_training.threading.Thread", side_effect=lambda target, args, daemon:
                   SimpleNamespace(start=lambda: target(*args))):
            manager.start("fixtureuser", "fixturepass", 2, remote=remote)
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["execution"], "remote")
        self.assertIn(b'logGamesAsJson = true', requested[0])
        self.assertEqual(snapshot["boards"][0]["status"], "ended")
        self.assertNotIn("fixturepass", str(snapshot))
        saved = manager.history_file.read_text(encoding="utf-8")
        self.assertNotIn("fixturepass", saved)
        self.assertNotIn("fixtureuser", saved)
        self.assertNotIn("https://", saved)
        self.assertEqual(CloudTraining(temporary.name).snapshot()["history"], snapshot["history"])
        self.assertEqual(snapshot["history"][0]["execution"], "remote")
        self.assertEqual(snapshot["history"][0]["phase"], "stopped")

    def test_history_keeps_recent_summary_only_and_ignores_untrusted_records(self):
        with tempfile.TemporaryDirectory() as root:
            manager = CloudTraining(root)
            for i in range(MAX_SESSIONS + 5):
                manager.session_start = (f"{i:032x}", i, 0.0)
                manager.phase = "error" if i == MAX_SESSIONS + 4 else "stopped"
                manager.execution = "local"
                manager.started = i
                manager.training_rows = i * 10
                with patch("cloud_training.time.time", return_value=i), patch("cloud_training.time.monotonic", return_value=10):
                    manager._save_session()
            history = list(CloudTraining(root).snapshot()["history"])
            self.assertEqual(len(history), MAX_SESSIONS)
            self.assertEqual([entry["startedAt"] for entry in history], list(range(MAX_SESSIONS + 4, 4, -1)))
            self.assertEqual((history[0]["phase"], history[0]["trainingRows"]), ("error", (MAX_SESSIONS + 4)*10))
            first = {**history[0], "private": "do not load me"}
            invalid = {**history[1], "duration": True}
            manager.history_file.write_text(json.dumps([invalid, first]), encoding="utf-8")
            self.assertEqual(CloudTraining(root).snapshot()["history"], (history[0],))

    def test_history_write_failure_leaves_summary_available(self):
        with tempfile.TemporaryDirectory() as root:
            manager = CloudTraining(root)
            manager.session_start = ("a" * 32, 0, 0)
            manager.phase = "stopped"
            manager.execution = "local"
            with patch("pathlib.Path.replace", side_effect=PermissionError):
                manager._save_session()
            state = manager.snapshot()
            self.assertTrue(state["historySaveFailed"])
            self.assertEqual(len(state["history"]), 1)
            self.assertFalse(manager.history_file.exists())
