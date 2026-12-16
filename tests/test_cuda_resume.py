import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import training
import training_resume
from training_update import _augment_sample


class CudaResumeTests(unittest.TestCase):
    @unittest.skipUnless(torch.cuda.is_available(), "requires CUDA")
    @torch.inference_mode()
    def test_rating_graph_matches_eager_after_weight_updates(self):
        import az
        net = az.load_net(training.REFERENCE, "cuda")[0].eval()
        for size in (9, 15):
            for batch in (1, 6, 12):
                with az.rating_graphs(True):
                    for step in range(2):
                        if step:
                            net.policy[-1].bias.add_(.125)
                            net.value[-2].bias.sub_(.125)
                        x = torch.randn((batch, 3, size, size), device="cuda")
                        with az.rating_graphs(False):
                            eager = az._predict_batch(net, x, size, x.device)
                        replayed = az._predict_batch(net, x, size, x.device)
                        for a, b in zip(eager, replayed):
                            self.assertTrue(torch.equal(a, b), (size, batch, step))

    def test_resume_keeps_history_learning_rate_and_restores_optimizer_after_rejection(self):
        net = training.FCNNetwork(width=8, blocks=1)
        model = dict(weights=net.state_dict(), config=net.config, round=1, formatVersion=2,
                     rules="freestyle")
        data = {9: [(np.zeros((3, 9, 9), dtype=np.float32),
                     np.full(81, 1 / 81, dtype=np.float32), 1.0)]}
        row = dict(round=1, policy=1., value=1., accepted=True, match="W" * 24,
                   startRating=1500, ratingVersion=3, referenceRating=1500,
                   diagnostics=dict(optimizerSteps=1, selfPlaySeconds=.1))
        state = dict(version=1, rounds=4, seed=42, model=model, best=model, optimizer=None,
                     metrics=[row], samples=1, gamesBySize={9: 1}, elapsed=10, replay=[])
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(training, "TRAIN_EPOCHS", 1), \
                patch.object(training, "REFERENCE", Path(directory) / "initial.pt"), \
                patch.object(training.Training, "_round_data", return_value=(data, {}, {9: 1})), \
                patch.object(training, "benchmark_games", return_value="D" * 12), \
                patch.object(training, "random_benchmark_games", return_value="W" * 12), \
                patch.object(training, "gate_match", side_effect=["W" * 24, "L" * 24]):
            torch.save(model, training.REFERENCE)
            path = Path(directory) / "session.pt"
            training_resume.save_session(path, state)
            for index in (2, 3):
                service = training.Training(directory, manual_submit=True, rng_seed=42)
                try:
                    service.start(index, training.REFERENCE, seed_rating=1500,
                                  resume=(path, training_resume.read_session(path)))
                    service.worker.join(timeout=30)
                    snapshot = service.snapshot()
                    self.assertEqual(snapshot["phase"], "finished", snapshot.get("error"))
                    self.assertTrue(snapshot["pending"], snapshot.get("reportError"))
                    result = training_resume.read_session(path)
                    self.assertEqual(len(result["metrics"]), index)
                    self.assertEqual(result["model"]["round"], 2)
                    self.assertEqual(result["best"]["round"], 2)
                    self.assertEqual(len(result["replay"]), index - 1)
                    self.assertEqual(result["metrics"][-1]["replay"], index - 2)
                    lr = result["metrics"][-1]["diagnostics"]["learningRate"]
                    self.assertAlmostEqual(lr, training.FINE_TUNE_LR * .85 ** (index - 1))
                    self.assertEqual(next(iter(result["optimizer"]["state"].values()))["step"].item(), 1)
                finally:
                    service.close()

    @unittest.skipUnless(os.getenv("QIXI_TRITON") == "1" and torch.cuda.is_available(),
                         "requires local Triton and CUDA")
    def test_compact_search_matches_full_planes(self):
        import az
        import parallel_search
        model = az.load_net(training.REFERENCE, "cuda")[0]
        inference = az.prepare_training_inference(model)
        self.assertEqual(inference.mode, "cuda-triton-bias-graph")
        pool = object.__new__(parallel_search.ParallelSearchBackend)
        pool.inference = inference
        pool.net, pool.device = model, torch.device("cuda")
        rng = np.random.default_rng(903)
        for sizes in ([9] * 9, [15] * 6, list(range(9, 16)) * 5, [11, 9, 10]):
            leaves = [{"size": n, "board": rng.integers(-1, 2, n*n, dtype=np.int8).tobytes(),
                       "turn": 1 if i % 2 else -1} for i, n in enumerate(sizes)]
            expected = pool._predict(leaves)
            packed = inference.predict_compact(leaves)
            for row, item in zip(packed, expected):
                np.testing.assert_array_equal(row[:item["size"]**2], item["scores"])
                self.assertEqual(row[-1], item["value"])
        inference.close()

    @unittest.skipUnless(os.getenv("QIXI_TRITON") == "1" and torch.cuda.is_available(),
                         "requires local Triton and CUDA")
    @torch.inference_mode()
    def test_large_fused_graph_matches_previous_graph(self):
        import az
        from triton_fcn import GraphInference
        net = az.load_net(training.REFERENCE, "cuda")[0]
        new = az.prepare_training_inference(net)
        reference = GraphInference(new.model)
        reference.mode = "cuda-triton-graph"
        rng = np.random.default_rng(4060)
        for count in (160, 240):
            leaves = [{"size": n, "board": rng.integers(-1, 2, n*n, dtype=np.int8).tobytes(),
                       "turn": 1 if i % 2 else -1} for i in range(count) for n in [9 + i % 7]]
            np.testing.assert_array_equal(new.predict_compact(leaves), reference.predict_compact(leaves))
        reference.close()
        new.close()

    @unittest.skipUnless(os.getenv("QIXI_TRITON") == "1" and torch.cuda.is_available(),
                         "requires local Triton and CUDA")
    def test_d4_kernel_matches_numpy_and_rng(self):
        from triton_fcn import RoundSamples
        for size in range(9, 16):
            cells = size * size
            items = [(np.arange(3 * cells, dtype=np.float32).reshape(3, size, size) + i,
                      np.arange(cells, dtype=np.float32) + i, float(i)) for i in range(64)]
            a, b = np.random.default_rng(33), np.random.default_rng(33)
            got = RoundSamples({size: items}).batch(size, items, a)
            expected = [(*_augment_sample(x, p, int(b.integers(8))), v) for x, p, v in items]
            for output, values in zip(got, zip(*expected)):
                np.testing.assert_array_equal(output.cpu().numpy(), np.stack(values))
            self.assertEqual(a.bit_generator.state, b.bit_generator.state)
