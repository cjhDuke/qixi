"""Local KataGo CUDA preference and CPU fallback regressions."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import engines


class Process:
    def __init__(self, lines=()):
        self.running = True
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.running = False

    def wait(self, timeout=None):
        return 0 if not self.running else 0


class LocalKataGoTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT / "tests")))
        self.model = self.folder / "model.bin"
        self.model.write_bytes(b"model")
        (self.folder / "katago.exe").write_bytes(b"cpu")
        (self.folder / "katago-cuda.exe").write_bytes(b"cuda")
        self.enterContext(patch.object(engines, "ASSETS", self.folder))
        self.engine = engines.KataGo()
        self.addCleanup(self.engine.close)

    def test_prefers_cuda_when_nvidia_driver_is_available(self):
        process = Process()
        with patch.object(engines, "_nvidia_cuda_available", return_value=True), \
                patch.object(engines.subprocess, "Popen", return_value=process) as popen:
            self.engine.start(self.model)
        self.assertEqual(self.engine.engine_backend, "cuda")
        self.assertEqual(Path(popen.call_args.args[0][0]).name, "katago-cuda.exe")

    def test_uses_cpu_when_nvidia_driver_is_unavailable(self):
        process = Process()
        with patch.object(engines, "_nvidia_cuda_available", return_value=False), \
                patch.object(engines.subprocess, "Popen", return_value=process) as popen:
            self.engine.start(self.model)
        self.assertEqual(self.engine.engine_backend, "cpu")
        self.assertEqual(Path(popen.call_args.args[0][0]).name, "katago.exe")

    def test_launch_failure_falls_back_to_cpu(self):
        cpu = Process()

        def popen(command, **kwargs):
            if Path(command[0]).name == "katago-cuda.exe":
                raise OSError("missing CUDA DLL")
            return cpu

        with patch.object(engines, "_nvidia_cuda_available", return_value=True), \
                patch.object(engines.subprocess, "Popen", side_effect=popen) as start:
            self.engine.start(self.model)
        self.assertEqual(self.engine.engine_backend, "cpu")
        self.assertEqual(start.call_count, 2)
        self.assertEqual(Path(start.call_args.args[0][0]).name, "katago.exe")

    def test_query_failure_retries_the_same_request_on_cpu(self):
        cuda = Process([json.dumps({"error": "CUDA initialization failed"})])
        cpu = Process([json.dumps({
            "id": "2", "rootInfo": {"visits": 1}, "moveInfos": [{"move": "E5"}],
        })])
        processes = [cuda, cpu]

        def start(model_path=None, cancelled=None):
            self.engine.process = processes.pop(0)
            if self.engine.force_cpu:
                self.engine.engine_backend = "cpu"
                self.engine.engine_path = self.folder / "katago.exe"
            else:
                self.engine.engine_backend = "cuda"
                self.engine.engine_path = self.folder / "katago-cuda.exe"

        with patch.object(self.engine, "start", side_effect=start):
            reply = self.engine.analyze([], 1, size=9)
        self.assertTrue(self.engine.force_cpu)
        self.assertEqual(self.engine.engine_backend, "cpu")
        self.assertEqual(reply["moveInfos"][0]["move"], "E5")
        self.assertEqual(processes, [])

    def test_cpu_override_skips_cuda_engine(self):
        process = Process()
        with patch.dict(os.environ, {"QIXI_KATAGO_BACKEND": "cpu"}), \
                patch.object(engines, "_nvidia_cuda_available", return_value=True), \
                patch.object(engines.subprocess, "Popen", return_value=process) as popen:
            self.engine.start(self.model)
        self.assertEqual(self.engine.engine_backend, "cpu")
        self.assertEqual(Path(popen.call_args.args[0][0]).name, "katago.exe")


if __name__ == "__main__":
    unittest.main()
