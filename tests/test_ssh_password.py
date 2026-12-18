"""Direct password SSH: parsing, host key pinning, deployment and real channel I/O."""
import io
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import posixpath
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import paramiko

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import ssh_password as ssh


class MemoryFS:
    def __init__(self):
        self.lock = threading.RLock()
        self.dirs = {"/", "/home", "/home/test"}
        self.files = {}
        self.writes = 0
        self.delay = 0
        self.write_started = threading.Event()

    @staticmethod
    def norm(path):
        return posixpath.normpath(path if path.startswith("/") else "/home/test/" + path)

    def attrs(self, path):
        value = paramiko.SFTPAttributes()
        value.st_mode = (stat.S_IFDIR | 0o700) if path in self.dirs else (stat.S_IFREG | 0o600)
        value.st_size = 0 if path in self.dirs else len(self.files[path])
        value.filename = posixpath.basename(path)
        return value


class MemoryHandle(paramiko.SFTPHandle):
    def __init__(self, fs, path, flags):
        super().__init__(flags)
        self.fs, self.path = fs, path

    def read(self, offset, length):
        with self.fs.lock:
            return bytes(self.fs.files[self.path][offset:offset + length])

    def write(self, offset, data):
        self.fs.write_started.set()
        if self.fs.delay:
            time.sleep(self.fs.delay)
        with self.fs.lock:
            content = self.fs.files[self.path]
            if len(content) < offset:
                content.extend(b"\0" * (offset - len(content)))
            content[offset:offset + len(data)] = data
            self.fs.writes += 1
        return paramiko.SFTP_OK

    def stat(self):
        with self.fs.lock:
            return self.fs.attrs(self.path)


class MemorySFTP(paramiko.SFTPServerInterface):
    def __init__(self, server, *args, fs=None, **kwargs):
        super().__init__(server, *args, **kwargs)
        self.fs = fs

    def canonicalize(self, path):
        return self.fs.norm(path)

    def stat(self, path):
        path = self.fs.norm(path)
        with self.fs.lock:
            if path not in self.fs.dirs and path not in self.fs.files:
                return paramiko.SFTP_NO_SUCH_FILE
            return self.fs.attrs(path)

    lstat = stat

    def list_folder(self, path):
        path = self.fs.norm(path)
        with self.fs.lock:
            if path not in self.fs.dirs:
                return paramiko.SFTP_NO_SUCH_FILE
            return [self.fs.attrs(entry) for entry in self.fs.dirs | set(self.fs.files)
                    if posixpath.dirname(entry) == path and entry != path]

    def mkdir(self, path, attr):
        path = self.fs.norm(path)
        with self.fs.lock:
            if path in self.fs.dirs or path in self.fs.files or posixpath.dirname(path) not in self.fs.dirs:
                return paramiko.SFTP_FAILURE
            self.fs.dirs.add(path)
            return paramiko.SFTP_OK

    def open(self, path, flags, attr):
        path = self.fs.norm(path)
        with self.fs.lock:
            exists = path in self.fs.files
            if exists and flags & os.O_EXCL:
                return paramiko.SFTP_FAILURE
            if not exists:
                if not flags & os.O_CREAT or posixpath.dirname(path) not in self.fs.dirs:
                    return paramiko.SFTP_NO_SUCH_FILE
                self.fs.files[path] = bytearray()
            elif flags & os.O_TRUNC:
                self.fs.files[path] = bytearray()
            return MemoryHandle(self.fs, path, flags)

    def rename(self, oldpath, newpath):
        oldpath, newpath = self.fs.norm(oldpath), self.fs.norm(newpath)
        with self.fs.lock:
            if oldpath not in self.fs.files or newpath in self.fs.files:
                return paramiko.SFTP_FAILURE
            self.fs.files[newpath] = self.fs.files.pop(oldpath)
            return paramiko.SFTP_OK


