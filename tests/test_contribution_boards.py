"""Exercise actual-shape KataGo stdout without connecting or uploading."""
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from cloud_training import CloudTraining, _config
from contribution_boards import ContributionBoards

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
            "Starting game 12 (rating) (testmodel)",
            "Performance: in the last 75.0 seconds, played 12 moves (0.2/sec) and 201 nn evals (2.680000/sec)",
            frame(), frame(game="aabb", move=("B", "C1")),
            f"Finished game 10 (training), uploaded sgf C:/example/{GAME}.sgf and training data misc",
            "Finished game 11 (training), skipping uploading sgf C:/example/aabb.sgf since it's an empty game",
            frame(game="aa11", move=("B", "D1")),
        ])
        process = SimpleNamespace(stdout=io.BytesIO(wire.encode()), stdin=io.BytesIO(), wait=lambda: 0)
        manager.process, manager.phase = process, "starting"
        manager._read(process, "fixtureuser", "fixturepass")
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["uploaded"], 1)
        self.assertEqual((snapshot["started"], snapshot["completed"]), (3, 2))
        self.assertEqual(snapshot["performance"]["nnEvalsPerSecond"], 2.68)
        self.assertIsNone(snapshot["download"])
        self.assertEqual({g["id"]: g["status"] for g in snapshot["boards"]},
                         {GAME: "uploaded", "aabb": "finished", "aa11": "ended"})
        self.assertNotIn("gameId", str(snapshot["logs"]))
        self.assertIn(b"logGamesAsJson = true\n", _config("user", "password", 2))

    def test_remote_process_can_start_without_local_engine_and_uses_same_parser(self):
        manager = CloudTraining(Path(__file__).parent / "nonexistent-boards-test")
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
