import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_profile
from az import FCNNetwork
from rules import Position
from training_profile import (
    PLAYABLE_SIZES,
    PROFILE_ID,
    ROUND_QUOTAS,
    RATING_OPENINGS,
    EXTRA_OPENINGS,
    TRAINING_SIZES,
    make_board,
    move_temperature,
    openings_for,
    quota_sizes,
    sample_sizes,
    search_visits,
    transform_opening,
)


class TrainingProfileTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(PROFILE_ID, "gomoku-mixed-v1")
        self.assertEqual(TRAINING_SIZES, (9, 10, 11, 12, 13, 14, 15))
        self.assertEqual(PLAYABLE_SIZES, (9, 15))
        self.assertEqual(ROUND_QUOTAS,
                         {9: 40, 10: 6, 11: 8, 12: 10, 13: 14, 14: 22, 15: 100})

    def test_round_quotas_are_exact_for_arbitrary_sizes(self):
        self.assertEqual(quota_sizes(200), ROUND_QUOTAS)
        for count in (0, 1, 3, 7, 40, 239):
            quotas = quota_sizes(count)
            self.assertEqual(sum(quotas.values()), count)
            for size in TRAINING_SIZES:
                expected = count * training_profile.SIZE_WEIGHTS[size] / 100
                self.assertLess(abs(quotas[size] - expected), 1)

    def test_sample_sizes_matches_weights(self):
        rng = np.random.default_rng(20261213)
        draws = sample_sizes(rng, 1000)
        self.assertEqual(len(draws), 1000)
        self.assertTrue(set(draws) <= set(TRAINING_SIZES))
        weights = {15: 50, 14: 11, 13: 7, 12: 5, 11: 4, 10: 3, 9: 20}
        for size, weight in weights.items():
            self.assertAlmostEqual(draws.count(size) / 1000, weight / 100, delta=0.06)

    def test_openings_translate_and_remain_legal(self):
        for size in TRAINING_SIZES:
            rated, extra = openings_for(size)
            self.assertEqual(len(rated), len(RATING_OPENINGS))
            self.assertEqual(len(extra), len(EXTRA_OPENINGS))
            for opening in rated + extra:
                self.assertEqual(len(opening), 4)
                self.assertTrue(all(0 <= point < size * size for point in opening))
                position = Position(board=make_board(size))
                for point in opening:
                    position = position.play(point)
                self.assertEqual(sum(stone != 0 for stone in position.board), 4)
                self.assertFalse(position.ended)

    def test_even_sizes_use_all_four_offsets(self):
        for size in (10, 12, 14):
            low = (size - 9) // 2
            rated, extra = openings_for(size)
            offsets = set()
            for opening in rated + extra:
                row, column = divmod(opening[0], size)
                offsets.add((row - 4, column - 4))
            self.assertEqual(offsets, {(low, low), (low, low + 1),
                                       (low + 1, low), (low + 1, low + 1)})

    def test_symmetry_keeps_points_on_board(self):
        opening = openings_for(10)[0][0]
        for symmetry in range(8):
            transformed = transform_opening(opening, 10, symmetry)
            self.assertTrue(all(0 <= point < 100 for point in transformed))
            self.assertEqual(len(set(transformed)), len(transformed))

    def test_search_visits_device_and_interpolation(self):
        net = FCNNetwork(width=8, blocks=1).eval()
        self.assertEqual(search_visits(None, 9), 32)
        self.assertEqual(search_visits(net, 15), 32)
        cuda = SimpleNamespace(parameters=lambda: iter([SimpleNamespace(device=SimpleNamespace(type="cuda"))]))
        expected = {9: 192, 10: 213, 11: 235, 12: 256, 13: 277, 14: 299, 15: 320}
        for size, visits in expected.items():
            self.assertEqual(search_visits(cuda, size), visits)

    def test_move_temperature_interpolation(self):
        expected = {9: 6, 10: 7, 11: 8, 12: 9, 13: 10, 14: 11, 15: 12}
        for size, limit in expected.items():
            self.assertEqual(move_temperature(0, size), 0.75)
            self.assertEqual(move_temperature(limit, size), 0.15)
            self.assertGreater(move_temperature(1, size),
                               move_temperature(limit - 1, size))

    def test_invalid_sizes_are_rejected(self):
        for size in (0, 8, 16, -1, "9"):
            with self.assertRaises(ValueError):
                make_board(size)
            with self.assertRaises(ValueError):
                openings_for(size)
            with self.assertRaises(ValueError):
                search_visits(None, size)
            with self.assertRaises(ValueError):
                move_temperature(0, size)

    def test_make_board_shape(self):
        for size in TRAINING_SIZES:
            board = make_board(size)
            self.assertIsInstance(board, tuple)
            self.assertEqual(len(board), size * size)
            self.assertFalse(any(board))


if __name__ == "__main__":
    unittest.main()