class TestSSHServer(paramiko.ServerInterface):
    def __init__(self, state):
        self.state = state

    def check_auth_password(self, username, password):
        self.state.auth_attempts += 1
        return (paramiko.AUTH_SUCCESSFUL if username == "tester" and password == "test-only-password"
                else paramiko.AUTH_FAILED)

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, channel_id):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        text = command.decode("utf-8")
        self.state.commands.append(text)

        def respond():
            time.sleep(0.05)
            if "sys.version_info" in text:
                channel.sendall(self.state.python_version.encode("ascii") + b"\n")
            elif text.endswith(" check"):
                value = {"protocol": 1, "analysis": False, "gomoku": True, "training": True,
                         "contribution": False, "cuda": False, "python": "3.12.0", "details": {}}
                channel.sendall((json.dumps(value) + "\n").encode())
            elif text.endswith((" training", " gomoku", " contribution")):
                line = bytearray()
                while not line.endswith(b"\n"):
                    data = channel.recv(1)
                    if not data:
                        break
                    line += data
                channel.sendall(b"received:" + line)
            channel.send_exit_status(0)
            channel.close()

        threading.Thread(target=respond, daemon=True).start()
        return True


class LiveSSHFixture:
    def __init__(self):
        self.key = paramiko.RSAKey.generate(2048)
        self.fs = MemoryFS()
        self.auth_attempts = 0
        self.commands = []
        self.transports = []
        self.python_version = "3.12"
        self.closed = threading.Event()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.closed.is_set():
            try:
                conn, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            transport = paramiko.Transport(conn)
            self.transports.append(transport)
            transport.add_server_key(self.key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, MemorySFTP, fs=self.fs)
            try:
                transport.start_server(server=TestSSHServer(self))
            except (OSError, paramiko.SSHException, EOFError):
                transport.close()

    def close(self):
        self.closed.set()
        self.listener.close()
        for transport in self.transports:
            transport.close()
        self.thread.join(timeout=3)


