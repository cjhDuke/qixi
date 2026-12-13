import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_profile
import training_selfplay
from az import FCNNetwork


class TrainingSelfPlayTests(unittest.TestCase):
    def test_plan_round_is_deterministic(self):
        first = training_selfplay.plan_round(np.random.default_rng(7), 3, count=5)
        second = training_selfplay.plan_round(np.random.default_rng(7), 3, count=5)
        self.assertEqual(first, second)
        self.assertEqual([task["gameId"] for task in first], [f"3-{i}" for i in range(5)])
        for task in first:
            self.assertIn(task["size"], training_profile.TRAINING_SIZES)
            self.assertIsInstance(task["openingSeed"], int)
            self.assertIsInstance(task["moveSeed"], int)

    def test_play_round_buckets_samples_by_size(self):
        tasks = [
            {"gameId": "7-0", "size": 9, "openingSeed": 1, "moveSeed": 11},
            {"gameId": "7-1", "size": 10, "openingSeed": 2, "moveSeed": 12},
            {"gameId": "7-2", "size": 15, "openingSeed": 3, "moveSeed": 13},
            {"gameId": "7-3", "size": 9, "openingSeed": 4, "moveSeed": 14},
        ]
        net = FCNNetwork(width=8, blocks=1).eval()
        published = []
        started = time.monotonic()
        with patch.object(training_profile, "search_visits", return_value=1):
            result = training_selfplay.play_round(
                net, tasks, np.random.default_rng(5), threading.Event(), published.append
            )
        self.assertLess(time.monotonic() - started, 20)
        self.assertIsNotNone(result)
        sizes = {task["size"] for task in tasks}
        self.assertEqual(set(result["samples"]), sizes)
        self.assertEqual(set(result["gamesBySize"]), sizes)

        for size, samples in result["samples"].items():
            self.assertTrue(samples)
            for planes, policy, value in samples:
                self.assertEqual(planes.shape, (3, size, size))
                self.assertEqual(policy.shape, (size * size,))
                self.assertAlmostEqual(float(policy.sum()), 1.0, places=5)
                self.assertIn(value, (-1, 0, 1))

        health = result["health"]
        completed = health["blackWins"] + health["whiteWins"] + health["draws"]
        self.assertEqual(sum(result["gamesBySize"].values()), completed)
        self.assertEqual(completed, len(tasks))
        self.assertIsInstance(health["averagePlies"], float)

        self.assertTrue(published)
        examples = 0
        for state in published:
            self.assertIn(state["boardSize"], sizes)
            self.assertEqual(len(state["board"]), state["boardSize"] ** 2)
            self.assertIn(state["gameId"], {task["gameId"] for task in tasks})
            self.assertEqual(sum(state["gamesBySize"].values()), state["learning"]["games"])
            example = state["learning"].get("example")
            if example is None:
                continue
            examples += 1
            self.assertEqual(example["kind"], "next")
            self.assertIsNone(example["move"])
            self.assertEqual(example["turn"], 1 if state["board"].count(1) == state["board"].count(-1) else -1)
            self.assertEqual(example["ply"], sum(stone != 0 for stone in state["board"]))
            self.assertTrue(1 <= len(example["candidates"]) <= 5)
            self.assertTrue(any(row["visits"] > 0 for row in example["candidates"]))
            self.assertTrue(all(state["board"][row["move"]] == 0 for row in example["candidates"]))
            self.assertLessEqual(sum(row["visits"] for row in example["candidates"]),
                                 example["visits"])
            self.assertIsNone(example["target"])
        self.assertGreater(examples, 0)

    def test_cancel_before_finish_returns_none(self):
        tasks = [{"gameId": "9-0", "size": 9, "openingSeed": 1, "moveSeed": 2}]
        cancel = threading.Event()
        cancel.set()
        with patch.object(training_profile, "search_visits", return_value=1):
            result = training_selfplay.play_round(
                FCNNetwork(width=8, blocks=1).eval(),
                tasks,
                np.random.default_rng(1),
                cancel,
                lambda state: None,
            )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
