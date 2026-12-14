"""15 路棋规和 CPU 策略搜索回归。"""
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

import torch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

from az import Network, best, searches
from evaluation import wins as evaluation_wins
from rules import Position, RULES, line, replay, rules_for, wins


def place_stones(size, groups, turn):
    board = [0] * (size * size)
    for color, points in groups.items():
        for point in points:
            board[point] = color
    return Position("gomoku", tuple(board), turn,
                    history=frozenset({tuple(board)}))


class Gomoku15Tests(unittest.TestCase):
    def test_rules_are_size_specific_and_nine_route_stays_unchanged(self):
        self.assertIs(evaluation_wins, wins)
        self.assertEqual(rules_for("gomoku", 15), "freestyle-15")
        self.assertEqual(rules_for("gomoku", 9), RULES["gomoku"])
        self.assertEqual(replay("gomoku", [112], 15)[-1].board[112], 1)
        self.assertEqual(replay("gomoku", [40], 9)[-1].size, 9)
        self.assertEqual(replay("go", [], 9)[-1].size, 9)
        self.assertEqual(replay("go", [], 19)[-1].size, 19)

    def test_five_in_all_four_directions_including_edges_and_corners(self):
        cases = [
            (1, 0, 0),             # 横向贴上边和左角
            (0, 1, 10),            # 纵向贴左边
            (1, 1, 0),             # 主对角线从左上角开始
            (1, -1, 4 * 15),       # 副对角线触及右上角
        ]
        for dx, dy, start in cases:
            with self.subTest(direction=(dx, dy), start=start):
                ps = [start + i * (dy * 15 + dx) for i in range(5)]
                state = place_stones(15, {1: ps[:-1]}, 1).play(ps[-1])
                self.assertEqual(state.result, 1)
                self.assertEqual(set(state.winning), set(ps))

    def test_overline_wins_and_full_board_draw(self):
        ps = [5 * 15 + x for x in range(2, 8)]
        state = place_stones(15, {1: ps[:-1]}, 1).play(ps[-1])
        self.assertEqual(state.result, 1)
        board = [1 if (i * 17 + i // 15 * 11) % 2 else -1 for i in range(225)]
        board[-1] = 0
        board = tuple(board)
        draw = Position("gomoku", board, 1, history=frozenset({board}))
        drawn = draw.play(224)
        self.assertEqual(drawn.result, 0)
        self.assertTrue(drawn.ended)

    def test_all_immediate_winning_points_and_unique_defense(self):
        four = [7 * 15 + x for x in (3, 4, 5, 6)]
        state = place_stones(15, {1: four, -1: [20, 22, 24, 26]}, 1)
        self.assertEqual(set(wins(state, 1)), {7 * 15 + 2, 7 * 15 + 7})
        threat = place_stones(15, {1: [7 * 15 + x for x in (4, 5, 6, 7)]}, -1)
        self.assertEqual(wins(threat, -1), [])
        self.assertEqual(set(wins(threat, 1)), {7 * 15 + 3, 7 * 15 + 8})

    def test_cpu_search_is_legal_on_15_and_9_and_keeps_checkpoint_shape(self):
        torch.set_num_threads(1)
        net = Network(width=8, blocks=1).eval()
        for size, moves in ((15, [112, 111, 97]), (9, [40, 39, 31])):
            state = replay("gomoku", moves, size)[-1]
            root = searches(net, [state], 2)[0]
            move = best(root)
            self.assertIn(move, state.empty)
            self.assertEqual(root.count, 3)
        self.assertEqual(net.policy[-1].weight.shape, (81, 162))

    def test_search_keeps_all_legal_moves_even_with_immediate_win_or_block(self):
        from az import FCNNetwork, choose_move

        own = [7 * 15 + x for x in (4, 5, 6, 7)]
        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        states = [replay("gomoku", [], 15)[-1], replay("gomoku", [112], 15)[-1]]
        states.extend(place_stones(15, {1: own, -1: [20, 22, 24]}, turn) for turn in (-1, 1))
        # 故意让网络偏好远角，验证空盘、胜点和防点都不被手工规则覆盖。
        logits = torch.zeros(1, 225)
        logits[0, 0] = 10
        with patch.object(net, "forward", return_value=(logits, torch.zeros(1))), \
                patch("az.tactical_move", side_effect=AssertionError), \
                patch("az.wins", side_effect=AssertionError):
            for state in states:
                root, = searches(net, [state], 1)
                self.assertEqual(set(root.children), set(state.legal_moves))
                self.assertEqual(choose_move(net, state, visits=1), 0)

    def test_search_accepts_mixed_9_and_15_positions_in_one_cpu_batch(self):
        torch.set_num_threads(1)
        net = Network(width=8, blocks=1).eval()
        states = [replay("gomoku", [112], 15)[-1], replay("gomoku", [40], 9)[-1]]
        roots = searches(net, states, 1)
        self.assertEqual(len(roots), 2)
        for state, root in zip(states, roots):
            self.assertIn(best(root), state.empty)

    def test_fcn_mixed_batch_supports_per_size_visit_budgets(self):
        from az import FCNNetwork

        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        states = [
            replay("gomoku", [40], 9)[-1],
            place_stones(12, {1: [76]}, -1),
            replay("gomoku", [112], 15)[-1],
        ]
        roots = searches(net, states, [2, 3, 4])
        self.assertEqual([root.count for root in roots], [3, 4, 5])
        for state, root in zip(states, roots):
            self.assertIn(best(root), state.empty)

    def test_fcn_padded_mixed_trunk_preserves_policy_and_value(self):
        import numpy as np
        from az import FCNNetwork, _predict_batch, _predict_mixed_batch

        torch.set_num_threads(1)
        torch.manual_seed(4)
        net = FCNNetwork(width=8, blocks=2).eval()
        sizes = np.asarray([9, 12, 15], dtype=np.intp)
        boards = [torch.randn(1, 3, int(size), int(size)) for size in sizes]
        inputs = np.zeros((len(sizes), 3, 15, 15), dtype=np.float32)
        for index, (size, board) in enumerate(zip(sizes, boards)):
            inputs[index, :, :size, :size] = board.numpy()[0]
        with torch.inference_mode():
            logits, values = _predict_mixed_batch(
                net, inputs, sizes, 15, torch.device("cpu"))
            for index, (size, board) in enumerate(zip(sizes, boards)):
                mixed_logits = torch.from_numpy(
                    logits[index].reshape(15, 15)[:size, :size].reshape(1, -1))
                policy, value = _predict_batch(net, board, int(size), torch.device("cpu"))
                self.assertLessEqual(
                    float((policy.softmax(1) - mixed_logits.softmax(1)).abs().max()),
                    1e-5,
                )
                self.assertLessEqual(abs(float(value) - values[index]), 1e-4)

    def test_mixed_padding_writes_each_board_into_its_two_dimensional_region(self):
        import numpy as np
        from az import FCNNetwork

        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        states = [
            place_stones(size, {1: [size // 2], -1: [size + 1]}, 1)
            for size in range(9, 16)
        ]
        seen = []
        original_features = net._features

        def capture_features(planes, mask=None):
            seen.append((planes.detach().cpu().numpy().copy(),
                         None if mask is None else mask.detach().cpu().numpy().copy()))
            return original_features(planes, mask)

        with patch.object(net, "_features", side_effect=capture_features):
            roots = searches(net, states, 1)
        self.assertEqual(len(roots), len(states))
        planes, mask = seen[0]
        self.assertEqual(planes.shape, (7, 3, 15, 15))
        self.assertEqual(mask.shape, (7, 1, 15, 15))
        for index, state in enumerate(states):
            size = state.size
            board = np.asarray(state.board, dtype=np.int8).reshape(size, size)
            expected = np.stack([
                board == state.turn,
                board == -state.turn,
                np.full_like(board, state.turn == 1, dtype=bool),
            ])
            np.testing.assert_array_equal(planes[index, :, :size, :size] != 0,
                                          expected)
            self.assertFalse(planes[index, :, size:, :].any())
            self.assertFalse(planes[index, :, :, size:].any())
            self.assertTrue(mask[index, 0, :size, :size].all())
            self.assertFalse(mask[index, 0, size:, :].any())
            self.assertFalse(mask[index, 0, :, size:].any())

        seen.clear()
        with patch.object(net, "_features", side_effect=capture_features):
            searches(net, states[:-1], 1)
        smaller_planes, smaller_mask = seen[0]
        self.assertEqual(smaller_planes.shape, (6, 3, 14, 14))
        for index, state in enumerate(states[:-1]):
            size = state.size
            self.assertFalse(smaller_planes[index, :, size:, :].any())
            self.assertFalse(smaller_planes[index, :, :, size:].any())
            self.assertFalse(smaller_mask[index, 0, size:, :].any())
            self.assertFalse(smaller_mask[index, 0, :, size:].any())

    def test_mixed_search_restores_all_eight_d4_logits_to_original_coordinates(self):
        import numpy as np
        from az import FCNNetwork, _search_mixed_sizes, _symmetry_permutations

        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        state = place_stones(9, {1: [20], -1: [21]}, 1)
        target = 40
        for symmetry in range(8):
            permutation, _ = _symmetry_permutations(9, symmetry)
            transformed_target = int(np.flatnonzero(permutation == target)[0])

            def fixed_logits(_net, _inputs, _sizes, _max_size, _device, mask):
                self.assertEqual(mask.shape, (1, 1, 9, 9))
                values = np.full(_max_size * _max_size, -30.0, dtype=np.float32)
                values[transformed_target] = 30.0
                return values.reshape(1, -1), [0.0]

            with self.subTest(symmetry=symmetry), \
                    patch("az._predict_mixed_batch", side_effect=fixed_logits):
                root, = _search_mixed_sizes(
                    net, [state], [1], symmetries=[symmetry]
                )
                moves, priors = root.expansion
                self.assertEqual(moves[int(np.argmax(priors))], target)

    def test_mixed_noise_keeps_original_index_when_another_game_ends_early(self):
        import numpy as np
        from az import FCNNetwork, _search_mixed_sizes

        class TrackingRng:
            def __init__(self):
                self.sizes = []

            def dirichlet(self, alpha):
                self.sizes.append(len(alpha))
                return np.full(len(alpha), 1 / len(alpha), dtype=np.float64)

        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        normal = place_stones(9, {1: [20], -1: [21]}, 1)
        winning = place_stones(12, {1: [0, 1, 2, 3]}, 1)
        rng = TrackingRng()

        def zero_logits(_net, inputs, sizes, max_size, _device, mask):
            self.assertEqual(mask.shape[0], len(inputs))
            return (np.zeros((len(inputs), max_size * max_size), dtype=np.float32),
                    [0.0] * len(inputs))

        with patch("az._predict_mixed_batch", side_effect=zero_logits):
            roots = _search_mixed_sizes(
                net,
                [normal, winning],
                [3, 3],
                rng=rng,
                noise_mask=[True, False],
            )
        self.assertEqual(len(roots), 2)
        self.assertEqual(rng.sizes, [79])
        self.assertGreaterEqual(roots[0].count, 2)
        self.assertGreaterEqual(roots[1].count, 2)

    def test_round_200_mixed_cpu_matches_native_policy_and_value(self):
        import numpy as np
        from az import _predict_batch, _predict_mixed_batch, encode, load_net

        checkpoint = PROJECT / "app/models/gomoku-checkpoints/round-00200.pt"
        if not checkpoint.is_file():
            self.skipTest("内置第 200 轮权重不可用")
        torch.set_num_threads(1)
        net, round_number = load_net(checkpoint)
        self.assertEqual(round_number, 200)
        states = []
        for size in (9, 12, 15):
            center = (size // 2) * size + size // 2
            black = (center, center - 1, center + size + 2, center - size - 3)
            white = (center + 1, center - size, center + size + 1, center + 3)
            states.append(place_stones(size, {1: black, -1: white}, 1))
        sizes = np.asarray([state.size for state in states], dtype=np.intp)
        inputs = np.zeros((len(states), 3, 15, 15), dtype=np.float32)
        for index, state in enumerate(states):
            size = state.size
            inputs[index, :, :size, :size] = encode(state)
        with torch.inference_mode():
            mixed_logits, mixed_values = _predict_mixed_batch(
                net, inputs, sizes, 15, torch.device("cpu")
            )
            for index, state in enumerate(states):
                size = state.size
                planes = torch.from_numpy(encode(state)[None])
                native_logits, native_value = _predict_batch(
                    net, planes, size, torch.device("cpu")
                )
                legal = np.asarray(state.legal_moves)
                native = native_logits.numpy().reshape(-1)[legal]
                mixed = mixed_logits[index].reshape(15, 15)[:size, :size].reshape(-1)[legal]
                native_prob = np.exp(native - native.max())
                mixed_prob = np.exp(mixed - mixed.max())
                native_prob /= native_prob.sum()
                mixed_prob /= mixed_prob.sum()
                self.assertLessEqual(float(np.abs(native_prob - mixed_prob).max()), 1e-5)
                self.assertLessEqual(abs(float(native_value[0]) - mixed_values[index]), 1e-4)

    @unittest.skipUnless(torch.cuda.is_available(), "CUDA 不可用")
    def test_round_200_mixed_cuda_float16_matches_native_within_recorded_tolerance(self):
        import numpy as np
        from az import _predict_batch, _predict_mixed_batch, encode, load_net

        checkpoint = PROJECT / "app/models/gomoku-checkpoints/round-00200.pt"
        if not checkpoint.is_file():
            self.skipTest("内置第 200 轮权重不可用")
        device = torch.device("cuda")
        net, round_number = load_net(checkpoint, device)
        self.assertEqual(round_number, 200)
        states = []
        for size in (9, 12, 15):
            center = (size // 2) * size + size // 2
            black = (center, center - 1, center + size + 2, center - size - 3)
            white = (center + 1, center - size, center + size + 1, center + 3)
            states.append(place_stones(size, {1: black, -1: white}, 1))
        sizes = np.asarray([state.size for state in states], dtype=np.intp)
        inputs = np.zeros((len(states), 3, 15, 15), dtype=np.float32)
        for index, state in enumerate(states):
            size = state.size
            inputs[index, :, :size, :size] = encode(state)
        with torch.inference_mode():
            mixed_logits, mixed_values = _predict_mixed_batch(
                net, inputs, sizes, 15, device
            )
            for index, state in enumerate(states):
                size = state.size
                planes = torch.from_numpy(encode(state)[None]).to(device)
                native_logits, native_value = _predict_batch(
                    net, planes, size, device
                )
                legal = np.asarray(state.legal_moves)
                native = native_logits.float().cpu().numpy().reshape(-1)[legal]
                mixed = mixed_logits[index].reshape(15, 15)[:size, :size].reshape(-1)[legal]
                native_prob = np.exp(native - native.max())
                mixed_prob = np.exp(mixed - mixed.max())
                native_prob /= native_prob.sum()
                mixed_prob /= mixed_prob.sum()
                # RTX 2080 Ti FP16 autocast: observed policy <=7.2e-4, value <=4.9e-4.
                self.assertLessEqual(float(np.abs(native_prob - mixed_prob).max()), 2e-3)
                self.assertLessEqual(
                    abs(float(native_value.float().cpu()[0]) - mixed_values[index]),
                    1e-3,
                )

    def test_fcn_network_native_9_and_15_and_load_net(self):
        import tempfile
        from pathlib import Path
        from az import FCNNetwork, choose_move, load_net

        torch.set_num_threads(1)
        net = FCNNetwork(width=16, blocks=2).eval()
        for size, moves in ((9, [40, 31]), (15, [112, 97])):
            state = replay("gomoku", moves, size)[-1]
            root = searches(net, [state], 2)[0]
            self.assertIn(best(root), state.empty)
            self.assertIn(choose_move(net, state, visits=2), state.empty)
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = Path(tmp) / "round-00010.pt"
            torch.save(
                {"rules": "freestyle-9", "config": net.config, "weights": net.state_dict(), "round": 10, "run_id": "t"},
                ckpt,
            )
            loaded, r = load_net(ckpt)
            self.assertIsInstance(loaded, FCNNetwork)
            self.assertEqual(r, 10)

    def test_load_net_v2_mixed_fcn_has_native_sizes(self):
        import tempfile
        from pathlib import Path
        from az import FCNNetwork, load_net

        torch.set_num_threads(1)
        net = FCNNetwork(width=8, blocks=1).eval()
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = Path(tmp) / "mixed-round-00001.pt"
            torch.save(
                {
                    "formatVersion": 2,
                    "rules": "freestyle",
                    "config": net.config,
                    "round": 1,
                    "profileId": "gomoku-mixed-v1",
                    "trainedSizes": [9, 13, 15],
                    "gamesBySize": {"9": 4, "13": 2, "15": 6},
                    "weights": net.state_dict(),
                },
                ckpt,
            )
            loaded, r = load_net(ckpt)
            self.assertIsInstance(loaded, FCNNetwork)
            self.assertEqual(r, 1)
            self.assertIsNone(loaded.board_size)
            with torch.inference_mode():
                policy9, value9 = loaded(torch.zeros(1, 3, 9, 9))
                policy15, value15 = loaded(torch.zeros(1, 3, 15, 15))
            self.assertEqual(policy9.shape, (1, 81))
            self.assertEqual(policy15.shape, (1, 225))
            self.assertEqual(value9.shape, (1,))
            self.assertEqual(value15.shape, (1,))

    def test_load_net_rejects_unknown_version_and_non_fcn_v2(self):
        import tempfile
        from pathlib import Path
        from az import Network, load_net

        net = Network(width=8, blocks=1)
        base = {"rules": "freestyle-9", "config": net.config, "round": 1, "weights": net.state_dict()}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, payload in (
                ("version-3.pt", {**base, "formatVersion": 3}),
                ("version-text.pt", {**base, "formatVersion": "2"}),
                ("v2-resnet.pt", {**base, "formatVersion": 2, "rules": "freestyle"}),
            ):
                with self.subTest(name=name):
                    ckpt = folder / name
                    torch.save(payload, ckpt)
                    with self.assertRaises(ValueError):
                        load_net(ckpt)

    def test_load_net_keeps_legacy_board_size_formats(self):
        import tempfile
        from pathlib import Path
        from az import FCNNetwork, Network, load_net

        torch.set_num_threads(1)
        resnet = Network(width=8, blocks=1).eval()
        fcn = FCNNetwork(width=8, blocks=1).eval()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            legacy9 = folder / "legacy-9.pt"
            legacy15 = folder / "legacy-15.pt"
            torch.save(
                {"rules": "freestyle-9", "boardSize": 9, "config": resnet.config,
                 "weights": resnet.state_dict(), "round": 9},
                legacy9,
            )
            torch.save(
                {"rules": "freestyle-15", "boardSize": 15, "config": fcn.config,
                 "weights": fcn.state_dict(), "round": 15},
                legacy15,
            )
            loaded9, round9 = load_net(legacy9)
            loaded15, round15 = load_net(legacy15)
            self.assertIsInstance(loaded9, Network)
            self.assertIsInstance(loaded15, FCNNetwork)
            self.assertEqual((loaded9.board_size, round9), (9, 9))
            self.assertEqual((loaded15.board_size, round15), (15, 15))
            with torch.inference_mode():
                self.assertEqual(loaded9(torch.zeros(1, 3, 9, 9))[0].shape, (1, 81))
                self.assertEqual(loaded15(torch.zeros(1, 3, 15, 15))[0].shape, (1, 225))

    def test_local_candidates_keeps_15_opening_near_center(self):
        from az import local_candidates

        state = replay("gomoku", [112], 15)[-1]  # H8 天元
        cands = local_candidates(state, radius=2)
        self.assertEqual(len(cands), 24)
        for p in cands:
            self.assertLessEqual(max(abs(p % 15 - 7), abs(p // 15 - 7)), 2)

    def test_tactical_move_wins_blocks_open_four_and_vcf(self):
        from az import tactical_move

        # 一步成五
        win_state = place_stones(15, {1: [7 * 15 + x for x in (4, 5, 6, 7)], -1: [0, 1, 2]}, 1)
        self.assertIn(tactical_move(win_state), {7 * 15 + 3, 7 * 15 + 8})
        # 必挡对手一步成五
        block_state = place_stones(15, {1: [7 * 15 + x for x in (4, 5, 6, 7)], -1: [0, 1, 2]}, -1)
        self.assertIn(tactical_move(block_state), {7 * 15 + 3, 7 * 15 + 8})
        # 一步成活四（双成五点）
        open4_state = place_stones(15, {1: [7 * 15 + x for x in (5, 6, 7)], -1: [0, 1, 2]}, 1)
        self.assertIn(tactical_move(open4_state), {7 * 15 + 4, 7 * 15 + 8})
        # 2 步 VCF 连续冲四杀：黑落 (7,8) 在第 7 行冲四迫使白挡 (7,9)，随后落 (8,8) 在第 8 列成活四必胜
        vcf_state = place_stones(
            15,
            {
                1: [7 * 15 + 5, 7 * 15 + 6, 7 * 15 + 7, 6 * 15 + 8, 5 * 15 + 8],
                -1: [7 * 15 + 4, 0, 2, 4, 6],
            },
            1,
        )
        m = tactical_move(vcf_state)
        self.assertEqual(m, 7 * 15 + 8)


if __name__ == "__main__":
    unittest.main()
