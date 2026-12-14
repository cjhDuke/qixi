import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_profile
import training_selfplay
from az import FCNNetwork, Node
from rules import Position


class TrainingSelfPlayTests(unittest.TestCase):
    def test_root_symmetry_maps_network_policy_back_to_board(self):
        class CornerNet(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.anchor = torch.nn.Parameter(torch.tensor(1.0))

            def forward(self, planes):
                scores = torch.zeros(
                    (len(planes), planes.shape[-2] * planes.shape[-1]),
                    device=planes.device,
                )
                scores[:, 0] = 20.0 + self.anchor
                return scores, torch.zeros(len(planes), device=planes.device)

        indexed_board = np.arange(81).reshape(9, 9)
        net = CornerNet()
        for symmetry in range(8):
            transformed = np.rot90(indexed_board, k=symmetry % 4)
            if symmetry >= 4:
                transformed = transformed[:, ::-1]
            expected, root = int(transformed[0, 0]), training_selfplay.searches(
                net, [Position()], 1, symmetries=[symmetry]
            )[0]
            with self.subTest(symmetry=symmetry):
                self.assertEqual(root.children[expected].count, 1)
                self.assertEqual(sum(child.count for child in root.children.values()), 1)

    def test_same_size_root_noise_uses_each_original_board_mask(self):
        class TrackingRng:
            def __init__(self):
                self.calls = []

            def dirichlet(self, alpha):
                self.calls.append(tuple(alpha))
                weights = np.arange(1, len(alpha) + 1, dtype=np.float64)
                return weights / weights.sum()

        net = FCNNetwork(width=8, blocks=1).eval()
        states = [Position().play(40), Position().play(40)]
        reference = training_selfplay.searches(
            net,
            states,
            1,
            prior_temperature=1.2,
        )
        expected = dict(zip(reference[0].expansion[0], reference[0].expansion[1]))
        for masks in ([True, False], [False, True]):
            rng = TrackingRng()
            roots = training_selfplay.searches(
                net,
                states,
                1,
                rng=rng,
                prior_temperature=1.2,
                noise_total=10.83,
                noise_mask=masks,
            )
            with self.subTest(masks=masks):
                self.assertEqual(len(rng.calls), 1)
                priors = [dict(zip(root.expansion[0], root.expansion[1]))
                          for root in roots]
                noisy = 0 if masks[0] else 1
                quiet = 1 - noisy
                for move, prior in expected.items():
                    self.assertAlmostEqual(priors[quiet][move], prior, places=7)
                differences = [
                    abs(priors[noisy][move] - prior) for move, prior in expected.items()
                ]
                self.assertGreater(max(differences), 1e-5)

    def test_value_labels_follow_each_rows_side_to_move(self):
        planes = np.zeros((3, 9, 9), dtype=np.float32)
        policy = np.full(81, 1 / 81, dtype=np.float32)
        cases = ((1, [1, -1, 1]), (-1, [-1, 1, -1]), (0, [0, 0, 0]))
        for result, expected in cases:
            game = SimpleNamespace(
                size=9,
                moves=(40, 41, 39),
                finished_order=0,
                position=SimpleNamespace(ended=True, result=result, board=(0,) * 81),
                history=[(planes, policy, turn) for turn in (1, -1, 1)],
            )
            samples = training_selfplay._result([game], (9,))["samples"][9]
            with self.subTest(result=result):
                self.assertEqual([value for _, _, value in samples], expected)

    def test_complete_scripted_games_keep_mcts_policy_and_winner_labels(self):
        class ScriptedNet(FCNNetwork):
            def __init__(self, moves):
                super().__init__(width=8, blocks=1)
                self.moves = tuple(moves)

            def forward(self, planes):
                logits = torch.full(
                    (len(planes), 81), -50.0, dtype=planes.dtype, device=planes.device
                )
                occupied = (planes[:, :2].abs().sum(1) > 0).reshape(len(planes), -1)
                for index, row in enumerate(occupied.cpu().numpy()):
                    ply = int(row.sum())
                    legal = np.flatnonzero(row == 0)
                    move = (self.moves[ply]
                            if ply < len(self.moves) and row[self.moves[ply]] == 0
                            else int(legal[0]))
                    logits[index, move] = 50.0
                return logits, torch.zeros(len(planes), dtype=planes.dtype,
                                           device=planes.device)

        cases = (
            ([40, 0, 41, 2, 42, 4, 43, 6, 44], 1,
             [1, -1, 1, -1, 1, -1, 1, -1, 1]),
            ([0, 72, 2, 73, 4, 74, 6, 75, 8, 76], -1,
             [-1, 1, -1, 1, -1, 1, -1, 1, -1, 1]),
        )
        for moves, result, labels in cases:
            task = dict(
                training_selfplay.plan_round(np.random.default_rng(15), 1, 1)[0],
                size=9,
            )
            with self.subTest(result=result), \
                    patch.object(training_profile, "search_visits", return_value=1), \
                    patch.object(training_profile, "root_noise_enabled",
                                 return_value=False):
                played = training_selfplay.play_round(
                    ScriptedNet(moves).eval(),
                    [task],
                    None,
                    threading.Event(),
                    None,
                    target_games=1,
                )
            samples = played["samples"][9]
            self.assertEqual(
                len(samples),
                len(moves),
                ([int(policy.argmax()) for _, policy, _ in samples], played["health"]),
            )
            self.assertEqual([value for _, _, value in samples], labels)
            self.assertEqual([int(policy.argmax()) for _, policy, _ in samples], moves)
            for _, policy, _ in samples:
                self.assertAlmostEqual(float(policy.sum()), 1.0, places=7)
            self.assertEqual(played["health"]["blackWins" if result == 1 else "whiteWins"], 1)

    def test_every_game_starts_empty_and_uses_search_from_move_one(self):
        for size in training_profile.TRAINING_SIZES:
            task = training_selfplay.plan_round(np.random.default_rng(size), 1, 1)[0]
            game = training_selfplay._start_game(dict(task, size=size))
            self.assertEqual(game.position.board, (0,) * (size * size))
            self.assertEqual(game.position.turn, 1)
            self.assertIsNone(game.last)
            self.assertEqual(game.history, [])

    def test_search_distribution_survives_win_block_and_fork_positions(self):
        for size in (9, 15):
            for stones, side in ((4, 1), (4, -1), (3, 1), (3, -1)):
                task = training_selfplay.plan_round(np.random.default_rng(size), 1, 1)[0]
                game = training_selfplay._start_game(dict(task, size=size))
                board = [0] * (size * size)
                board[3:3+stones] = [side] * stones
                if stones == 4:
                    board[2] = -side
                game.position = Position(board=tuple(board), turn=1)
                game.history = [None] * 9
                root = Node(count=9)
                root.children.update({size: Node(count=6), size+1: Node(count=2)})
                with patch.object(training_selfplay, "searches", return_value=[root]):
                    training_selfplay._advance([game], [0], None, 8, None, None)
                self.assertEqual(game.last, size)
                _, policy, turn = game.history[-1]
                self.assertEqual(turn, 1)
                self.assertEqual(np.flatnonzero(policy).tolist(), [size, size+1])
                self.assertEqual(policy[size:size+2].tolist(), [0.75, 0.25])

    def test_side_position_uses_alternative_mcts_target(self):
        task = training_selfplay.plan_round(np.random.default_rng(13), 1, 1)[0]
        game = training_selfplay._start_game(dict(task, size=9))
        main_root = Node(count=10)
        main_root.children.update({1: Node(count=8), 2: Node(count=2)})
        side_root = Node(count=10, total=-4.0)
        side_root.children[40] = Node(count=6)
        side_root.children[41] = Node(count=4)
        with patch.object(training_selfplay, "_choose_opening_move", return_value=1), \
                patch.object(training_selfplay, "_side_position_move", return_value=2), \
                patch.object(training_profile, "SIDE_POSITION_PROB", 1.0), \
                patch.object(training_selfplay, "searches",
                             side_effect=([main_root], [side_root])) as search:
            training_selfplay._advance(
                [game], [0], None, 10, np.random.default_rng(2), None)

        self.assertEqual(search.call_count, 2)
        side_position = search.call_args_list[1].args[1][0]
        self.assertEqual(side_position.board[2], 1)
        self.assertEqual(side_position.turn, -1)
        self.assertEqual(game.moves, [1])
        self.assertEqual(game.side_attempts, 1)
        self.assertEqual(len(game.side_history), 1)
        planes, policy, value, turn, ply = game.side_history[0]
        self.assertEqual(planes.shape, (3, 9, 9))
        self.assertEqual(np.flatnonzero(policy).tolist(), [40, 41])
        for actual, expected in zip(policy[[40, 41]], (0.6, 0.4)):
            self.assertAlmostEqual(float(actual), expected, places=7)
        self.assertAlmostEqual(value, -0.4)
        self.assertEqual(turn, -1)
        self.assertEqual(ply, 1)

    def test_side_positions_are_batched_once_at_round_end(self):
        task = training_selfplay.plan_round(
            np.random.default_rng(17), 1, 1)[0]
        task = dict(task, size=9)
        main_moves = [40, 0, 41, 2, 42, 4, 43, 6, 44]
        side_batches = []
        main_calls = 0

        def search(net, positions, visits, rng=None, **kwargs):
            nonlocal main_calls
            if len(positions) == 1:
                main_calls += 1
                move = main_moves[min(sum(
                    stone != 0 for stone in positions[0].board),
                    len(main_moves) - 1)]
                alternative = next(
                    point for point in positions[0].legal_moves
                    if point != move)
                root = Node(count=10)
                root.children[move] = Node(count=8)
                root.children[alternative] = Node(count=2)
                return [root]
            side_batches.append(list(positions))
            roots = []
            for position in positions:
                root = Node(count=4, total=0.0)
                move = position.legal_moves[0]
                root.children[move] = Node(count=4)
                roots.append(root)
            return roots

        with patch.object(training_profile, "search_visits", return_value=1), \
                patch.object(training_profile, "root_noise_enabled",
                             return_value=False), \
                patch.object(training_profile, "SIDE_POSITION_PROB", 1.0), \
                patch.object(training_selfplay, "_choose_opening_move",
                             side_effect=lambda game, *_: main_moves[
                                 len(game.moves)]), \
                patch.object(training_selfplay, "searches",
                             side_effect=search):
            played = training_selfplay.play_round(
                FCNNetwork(width=8, blocks=1).eval(),
                [task],
                np.random.default_rng(19),
                threading.Event(),
                None,
                target_games=1,
            )

        self.assertEqual(main_calls, len(main_moves))
        self.assertEqual(len(side_batches), 1)
        self.assertEqual(len(side_batches[0]), len(main_moves))
        self.assertEqual(played["health"]["sidePositions"], len(main_moves))

    def test_unvisited_estimate_changes_only_opted_in_search(self):
        root = Node(count=10, total=-9.0)
        root.children.update({0: Node(prior=0.5, count=2, total=0.8), 1: Node(prior=0.5)})
        self.assertEqual(root.select(0.1)[0], 1)
        self.assertEqual(root.select(0.1, parent_estimate=True)[0], 0)

    def test_root_noise_only_during_exploration(self):
        rng = np.random.default_rng(12)
        task = training_selfplay.plan_round(rng, 1, 1)[0]
        for size, limit in training_profile.TEMPERATURE_PLIES.items():
            game = training_selfplay._start_game(dict(task, size=size))
            game.history = [None] * (limit - 1)
            for move, expected in ((1, rng), (2, None)):
                root = Node(count=9)
                root.children[move] = Node(count=8)
                with patch.object(training_selfplay, "searches", return_value=[root]) as search:
                    training_selfplay._advance([game], [0], None, 8, rng, None)
                self.assertIs(search.call_args.args[3], expected)
                self.assertTrue(search.call_args.kwargs["parent_estimate"])

    def test_temperature_decays_without_becoming_deterministic(self):
        for size, limit in training_profile.TEMPERATURE_PLIES.items():
            self.assertEqual(training_profile.move_temperature(0, size), 0.75)
            self.assertEqual(training_profile.move_temperature(limit, size), 0.15)
            self.assertGreater(training_profile.move_temperature(1, size),
                               training_profile.move_temperature(limit - 1, size))
            self.assertTrue(training_profile.root_noise_enabled(limit - 1, size))
            self.assertFalse(training_profile.root_noise_enabled(limit, size))

    def test_duplicate_games_are_collapsed_by_board_symmetry(self):
        moves = [40, 41, 39, 50, 30, 48, 49, 31, 47]
        rotated = []
        for point in moves:
            row, column = divmod(point, 9)
            rotated.append(column * 9 + (8 - row))
        board = tuple(1 if index % 2 else -1 for index in range(81))
        games = [
            SimpleNamespace(
                size=9, moves=moves,
                finished_order=0,
                position=SimpleNamespace(ended=True, result=1, board=board),
                history=[(np.zeros((3, 9, 9), np.float32),
                          np.full(81, 1 / 81, np.float32), 1)],
            ),
            SimpleNamespace(
                size=9, moves=rotated,
                finished_order=1,
                position=SimpleNamespace(ended=True, result=1, board=board),
                history=[(np.zeros((3, 9, 9), np.float32),
                          np.full(81, 1 / 81, np.float32), 1)],
            ),
        ]
        result = training_selfplay._result(games, (9,))
        self.assertEqual(result["gamesBySize"][9], 2)
        self.assertEqual(len(result["samples"][9]), 1)
        self.assertEqual(result["health"]["uniqueGames"], 1)
        self.assertEqual(result["health"]["duplicateGames"], 1)
        capped = training_selfplay._result(games, (9,), target=1)
        self.assertEqual(capped["gamesBySize"][9], 1)
        self.assertEqual(capped["health"]["uniqueGames"], 1)

    def test_per_size_target_discards_only_surplus_after_quota(self):
        planes = np.zeros((3, 9, 9), dtype=np.float32)
        policy = np.full(81, 1 / 81, dtype=np.float32)
        games = [
            SimpleNamespace(
                size=9,
                moves=(index,),
                finished_order=index,
                position=SimpleNamespace(ended=True, result=1, board=(0,) * 81),
                history=[(planes, policy, 1)],
            )
            for index in range(3)
        ]
        result = training_selfplay._result(
            games, (9,), target_by_size={9: 2}
        )
        self.assertEqual(result["gamesBySize"][9], 2)
        self.assertEqual(len(result["samples"][9]), 2)
        self.assertEqual(result["health"]["completedGamesBySize"]["9"], 3)
        self.assertEqual(result["health"]["discardedGamesBySize"]["9"], 1)

    def test_missing_visits_cannot_become_uniform_labels(self):
        task = training_selfplay.plan_round(np.random.default_rng(5), 1, 1)[0]
        game = training_selfplay._start_game(task)
        root = Node()
        root.children[1] = Node()
        with patch.object(training_selfplay, "searches", return_value=[root]):
            with self.assertRaises(RuntimeError):
                training_selfplay._advance([game], [0], None, 1, None, None)
        self.assertFalse(game.history)

    def test_plan_round_is_deterministic(self):
        first = training_selfplay.plan_round(np.random.default_rng(7), 3, count=5)
        second = training_selfplay.plan_round(np.random.default_rng(7), 3, count=5)
        self.assertEqual(first, second)
        self.assertEqual([task["gameId"] for task in first], [f"3-{i}" for i in range(5)])
        for task in first:
            self.assertIn(task["size"], training_profile.TRAINING_SIZES)
            self.assertIsInstance(task["openingSeed"], int)
            self.assertIsInstance(task["moveSeed"], int)

    def test_plan_round_uses_exact_quota_and_per_size_reserves(self):
        plan = training_selfplay.plan_round(
            np.random.default_rng(21), 4, count=200, reserve_count=40
        )
        first = {size: sum(task["size"] == size for task in plan[:200])
                 for size in training_profile.TRAINING_SIZES}
        reserve = {size: sum(task["size"] == size for task in plan[200:])
                   for size in training_profile.TRAINING_SIZES}
        self.assertEqual(first, training_profile.ROUND_QUOTAS)
        self.assertEqual(reserve, training_profile.quota_sizes(40))
        self.assertEqual(len(plan), 240)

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
            self.assertEqual(sum(not planes[:2].any() for planes, _, _ in samples),
                             result["gamesBySize"][size])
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
            self.assertEqual(example["visits"], 1)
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

    def test_preview_reuses_the_actual_search_tree(self):
        task = training_selfplay.plan_round(np.random.default_rng(8), 1, 1)[0]
        game = training_selfplay._start_game(task)
        root = Node(count=9)
        root.children.update({1: Node(count=6), 2: Node(count=2)})
        with patch.object(training_selfplay, "searches", return_value=[root]) as search:
            _, (before, last, trace) = training_selfplay._advance(
                [game], [0], None, 8, np.random.default_rng(0), None, 0)
        search.assert_called_once()
        self.assertIsNone(last)
        self.assertFalse(any(before.board))
        self.assertEqual(trace["visits"], 8)
        for child in trace["candidates"]:
            self.assertEqual(game.history[0][1][child["move"]], child["visits"] / trace["visits"])

    def test_parallel_backend_receives_positions_without_duplicate_network(self):
        class RecordingBackend:
            def __init__(self):
                self.calls = []

            def search(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                self.first_board = tuple(args[0][0].board)
                root = Node(count=1)
                root.children[1] = Node(count=1)
                return [root]

        task = training_selfplay.plan_round(np.random.default_rng(9), 1, 1)[0]
        game = training_selfplay._start_game(task)
        expected_cells = game.position.size * game.position.size
        backend = RecordingBackend()
        training_selfplay._advance(
            [game], [0], None, 1, None, None, backend=backend)
        self.assertEqual(len(backend.calls), 1)
        args, _ = backend.calls[0]
        self.assertEqual(len(args), 3)
        self.assertIsInstance(args[0], list)
        self.assertEqual(backend.first_board, (0,) * expected_cells)
        self.assertNotIn("net", vars(backend))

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
