import sys
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_rating as rating
from rules import Position


def results(pattern):
    return [{
        "opening": index // 2 + 1,
        "side": "black" if index % 2 == 0 else "white",
        "result": value,
        "plies": 1,
        "size": 9,
    } for index, value in enumerate(pattern)]


class TrainingRatingTests(unittest.TestCase):
    def test_gate_openings_match_first_and_extra_sizes(self):
        first, extra = rating.gate_openings()
        self.assertEqual([size for size, _ in first], [9, 9] + [15] * 4)
        self.assertEqual([size for size, _ in extra], [9] * 4 + [15] * 8)
        self.assertEqual(len(first), 6)
        self.assertEqual(len(extra), 12)
        seen = set()
        for size, opening in first + extra:
            key = (size, tuple(opening))
            self.assertNotIn(key, seen)
            seen.add(key)
            self.assertTrue(opening)
            self.assertEqual(len(set(opening)), len(opening))
            self.assertTrue(all(0 <= point < size * size for point in opening))
            position = Position(board=(0,) * (size * size))
            for point in opening:
                position = position.play(int(point))
            self.assertFalse(position.ended)

    def test_mixed_games_returns_swapped_pair_results(self):
        first, _ = rating.gate_openings()
        pairs = [first[0], first[2]]
        calls = []

        def fake_searches(net, positions, visits, cancelled=None, **kwargs):
            calls.append((len(positions), positions[0].size, visits))
            return [position.legal_moves[0] for position in positions]

        with patch.object(rating, "searches", fake_searches), \
                patch.object(rating, "best", lambda root: root):
            games = rating.mixed_games(
                object(), object(), pairs,
                lambda size: 7 if size == 9 else 11, threading.Event())
        self.assertEqual(len(games), 4)
        self.assertEqual([(game["opening"], game["side"], game["size"])
                          for game in games],
                         [(1, "black", 9), (1, "white", 9),
                          (2, "black", 15), (2, "white", 15)])
        self.assertTrue(all(game["result"] in ("win", "draw", "loss") for game in games))
        self.assertTrue(all(game["plies"] >= 4 for game in games))
        self.assertTrue(calls)
        self.assertTrue(all(visits == (7 if size == 9 else 11)
                            for _, size, visits in calls))

    def test_gate_match_finishes_after_first_batch(self):
        calls = []

        def fake(candidate, previous, pairs, visits_for, cancel):
            calls.append(list(pairs))
            return results(["win"] * 10 + ["loss"] * 2)

        with patch.object(rating, "mixed_games", fake):
            match = rating.gate_match(None, None, threading.Event())
        self.assertEqual(len(match), 12)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], rating.gate_openings()[0])
        self.assertGreaterEqual(rating.score_rate(match), rating.GATE_MIN_RATE)

    def test_gate_match_adds_extra_when_close(self):
        calls = []

        def fake(candidate, previous, pairs, visits_for, cancel):
            calls.append(list(pairs))
            if len(pairs) == 6:
                return results(["win"] * 7 + ["loss"] * 5)
            return results(["win"] * 14 + ["loss"] * 10)

        with patch.object(rating, "mixed_games", fake):
            match = rating.gate_match(None, None, threading.Event())
        self.assertEqual(len(match), 36)
        self.assertEqual(match.count("W"), 21)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], rating.gate_openings()[1])

    def test_gate_match_returns_none_on_cancel_or_partial(self):
        with patch.object(rating, "mixed_games", return_value=None):
            self.assertIsNone(rating.gate_match(None, None, threading.Event()))
        with patch.object(rating, "mixed_games",
                          return_value=results(["win"] * 11)):
            self.assertIsNone(rating.gate_match(None, None, threading.Event()))
        cancel = threading.Event()
        cancel.set()
        with patch.object(rating, "mixed_games",
                          return_value=results(["win"] * 12)):
            self.assertIsNone(rating.gate_match(None, None, cancel))

    def test_score_rate_uses_half_points_for_draws(self):
        self.assertAlmostEqual(rating.score_rate("WWDDLL"), 0.5)
        self.assertAlmostEqual(rating.score_rate("W" * 12), 1.0)
        self.assertIsNone(rating.score_rate(""))

    def test_benchmark_games_returns_twelve_results(self):
        pattern = ["win", "draw", "loss"] * 4
        with patch.object(rating, "mixed_games", return_value=results(pattern)) as play:
            value = rating.benchmark_games(None, None, threading.Event())
        self.assertEqual(value, "WDL" * 4)
        self.assertEqual(len(value), 12)
        self.assertEqual(play.call_args.args[2], rating.gate_openings()[0])
        with patch.object(rating, "mixed_games", return_value=None):
            self.assertEqual(rating.benchmark_games(None, None, threading.Event()), "")

    def test_random_games_matches_first_batch_shape(self):
        def fake_searches(net, positions, visits, cancelled=None, **kwargs):
            self.assertEqual(visits, rating.RATING_VISITS)
            return [position.legal_moves[0] for position in positions]

        with patch.object(rating, "searches", fake_searches), \
                patch.object(rating, "best", lambda root: root):
            games = rating.random_games(object(), threading.Event())
        self.assertEqual(len(games), 12)
        self.assertEqual(Counter(game["size"] for game in games), {9: 4, 15: 8})
        sides = Counter((game["size"], game["side"]) for game in games)
        self.assertEqual(sides, {(9, "black"): 2, (9, "white"): 2,
                                 (15, "black"): 4, (15, "white"): 4})
        self.assertTrue(all(game["result"] in ("win", "draw", "loss") for game in games))
        self.assertTrue(all(game["plies"] >= 4 for game in games))

    def test_random_games_cancel_returns_empty(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(rating, "searches", side_effect=AssertionError):
            self.assertEqual(rating.random_games(object(), cancel), [])


if __name__ == "__main__":
    unittest.main()
