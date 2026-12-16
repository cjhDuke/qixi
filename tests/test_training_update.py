import sys
import threading
import unittest
from pathlib import Path

import numpy as np
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training_update as update


def sample(size, value=0.0, marker=0):
    planes = np.zeros((3, size, size), np.float32)
    planes[0].reshape(-1)[marker] = 1
    policy = np.zeros(size * size, np.float32)
    policy[marker] = 1
    return planes, policy, value


class UniformNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.bias = nn.Parameter(torch.zeros(()))
        self.calls = []

    def forward(self, inputs):
        batch, _, height, width = inputs.shape
        cells = height * width
        self.calls.append((batch, cells))
        zero = self.bias * 0
        return (torch.zeros(batch, cells, device=inputs.device) + zero,
                torch.zeros(batch, device=inputs.device) + zero)


class CountingOptimizer:
    def __init__(self, parameters):
        self.parameters = list(parameters)
        self.steps = 0

    def zero_grad(self):
        for parameter in self.parameters:
            parameter.grad = None

    def step(self):
        self.steps += 1


class TrainingUpdateTests(unittest.TestCase):
    def test_require_terminal_targets_and_measure_actual_play(self):
        net = UniformNet()
        opt = CountingOptimizer(net.parameters())
        rng = np.random.default_rng(741)
        stats = {}
        with self.assertRaisesRegex(ValueError, "终局"):
            update.train_batches(net, opt, [(9, [sample(9, None), sample(9, 1.0)])], rng)
        self.assertEqual(opt.steps, 0)
        _, value = update.train_batches(net, opt, [(9, [sample(9, 0), sample(9, 1)])],
                                        rng, stats=stats)
        self.assertEqual(value, 1.0)
        self.assertAlmostEqual(stats["policyEntropy"], np.log(81), places=5)
        self.assertEqual(stats["gradNorm"], 0)

    def test_replay_sample_keeps_size_buckets(self):
        current = {9: [sample(9, 0, i) for i in range(3)],
                   15: [sample(15, 0, i) for i in range(2)]}
        history = [
            {9: [sample(9, 0, i) for i in range(10, 15)],
             15: [sample(15, 0, i) for i in range(10, 15)]},
            {9: [sample(9, 0, i) for i in range(15, 20)]},
        ]
        merged, count = update.replay_sample(current, history, np.random.default_rng(3))
        self.assertEqual(count, 5)
        added = (len(merged[9]) - 3) + (len(merged[15]) - 2)
        self.assertEqual(added, count)
        self.assertEqual(sum(len(samples) for samples in merged.values()), 5 + count)
        self.assertEqual(len(current[9]), 3)
        self.assertEqual(len(current[15]), 2)

    def test_replay_sample_caps_at_8192(self):
        current = {9: [object()] * 5000}
        history = [{9: [object()] * 6000}]
        _, count = update.replay_sample(current, history, np.random.default_rng(0))
        self.assertEqual(count, 5000)
        current = {9: [object()] * 9000}
        history = [{9: [object()] * 12000}]
        _, count = update.replay_sample(current, history, np.random.default_rng(0))
        self.assertEqual(count, 8192)

    def test_replay_sample_without_history(self):
        current = {9: [sample(9)]}
        merged, count = update.replay_sample(current, [], np.random.default_rng(0))
        self.assertEqual(count, 0)
        self.assertEqual(len(merged[9]), 1)
        self.assertIs(merged[9][0], current[9][0])

    def test_make_batches_split_evenly_and_shuffle_sizes(self):
        data = {
            9: [("9", index) for index in range(130)],
            15: [("15", index) for index in range(5)],
            11: [("11", index) for index in range(1)],
        }
        batches = update.make_batches(data, np.random.default_rng(0))
        self.assertTrue(all(len(samples) <= 64 for _, samples in batches))
        counts = {}
        for size, samples in batches:
            self.assertTrue(all(item[0] == str(size) for item in samples))
            counts[size] = counts.get(size, 0) + len(samples)
        self.assertEqual(counts, {9: 130, 15: 5, 11: 1})
        nine = sorted(len(samples) for size, samples in batches if size == 9)
        self.assertEqual(nine, [43, 43, 44])
        sizes = [size for size, _ in batches]
        self.assertNotEqual(sizes, sorted(sizes))

    def test_validation_loss_is_unaugmented_and_preserves_model_mode(self):
        net = UniformNet()
        data = {9: [sample(9, 0.0, 0), sample(9, 1.0, 1)]}
        loss, count = update.validation_loss(net, data, value_weight=0.5, batch_size=64)
        self.assertEqual(count, 2)
        self.assertAlmostEqual(loss, np.log(81) + 0.25, places=6)
        self.assertTrue(net.training)
        self.assertEqual(net.calls, [(2, 81)])

    def test_augment_keeps_board_and_policy_aligned(self):
        planes = np.zeros((3, 9, 9), np.float32)
        policy = np.zeros(81, np.float32)
        point = 2 * 9 + 3
        planes[0].reshape(-1)[point] = 1
        policy[point] = 1
        for symmetry in range(8):
            board, moved = update._augment_sample(planes, policy, symmetry)
            marker = np.flatnonzero(board[0].reshape(-1) == 1)
            self.assertEqual(len(marker), 1)
            self.assertEqual(int(moved.argmax()), int(marker[0]))
            self.assertEqual(float(moved.sum()), 1.0)

    def test_train_batches_weights_losses_and_checks_sizes(self):
        net = UniformNet()
        optimizer = CountingOptimizer(net.parameters())
        batches = [
            (9, [sample(9, 1.0), sample(9, -1.0)]),
            (15, [sample(15, 0.5)]),
        ]
        records = []
        policy_total, value_total = update.train_batches(
            net, optimizer, batches, np.random.default_rng(1),
            on_batch=lambda index, total, policy, value: records.append(
                (index, total, policy, value)))
        self.assertEqual(optimizer.steps, 2)
        self.assertEqual([(index, total) for index, total, _, _ in records],
                         [(1, 2), (2, 2)])
        self.assertEqual(net.calls, [(2, 81), (1, 225)])
        expected_policy = records[0][2] * 2 + records[1][2] * 1
        expected_value = records[0][3] * 2 + records[1][3] * 1
        self.assertAlmostEqual(policy_total, expected_policy, places=6)
        self.assertAlmostEqual(value_total, expected_value, places=6)
        self.assertGreater(value_total, 0)

    def test_train_batches_clips_gradients_before_optimizer_step(self):
        net = UniformNet()
        optimizer = CountingOptimizer(net.parameters())
        stats = {}
        update.train_batches(
            net, optimizer, [(9, [sample(9, 1.0)])], np.random.default_rng(1),
            stats=stats, max_grad_norm=0.01)
        self.assertEqual(optimizer.steps, 1)
        self.assertIn("clippedGradNorm", stats)
        self.assertLessEqual(stats["clippedGradNorm"], 0.011)

    def test_train_batches_cancel_stops_after_current_batch(self):
        net = UniformNet()
        optimizer = CountingOptimizer(net.parameters())
        batches = [
            (9, [sample(9, 1.0)]),
            (15, [sample(15, 1.0)]),
        ]
        cancel = threading.Event()

        def stop(index, total, policy, value):
            if index == 1:
                cancel.set()

        policy_total, value_total = update.train_batches(
            net, optimizer, batches, np.random.default_rng(0),
            on_batch=stop, cancel=cancel)
        self.assertEqual(optimizer.steps, 1)
        self.assertEqual(len(net.calls), 1)
        self.assertGreater(policy_total, 0)
        self.assertGreater(value_total, 0)

    def test_train_batches_cancel_before_start(self):
        net = UniformNet()
        optimizer = CountingOptimizer(net.parameters())
        cancel = threading.Event()
        cancel.set()
        result = update.train_batches(
            net, optimizer, [(9, [sample(9)])], np.random.default_rng(0), cancel=cancel)
        self.assertEqual(result, (0.0, 0.0))
        self.assertEqual(optimizer.steps, 0)


if __name__ == "__main__":
    unittest.main()
