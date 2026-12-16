import importlib.util
import sys
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_rating as rating
from rules import Position


def load_heldout_tool():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "qixi_evaluate_heldout_match", root / "tools" / "evaluate_heldout_match.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_verify_tool():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "qixi_verify_mixed", root / "tools" / "verify_mixed.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        self.assertEqual([size for size, _ in first], [9] * 6 + [15] * 12)
        self.assertEqual([size for size, _ in extra], [9] * 2 + [15] * 4)
        self.assertEqual(len(first), 18)
        self.assertEqual(len(extra), 6)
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

    def test_evaluation_openings_are_fixed_legal_and_disjoint(self):
        first, extra = rating.gate_openings()
        promotion = set()
        for size, opening in (*first, *extra):
            promotion.update(rating._opening_family(opening, size))
        pairs = rating.evaluation_openings()
        self.assertEqual(pairs, rating.evaluation_openings())
        self.assertEqual([size for size, _ in pairs], [9, 9] + [15] * 4)
        for size, opening in pairs:
            self.assertFalse(rating._opening_family(opening, size) & promotion)
            position = Position(board=(0,) * (size * size))
            for point in opening:
                position = position.play(int(point))
            self.assertFalse(position.ended)

    def test_heldout_tool_uses_seeded_openings_disjoint_from_all_gates(self):
        tool = load_heldout_tool()
        first, extra = rating.gate_openings()
        for size in (9, 15):
            promotion = set()
            for gate_size, opening in (*first, *extra):
                if gate_size == size:
                    promotion.update(rating._opening_family(opening, size))
            openings = tool.heldout_openings(size, 8, 12345)
            self.assertEqual(openings, tool.heldout_openings(size, 8, 12345))
            self.assertNotEqual(openings, tool.heldout_openings(size, 8, 54321))
            seen = set()
            for opening in openings:
                family = rating._opening_family(opening, size)
                self.assertFalse(family & promotion)
                self.assertFalse(family & seen)
                seen.update(family)
                position = Position(board=(0,) * (size * size))
                for point in opening:
                    position = position.play(int(point))
                self.assertFalse(position.ended)

    def test_verify_tool_reuses_gate_disjoint_openings_and_reports_real_gate_budget(self):
        tool = load_verify_tool()
        first, extra = rating.gate_openings()
        pairs = tool.holdout_openings(3557911, 4)
        self.assertEqual([size for size, _ in pairs], [9] * 4 + [15] * 8)
        for size in (9, 15):
            promotion = set()
            for gate_size, opening in (*first, *extra):
                if gate_size == size:
                    promotion.update(rating._opening_family(opening, size))
            for pair_size, opening in pairs:
                if pair_size == size:
                    self.assertFalse(rating._opening_family(opening, size) & promotion)
        self.assertEqual(tool.GATE_VISITS, rating.GATE_VISITS)

    def test_verify_tool_accepts_bounded_training_epochs(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "tools" / "verify_mixed.py").read_text(encoding="utf-8")
        self.assertIn('parser.add_argument("--train-epochs"', source)
        self.assertIn("training.TRAIN_EPOCHS = args.train_epochs", source)

    def test_mixed_games_returns_swapped_pair_results(self):
        first, _ = rating.gate_openings()
        pairs = [first[0], first[6]]
        calls = []
        updates = []

        def fake_searches(net, positions, visits, cancelled=None, **kwargs):
            calls.append((len(positions), positions[0].size, visits))
            return [position.legal_moves[0] for position in positions]

        with patch.object(rating, "searches", fake_searches), \
                patch.object(rating, "best", lambda root: root):
            games = rating.mixed_games(
                object(), object(), pairs,
                lambda size: 7 if size == 9 else 11, threading.Event(),
                on_update=updates.append)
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
        self.assertGreater(len(updates), 2)
        self.assertGreaterEqual(updates[0]["game"]["ply"], 4)
        self.assertTrue(all(board > 0 for item in updates
                            for board in [sum(stone != 0 for stone in item["game"]["board"])]))
        self.assertEqual([item["completed"] for item in updates],
                         sorted(item["completed"] for item in updates))
        self.assertEqual(updates[-1]["completed"], 4)

    def test_gate_match_finishes_after_first_batch(self):
        calls = []
        visits = []

        def fake(candidate, previous, pairs, visits_for, cancel):
            calls.append(list(pairs))
            visits.append(visits_for(9))
            return results(["win"] * 30 + ["loss"] * 6)

        with patch.object(rating, "mixed_games", fake):
            match = rating.gate_match(None, None, threading.Event())
        self.assertEqual(len(match), 36)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], rating.gate_openings()[0])
        self.assertEqual(visits, [rating.GATE_VISITS])
        self.assertGreaterEqual(rating.score_rate(match), rating.GATE_MIN_RATE)

    def test_gate_match_adds_extra_when_close(self):
        calls = []

        def fake(candidate, previous, pairs, visits_for, cancel):
            calls.append(list(pairs))
            if len(pairs) == 18:
                return results(["win"] * 19 + ["loss"] * 17)
            return results(["win"] * 8 + ["loss"] * 4)

        with patch.object(rating, "mixed_games", fake):
            match = rating.gate_match(None, None, threading.Event())
        self.assertEqual(len(match), 48)
        self.assertEqual(match.count("W"), 27)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1], rating.gate_openings()[1])

    def test_gate_updates_keep_cumulative_progress_across_extra_games(self):
        updates = []

        def fake(candidate, previous, pairs, visits_for, cancel, on_update=None):
            pattern = ["win"] * (19 if len(pairs) == 18 else 8) \
                + ["loss"] * (17 if len(pairs) == 18 else 4)
            rows = results(pattern)
            if on_update:
                on_update({
                    "results": rows,
                    "completed": len(rows),
                    "total": len(rows),
                    "wins": pattern.count("win"),
                    "draws": 0,
                    "losses": pattern.count("loss"),
                    "game": {"number": len(rows)},
                })
            return rows

        with patch.object(rating, "mixed_games", side_effect=fake):
            match = rating.gate_match(None, None, threading.Event(), on_update=updates.append)
        self.assertEqual(len(match), 48)
        self.assertEqual([item["completed"] for item in updates], [36, 48])
        self.assertEqual([item["total"] for item in updates], [36, 48])
        self.assertEqual([item["game"]["number"] for item in updates], [36, 48])
        self.assertEqual((updates[-1]["wins"], updates[-1]["draws"], updates[-1]["losses"]),
                         (27, 0, 21))

    def test_gate_match_returns_none_on_cancel_or_partial(self):
        with patch.object(rating, "mixed_games", return_value=None):
            self.assertIsNone(rating.gate_match(None, None, threading.Event()))
        with patch.object(rating, "mixed_games",
                          return_value=results(["win"] * 35)):
            self.assertIsNone(rating.gate_match(None, None, threading.Event()))
        cancel = threading.Event()
        cancel.set()
        with patch.object(rating, "mixed_games",
                          return_value=results(["win"] * 36)):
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
        self.assertEqual(play.call_args.args[2], rating.evaluation_openings())
        with patch.object(rating, "mixed_games", return_value=None):
            self.assertEqual(rating.benchmark_games(None, None, threading.Event()), "")

    def test_random_games_matches_first_batch_shape(self):
        updates = []

        def fake_searches(net, positions, visits, cancelled=None, **kwargs):
            self.assertEqual(visits, rating.RATING_VISITS)
            return [position.legal_moves[0] for position in positions]

        with patch.object(rating, "searches", fake_searches), \
                patch.object(rating, "best", lambda root: root):
            games = rating.random_games(object(), threading.Event(), on_update=updates.append)
        self.assertEqual(len(games), 12)
        self.assertEqual(Counter(game["size"] for game in games), {9: 4, 15: 8})
        sides = Counter((game["size"], game["side"]) for game in games)
        self.assertEqual(sides, {(9, "black"): 2, (9, "white"): 2,
                                 (15, "black"): 4, (15, "white"): 4})
        self.assertTrue(all(game["result"] in ("win", "draw", "loss") for game in games))
        self.assertGreater(len(updates), 2)
        self.assertEqual(updates[-1]["completed"], 12)
        self.assertTrue(any(item["game"]["ply"] > updates[0]["game"]["ply"] for item in updates))
        self.assertTrue(all(game["plies"] >= 4 for game in games))

    def test_random_games_cancel_returns_empty(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(rating, "searches", side_effect=AssertionError):
            self.assertEqual(rating.random_games(object(), cancel), [])


if __name__ == "__main__":
    unittest.main()
