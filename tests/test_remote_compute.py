import hashlib
import json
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


class RemoteWorkerTests(unittest.TestCase):
    def test_stop_does_not_wait_for_request_lock(self):
        net = RemoteGomoku(RemoteCompute("localhost-test"), "f" * 64, "round-00050.pt")
        with patch("remote_compute.subprocess.Popen") as launch:
            net.process = launch.return_value
            net.process.poll.return_value = None
            with net.lock:
                net.stop()
            net.process.terminate.assert_called_once()
            self.assertTrue(net.stopping.is_set())

    def test_real_worker_training_round_without_ssh(self):
        script = ("import sys; from pathlib import Path; sys.path.insert(0, 'tools'); "
                  "import remote_worker, torch; torch.set_num_threads(1); "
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
                process.wait(timeout=45)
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
            self.assertEqual(learning["example"]["move"], final["last"])
            self.assertEqual((final["phase"], final["games"], len(final["metrics"])), ("finished", 4, 1))
            self.assertTrue(final["samples"] > 0)
            checkpoint = final["checkpoint"].rsplit("/", 1)[-1]
            self.assertTrue((Path(folder) / "runs" / "local-training" / checkpoint).is_file())

    def test_real_worker_gomoku_round_trip_without_ssh(self):
        path = APP / "models" / "gomoku-checkpoints" / "round-00050.pt"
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
        path = APP / "models" / "gomoku-checkpoints" / "round-00050.pt"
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
                self.assertTrue(set(root.children) <= set(pos.legal_moves))
            finally:
                process = net.process
                net.close()
                if process is not None:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
