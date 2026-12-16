"""Opt-in parallel search configuration and root result compatibility."""
from pathlib import Path
import multiprocessing as mp
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import parallel_search
from az import (
    CudaFCNInference,
    FCNNetwork,
    _fuse_fcn_inference,
    _predict_batch,
    _predict_mixed_batch,
    encode,
    prepare_training_inference,
    training_inference_label,
)
from rules import Position


class ParallelSearchTests(unittest.TestCase):
    def test_actor_count_is_explicit_or_auto(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(parallel_search.ENV_NAME, None)
            self.assertIsNone(parallel_search.configured_actors())
            self.assertGreaterEqual(parallel_search.recommended_actors(240), 2)
            self.assertLessEqual(parallel_search.recommended_actors(240),
                                 parallel_search.MAX_ACTORS)
            with patch.object(parallel_search.os, "cpu_count", return_value=12):
                with patch.object(
                        parallel_search, "available_cpu_cores", return_value=12):
                    self.assertEqual(
                        parallel_search.recommended_actors(240), 10)
                    self.assertEqual(parallel_search.recommended_actors(64), 4)
        for raw, expected in (("2", 2), ("4", 4), ("8", 8), ("12", 12), ("0", 0)):
            with patch.dict(os.environ,
                            {parallel_search.ENV_NAME: raw}, clear=False):
                self.assertEqual(
                    parallel_search.configured_actors(), expected)
        for raw in ("-1", "13", "many"):
            with patch.dict(os.environ,
                            {parallel_search.ENV_NAME: raw}, clear=False):
                with self.assertRaises(ValueError):
                    parallel_search.configured_actors()

    def test_linux_cpu_quota_limits_automatic_actor_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "cpu.max").write_text("1200000 100000\n", encoding="ascii")
            self.assertEqual(parallel_search._cgroup_cpu_limit(root), 12)
            (root / "cpu.max").write_text("max 100000\n", encoding="ascii")
            quota = root / "cpu"
            quota.mkdir()
            (quota / "cpu.cfs_quota_us").write_text(
                "1200000\n", encoding="ascii")
            (quota / "cpu.cfs_period_us").write_text(
                "100000\n", encoding="ascii")
            self.assertEqual(parallel_search._cgroup_cpu_limit(root), 12)
        with patch.object(parallel_search, "_affinity_cpu_count",
                          return_value=96), \
                patch.object(parallel_search, "_cgroup_cpu_limit",
                             return_value=12):
            self.assertEqual(parallel_search.available_cpu_cores(), 12)
            self.assertEqual(parallel_search.recommended_actors(240), 10)

    def test_cpu_and_short_batches_keep_the_serial_backend(self):
        net = FCNNetwork(width=4, blocks=1)
        with patch.dict(os.environ,
                        {parallel_search.ENV_NAME: "4"}, clear=False):
            self.assertIsNone(parallel_search.backend_for_round(net))

    @patch.object(parallel_search, "ParallelSearchBackend")
    @patch.object(parallel_search, "_device", return_value=torch.device("cuda"))
    def test_actor_pool_requires_a_full_training_batch(
            self, _device, backend_class):
        net = FCNNetwork(width=4, blocks=1)
        positions = [object()] * (parallel_search.MIN_POSITIONS - 1)
        with patch.dict(os.environ,
                        {parallel_search.ENV_NAME: "8"}, clear=False), \
                patch.object(os, "name", "posix"), \
                patch.object(sys, "platform", "linux"):
            self.assertIsNone(
                parallel_search.backend_for_round(net, positions))
            positions.append(object())
            parallel_search.backend_for_round(net, positions)
        backend_class.assert_called_once_with(net, 8)

    @patch.object(parallel_search, "ParallelSearchBackend")
    @patch.object(parallel_search, "_device", return_value=torch.device("cuda"))
    def test_auto_actors_enable_only_for_large_linux_cuda_batches(
            self, _device, backend_class):
        net = FCNNetwork(width=4, blocks=1)
        positions = [object()] * parallel_search.MIN_POSITIONS
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(parallel_search, "recommended_actors",
                             return_value=4), \
                patch.object(os, "name", "posix"), \
                patch.object(sys, "platform", "linux"):
            os.environ.pop(parallel_search.ENV_NAME, None)
            parallel_search.backend_for_round(net, positions)
        backend_class.assert_called_once_with(net, 4)
        with patch.dict(os.environ, {parallel_search.ENV_NAME: "0"}, clear=False), \
                patch.object(os, "name", "posix"), \
                patch.object(sys, "platform", "linux"):
            self.assertIsNone(
                parallel_search.backend_for_round(net, positions))

    @patch.object(parallel_search, "ParallelSearchBackend")
    @patch.object(parallel_search, "_device", return_value=torch.device("cuda"))
    def test_actor_pool_receives_the_shared_inference_engine(
            self, _device, backend_class):
        net = FCNNetwork(width=4, blocks=1)
        positions = [object()] * parallel_search.MIN_POSITIONS
        inference = object()
        with patch.dict(os.environ,
                        {parallel_search.ENV_NAME: "8"}, clear=False), \
                patch.object(os, "name", "posix"), \
                patch.object(sys, "platform", "linux"):
            parallel_search.backend_for_round(
                net, positions, inference=inference)
        backend_class.assert_called_once_with(net, 8, inference=inference)

    def test_cpu_inference_uses_fused_copy_and_reports_cpu_mode(self):
        net = FCNNetwork(width=4, blocks=1).eval()
        inference = prepare_training_inference(net)
        self.assertIsNotNone(inference)
        self.assertEqual(inference.mode, "cpu-fp32-fused")
        self.assertEqual(training_inference_label(net, inference), "cpu-fp32-fused")
        self.assertEqual(training_inference_label(net), "cpu-fp32")
        inference.close()

    def test_fused_inference_matches_unfused_mixed_outputs(self):
        torch.set_num_threads(1)
        torch.manual_seed(17)
        net = FCNNetwork(width=8, blocks=2).eval()
        with torch.no_grad():
            for module in net.modules():
                if isinstance(module, torch.nn.BatchNorm2d):
                    module.running_mean.normal_()
                    module.running_var.uniform_(0.5, 2.0)
                    module.weight.normal_()
                    module.bias.normal_()
        sizes = np.asarray([9, 15], dtype=np.intp)
        inputs = np.random.default_rng(3).normal(
            size=(2, 3, 15, 15)).astype(np.float32)
        mask = np.zeros((2, 1, 15, 15), dtype=np.float32)
        mask[0, 0, :9, :9] = 1
        mask[1, 0, :15, :15] = 1
        fused = _fuse_fcn_inference(net)
        with torch.inference_mode():
            expected_logits, expected_values = _predict_mixed_batch(
                net, inputs, sizes, 15, torch.device("cpu"), mask)
            actual_logits, actual_values = _predict_mixed_batch(
                fused, inputs, sizes, 15, torch.device("cpu"), mask)
            np.testing.assert_allclose(actual_logits, expected_logits, atol=1e-5)
            np.testing.assert_allclose(actual_values, expected_values, atol=1e-5)
            half = fused.half()
            planes = torch.from_numpy(inputs).half()
            half_mask = torch.from_numpy(mask).half()
            features = half._features(planes, half_mask)
            values = half.mixed_value(features, half_mask)
            self.assertEqual(values.dtype, torch.float32)
            self.assertEqual(tuple(values.shape), (2,))

    def test_serial_fallback_for_small_batches_uses_inference_engine(self):
        class FakeInference:
            mode = "test"

            def __init__(self):
                self.calls = 0

            def predict(self, inputs, sizes, max_size, mask=None):
                self.calls += 1
                return (
                    np.zeros((len(inputs), max_size * max_size), dtype=np.float32),
                    [0.0] * len(inputs),
                )

        net = FCNNetwork(width=4, blocks=1).eval()
        backend = parallel_search.ParallelSearchBackend.__new__(
            parallel_search.ParallelSearchBackend)
        backend.net = net
        backend.actor_count = 2
        backend.closed = False
        backend._broken = False
        inference = FakeInference()
        backend.inference = inference
        positions = [
            Position(board=(0,) * 81),
            Position(board=(0,) * 225),
        ]
        with torch.inference_mode():
            roots = backend.search(positions, visits=1)
        self.assertEqual(len(roots), 2)
        self.assertGreaterEqual(inference.calls, 1)

    def test_root_summary_supports_training_room_consumers(self):
        summary = parallel_search.RootSummary(
            moves=(3, 1, 2),
            priors=(0.2, 0.5, 0.3),
            counts=(4, 2, 1),
            total=-3.5,
            count=9,
        )
        self.assertEqual(summary.best_move(), 3)
        self.assertAlmostEqual(summary.value, -3.5 / 9)
        self.assertEqual(
            summary.candidate_stats(),
            [(3, 0.2, 4), (1, 0.5, 2), (2, 0.3, 1)],
        )
        policy = summary.visit_policy(9)
        np.testing.assert_allclose(policy[:4], [0, 2 / 7, 1 / 7, 4 / 7])
        self.assertEqual(float(policy.sum()), 1.0)

    def test_scheduler_does_not_time_out_a_quiet_actor(self):
        backend = parallel_search.ParallelSearchBackend.__new__(
            parallel_search.ParallelSearchBackend)
        backend.net = FCNNetwork(width=4, blocks=1).eval()
        backend.actor_count = 2
        backend.closed = False
        backend._broken = False
        pairs = [mp.Pipe(duplex=True) for _ in range(2)]
        backend.connections = [parent for parent, _ in pairs]
        backend._conn_to_actor = {
            conn: index for index, conn in enumerate(backend.connections)
        }
        positions = [
            Position(board=(0,) * ((9 if index % 2 else 15) ** 2))
            for index in range(parallel_search.MIN_ACTIVE_POSITIONS)
        ]

        def fake_actor(actor, conn, delay):
            task = conn.recv()
            if delay:
                time.sleep(delay)
            conn.send({
                "kind": "step",
                "actor": actor,
                "step": 0,
                "leaves": [
                    {
                        "positionIndex": index,
                        "size": positions[index].size,
                        "turn": 1,
                        "board": b"\x00" * (positions[index].size ** 2),
                    }
                    for index in task["globalIndices"]
                ],
            })
            reply = conn.recv()
            self.assertEqual(reply["kind"], "prediction")
            conn.send({
                "kind": "done",
                "actor": actor,
                "roots": [
                    parallel_search.RootSummary(
                        moves=(), priors=(), counts=(), total=0.0, count=0)
                    for _ in task["globalIndices"]
                ],
            })

        actors = [
            threading.Thread(target=fake_actor,
                             args=(index, pairs[index][1], 0.35 if index == 0 else 0))
            for index in range(2)
        ]
        for actor in actors:
            actor.start()

        def fake_predict(leaves):
            return [
                {
                    "size": leaf["size"],
                    "scores": np.zeros(leaf["size"] ** 2, dtype=np.float32),
                    "value": 0.0,
                }
                for leaf in leaves
            ]

        with patch.object(backend, "_predict", side_effect=fake_predict):
            roots = backend.search(positions, visits=1)
        for actor in actors:
            actor.join(timeout=2)
        self.assertEqual(len(roots), len(positions))
        self.assertTrue(all(root is not None for root in roots))
        for _, child in pairs:
            child.close()
        for conn in backend.connections:
            conn.close()

    def test_gpu_owner_predicts_without_building_an_autograd_graph(self):
        backend = parallel_search.ParallelSearchBackend.__new__(
            parallel_search.ParallelSearchBackend)
        backend.net = FCNNetwork(width=4, blocks=1).eval()
        backend.device = torch.device("cpu")
        leaves = [{
            "size": 9,
            "planes": np.zeros((3, 9, 9), dtype=np.float32),
        }]
        with torch.enable_grad():
            predictions = backend._predict(leaves)
        self.assertEqual(len(predictions), 1)
        self.assertEqual(np.asarray(predictions[0]["scores"]).shape, (81,))

    def test_compact_board_predictions_match_native_for_uniform_and_mixed(self):
        torch.set_num_threads(1)
        torch.manual_seed(11)
        net = FCNNetwork(width=8, blocks=1).eval()
        backend = parallel_search.ParallelSearchBackend.__new__(
            parallel_search.ParallelSearchBackend)
        backend.net = net
        backend.device = torch.device("cpu")

        def state(size):
            position = Position(board=(0,) * (size * size))
            for move in (size * (size // 2) + size // 2, size * (size // 2) + size // 2 + 1):
                position = position.play(move)
            return position

        for sizes in ((15, 15), (9, 15)):
            positions = [state(size) for size in sizes]
            leaves = [{
                "size": position.size,
                "turn": int(position.turn),
                "board": np.asarray(position.board, dtype=np.int8).tobytes(),
            } for position in positions]
            with torch.inference_mode():
                predictions = backend._predict(leaves)
                for position, prediction in zip(positions, predictions):
                    size = position.size
                    logits, value = _predict_batch(
                        net,
                        torch.from_numpy(encode(position)[None]),
                        size,
                        torch.device("cpu"),
                    )
                    np.testing.assert_allclose(
                        np.asarray(prediction["scores"]).reshape(size, size),
                        logits.numpy().reshape(size, size),
                        atol=1e-5,
                    )
                    self.assertAlmostEqual(
                        prediction["value"], float(value[0]), places=4)

    @unittest.skipUnless(torch.cuda.is_available(), "CUDA 不可用")
    @patch.dict(os.environ, {"QIXI_TRITON": "0"})
    def test_cuda_fused_inference_matches_autocast_for_uniform_and_mixed(self):
        torch.manual_seed(31)
        device = torch.device("cuda")
        net = FCNNetwork(width=8, blocks=2).eval().to(device)

        def state(size, offset):
            position = Position(board=(0,) * (size * size))
            center = (size // 2) * size + size // 2
            for move in (center, center + 1 + offset,
                         center + size, center - size):
                position = position.play(move)
            return position

        inference = prepare_training_inference(net, allow_compile=False)
        self.assertIsNotNone(inference)
        self.assertEqual(inference.mode, "cuda-fp16-fused")
        self.assertEqual(training_inference_label(net, inference),
                         "cuda-fp16-fused")
        try:
            for states, uniform in (
                ([state(15, 0), state(15, 1)], True),
                ([state(9, 0), state(15, 1)], False),
                ([state(9, 0), state(9, 1)], True),
            ):
                max_size = max(item.size for item in states)
                sizes = np.asarray([item.size for item in states], dtype=np.intp)
                inputs = np.zeros(
                    (len(states), 3, max_size, max_size), dtype=np.float32)
                mask = None
                if not uniform:
                    mask = np.zeros(
                        (len(states), 1, max_size, max_size), dtype=np.float32)
                for index, item in enumerate(states):
                    size = item.size
                    inputs[index, :, :size, :size] = encode(item)
                    if mask is not None:
                        mask[index, 0, :size, :size] = 1.0
                with torch.inference_mode():
                    expected_logits, expected_values = _predict_mixed_batch(
                        net, inputs, sizes, max_size, device, mask)
                    actual_logits, actual_values = inference.predict(
                        inputs, sizes, max_size, mask)
                for index in range(len(states)):
                    expected = expected_logits[index]
                    actual = actual_logits[index]
                    expected_prob = np.exp(expected - expected.max())
                    actual_prob = np.exp(actual - actual.max())
                    expected_prob /= expected_prob.sum()
                    actual_prob /= actual_prob.sum()
                    self.assertLessEqual(
                        float(np.abs(expected_prob - actual_prob).max()), 3e-3)
                    self.assertLessEqual(
                        abs(expected_values[index] - actual_values[index]), 2e-3)
        finally:
            inference.close()

    @unittest.skipUnless(torch.cuda.is_available(), "CUDA 不可用")
    @patch.dict(os.environ, {"QIXI_TRITON": "0"})
    def test_cuda_compiled_inference_works_or_falls_back_and_recovers(self):
        torch.manual_seed(37)
        device = torch.device("cuda")
        net = FCNNetwork(width=8, blocks=1).eval().to(device)
        inference = prepare_training_inference(net, allow_compile=True)
        self.assertIsNotNone(inference)
        self.assertIn(inference.mode, ("cuda-fp16-compile", "cuda-fp16-fused"))
        inputs = np.zeros((1, 3, 15, 15), dtype=np.float32)
        inputs[0, 0, 7, 7] = 1.0
        inputs[0, 2] = 1.0
        sizes = np.asarray([15], dtype=np.intp)
        try:
            with torch.inference_mode():
                expected_logits, expected_values = _predict_mixed_batch(
                    net, inputs, sizes, 15, device, None)
                actual_logits, actual_values = inference.predict(
                    inputs, sizes, 15, None)
            expected_prob = np.exp(expected_logits[0] - expected_logits[0].max())
            expected_prob /= expected_prob.sum()
            actual_prob = np.exp(actual_logits[0] - actual_logits[0].max())
            actual_prob /= actual_prob.sum()
            self.assertLessEqual(
                float(np.abs(expected_prob - actual_prob).max()), 3e-3)
            self.assertLessEqual(
                abs(expected_values[0] - actual_values[0]), 2e-3)

            mixed_inputs = np.zeros((2, 3, 15, 15), dtype=np.float32)
            mixed_inputs[0, 0, 4, 4] = 1.0
            mixed_inputs[0, 2] = 1.0
            mixed_inputs[1, 1, 7, 7] = 1.0
            mixed_mask = np.zeros((2, 1, 15, 15), dtype=np.float32)
            mixed_mask[0, 0, :9, :9] = 1.0
            mixed_mask[1, 0, :15, :15] = 1.0
            mixed_sizes = np.asarray([9, 15], dtype=np.intp)
            with torch.inference_mode():
                expected_mixed_logits, expected_mixed_values = _predict_mixed_batch(
                    net, mixed_inputs, mixed_sizes, 15, device, mixed_mask)
                actual_mixed_logits, actual_mixed_values = inference.predict(
                    mixed_inputs, mixed_sizes, 15, mixed_mask)
            for index in range(2):
                expected = expected_mixed_logits[index]
                actual = actual_mixed_logits[index]
                expected_prob = np.exp(expected - expected.max())
                actual_prob = np.exp(actual - actual.max())
                expected_prob /= expected_prob.sum()
                actual_prob /= actual_prob.sum()
                self.assertLessEqual(
                    float(np.abs(expected_prob - actual_prob).max()), 3e-3)
                self.assertLessEqual(
                    abs(expected_mixed_values[index] - actual_mixed_values[index]),
                    2e-3)

            def broken_compiled(_planes, _mask):
                raise RuntimeError("模拟编译内核失败")

            inference.compiled = broken_compiled
            inference.mode = "cuda-fp16-compile"
            with torch.inference_mode():
                fallback_logits, fallback_values = inference.predict(
                    inputs, sizes, 15, None)
            self.assertEqual(inference.mode, "cuda-fp16-fused")
            fallback_prob = np.exp(
                fallback_logits[0] - fallback_logits[0].max())
            fallback_prob /= fallback_prob.sum()
            self.assertLessEqual(
                float(np.abs(expected_prob - fallback_prob).max()), 3e-3)
            self.assertLessEqual(
                abs(expected_values[0] - fallback_values[0]), 2e-3)
        finally:
            inference.close()

    @unittest.skipUnless(torch.cuda.is_available(), "CUDA 不可用")
    def test_cuda_compile_exception_falls_back_to_fused(self):
        net = FCNNetwork(width=4, blocks=1).eval().to("cuda")
        with patch("az.torch.compile", side_effect=RuntimeError("compile failed")):
            inference = CudaFCNInference(net, allow_compile=True)
        try:
            self.assertEqual(inference.mode, "cuda-fp16-fused")
        finally:
            inference.close()


if __name__ == "__main__":
    unittest.main()