class PasswordSSHTests(unittest.TestCase):
    def test_image_reuses_verified_environment_if_miniconda_lacks_cuda(self):
        checks = dict.fromkeys(ssh.CHECK_KEYS, True)
        ready = {"autoDL": True, "cuda": True, "requirements": {"torchRun": True}}
        managed = "/root/.qixi/managed/env-1234567890abcdef-12345678/bin/python"
        with (patch.object(ssh, "_probe_python", return_value="3.12"),
              patch.object(ssh, "_managed_pythons", return_value=[managed]),
              patch.object(ssh, "_check_worker", side_effect=[dict(ready, cuda=False), ready]) as check):
            self.assertEqual(ssh._image_python(Mock(), "root", checks), (managed, ready))
            self.assertEqual(check.call_args_list[0].args[2], "/root/miniconda3/bin/python")
            self.assertEqual(check.call_args_list[1].args[3], checks)

    def test_image_missing_python_keeps_selected_checks_for_install(self):
        with (patch.object(ssh, "_probe_python", return_value=None),
              patch.object(ssh, "_managed_pythons", return_value=[])):
            _, status = ssh._image_python(Mock(), "root", None)
        self.assertTrue(status["autoDL"])
        self.assertEqual(status["checked"], dict.fromkeys(ssh.CHECK_KEYS, True))
        self.assertFalse(status["requirements"]["python"])

    def test_image_rejects_unrelated_worker(self):
        with (patch.object(ssh, "_probe_python", return_value="3.12"),
              patch.object(ssh, "_check_worker", return_value={"autoDL": False}),
              self.assertRaisesRegex(RuntimeError, "KataGo 1.18.2")):
            ssh._image_python(Mock(), "root", None)

    def test_initial_deployment_excludes_large_models(self):
        _, files = ssh._manifest()
        names = [name for name, _ in files]
        self.assertIn("app/models/gomoku-checkpoints/manifest.json", names)
        self.assertIn("app/parallel_search.py", names)
        self.assertIn("app/training_continuous.py", names)
        self.assertIn("app/training_resume.py", names)
        self.assertIn("app/triton_fcn.py", names)
        self.assertNotIn(ssh.DEFAULT_GO_MODEL, names)
        self.assertFalse(any(name.endswith(".pt") for name in names))
        self.assertLess(sum(path.stat().st_size for _, path in files), 1024 * 1024)

    def test_real_sftp_deployment_sends_only_lightweight_components(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        self.addCleanup(client.close)
        progress = []
        root = ssh._deploy(client, progress=progress.append)
        for name in ssh.BUNDLE_FILES:
            self.assertEqual(bytes(server.fs.files[root + "/" + name]), (ROOT / name).read_bytes())
        self.assertNotIn(root + "/" + ssh.DEFAULT_GO_MODEL, server.fs.files)
        self.assertFalse(any(name.endswith(".pt") for name in server.fs.files))
        self.assertLess(sum(len(data) for data in server.fs.files.values()), 1024 * 1024)
        self.assertTrue(any("发送远程组件" in item for item in progress))

    def test_default_go_model_is_synced_lazily_and_reused(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        root = "/home/test/.qixi/workers/" + "a" * 20
        server.fs.dirs.update(("/home/test/.qixi", "/home/test/.qixi/workers", root))
        content = b"small fake default model"
        digest = hashlib.sha256(content).hexdigest()

        class FakeFile:
            def is_file(self): return True
            def is_symlink(self): return False
            def open(self, mode): return io.BytesIO(content)

        class FakeProject:
            def __truediv__(self, path): return FakeFile()

        target = ssh.PasswordRemoteCompute(address, "test-only-password", ssh._fingerprint(server.key), root)
        with patch.object(ssh, "PROJECT", FakeProject()), \
             patch.object(ssh, "DEFAULT_GO_MODEL", "app/models/katago/default.bin.gz"), \
             patch.object(ssh, "DEFAULT_GO_SHA", digest):
            self.assertEqual(target._sync_model("default.bin.gz", digest, "go-default"), "default.bin.gz")
            self.assertEqual(bytes(server.fs.files[root + "/app/models/katago/default.bin.gz"]), content)
            self.assertEqual(bytes(server.fs.files[root + "/.qixi-model-ready"]).strip(), digest.encode())
            writes = server.fs.writes
            with patch.object(ssh, "PROJECT", None):
                target._sync_model("default.bin.gz", digest, "go-default")
            self.assertEqual(server.fs.writes, writes)

    def test_default_go_analysis_requests_model_sync_in_background_bridge(self):
        address = ssh.SSHAddress("example.com", 22, "tester")
        root = "/home/test/.qixi/workers/" + "a" * 20
        target = ssh.PasswordRemoteCompute(address, "test-only-password", "SHA256:" + "A" * 43, root)
        process = Mock()
        process.stdin = io.StringIO()
        with patch.object(ssh.subprocess, "Popen", return_value=process):
            target.popen("analysis", text=True)
        bootstrap = json.loads(process.stdin.getvalue())
        self.assertEqual(bootstrap["syncModel"], {"file": Path(ssh.DEFAULT_GO_MODEL).name,
                         "sha256": ssh.DEFAULT_GO_SHA, "kind": "go-default"})

    def test_preinstalled_go_analysis_skips_model_sync_and_sends_profile(self):
        address = ssh.SSHAddress("example.com", 22, "tester")
        root = "/home/test/.qixi/workers/" + "a" * 20
        profile_id, model_sha = "b" * 24, "c" * 64
        capabilities = {
            "analysis": True,
            "requirements": {
                "analysisProvider": "preinstalled", "analysisProfileId": profile_id,
                "analysisModelSha256": model_sha, "analysisVersion": "v1.18.2",
                "analysisSuggestedThreads": 24, "analysisActiveBackend": "cuda",
            },
        }
        target = ssh.PasswordRemoteCompute(
            address, "test-only-password", "SHA256:" + "A" * 43, root,
            capabilities=capabilities)
        process = Mock()
        process.stdin = io.StringIO()
        with patch.object(ssh.subprocess, "Popen", return_value=process):
            target.popen("analysis", text=True)
        bootstrap, profile = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
        self.assertEqual(bootstrap["mode"], "analysis-preinstalled")
        self.assertIsNone(bootstrap["syncModel"])
        self.assertEqual(profile, {"profileId": profile_id})

    def test_preinstalled_go_custom_only_syncs_the_weight(self):
        address = ssh.SSHAddress("example.com", 22, "tester")
        root = "/home/test/.qixi/workers/" + "a" * 20
        profile_id, model_sha = "b" * 24, "c" * 64
        capabilities = {
            "analysis": True,
            "requirements": {
                "analysisProvider": "preinstalled", "analysisProfileId": profile_id,
                "analysisModelSha256": model_sha, "analysisVersion": "v1.18.2",
                "analysisSuggestedThreads": 16, "analysisActiveBackend": "cuda",
            },
        }
        target = ssh.PasswordRemoteCompute(
            address, "test-only-password", "SHA256:" + "A" * 43, root,
            capabilities=capabilities)
        process = Mock()
        process.stdin = io.StringIO()
        digest = "d" * 64
        with patch.object(ssh.subprocess, "Popen", return_value=process):
            target.custom_analysis("custom.bin.gz", digest)
        bootstrap, payload = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
        self.assertEqual(bootstrap["mode"], "analysis-preinstalled-custom")
        self.assertEqual(bootstrap["syncModel"],
                         {"file": "custom.bin.gz", "sha256": digest, "kind": "go"})
        self.assertEqual(payload, {"file": digest + ".bin.gz", "sha256": digest,
                                   "profileId": profile_id})

    def test_default_go_bridge_uploads_model_before_starting_analysis(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        root = "/home/test/.qixi/workers/" + "a" * 20
        server.fs.dirs.update(("/home/test/.qixi", "/home/test/.qixi/workers", root))
        content = b"small fake default model"
        digest = hashlib.sha256(content).hexdigest()
        model = "app/models/katago/default.bin.gz"
        script = f'''
import io, sys
sys.path.insert(0, {str(ROOT / "app")!r})
import ssh_password as ssh
class FakeFile:
    def is_file(self): return True
    def is_symlink(self): return False
    def open(self, mode): return io.BytesIO({content!r})
class FakeProject:
    def __truediv__(self, path): return FakeFile()
ssh.PROJECT = FakeProject()
ssh.DEFAULT_GO_MODEL = {model!r}
ssh.DEFAULT_GO_SHA = {digest!r}
raise SystemExit(ssh._bridge())
'''

        class BridgeProcess(subprocess.Popen):
            def __init__(self, args, **kwargs):
                super().__init__([sys.executable, "-B", "-u", "-c", script], **kwargs)

        target = ssh.PasswordRemoteCompute(address, "test-only-password", ssh._fingerprint(server.key), root)
        with patch.object(ssh, "DEFAULT_GO_MODEL", model), patch.object(ssh, "DEFAULT_GO_SHA", digest), \
             patch.object(ssh.subprocess, "Popen", BridgeProcess):
            process = target.popen("analysis", text=True)
        try:
            self.assertEqual(process.wait(timeout=15), 0)
            self.assertEqual(bytes(server.fs.files[root + "/app/models/katago/default.bin.gz"]), content)
            self.assertTrue(any(command.endswith(" analysis") for command in server.commands))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()

    def test_connection_tracker_cancels_active_and_early_requests(self):
        tracker = ssh.ConnectionTracker()
        token = "a" * 32
        event = tracker.begin(token)
        tracker.update(token, "正在发送远程组件：50%")
        self.assertEqual(tracker.status(token), {"message": "正在发送远程组件：50%"})
        client = Mock()
        self.assertTrue(tracker.attach(token, client))
        tracker.cancel(token)
        self.assertTrue(event.is_set())
        client.close.assert_called_once()
        tracker.finish(token)
        early = "b" * 32
        tracker.cancel(early)
        with self.assertRaisesRegex(RuntimeError, "取消"):
            tracker.begin(early)

    def test_cancel_before_connect_skips_authentication_and_closes_client(self):
        client = Mock()
        address = ssh.SSHAddress("example.com", 22, "tester")
        with patch.object(paramiko, "SSHClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "取消"):
                ssh._connect(address, "test-only-password", None, attach=lambda value: False)
        client.connect.assert_not_called()
        client.close.assert_called_once()

    def test_cancel_while_connecting_closes_client_and_rejects_late_success(self):
        tracker = ssh.ConnectionTracker()
        token = "e" * 32
        cancelled = tracker.begin(token)
        client = Mock()
        started, release = threading.Event(), threading.Event()
        outcome = []
        address = ssh.SSHAddress("example.com", 22, "tester")

        def connect(*args, **kwargs):
            started.set()
            self.assertTrue(release.wait(5))

        def attempt():
            try:
                ssh._connect(address, "test-only-password", None,
                             attach=lambda value: tracker.attach(token, value), cancelled=cancelled)
                outcome.append("connected")
            except RuntimeError as error:
                outcome.append(str(error))

        client.connect.side_effect = connect
        with patch.object(paramiko, "SSHClient", return_value=client):
            thread = threading.Thread(target=attempt, daemon=True)
            thread.start()
            self.assertTrue(started.wait(5))
            tracker.cancel(token)
            self.assertTrue(cancelled.is_set())
            client.close.assert_called_once()
            release.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome, ["连接已取消。"])
        self.assertEqual(client.close.call_count, 2)

    def test_cancel_during_deployment_closes_transport_and_leaves_no_ready_marker(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        server.fs.delay = 1
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        client = ssh._connect(address, "test-only-password", ssh._fingerprint(server.key))
        tracker = ssh.ConnectionTracker()
        token = "a" * 32
        event = tracker.begin(token)
        self.assertTrue(tracker.attach(token, client))
        outcome = []
        source = ROOT / "app" / "rules.py"

        def deploy():
            try:
                ssh._deploy(client, cancelled=event)
                outcome.append("completed")
            except (OSError, EOFError, RuntimeError):
                outcome.append("canceled")

        with patch.object(ssh, "_manifest", return_value=("a" * 64, [("app/rules.py", source)])):
            thread = threading.Thread(target=deploy, daemon=True)
            thread.start()
            self.assertTrue(server.fs.write_started.wait(5))
            tracker.cancel(token)
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome, ["canceled"])
        self.assertFalse(any(name.endswith("/.qixi-ready") for name in server.fs.files))

    def test_worker_model_hash_supports_python_without_file_digest(self):
        spec = importlib.util.spec_from_file_location("test_remote_worker", ROOT / "tools" / "remote_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        content = b"model" * 300000
        with patch.object(worker.hashlib, "file_digest", side_effect=AttributeError("Python 3.10")):
            self.assertEqual(worker.model_sha256(io.BytesIO(content)), hashlib.sha256(content).hexdigest())

    def test_parse_standard_commands_and_reject_injection(self):
        for value in ("ssh -p 2222 tester@example.com", "ssh tester@example.com -p 2222", "ssh -p2222 -l tester example.com"):
            self.assertEqual(ssh.parse_ssh_command(value), ssh.SSHAddress("example.com", 2222, "tester"))
        self.assertEqual(ssh.parse_ssh_command("ssh -p 22 tester@[::1]"), ssh.SSHAddress("::1", 22, "tester"))
        for value in ("ssh -o ProxyCommand=bad tester@example.com", "ssh tester@example.com;whoami",
                      "ssh -p 22 -p 23 tester@example.com", "ssh tester@example.com echo hello", "ssh -p 70000 tester@example.com"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ssh.parse_ssh_command(value)

    def test_first_connection_pins_key_before_password_and_reuses_deployment(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        pins = {}
        remember = lambda address, key: pins.setdefault((address.host, address.port), key)
        files = [("app/rules.py", ROOT / "app" / "rules.py"), ("tools/remote_worker.py", ROOT / "tools" / "remote_worker.py")]
        signature = "a" * 64
        cmd = f"ssh -p {server.port} tester@127.0.0.1"
        with patch.object(ssh, "_pins", side_effect=lambda: dict(pins)), \
             patch.object(ssh, "_remember", side_effect=remember), \
             patch.object(ssh, "_manifest", return_value=(signature, files)):
            with self.assertRaises(ssh.HostKeyRequired) as caught:
                ssh.connect_and_prepare(cmd, "test-only-password")
            self.assertEqual(caught.exception.fingerprint, ssh._fingerprint(server.key))
            self.assertEqual(server.auth_attempts, 0)
            progress = []
            target, status = ssh.connect_and_prepare(cmd, "test-only-password", caught.exception.fingerprint,
                                                      progress=progress.append)
            self.assertTrue(status["training"])
            self.assertFalse(status["mixedTraining"])
            self.assertTrue(any("发送远程组件" in message for message in progress))
            self.assertTrue(target.root.startswith("/home/test/.qixi/workers/"))
            self.assertNotIn("test-only-password", repr(target))
            self.assertEqual(bytes(server.fs.files[target.root + "/app/rules.py"]), (ROOT / "app" / "rules.py").read_bytes())
            writes = server.fs.writes
            again, _ = ssh.connect_and_prepare(cmd, "test-only-password")
            self.assertEqual(again.root, target.root)
            self.assertEqual(server.fs.writes, writes)
            changed = target.root + "/app/rules.py"
            server.fs.files[changed] = bytearray(b"remote user's changed file")
            refreshed, _ = ssh.connect_and_prepare(cmd, "test-only-password")
            self.assertNotEqual(refreshed.root, target.root)
            self.assertEqual(bytes(server.fs.files[changed]), b"remote user's changed file")
            process = refreshed.training(2)
            self.assertNotIn("test-only-password", str(process.args))
            try:
                self.assertEqual(process.stdout.readline(), b'received:{"rounds": 2, "boardSize": 9}\n')
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                process.stdin.close()
                process.stdout.close()
            self.assertTrue(any(command.endswith(" training") for command in server.commands))

    def test_changed_key_requires_confirmation_and_successful_login(self):
        import tempfile
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        cmd = f"ssh -p {server.port} tester@127.0.0.1"
        old, new = "SHA256:" + "A" * 43, ssh._fingerprint(server.key)
        read, remember = ssh._pins, ssh._remember
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.jsonl"
            remember(address, old, path)
            remember(ssh.SSHAddress("other.example", 22, "tester"), old, path)
            with (
                patch.object(ssh, "_pins", side_effect=lambda file=path: read(file)),
                patch.object(ssh, "_remember", side_effect=lambda addr, key, **kw: remember(addr, key, path, **kw)),
                patch.object(ssh, "_deploy", return_value="/test"),
                patch.object(ssh, "_checked_python", return_value=("python3", {})),
            ):
                with self.assertRaises(ssh.HostKeyChanged) as caught:
                    ssh.connect_and_prepare(cmd, "test-only-password")
                self.assertEqual((caught.exception.previous, caught.exception.fingerprint), (old, new))
                with self.assertRaises(ssh.HostKeyChanged):
                    ssh.connect_and_prepare(cmd, "test-only-password", "SHA256:" + "B" * 43, replacing=old)
                self.assertEqual(server.auth_attempts, 0)
                with self.assertRaisesRegex(RuntimeError, "用户名、密码"):
                    ssh.connect_and_prepare(cmd, "wrong", new, replacing=old)
                self.assertEqual(read(path)[(address.host, address.port)], old)
                ssh.connect_and_prepare(cmd, "test-only-password", new, replacing=old)
                self.assertEqual(read(path), {(address.host, address.port): new, ("other.example", 22): old})

    def test_wrong_key_is_rejected_before_authentication(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        with self.assertRaisesRegex(RuntimeError, "指纹"):
            ssh._connect(address, "test-only-password", "SHA256:" + "A" * 43)
        self.assertEqual(server.auth_attempts, 0)

    def test_existing_remote_directory_is_not_overwritten(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        prefix = "b" * 20
        base = "/home/test/.qixi/workers"
        server.fs.dirs.update({"/home/test/.qixi", base, base + "/" + prefix})
        protected = base + "/" + prefix + "/existing.txt"
        server.fs.files[protected] = bytearray(b"keep this user file")
        files = [("app/rules.py", ROOT / "app" / "rules.py")]
        command = f"ssh -p {server.port} tester@127.0.0.1"
        with patch.object(ssh, "_pins", return_value={}), patch.object(ssh, "_remember"), \
             patch.object(ssh, "_manifest", return_value=("b" * 64, files)):
            target, _ = ssh.connect_and_prepare(command, "test-only-password", ssh._fingerprint(server.key))
        self.assertRegex(target.root, prefix + r"-[a-f0-9]{8}$")
        self.assertEqual(bytes(server.fs.files[protected]), b"keep this user file")

    def test_wrong_password_reports_clear_error(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        with self.assertRaisesRegex(RuntimeError, "用户名、密码"):
            ssh._connect(address, "wrong", ssh._fingerprint(server.key))

    def test_selected_weight_is_uploaded_once_with_content_addressed_name(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "c" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        local = ROOT / "app" / "models" / "gomoku-checkpoints" / "round-00020.pt"
        import hashlib
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key), root)
        name = target._sync_model(local.name, digest, "gomoku")
        uploaded = root + "/app/models/gomoku-custom/" + name
        self.assertEqual(name, digest + ".pt")
        self.assertEqual(bytes(server.fs.files[uploaded]), local.read_bytes())
        writes = server.fs.writes
        self.assertEqual(target._sync_model(local.name, digest, "gomoku"), name)
        self.assertEqual(server.fs.writes, writes)

    def test_training_seed_is_uploaded_with_name_and_rating(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "1" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        local = ROOT / "app" / "models" / "gomoku-checkpoints" / "round-00020.pt"
        import hashlib
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key), root)
        process = target.training(1, local, "内置第 20 轮", 1500)
        try:
            line = process.stdout.readline()
            payload = json.loads(line[len(b"received:"):])
            self.assertEqual(payload["seed"], "app/models/gomoku-custom/" + digest + ".pt")
            self.assertEqual(payload["seedName"], "内置第 20 轮")
            self.assertEqual(payload["seedRating"], 1500)
            uploaded = root + "/app/models/gomoku-custom/" + digest + ".pt"
            self.assertEqual(bytes(server.fs.files[uploaded]), local.read_bytes())
            self.assertEqual(process.wait(timeout=10), 0)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()
        with self.assertRaisesRegex(ValueError, "起始模型"):
            target.training(1, ROOT / "README.md")

    def test_mixed_training_sends_profile_and_requires_worker_marker(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "2" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        fingerprint = ssh._fingerprint(server.key)
        target = ssh.PasswordRemoteCompute(address, "test-only-password", fingerprint, root,
                                           capabilities={"mixedTraining": True})
        process = target.training(1, profile_id="gomoku-mixed-v1",
                                  training_sizes=[9, 15], random_seed=42)
        try:
            line = process.stdout.readline()
            payload = json.loads(line[len(b"received:"):])
            self.assertEqual(payload["profileId"], "gomoku-mixed-v1")
            self.assertEqual(payload["trainingSizes"], [9, 15])
            self.assertEqual(payload["randomSeed"], 42)
            self.assertNotIn("boardSize", payload)
            self.assertEqual(process.wait(timeout=10), 0)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()
        old = ssh.PasswordRemoteCompute(address, "test-only-password", fingerprint, root)
        with self.assertRaisesRegex(ValueError, "过旧"):
            old.training(1, profile_id="gomoku-mixed-v1", training_sizes=[9])

    def test_continuous_training_uploads_seed_with_simulation_budget(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "3" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        address = ssh.SSHAddress("127.0.0.1", server.port, "tester")
        target = ssh.PasswordRemoteCompute(
            address, "test-only-password", ssh._fingerprint(server.key), root,
            capabilities={"continuousTraining": True})
        with tempfile.TemporaryDirectory() as folder:
            seed = Path(folder) / "seed.pt"
            seed.write_bytes(b"test-only-model")
            process = target.training(
                5, seed, "自训 · 第44轮", 1854, profile_id="gomoku-continuous-v1",
                training_sizes=[9, 15], random_seed=42, simulation_visits=8)
            try:
                line = process.stdout.readline()
                payload = json.loads(line[len(b"received:"):])
                self.assertEqual(payload["profileId"], "gomoku-continuous-v1")
                self.assertEqual(payload["simulationVisits"], 8)
                self.assertTrue(payload["seed"].startswith("app/models/gomoku-custom/"))
                self.assertNotIn("builtinSeed", payload)
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                process.stdin.close()
                process.stdout.close()

    def test_worker_bridge_uploads_weight_and_preserves_next_frame(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "d" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        local = ROOT / "app" / "models" / "gomoku-checkpoints" / "round-00020.pt"
        import hashlib
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key), root)
        process = target._job("gomoku", {"file": local.name, "sha256": digest})
        try:
            output = process.stdout.readline()
            self.assertTrue(output.startswith(b"received:"))
            self.assertEqual(json.loads(output[len(b"received:"):])["file"], digest + ".pt")
            self.assertEqual(process.wait(timeout=10), 0)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()

    def test_bridge_can_be_terminated_during_model_upload(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "e" * 20
        server.fs.dirs.update({"/home/test/.qixi", "/home/test/.qixi/workers", root})
        server.fs.delay = 2
        local = ROOT / "app" / "models" / "gomoku-checkpoints" / "round-00020.pt"
        import hashlib
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key), root)
        process = target._job("gomoku", {"file": local.name, "sha256": digest})
        try:
            self.assertTrue(server.fs.write_started.wait(10))
            process.terminate()
            process.wait(timeout=3)
            self.assertIsNotNone(process.poll())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()

    def test_remote_contribution_config_stays_out_of_command_arguments(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        root = "/home/test/.qixi/workers/" + "f" * 20
        target = ssh.PasswordRemoteCompute(ssh.SSHAddress("127.0.0.1", server.port, "tester"),
                                           "test-only-password", ssh._fingerprint(server.key), root)
        config = b"serverUrl = https://katagotraining.org/\npassword = fake-contribution-secret\n"
        process = target.contribution(config)
        try:
            line = process.stdout.readline()
            payload = json.loads(line[len(b"received:"):])
            import base64
            self.assertEqual(base64.b64decode(payload["config"]), config)
            self.assertNotIn("test-only-password", str(process.args))
            self.assertNotIn("fake-contribution-secret", str(process.args))
            self.assertEqual(process.wait(timeout=10), 0)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()

    def test_conda_python_outside_noninteractive_path_is_detected(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        server.fs.dirs.update({"/home/test/miniconda3", "/home/test/miniconda3/bin"})
        server.fs.files["/home/test/miniconda3/bin/python3"] = bytearray(b"python")
        pins = {}
        files = [("app/rules.py", ROOT / "app" / "rules.py")]
        command = f"ssh -p {server.port} tester@127.0.0.1"
        with patch.object(ssh, "_pins", side_effect=lambda: dict(pins)), \
             patch.object(ssh, "_remember", side_effect=lambda address, key: pins.setdefault(
                 (address.host, address.port), key)), \
             patch.object(ssh, "_manifest", return_value=("a" * 64, files)):
            target, status = ssh.connect_and_prepare(
                command, "test-only-password", ssh._fingerprint(server.key))
        self.assertEqual(target.python, "/home/test/miniconda3/bin/python3")
        self.assertTrue(status["training"])
        self.assertTrue(any(command.startswith(
            "QIXI_REMOTE_PYTHON_LOCKED=1 /home/test/miniconda3/bin/python3 -u ") and command.endswith(" check")
            for command in server.commands))

    def test_old_python_candidate_is_skipped(self):
        server = LiveSSHFixture()
        self.addCleanup(server.close)
        server.python_version = "3.9"
        server.fs.dirs.update({"/home/test/miniconda3", "/home/test/miniconda3/bin"})
        server.fs.files["/home/test/miniconda3/bin/python3"] = bytearray(b"python")
        command = f"ssh -p {server.port} tester@127.0.0.1"
        with patch.object(ssh, "_pins", return_value={}), patch.object(ssh, "_remember"), \
             patch.object(ssh, "_manifest", return_value=("a" * 64, [("app/rules.py", ROOT / "app" / "rules.py")])):
            target, _ = ssh.connect_and_prepare(command, "test-only-password", ssh._fingerprint(server.key))
        self.assertEqual(target.python, "python3")

    def test_broken_detected_python_falls_back_to_path_python(self):
        root = "/home/test/.qixi/workers/" + "a" * 20
        status = {"protocol": 1, "analysis": False, "gomoku": False, "training": True,
                  "contribution": False, "cuda": False, "python": "3.12.0"}
        with patch.object(ssh, "_detect_python", return_value="/home/test/miniconda3/bin/python3"), \
             patch.object(ssh, "_check_worker", side_effect=[RuntimeError("损坏"), status]):
            python, value = ssh._checked_python(Mock(), root)
        self.assertEqual((python, value), ("python3", status))

    def test_remote_command_accepts_detected_python_but_not_shell_syntax(self):
        root = "/home/test/.qixi/workers/" + "a" * 20
        command = ssh._remote_command(root, "check", "/home/test/miniconda3/bin/python3")
        self.assertTrue(command.startswith("QIXI_REMOTE_PYTHON_LOCKED=1 /home/test/miniconda3/bin/python3 -u "))
        for bad in ("python3.12; id", "/home/test/../x/bin/python3", "/home/test/x/bin/python3 -c x",
                    "/home/test/bin", "miniconda3/bin/python3"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ssh._remote_command(root, "check", bad)

    def test_remote_command_is_fixed_and_quoted(self):
        root = "/home/test/.qixi/workers/" + "a" * 20
        self.assertEqual(ssh._remote_command(root, "training"), "QIXI_REMOTE_PYTHON_LOCKED=1 python3 -u " + root + "/tools/remote_worker.py training")
        for bad in (root + "/../../x", "/tmp/evil", root + "\nignored"):
            with self.assertRaises(ValueError):
                ssh._remote_command(bad, "training")


if __name__ == "__main__":
    unittest.main()
