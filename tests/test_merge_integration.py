"""Regression checks for model controls combined with remote compute."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))

import engines
import remote_worker
import desk
import web_desk
from az import searches
from remote_compute import RemoteCompute, RemoteGomoku
from rules import Position
from setup_katago import VERSION


class RemoteModelIntegrationTests(unittest.TestCase):
    def test_preinstalled_go_model_records_real_engine_and_model_identity(self):
        profile = {"id": "a" * 24, "version": "v1.18.2", "modelSha256": "b" * 64,
                   "suggestedThreads": 24, "backend": "cuda", "provider": "preinstalled"}
        remote = SimpleNamespace(alias="compute", analysis_profile=profile)
        registry = engines.Engines()
        registry.remote = remote
        path, version = registry.go_model("KataGo")
        self.assertEqual(path, engines.ASSETS / engines.NETWORK)
        self.assertEqual(version, "KataGo/v1.18.2/" + "b" * 12 + "/preinstalled")
        engine = engines.KataGo(remote)
        self.assertEqual(engine._model_key()[2:], (
            "default", "preinstalled", profile["id"], profile["version"], profile["modelSha256"]))

    def test_remote_go_default_does_not_require_local_weight(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engines, "ASSETS", Path(folder)):
            remote = MagicMock(alias="compute")
            remote.alias = "compute"
            process = remote.popen.return_value
            process.poll.return_value = None
            engine = engines.KataGo(remote)
            try:
                engine.start()
                self.assertFalse(engine.is_ready())
                engine.ready_model_key = engine.model_key
                self.assertTrue(engine.is_ready())
                remote.popen.assert_called_once()
            finally:
                engine.close()

    def test_remote_go_custom_identifies_the_selected_file_and_hash(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(engines, "ASSETS", Path(folder)):
            model = Path(folder) / "custom" / "自选-123.bin.gz"
            model.parent.mkdir()
            model.write_bytes(b"custom network")
            remote = MagicMock()
            remote.alias = "compute"
            process = remote.custom_analysis.return_value
            process.poll.return_value = None
            engine = engines.KataGo(remote)
            try:
                engine.start(model)
                engine.ready_model_key = engine.model_key
                self.assertTrue(engine.is_ready(model))
                self.assertFalse(engine.is_ready())
                remote.custom_analysis.assert_called_once_with(
                    model.name, hashlib.sha256(model.read_bytes()).hexdigest(), stderr=engine.log)
            finally:
                engine.close()

    def test_remote_gomoku_is_warmed_before_it_is_ready(self):
        registry = engines.Engines()
        registry.remote = RemoteCompute("compute")
        path, record = Path("custom.pt"), {"sha256": "a" * 64}
        net = MagicMock()
        net.stopping.is_set.return_value = False
        with patch.object(registry, "gomoku_metadata", return_value=(path, record)), \
             patch.object(engines, "RemoteGomoku", return_value=net), \
             patch.object(engines, "warm_gomoku") as warm:
            selected, _ = registry.gomoku("custom")
            again, _ = registry.gomoku("custom")
        self.assertIs(selected, net)
        self.assertIs(again, net)
        self.assertTrue(net.ready)
        warm.assert_called_once_with(net)

    def test_search_settings_are_sent_and_old_workers_do_not_silently_ignore_them(self):
        net = RemoteGomoku(RemoteCompute("compute"), "a" * 64, "自选-123.pt")
        position = Position()
        with patch.object(net, "_request", return_value={"protocol": 2, "roots": [[1, 1.0, 0, {}]]}) as request:
            roots = searches(net, [position], 10, max_time=3, exploration=2.25)
        self.assertEqual(roots[0].count, 1)
        self.assertEqual(request.call_args.args[0]["maxTime"], 3)
        self.assertEqual(request.call_args.args[0]["exploration"], 2.25)
        with patch.object(net, "_request", return_value={"roots": [[1, 1.0, 0, {}]]}), \
             self.assertRaisesRegex(RuntimeError, "更新远程"):
            searches(net, [position], 10, max_time=3)

    def test_worker_loads_matching_custom_gomoku_and_rejects_bad_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "models" / "gomoku-custom" / "自选-123.pt"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"known model")
            digest = hashlib.sha256(model.read_bytes()).hexdigest()
            with patch.object(remote_worker, "APP", root), patch("az.load_net", return_value=("network", {})) as load:
                self.assertEqual(remote_worker._model(model.name, digest), "network")
                self.assertEqual(load.call_args.args[0], model)
                with self.assertRaises(ValueError):
                    remote_worker._model("../secret.pt", digest)
                with self.assertRaises(FileNotFoundError):
                    remote_worker._model(model.name, "0" * 64)

    def test_worker_launches_only_hash_matched_custom_go(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "models" / "katago" / "custom" / "自选-123.bin.gz"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"known go model")
            payload = {"file": model.name, "sha256": hashlib.sha256(model.read_bytes()).hexdigest()}
            version = SimpleNamespace(returncode=0, stdout=("KataGo " + VERSION + "\n").encode())
            with patch.object(remote_worker, "APP", root), patch.object(remote_worker, "read_exec_frame", return_value=payload), \
                 patch.object(remote_worker, "katago", return_value="katago"), \
                 patch.object(remote_worker.subprocess, "run", return_value=version), \
                 patch.object(remote_worker.os, "chdir"), patch.object(remote_worker.os, "execv") as run:
                remote_worker.analysis(custom=True)
            self.assertIn(str(model), run.call_args.args[1])

    def test_custom_go_header_does_not_consume_the_following_katago_query(self):
        reader, writer = os.pipe()
        try:
            os.write(writer, b'{"file":"model.bin","sha256":"hash"}\n{"id":"1"}\n')
            with patch.object(remote_worker.sys, "stdin", SimpleNamespace(fileno=lambda: reader)):
                header = remote_worker.read_exec_frame()
            self.assertEqual(header["file"], "model.bin")
            self.assertEqual(os.read(reader, 100), b'{"id":"1"}\n')
        finally:
            os.close(reader)
            os.close(writer)

    def test_worker_applies_remote_search_settings(self):
        import torch

        net = MagicMock()
        net.parameters.return_value = iter([torch.empty(0)])
        position = Position()
        request = {"type": "search", "positions": [[list(position.board), position.turn]],
                   "visits": 12, "maxTime": 2, "exploration": 2.25}
        with patch.object(remote_worker, "read_frame", side_effect=[{"file": "x.pt"}, request, None]), \
             patch.object(remote_worker, "_model", return_value=net), \
             patch.object(remote_worker, "_node", return_value=[1, 1.0, 0, {}]), \
             patch.object(remote_worker, "emit") as emit, \
             patch("az.searches", return_value=[object()]) as search:
            remote_worker.gomoku()
        self.assertEqual(search.call_args.kwargs, {"max_time": 2, "exploration": 2.25})
        self.assertEqual(emit.call_args.args[0]["protocol"], 2)

    def test_remote_gomoku_exit_updates_the_web_shortcut(self):
        web = object.__new__(web_desk.WebDesk)
        web.active = False
        web.results = SimpleNamespace(empty=lambda: True)
        web._last_analysis_shortcut = {"game": "gomoku", "state": "ready"}
        web.cloud_training = SimpleNamespace(snapshot=lambda: {"phase": "idle"})
        web._cloud_state = {"phase": "idle"}
        web.analysis_model_ready = MagicMock(return_value=False)
        web._sync = MagicMock()
        with patch.object(desk.Desk, "poll"):
            web.poll()
        web.analysis_model_ready.assert_called_once_with("gomoku")
        web._sync.assert_called_once()


if __name__ == "__main__":
    unittest.main()
