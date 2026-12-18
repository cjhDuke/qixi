import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))

from az import best, searches
from coach import eval_gomoku_winrate
from remote_compute import RemoteCompute, RemoteGomoku, clean_training_snapshot
from rules import Position


class TransportTests(unittest.TestCase):
    def test_rejects_legacy_search_that_forces_center(self):
        net = RemoteGomoku(RemoteCompute("test-worker"), "a" * 64, "round-00200.pt")
        old = {"protocol": 2, "roots": [[2, 1.0, 0, {"112": [1, 1.0, 0, {}]}]]}
        with patch.object(net, "_request", return_value=old), self.assertRaisesRegex(RuntimeError, "全部合法候选"):
            searches(net, [Position(board=(0,) * 225)], 1)

    def test_only_known_modes_and_aliases(self):
        for bad in ("", "-oProxyCommand=x", "host; ls", "user@host", "host name"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RemoteCompute(bad)
        target = RemoteCompute("qixi-gpu")
        with self.assertRaises(ValueError):
            target.popen("arbitrary")
        with patch("remote_compute.shutil.which", return_value="ssh"), patch("remote_compute.subprocess.Popen") as call:
            target.popen("analysis", text=True)
        args = call.call_args.args[0]
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertIn("BatchMode=yes", args)
        self.assertEqual(args[-5:], ["qixi-gpu", "python3", "-u", "~/qixi/tools/remote_worker.py", "analysis"])

    def test_contribution_credentials_are_only_in_initial_frame(self):
        with patch.object(RemoteCompute, "popen") as launch:
            RemoteCompute("qixi-gpu").contribution(b"secret-config")
        self.assertEqual(launch.call_args.args, ("contribution",))
        self.assertEqual(launch.call_args.kwargs, {"stderr": subprocess.STDOUT})
        self.assertNotIn(b"secret-config", launch.return_value.stdin.write.call_args.args[0])

    def test_filter_training_progress(self):
        snapshot = dict(phase="running", board=[0] * 81, last=None, rounds=3, games=4,
                        samples=60, elapsed=8, metrics=[dict(round=1, policy=2.1, value=.5)],
                        checkpoint="app/runs/local-training/012345abcdef-latest.pt", unwanted="ignore")
        good = clean_training_snapshot(json.dumps(snapshot).encode(), 3)
        self.assertEqual(good["checkpoint"], "远程：" + snapshot["checkpoint"])
        self.assertNotIn("unwanted", good)
        for updates in ({"board": [False] * 81}, {"metrics": [{"round": 1, "policy": float("nan"), "value": 0}]},
                        {"elapsed": -1}, {"checkpoint": "C:/key.txt"}, {"rounds": 4}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                clean_training_snapshot(json.dumps({**snapshot, **updates}).encode(), 3)

    def test_remote_training_progress_preserves_live_evaluation_board_metadata(self):
        board = [0] * 81
        board[40] = 1
        snapshot = {
            "phase": "running", "rounds": 1, "round": 1, "boardSize": 9,
            "board": board, "last": 40, "metrics": [], "games": 0, "samples": 0,
            "elapsed": 1, "checkpoint": "", "profileId": "gomoku-mixed-v1",
            "trainingSizes": list(range(9, 16)),
            "learning": {
                "stage": "evaluate", "round": 1, "gameTotal": 24, "games": 24,
                "positions": 81, "batch": 1, "batches": 1,
                "evaluation": {
                    "phase": "gate", "completed": 3, "total": 24,
                    "wins": 2, "draws": 0, "losses": 1,
                    "game": {
                        "number": 4, "opening": 2, "side": "white", "size": 9,
                        "last": 40, "ply": 1, "turn": "black",
                        "ended": False, "result": None,
                    },
                },
            },
        }
        cleaned = clean_training_snapshot(
            json.dumps(snapshot).encode(), 1, training_sizes=list(range(9, 16)),
        )
        evaluation = cleaned["learning"]["evaluation"]
        self.assertEqual((evaluation["phase"], evaluation["wins"], evaluation["losses"]),
                         ("gate", 2, 1))
        self.assertEqual(evaluation["game"]["number"], 4)

        snapshot["learning"]["evaluation"]["losses"] = 2
        invalid = clean_training_snapshot(
            json.dumps(snapshot).encode(), 1, training_sizes=list(range(9, 16)),
        )
        self.assertIsNone(invalid["learning"])


class RemoteWorkerTests(unittest.TestCase):
    @staticmethod
    def worker_module():
        spec = importlib.util.spec_from_file_location("worker_runtime", ROOT / "tools/remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        return worker

    def test_worker_enables_verified_cuda_training_runtime(self):
        worker = self.worker_module()
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(worker, "compute_device", return_value="cuda"), \
                patch.object(worker, "_training_triton_available", return_value=True), \
                patch("torch.set_num_threads") as set_threads:
            worker._configure_training_runtime()
            self.assertEqual(os.environ.get("QIXI_TRITON"), "1")
            set_threads.assert_called_once_with(1)

    def test_worker_keeps_explicit_triton_disable_on_cuda(self):
        worker = self.worker_module()
        with patch.dict(os.environ, {"QIXI_TRITON": "0"}, clear=True), \
                patch.object(worker, "compute_device", return_value="cuda"), \
                patch.object(worker, "_training_triton_available") as probe, \
                patch("torch.set_num_threads") as set_threads:
            worker._configure_training_runtime()
            self.assertEqual(os.environ.get("QIXI_TRITON"), "0")
            probe.assert_not_called()
            set_threads.assert_called_once_with(1)

    def test_worker_skips_cuda_runtime_settings_on_cpu(self):
        worker = self.worker_module()
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(worker, "compute_device", return_value="cpu"), \
                patch("torch.set_num_threads") as set_threads:
            worker._configure_training_runtime()
            self.assertNotIn("QIXI_TRITON", os.environ)
            set_threads.assert_not_called()

    def test_remote_progress_keeps_triton_backend_labels(self):
        base = dict(phase="running", rounds=1, board=[0] * 81, last=None,
                    metrics=[], games=0, samples=0, elapsed=0, checkpoint="",
                    boardSize=9, profileId="gomoku-mixed-v1", trainingSizes=list(range(9, 16)))
        learner = dict(
            architecture={"width": 128, "blocks": 8}, device="cuda",
            learningRate=.0001, checkpointRound=0, updates=0,
            generatedPositions=0, selfPlaySeconds=0, positionsPerSecond=None,
            latestBatch=None,
        )
        for backend in ("cpu-fp32-fused", "cuda-triton-graph", "cuda-triton-bias-graph"):
            raw = {**base, "learner": {**learner, "inferenceBackend": backend}}
            cleaned = clean_training_snapshot(
                json.dumps(raw).encode(), 1, training_sizes=list(range(9, 16)),
            )
            self.assertEqual(cleaned["learner"]["inferenceBackend"], backend)

    def test_heartbeat_watchdog_waits_for_opt_in_and_expires_after_silence(self):
        import threading
        spec = importlib.util.spec_from_file_location("worker_watch", ROOT / "tools/remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        ping, expired = threading.Event(), threading.Event()
        watcher = threading.Thread(target=worker._watch_training_connection,
                                   args=(ping, expired.set, 0.1), daemon=True)
        watcher.start()
        self.assertFalse(expired.wait(0.15))
        ping.set()
        self.assertTrue(expired.wait(2))
        watcher.join(1)
        self.assertFalse(watcher.is_alive())


    def test_draft_worker_returns_weights_and_waits_for_local_submit(self):
        from training import Training
        script = ("import sys; from pathlib import Path; sys.path.insert(0, 'tools'); "
                  "import remote_worker, training, torch; torch.set_num_threads(1); "
                  "training.TRAIN_EPOCHS = 1; "
                  "training.GAMES = training.VISITS = 1; training.GATE_MIN_RATE = 0; "
                  "training.random_benchmark_games = lambda *args, **kwargs: 'W'*12; "
                  "gates = iter(['W'*12, 'D'*12]); training.gate_match = lambda *args, **kwargs: next(gates); "
                  "outcomes = iter(['D'*12, 'W'*12, 'L'*12]); "
                  "training.benchmark_games = lambda *args, **kwargs: next(outcomes); "
                  "remote_worker.APP = Path(sys.argv[1]); remote_worker.training()")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            service = Training(root / "local", manual_submit=True)
            self.addCleanup(service.close)
            def launch(mode, **kwargs):
                return subprocess.Popen([sys.executable, "-B", "-u", "-c", script, str(root / "worker")],
                                        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            with patch.object(RemoteCompute, "popen", side_effect=launch):
                service.set_remote(RemoteCompute("test-worker"))
                run = service.start(2)["runId"]
                service.worker.join(timeout=90)
            state = service.snapshot()
            self.assertEqual(state["phase"], "finished", state.get("error"))
            self.assertTrue(state["pending"])
            self.assertFalse(service.reports())
            self.assertFalse(list((root / "worker").rglob("*.pt")))
            service.resolve_draft(run, True)
            report, = service.reports()
            self.assertTrue(report["retrieved"])
            self.assertEqual(report["completedRounds"], 2)
            self.assertEqual(report["checkpointRound"], 2)
            self.assertEqual(len(list(service.output.glob("*.pt"))), 1)
            from az import load_net
            self.assertEqual(load_net(service.output / Path(report["checkpoint"]).name)[1], 2)

    def test_training_seed_is_confined_to_uploaded_weights(self):
        spec = importlib.util.spec_from_file_location("remote_worker_under_test",
                                                      ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            custom = app / "app" / "models" / "gomoku-custom"
            custom.mkdir(parents=True)
            weight = custom / ("a" * 64 + ".pt")
            weight.write_bytes(b"weight")
            worker.ROOT, worker.APP = app, app / "app"
            path, name, rating = worker._training_seed({
                "seed": "app/models/gomoku-custom/" + weight.name,
                "seedName": "内置第 20 轮", "seedRating": 1500,
            })
            self.assertEqual(path, weight.resolve())
            self.assertEqual((name, rating), ("内置第 20 轮", 1500))
            for payload in (
                {"seedName": "缺少路径"},
                {"seed": str(weight.resolve())},
                {"seed": "app/models/gomoku-custom/../" + weight.name},
                {"seed": "app/models/gomoku-custom/missing.pt"},
                {"seed": "app/models/gomoku-custom/" + weight.name, "seedName": "../x"},
                {"seed": "app/models/gomoku-custom/" + weight.name, "seedRating": 99},
            ):
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    worker._training_seed(payload)

    def test_worker_capability_marker_follows_the_shipped_profile(self):
        spec = importlib.util.spec_from_file_location("remote_worker_under_test",
                                                      ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        self.assertIs(worker._mixed_training(), (APP / "training_profile.py").is_file())
        self.assertIs(worker._continuous_training(),
                      (APP / "training_continuous.py").is_file())

    def test_stop_does_not_wait_for_request_lock(self):
        net = RemoteGomoku(RemoteCompute("localhost-test"), "f" * 64, "round-00020.pt")
        with patch("remote_compute.subprocess.Popen") as launch:
            net.process = launch.return_value
            net.process.poll.return_value = None
            with net.lock:
                net.stop()
            net.process.terminate.assert_called_once()
            self.assertTrue(net.stopping.is_set())

    def test_real_worker_training_round_without_ssh(self):
        script = ("import sys; from pathlib import Path; sys.path.insert(0, 'tools'); "
                  "import remote_worker, training, torch; torch.set_num_threads(1); "
                  "training.GAMES = training.VISITS = 1; training.GATE_MIN_RATE = 0; "
                  "remote_worker.APP = Path(sys.argv[1]); remote_worker.training()")
        with (tempfile.TemporaryDirectory() as folder,
              tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr,
              subprocess.Popen([sys.executable, "-B", "-u", "-c", script, folder],
                               cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr) as process):
            try:
                process.stdin.write(b'{"rounds":1}\n')
                process.stdin.flush()
                # EOF is cancellation: keep stdin open. Capture progress in files so the
                # worker can finish even when telemetry exceeds the Windows pipe buffer.
                process.wait(timeout=90)
                stdout.seek(0)
                output = stdout.read()
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.fail("training worker timed out")
            stderr.seek(0)
            self.assertEqual(process.returncode, 0, stderr.read().decode("utf-8", "replace"))
            snapshots = [clean_training_snapshot(line, 1) for line in output.splitlines()]
            self.assertEqual(snapshots[0]["phase"], "running")
            final = snapshots[-1]
            learning = final["learning"]
            self.assertEqual(learning["stage"], "complete")
            self.assertEqual(sum(learning["targets"]), final["samples"])
            self.assertIsNotNone(final["last"])
            self.assertEqual((final["phase"], final["games"], len(final["metrics"])), ("finished", 1, 1))
            self.assertTrue(final["samples"] > 0)
            checkpoint = final["checkpoint"].rsplit("/", 1)[-1]
            self.assertTrue((Path(folder) / "runs" / "local-training" / checkpoint).is_file())

    def test_real_worker_training_loads_the_uploaded_seed(self):
        source = APP / "models" / "gomoku-checkpoints" / "round-00020.pt"
        if not source.is_file():
            self.skipTest("requires bundled checkpoint")
        script = ("import sys; from pathlib import Path; sys.path.insert(0, 'tools'); "
                  "import remote_worker, training, training_rating, torch; torch.set_num_threads(1); "
                  "training.GAMES = training.VISITS = training.RATING_VISITS = 1; "
                  "training.TRAIN_EPOCHS = 1; "
                  "training.GATE_MIN_RATE = 0; "
                  "training.random_benchmark_games = lambda *args, **kwargs: 'W'*12; "
                  "training.gate_match = lambda *args, **kwargs: 'W'*12; "
                  "training.benchmark_games = lambda *args, **kwargs: 'D'*12; "
                  "training_rating.mixed_games = lambda *args, **kwargs: [{'result': 'draw'}] * 12; "
                  "remote_worker.ROOT = Path(sys.argv[1]); "
                  "remote_worker.APP = Path(sys.argv[1]) / 'app'; remote_worker.training()")
        with (tempfile.TemporaryDirectory() as folder,
              tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr,
              subprocess.Popen([sys.executable, "-B", "-u", "-c", script, folder],
                               cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr) as process):
            custom = Path(folder) / "app" / "models" / "gomoku-custom"
            custom.mkdir(parents=True)
            (custom / "seed.pt").write_bytes(source.read_bytes())
            try:
                process.stdin.write(json.dumps({
                    "rounds": 1, "seed": "app/models/gomoku-custom/seed.pt",
                    "seedName": "内置第 20 轮", "seedRating": 1500,
                }).encode() + b"\n")
                process.stdin.flush()
                process.wait(timeout=90)
                stdout.seek(0)
                output = stdout.read()
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.fail("seeded training worker timed out")
            stderr.seek(0)
            self.assertEqual(process.returncode, 0, stderr.read().decode("utf-8", "replace"))
            final = json.loads(output.splitlines()[-1])
            self.assertEqual(final["phase"], "finished")
            self.assertEqual(final["seed"], "seed.pt")
            self.assertEqual(final["seedName"], "内置第 20 轮")
            self.assertEqual(final["seedRating"], 1500)
            self.assertEqual(final["metrics"][-1]["vsSeed"], "D" * 12)
            checkpoint = final["checkpoint"].rsplit("/", 1)[-1]
            self.assertTrue((Path(folder) / "app" / "runs" / "local-training" / checkpoint).is_file())

    def test_real_worker_continuous_round_trip_without_ssh(self):
        import torch
        import training_continuous as ct

        torch.set_num_threads(1)
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, 'tools')\n"
            "import remote_worker, training_continuous as ct, torch\n"
            "torch.set_num_threads(1)\n"
            "ct.QUOTA = {9:2, 10:2, 11:2, 12:2, 13:2, 14:2, 15:2}\n"
            "ct.protocol = lambda: ({5:[()]*50}, {5:[()]*50}, [()]*100, [], set())\n"
            "ct.match = lambda a, b, pairs, **kwargs: [{'result':'win'} "
            "for _ in pairs for _ in range(2)]\n"
            "ct.summary = lambda games: dict(score=1., low=.98, high=1., wins=len(games), "
            "draws=0, losses=0, bySize={}, wdl='W'*len(games))\n"
            "def schedule(net, rng, index, blocked):\n"
            "    tasks = ct.sp.plan_round(rng, index, 14, 0)\n"
            "    return [dict(task, size=9 + slot // 2, opening=(40, 41, 30, 50)) "
            "for slot, task in enumerate(tasks)]\n"
            "ct.schedule = schedule\n"
            "ct.review = lambda *args, **kwargs: {}\n"
            "ct.budget = lambda game: 2\n"
            "remote_worker.ROOT = Path(sys.argv[1])\n"
            "remote_worker.APP = Path(sys.argv[1]) / 'app'\n"
            "remote_worker.training()\n"
        )
        sizes = list(range(9, 16))
        with (tempfile.TemporaryDirectory() as folder,
              tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr,
              subprocess.Popen(
                  [sys.executable, "-B", "-u", "-c", script, folder],
                  cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr) as process):
            custom = Path(folder) / "app" / "models" / "gomoku-custom"
            custom.mkdir(parents=True)
            ct.save_session(custom / "seed.pt", dict(
                formatVersion=2, rules="freestyle", round=44,
                config=dict(arch="fcn", width=8, blocks=1),
                weights=ct.az.FCNNetwork(width=8, blocks=1).state_dict()))
            try:
                process.stdin.write(json.dumps({
                    "rounds": 5, "profileId": "gomoku-continuous-v1",
                    "trainingSizes": sizes, "seed": "app/models/gomoku-custom/seed.pt",
                    "seedName": "自训 · 第44轮", "seedRating": 1854, "draft": True,
                }).encode() + b"\n")
                process.stdin.flush()
                process.wait(timeout=90)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.fail("continuous training worker timed out")
            stdout.seek(0)
            snapshots = []
            last_state = None
            while raw := stdout.readline():
                state = json.loads(raw)
                last_state = state
                try:
                    snapshots.append(clean_training_snapshot(raw, 5, training_sizes=sizes))
                except ValueError as error:
                    self.fail(f"invalid continuous snapshot: {error}: {state}")
                if state["phase"] in ("finished", "failed", "cancelled"):
                    if state["phase"] != "failed":
                        header = stdout.readline().split()
                        self.assertEqual(header[:2], [b"weight", b"5"])
                        self.assertGreater(int(header[2]), 0)
                        self.assertEqual(len(stdout.read(int(header[2]))), int(header[2]))
                        self.assertEqual(stdout.readline().strip(), b"done")
                    break
            stderr.seek(0)
            self.assertEqual(
                process.returncode, 0,
                (last_state or {}).get("error", stderr.read().decode("utf-8", "replace")))
            final = snapshots[-1]
            self.assertEqual(final["profileId"], "gomoku-continuous-v1")
            self.assertEqual(final["phase"], "finished")
            self.assertEqual(final["games"], 70)
            self.assertEqual(final["metrics"][-1]["champion"], 5)
            self.assertEqual(final["learning"]["stage"], "complete")
            self.assertEqual(final["learning"]["gamesBySize"][15], 2)
            self.assertEqual(final["learner"]["quota"][15], 2)

    def test_real_worker_gomoku_round_trip_without_ssh(self):
        path = APP / "models" / "gomoku-checkpoints" / "round-00020.pt"
        if not path.is_file():
            self.skipTest("requires bundled checkpoint")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        worker = ROOT / "tools" / "remote_worker.py"

        def local(mode, **kwargs):
            return subprocess.Popen([sys.executable, "-B", "-u", str(worker), mode],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        with patch.object(RemoteCompute, "popen", side_effect=local):
            net = RemoteGomoku(RemoteCompute("localhost-test"), digest, path.name)
            try:
                pos = Position().play(40)
                root = searches(net, [pos], 4)[0]
                self.assertIn(best(root), pos.empty)
                self.assertEqual(root.count, 5)
                value = eval_gomoku_winrate(net, pos)
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, 1)
            finally:
                process = net.process
                net.close()
                if process is not None:
                    process.stderr.close()

    def test_remote_search_honours_renju_forbidden(self):
        path = APP / "models" / "gomoku-checkpoints" / "round-00020.pt"
        if not path.is_file():
            self.skipTest("requires bundled checkpoint")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        worker = ROOT / "tools" / "remote_worker.py"

        def local(mode, **kwargs):
            return subprocess.Popen([sys.executable, "-B", "-u", str(worker), mode],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        # 落 (7,7) 同时构成横向活三与纵向活三 -> 三三禁手
        board = [0] * 225
        for x, y in ((5, 7), (6, 7), (7, 5), (7, 6)):
            board[y * 15 + x] = 1
        pos = Position("gomoku", tuple(board), 1, forbidden="black")
        forbidden_point = 7 * 15 + 7
        with self.assertRaises(ValueError):
            pos.play(forbidden_point)

        with patch.object(RemoteCompute, "popen", side_effect=local):
            net = RemoteGomoku(RemoteCompute("localhost-test"), digest, path.name)
            try:
                root = searches(net, [pos], 16)[0]
                self.assertNotIn(forbidden_point, root.children)
                self.assertEqual(set(root.children), set(pos.legal_moves))
            finally:
                process = net.process
                net.close()
                if process is not None:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
