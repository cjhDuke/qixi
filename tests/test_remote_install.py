"""Remote setup only installs requested, verified packages into isolated directories."""
import hashlib
import http.client
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import re
import paramiko

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import remote_install as setup
import ssh_password as ssh
from tests.test_ssh_password import LiveSSHFixture, MemorySFTP


class RemoteInstallTests(unittest.TestCase):
    def test_remote_fetch_verifies_checksum_and_archive_before_success(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("katago", b"test engine")
        content = archive.getvalue()
        real_zip = zipfile.ZipFile

        class Response(io.BytesIO):
            status = 200

        class KeptBuffer(io.BytesIO):
            def close(self): pass

        def run(expected, payload=content):
            stored = KeptBuffer()
            stdout, stderr = io.StringIO(), io.StringIO()
            args = ["remote", "https://example.test/katago.zip", "/tmp/test.zip", expected, str(len(payload))]
            with patch.object(setup.urllib.request, "urlopen", side_effect=lambda request, timeout: Response(payload)), \
                 patch("builtins.open", return_value=stored), \
                 patch.object(zipfile, "ZipFile", side_effect=lambda path: real_zip(io.BytesIO(stored.getvalue()))), \
                 patch.object(sys, "argv", args), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exec(compile(setup._REMOTE_FETCH, "<remote-download>", "exec"), {})
            return stdout.getvalue(), stderr.getvalue()

        stdout, _ = run(hashlib.sha256(content).hexdigest())
        self.assertIn("QIXI_PROGRESS:100", stdout)
        with self.assertRaises(SystemExit) as error:
            run("0" * 64)
        self.assertEqual(error.exception.code, 1)
        unsafe = io.BytesIO()
        with zipfile.ZipFile(unsafe, "w") as output:
            output.writestr("katago", b"test engine")
            output.writestr("../escape", b"bad")
        bad_content = unsafe.getvalue()
        with self.assertRaises(SystemExit):
            run(hashlib.sha256(bad_content).hexdigest(), bad_content)

    def test_remote_fetch_aborts_a_trickling_connection_before_full_buffer(self):
        class Response(io.BytesIO):
            status = 200
            def read(self, *_):
                raise AssertionError("download must not wait for a full buffer")
            def read1(self, *_):
                return b"x"

        output = io.BytesIO()
        with patch.object(setup.urllib.request, "urlopen", side_effect=lambda request, timeout: Response()), \
             patch("builtins.open", return_value=output), \
             patch.object(sys, "argv", ["remote", "https://example.test/package", "/tmp/test.zip", "0" * 64, "100"]), \
             patch.object(setup.time, "monotonic", side_effect=[0, 13]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                exec(compile(setup._REMOTE_FETCH, "<remote-download>", "exec"), {})
        self.assertEqual(error.exception.code, 1)

    def test_katago_installer_prefers_remote_download_then_falls_back_to_sftp(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("katago", b"test engine")
        content = archive.getvalue()
        for remote_code in (0, 1, "timeout"):
            with self.subTest(remote_code=remote_code):
                server = LiveSSHFixture()
                self.addCleanup(server.close)
                address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
                client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
                self.addCleanup(client.close)
                server.fs.dirs.add("/home/test/.qixi")
                target = SimpleNamespace(root="/home/test/.qixi/workers/" + "a" * 20, python="python3")
                messages = []
                run_result = RuntimeError("timeout") if remote_code == "timeout" else (remote_code, "")
                with patch.object(setup, "_run", side_effect=run_result if isinstance(run_result, Exception) else None,
                                  return_value=run_result if isinstance(run_result, tuple) else None), \
                     patch.object(setup, "_run_required", return_value=""), \
                     patch.object(setup, "_download", return_value=content) as download, \
                     patch.object(paramiko.SFTPClient, "chmod"):
                    setup._install_katago(client, target, "contribution", "opencl", messages.append, threading.Event())
                if remote_code == 0:
                    download.assert_not_called()
                    self.assertFalse(any(name.endswith("katago-local.zip") for name in server.fs.files))
                else:
                    download.assert_called_once()
                    uploaded = [data for name, data in server.fs.files.items() if name.endswith("katago-local.zip")]
                    self.assertEqual([bytes(data) for data in uploaded], [content])
                    self.assertTrue(any("本机下载并上传" in item for item in messages))

    def test_download_checks_hash_and_falls_back_without_executing_bad_data(self):
        content = b"verified package"
        asset = ("test/file", hashlib.sha256(content).hexdigest(), len(content), ("https://mirror.example/file",))

        class Response(io.BytesIO):
            status = 200

        calls = []

        def urlopen(request, timeout):
            calls.append((request.full_url, request.get_method()))
            if request.full_url.startswith("https://github.com/"):
                raise OSError("offline")
            return Response(b"" if request.get_method() == "HEAD" else content)

        messages = []
        with patch.dict(setup.ASSETS, {"test": asset}), patch.object(setup.urllib.request, "urlopen", side_effect=urlopen):
            self.assertEqual(setup._download("test", messages.append, threading.Event()), content)
        self.assertEqual(calls[-1], ("https://mirror.example/file", "GET"))
        self.assertTrue(any("镜像" in item for item in messages))
        corrupt = ("test/file", "0" * 64, len(content), ())
        with patch.dict(setup.ASSETS, {"test": corrupt}), patch.object(
                setup.urllib.request, "urlopen", side_effect=lambda request, timeout: Response(content)):
            with self.assertRaisesRegex(ValueError, "校验"):
                setup._download("test", lambda _: None, threading.Event())

    def test_slow_source_tries_mirror_and_slow_final_source_reports_failure(self):
        content = b"verified package"
        asset = ("test/file", hashlib.sha256(content).hexdigest(), len(content), ("https://mirror.example/file",))

        class Response(io.BytesIO):
            status = 200
            def __init__(self, data, *, slow=False):
                super().__init__(data)
                self.slow = slow
            def read(self, *_):
                raise AssertionError("download must not wait for a full buffer")
            def read1(self, size):
                return b"x" if self.slow else super().read1(size)

        def urlopen(request, timeout):
            if request.get_method() == "HEAD":
                return Response(b"")
            return Response(content, slow=request.full_url.startswith("https://github.com/"))

        messages = []
        with patch.dict(setup.ASSETS, {"test": asset}), patch.object(setup.urllib.request, "urlopen", side_effect=urlopen), \
             patch.object(setup.time, "monotonic", side_effect=[0, 9, 10, 10, 10]):
            self.assertEqual(setup._download("test", messages.append, threading.Event()), content)
        self.assertTrue(any("镜像" in item for item in messages))

        no_mirror = ("test/file", "0" * 64, 100, ())
        with patch.dict(setup.ASSETS, {"test": no_mirror}), \
             patch.object(setup.urllib.request, "urlopen", side_effect=lambda request, timeout: Response(b"", slow=True)), \
             patch.object(setup.time, "monotonic", side_effect=[0, 21]):
            with self.assertRaisesRegex(RuntimeError, "低于 64 KiB/s"):
                setup._download("test", lambda _: None, threading.Event())

    def test_download_has_total_deadline_and_cancels_after_read(self):
        asset = ("test/file", "0" * 64, 100, ())
        cancel = threading.Event()

        class Response(io.BytesIO):
            status = 200
            def read1(self, size):
                return b"x"

        def urlopen(request, timeout):
            return Response()

        with patch.dict(setup.ASSETS, {"test": asset}), patch.object(setup.urllib.request, "urlopen", side_effect=urlopen), \
             patch.object(setup.time, "monotonic", side_effect=[0, setup._DOWNLOAD_MAX_SECONDS + 1]):
            with self.assertRaisesRegex(RuntimeError, "超过 30 分钟"):
                setup._download("test", lambda _: None, cancel)

        class CancelResponse(Response):
            def read1(self, size):
                cancel.set()
                return b"x"

        with patch.dict(setup.ASSETS, {"test": asset}), \
             patch.object(setup.urllib.request, "urlopen", side_effect=lambda request, timeout: CancelResponse()):
            with self.assertRaisesRegex(RuntimeError, "安装已中断"):
                setup._download("test", lambda _: None, cancel)

    def test_slowdown_after_fast_start_is_detected_by_transfer_window(self):
        class Response(io.BytesIO):
            status = 200
            def __init__(self):
                super().__init__()
                self.parts = iter((b"x" * (2 * 1024 * 1024), b"x"))
            def read1(self, size):
                return next(self.parts)

        asset = ("test/file", "0" * 64, 3 * 1024 * 1024, ())
        with patch.dict(setup.ASSETS, {"test": asset}), \
             patch.object(setup.urllib.request, "urlopen", side_effect=lambda request, timeout: Response()), \
             patch.object(setup.time, "monotonic", side_effect=[0, 20, 40]):
            with self.assertRaisesRegex(RuntimeError, "低于 64 KiB/s"):
                setup._download("test", lambda _: None, threading.Event())

    def test_archive_validation_rejects_path_escape_and_symlinks_in_zip(self):
        good = io.BytesIO()
        with zipfile.ZipFile(good, "w") as archive:
            archive.writestr("katago", b"executable")
        setup._validate_katago_archive(good.getvalue())
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("katago", b"executable")
            archive.writestr("../escape", b"bad")
        with self.assertRaisesRegex(RuntimeError, "KataGo"):
            setup._validate_katago_archive(bad.getvalue())
        link = io.BytesIO()
        with zipfile.ZipFile(link, "w") as archive:
            archive.writestr("katago", b"executable")
            item = zipfile.ZipInfo("link")
            item.create_system = 3
            item.external_attr = 0o120777 << 16
            archive.writestr(item, "../outside")
        with self.assertRaisesRegex(RuntimeError, "KataGo"):
            setup._validate_katago_archive(link.getvalue())

        def python_tar(linkname):
            value = io.BytesIO()
            with tarfile.open(fileobj=value, mode="w:gz") as archive:
                binary = tarfile.TarInfo("python/bin/python3.12")
                binary.size = 3
                archive.addfile(binary, io.BytesIO(b"exe"))
                symbolic = tarfile.TarInfo("python/bin/python3")
                symbolic.type = tarfile.SYMTYPE
                symbolic.linkname = linkname
                archive.addfile(symbolic)
            return value.getvalue()

        setup._validate_python_archive(python_tar("python3.12"))
        with self.assertRaisesRegex(RuntimeError, "Python"):
            setup._validate_python_archive(python_tar("../../../escape"))

    def test_missing_python_does_not_hide_the_connected_session(self):
        class Channel:
            def recv_exit_status(self):
                return 127

        class Output(io.BytesIO):
            channel = Channel()

        class Client:
            def exec_command(self, command, timeout):
                return io.BytesIO(), Output(), io.BytesIO(b"python3 not found")

        root = "/home/test/.qixi/workers/" + "a" * 20
        result = ssh._check_worker(Client(), root)
        self.assertFalse(result["requirements"]["python"])
        self.assertFalse(result["contribution"])

    def test_gpu_probe_failure_keeps_installed_cpu_environment_usable(self):
        spec = importlib.util.spec_from_file_location("test_install_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        fake_cuda = SimpleNamespace(is_available=lambda: (_ for _ in ()).throw(RuntimeError("driver unavailable")))
        fake_torch = SimpleNamespace(cuda=fake_cuda)
        fake_az = SimpleNamespace(Network=lambda: None)
        output = io.StringIO()
        with patch.dict(sys.modules, {"torch": fake_torch, "az": fake_az}), \
             patch.object(worker, "APP", ROOT / "missing-test-app"), \
             patch.object(worker, "katago", side_effect=FileNotFoundError), contextlib.redirect_stdout(output):
            worker.check()
        status = json.loads(output.getvalue())
        self.assertTrue(status["requirements"]["torch"])
        self.assertFalse(status["cuda"])

    def test_worker_memfd_falls_back_to_libc_when_python_omits_wrapper(self):
        spec = importlib.util.spec_from_file_location("test_memfd_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with patch.object(worker.os, "memfd_create", None, create=True), \
             patch.object(worker, "_libc_memfd_create", return_value=9) as libc:
            self.assertEqual(worker.memfd_create("qixi-katago-config"), 9)
            libc.assert_called_once_with("qixi-katago-config")
        with patch.object(worker, "_libc_memfd_create", side_effect=OSError(38, "missing")), \
             patch.object(worker.os, "close") as close:
            self.assertFalse(worker.memfd_available())
            close.assert_not_called()

    def test_check_reports_libc_memfd_support_instead_of_python_wrapper(self):
        spec = importlib.util.spec_from_file_location("test_memfd_check_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
        fake_az = SimpleNamespace(Network=lambda: None)
        for available in (True, False):
            with self.subTest(available=available):
                output = io.StringIO()
                with patch.dict(sys.modules, {"torch": fake_torch, "az": fake_az}), \
                     patch.object(worker, "APP", ROOT / "missing-test-app"), \
                     patch.object(worker, "katago", side_effect=FileNotFoundError), \
                     patch.object(worker, "memfd_available", return_value=available), \
                     contextlib.redirect_stdout(output):
                    worker.check()
                status = json.loads(output.getvalue())
                self.assertEqual(status["requirements"]["memfd"], available)

    def test_check_recommends_matching_cuda_analysis_backend(self):
        spec = importlib.util.spec_from_file_location("test_backend_check_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        fake_az = SimpleNamespace(Network=lambda: None)
        for cuda, cudnn, expected in (("12.8", 90800, "cuda128"),
                                      ("12.5", 80907, "cuda125"),
                                      ("12.1", 80907, "cuda121"),
                                      ("12.4", 90100, "")):
            with self.subTest(cuda=cuda, cudnn=cudnn):
                fake_torch = SimpleNamespace(
                    cuda=SimpleNamespace(is_available=lambda: True),
                    version=SimpleNamespace(cuda=cuda),
                    backends=SimpleNamespace(cudnn=SimpleNamespace(version=lambda value=cudnn: value)),
                )
                output = io.StringIO()
                with patch.dict(sys.modules, {"torch": fake_torch, "az": fake_az}), \
                     patch.object(worker, "APP", ROOT / "missing-test-app"), \
                     patch.object(worker, "katago", side_effect=FileNotFoundError), \
                     patch.object(worker, "memfd_available", return_value=False), \
                     contextlib.redirect_stdout(output):
                    worker.check()
                status = json.loads(output.getvalue())
                self.assertEqual(status["requirements"]["analysisBackend"], expected)
                self.assertEqual(status["cudaVersion"], cuda)
                self.assertEqual(status["cudnnVersion"], worker._cudnn_text(cudnn))

    def test_analysis_assets_include_supported_cuda_builds(self):
        expected = {
            "opencl": "analysis",
            "cuda121": "analysis-cuda121",
            "cuda125": "analysis-cuda125",
            "cuda128": "analysis-cuda128",
        }
        self.assertEqual(setup.ANALYSIS_ASSETS, expected)
        for key in expected.values():
            self.assertIn(key, setup.ASSETS)
            self.assertIn("v1.16.3", setup.ASSETS[key][0])
            self.assertRegex(setup.ASSETS[key][1], r"^[a-f0-9]{64}$")

    def test_cuda_analysis_install_uses_the_selected_official_asset(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        root = "/home/test/.qixi/workers/" + "a" * 20
        server.fs.dirs.update(("/home/test/.qixi", "/home/test/.qixi/workers", root))
        target = SimpleNamespace(root=root, python="python3")
        commands = []

        def run(_, command, __, ___=120, ____=None):
            commands.append(command)
            return 0, ""

        with patch.object(setup, "_run", side_effect=run), \
             patch.object(setup, "_run_required", return_value=""), \
             patch.object(paramiko.SFTPClient, "chmod"):
            setup._install_katago(client, target, "analysis", "cuda128", lambda _: None, threading.Event())
        self.assertTrue(any("katago-v1.16.3-cuda12.8-cudnn9.8.0-linux-x64.zip" in command
                            for command in commands))
        self.assertTrue(any("/managed/katago-analysis-cuda128-" in name for name in server.fs.files))

    def test_appimage_is_unpacked_without_fuse_and_reused(self):
        spec = importlib.util.spec_from_file_location("test_appimage_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            appimage = folder / "KataGo.AppImage"
            appimage.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\0" * 64)
            appimage.chmod(0o755)
            self.assertTrue(worker._is_appimage(appimage))
            managed = folder / "managed"
            calls = []

            def run(command, **kwargs):
                calls.append(list(command))
                if command[-1] == "version" and str(command[0]).endswith("KataGo.AppImage"):
                    return SimpleNamespace(returncode=1, stdout=b"Cannot mount AppImage: FUSE is not available\n")
                if command[-1] == "--appimage-extract":
                    root = Path(kwargs["cwd"]) / "squashfs-root"
                    (root / "usr/bin").mkdir(parents=True)
                    (root / "AppRun").write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
                    (root / "usr/bin/katago").write_bytes(b"#!/bin/sh\nexit 0\n")
                    (root / "usr/bin/cacert.pem").write_text("certificate", encoding="ascii")
                    return SimpleNamespace(returncode=0, stdout=b"")
                return SimpleNamespace(returncode=0, stdout=b"KataGo v1.18.2\n")

            with patch.object(worker.subprocess, "run", side_effect=run):
                first = worker._resolve_appimage(appimage, managed)
                self.assertEqual(Path(first).parts[-2:], ("squashfs-root", "AppRun"))
                self.assertTrue(Path(first).is_file())
                self.assertTrue(Path(first).parent.parent.joinpath(".qixi-ready").is_file())
                self.assertEqual(worker._support_file(first, "cacert.pem").name, "cacert.pem")
                extract_calls = sum(command[-1] == "--appimage-extract" for command in calls)
                second = worker._resolve_appimage(appimage, managed)
                self.assertEqual(second, first)
                self.assertEqual(sum(command[-1] == "--appimage-extract" for command in calls), extract_calls)
                self.assertEqual(extract_calls, 1)

    def test_check_explains_when_appimage_unpacking_fails(self):
        spec = importlib.util.spec_from_file_location("test_appimage_check_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
        fake_az = SimpleNamespace(Network=lambda: None)

        def fake_katago(mode):
            if mode == "contribution":
                raise RuntimeError("AppImage 免 FUSE 解包失败：磁盘空间不足")
            raise FileNotFoundError("未安装 KataGo 引擎")

        output = io.StringIO()
        with patch.dict(sys.modules, {"torch": fake_torch, "az": fake_az}), \
             patch.object(worker, "APP", ROOT / "missing-test-app"), \
             patch.object(worker, "katago", side_effect=fake_katago), \
             contextlib.redirect_stdout(output):
            worker.check()
        status = json.loads(output.getvalue())
        self.assertTrue(status["requirements"]["contributionInstalled"])
        self.assertFalse(status["contribution"])
        self.assertIn("AppImage", status["details"]["contribution"])

    def test_newest_installed_katago_backend_is_selected(self):
        spec = importlib.util.spec_from_file_location("test_install_worker_order", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)

        class VirtualPath:
            def __init__(self, name): self.name = name
            def __truediv__(self, name): return VirtualPath(self.name + "/" + name)
            def is_dir(self): return True
            def is_file(self): return True
            def __str__(self): return self.name

        old = VirtualPath("katago-contribution-opencl-0000000000000001-11111111")
        new = VirtualPath("katago-contribution-cuda-0000000000000002-22222222")
        with patch.object(worker.Path, "glob", return_value=[old, new]), patch.object(worker.os, "access", return_value=True):
            result = worker.katago("contribution")
        self.assertIn("contribution-cuda", result)

    def test_deploy_supports_a_chrooted_home_at_filesystem_root(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        source = ROOT / "app" / "rules.py"
        signature = "a" * 64
        canonicalize = lambda sftp, path: "/" if path == "." else sftp.fs.norm(path)
        with patch.object(ssh, "_manifest", return_value=(signature, [("app/rules.py", source)])), \
             patch.object(MemorySFTP, "canonicalize", canonicalize):
            root = ssh._deploy(client)
        self.assertEqual(root, "/.qixi/workers/" + "a" * 20)
        self.assertTrue(ssh._remote_command(root, "check").endswith("/tools/remote_worker.py check"))

    def test_only_complete_managed_environment_is_selected(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        root = "/home/test/.qixi/workers/" + "a" * 20
        managed = "/home/test/.qixi/managed"
        ready = managed + "/python-0000000000000001-12345678"
        partial = managed + "/env-0000000000000002-12345678"
        for directory in ("/home/test/.qixi", managed, ready, ready + "/python", ready + "/python/bin",
                          partial, partial + "/bin"):
            server.fs.dirs.add(directory)
        server.fs.files[ready + "/.qixi-ready"] = bytearray(b"qixi-managed-v1\n")
        server.fs.files[ready + "/python/bin/python3.12"] = bytearray(b"python")
        server.fs.files[partial + "/bin/python"] = bytearray(b"partial")
        self.assertEqual(ssh._managed_python(client, root), ready + "/python/bin/python3.12")

    def test_invalid_install_choices_never_open_a_connection(self):
        class Target:
            pass
        for component, variant in (("python", "-c evil"), ("gomoku", "other"), ("../../x", "")):
            with self.subTest(component=component), patch.object(setup, "_connect") as connect:
                with self.assertRaises(ValueError):
                    setup.install(Target(), component, variant, lambda _: None, threading.Event())
                connect.assert_not_called()

    def test_missing_go_model_uses_verified_local_copy_and_new_remote_directory(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        root = "/home/test/.qixi/workers/" + "c" * 20
        server.fs.dirs.update(("/home/test/.qixi", "/home/test/.qixi/workers", root))
        content = b"known local model"

        class LocalModel:
            name = "test.bin.gz"
            def __truediv__(self, other): return self
            def is_file(self): return True
            def is_symlink(self): return False
            def stat(self): return SimpleNamespace(st_size=len(content))
            def open(self, mode): return io.BytesIO(content)

        asset = ("unused", hashlib.sha256(content).hexdigest(), len(content), ())
        target = SimpleNamespace(root="/home/test/.qixi/workers/" + "a" * 20)
        with patch.object(setup, "PROJECT", LocalModel()), patch.dict(setup.ASSETS, {"model": asset}), \
             patch.object(setup, "_deploy", return_value=root) as deploy, patch.object(setup, "_download") as download:
            result = setup._install_model(client, target, lambda _: None, threading.Event())
        self.assertEqual(result, root)
        self.assertEqual(bytes(server.fs.files[root + "/app/models/katago/test.bin.gz"]), content)
        self.assertEqual(bytes(server.fs.files[root + "/.qixi-model-ready"]).strip(), asset[1].encode())
        deploy.assert_called_once_with(client, force_new=True, include_model=False)
        download.assert_not_called()

    def test_reconnection_prefers_completed_remote_model(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        signature = "a" * 64
        workers = "/home/test/.qixi/workers"
        old, restored = workers + "/" + "a" * 20, workers + "/" + "a" * 20 + "-12345678"
        for folder in ("/home/test/.qixi", workers, old, restored, old + "/app", restored + "/app"):
            server.fs.dirs.add(folder)
        source = ROOT / "app" / "rules.py"
        for folder in (old, restored):
            server.fs.files[folder + "/.qixi-ready"] = bytearray((signature + "\n").encode())
            server.fs.files[folder + "/app/rules.py"] = bytearray(source.read_bytes())
        server.fs.files[restored + "/.qixi-model-ready"] = bytearray((ssh.DEFAULT_GO_SHA + "\n").encode())
        with patch.object(ssh, "_manifest", return_value=(signature, [("app/rules.py", source)])):
            self.assertEqual(ssh._deploy(client), restored)

    def test_gomoku_install_uses_selected_gpu_wheel_and_isolated_environment(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        root = "/home/test/.qixi/workers/" + "a" * 20
        server.fs.dirs.update(("/home/test/.qixi", "/home/test/.qixi/managed"))
        target = SimpleNamespace(root=root)
        python = "/home/test/.qixi/managed/python-0000000000000001-12345678/python/bin/python3.12"
        with patch.object(setup, "_detect_python", return_value=python), \
             patch.object(setup, "_run", return_value=(1, "offline")), \
             patch.object(setup, "_run_required", return_value="") as command:
            env_python = setup._install_gomoku(client, target, "cuda", lambda _: None, threading.Event())
        calls = [args.args[1] for args in command.call_args_list]
        self.assertTrue(any("pypi.tuna.tsinghua.edu.cn/simple" in item for item in calls))
        self.assertTrue(any("download.pytorch.org/whl/cu124" in item and "torch==2.5.0" in item for item in calls))
        folder = env_python.removesuffix("/bin/python")
        self.assertEqual(bytes(server.fs.files[folder + "/.qixi-ready"]), b"qixi-managed-v1\n")

    def test_recheck_uses_existing_conda_python_without_installing(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/miniconda3", "/home/test/miniconda3/bin"})
        server.fs.files["/home/test/miniconda3/bin/python3"] = bytearray(b"python")
        target = ssh.PasswordRemoteCompute(address, "test-only-password", ssh._fingerprint(server.key),
                                           "/home/test/.qixi/workers/" + "a" * 20)
        updated, status = setup.recheck(target)
        self.assertEqual(updated.python, "/home/test/miniconda3/bin/python3")
        self.assertTrue(status["training"])
        self.assertTrue(any(command.startswith(
            "QIXI_REMOTE_PYTHON_LOCKED=1 /home/test/miniconda3/bin/python3") for command in server.commands))

    def test_recheck_replaces_a_stale_worker_directory_before_checking(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        workers = "/home/test/.qixi/workers"
        signature = "b" * 64
        stale = workers + "/" + signature[:20]
        for folder in ("/home/test/.qixi", workers, stale, stale + "/tools"):
            server.fs.dirs.add(folder)
        worker = ROOT / "tools" / "remote_worker.py"
        server.fs.files[stale + "/.qixi-ready"] = bytearray((signature + "\n").encode())
        server.fs.files[stale + "/tools/remote_worker.py"] = bytearray(b"# stale worker\n")
        target = ssh.PasswordRemoteCompute(address, "test-only-password", ssh._fingerprint(server.key), stale)
        with patch.object(ssh, "_manifest", return_value=(signature, [("tools/remote_worker.py", worker)])):
            updated, status = setup.recheck(target)
        self.assertTrue(status["training"])
        self.assertNotEqual(updated.root, stale)
        self.assertTrue(updated.root.startswith(stale + "-"))
        self.assertEqual(bytes(server.fs.files[updated.root + "/tools/remote_worker.py"]), worker.read_bytes())
        self.assertTrue(any(updated.root + "/tools/remote_worker.py check" in command
                            for command in server.commands))

    def test_background_job_publishes_progress_and_session_without_password(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key),
                                           "/home/test/.qixi/workers/" + "a" * 20)
        sessions = ssh.PreparedSessions()
        jobs = setup.InstallJobs(sessions)
        self.addCleanup(jobs.close)
        release = threading.Event()
        started = threading.Event()

        def fake_install(value, component, variant, report, cancel):
            report("正在下载：50%")
            started.set()
            self.assertTrue(release.wait(5))
            return value, {"protocol": 1, "contribution": True}

        with patch.object(setup, "install", side_effect=fake_install):
            token = jobs.start(target, "contribution", "opencl")
            self.assertTrue(started.wait(5))
            self.assertEqual(jobs.status(token)["message"], "正在下载：50%")
            with self.assertRaisesRegex(RuntimeError, "已有安装"):
                jobs.start(target, "python", "")
            release.set()
            deadline = time.monotonic() + 5
            while jobs.status(token)["state"] == "running" and time.monotonic() < deadline:
                time.sleep(0.01)
        result = jobs.status(token)
        self.assertEqual(result["state"], "finished")
        self.assertNotIn("test-only-password", json.dumps(result))
        self.assertEqual(sessions.get(result["result"]["sessionId"]), target)

    def test_loopback_install_routes_require_session_and_recheck_after_install(self):
        import web_host

        class Root:
            def __init__(self): self.callbacks = {}
            def after(self, *_): pass
            def protocol(self, name, callback=None):
                if callback is None: return None
                self.callbacks[name] = callback
            def deiconify(self): pass

        class FakeProcess(web_host.subprocess.Popen):
            args_seen = None
            def __init__(self, args, **_):
                FakeProcess.args_seen = args
                self.running = True
            def poll(self): return None if self.running else 0
            def terminate(self): self.running = False
            def __del__(self): pass

        class FakeDesk:
            instance = None
            def __init__(self, root, publish, *, training, remote_sessions):
                self.sessions = remote_sessions
                FakeDesk.instance = self
            def snapshot(self): return {}
            def close(self): pass

        class FakeTraining:
            def close(self): pass

        class TrackingServer(web_host._Server):
            closed = threading.Event()
            def server_close(self):
                super().server_close()
                self.closed.set()

        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("example.com", 22, "tester"), "secret-for-test",
                                           "SHA256:" + "A" * 43, "/home/test/.qixi/workers/" + "a" * 20)
        capabilities = {"protocol": 1, "contribution": True}
        root = Root()
        with patch.object(web_host, "_find_edge", return_value="edge"), \
             patch.object(web_host.subprocess, "Popen", FakeProcess), \
             patch.object(web_host, "WebDesk", FakeDesk), patch.object(web_host, "Training", FakeTraining), \
             patch.object(web_host, "_Server", TrackingServer), \
             patch.object(web_host.tempfile, "mkdtemp", return_value=str(ROOT / "not-created-profile")), \
             patch.object(web_host.shutil, "rmtree") as cleanup, \
             patch.object(setup, "install", return_value=(target, capabilities)), \
             patch.object(setup, "recheck", return_value=(target, capabilities)):
            self.assertTrue(web_host.launch(root))
            try:
                url = next(arg[6:] for arg in FakeProcess.args_seen if arg.startswith("--app="))
                authority = url.removeprefix("http://").rstrip("/")
                port = int(authority.rsplit(":", 1)[1])
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request("GET", "/", headers={"Host": authority})
                page = connection.getresponse().read().decode("utf-8")
                token = re.search(r'<meta name="qixi-session" content="([^"]+)">', page).group(1)

                def post(path, body, authorized=True):
                    headers = {"Host": authority, "Origin": "http://" + authority, "Content-Type": "application/json"}
                    if authorized: headers["X-Qixi-Session"] = token
                    connection.request("POST", path, body=json.dumps(body), headers=headers)
                    response = connection.getresponse()
                    return response.status, json.loads(response.read())

                session = FakeDesk.instance.sessions.add(target)
                progress_id = "b" * 32
                self.assertEqual(post("/api/compute-connect-progress", {"progressId": progress_id}, authorized=False)[0], 403)
                status, progress = post("/api/compute-connect-progress", {"progressId": progress_id})
                self.assertEqual(status, 200)
                self.assertIn("连接", progress["message"])
                self.assertEqual(post("/api/compute-connect-cancel", {"progressId": progress_id})[0], 200)
                status, canceled = post("/api/compute-connect", {"command": "ssh tester@example.com", "password": "test-only",
                    "fingerprint": "", "progressId": progress_id})
                self.assertEqual(status, 400)
                self.assertIn("取消", canceled["error"])

                started = threading.Event()
                result_from_thread = []
                live_progress_id = "c" * 32

                def fake_connect(command, password, fingerprint, *, progress, cancelled, attach):
                    progress("正在发送远程组件：50%")
                    started.set()
                    cancelled.wait(5)
                    raise RuntimeError("连接已取消。")

                def start_connect():
                    other = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
                    headers = {"Host": authority, "Origin": "http://" + authority,
                               "Content-Type": "application/json", "X-Qixi-Session": token}
                    other.request("POST", "/api/compute-connect", body=json.dumps({
                        "command": "ssh tester@example.com", "password": "test-only", "fingerprint": "",
                        "progressId": live_progress_id}), headers=headers)
                    response = other.getresponse()
                    result_from_thread.append((response.status, json.loads(response.read())))
                    other.close()

                with patch.object(ssh, "connect_and_prepare", side_effect=fake_connect):
                    thread = threading.Thread(target=start_connect, daemon=True)
                    thread.start()
                    self.assertTrue(started.wait(5))
                    status, progress = post("/api/compute-connect-progress", {"progressId": live_progress_id})
                    self.assertEqual(progress["message"], "正在发送远程组件：50%")
                    self.assertEqual(post("/api/compute-connect-cancel", {"progressId": live_progress_id})[0], 200)
                    thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
                self.assertEqual(result_from_thread[0][0], 400)

                request = {"sessionId": session, "component": "contribution", "variant": "opencl"}
                self.assertEqual(post("/api/compute-install", request, authorized=False)[0], 403)
                self.assertEqual(post("/api/compute-install", {**request, "variant": "evil"})[0], 400)
                status, result = post("/api/compute-install", request)
                self.assertEqual(status, 200)
                job = result["jobId"]
                deadline = time.monotonic() + 5
                while True:
                    status, result = post("/api/compute-install-status", {"jobId": job})
                    if result["state"] != "running" or time.monotonic() >= deadline: break
                    time.sleep(0.01)
                self.assertEqual(result["state"], "finished")
                self.assertNotIn("secret-for-test", json.dumps(result))
                fresh = result["result"]["sessionId"]
                status, refreshed = post("/api/compute-refresh", {"sessionId": fresh})
                self.assertEqual(status, 200)
                self.assertTrue(refreshed["capabilities"]["contribution"])
                connection.close()
            finally:
                root.callbacks["WM_DELETE_WINDOW"]()
                self.assertTrue(TrackingServer.closed.wait(3))
                deadline = time.monotonic() + 2
                while not cleanup.called and time.monotonic() < deadline: time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
