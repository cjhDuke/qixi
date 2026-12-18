"""Password SSH transport for trusted Linux workers; credentials stay in memory and pipes."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid

from remote_compute import (MODES, RemoteCompute, _send, normalize_builtin_round,
                            normalize_simulation_visits, safe_model_filename, stop_process,
                            training_payload, validate_training_request)


APP = Path(__file__).resolve().parent
PROJECT = APP.parent
PIN_FILE = APP / "models" / "remote-ssh" / "known-hosts.jsonl"
PIN_LOCK = threading.Lock()
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,252}\Z", re.ASCII)
USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,63}\Z", re.ASCII)
FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}\Z", re.ASCII)
REMOTE_DIR = re.compile(r"/(?:[^\x00\r\n]*/)?\.qixi/workers/[a-f0-9]{20}(?:-[a-f0-9]{8})?\Z")
BUNDLE_FILES = (
    "app/az.py", "app/rules.py", "app/training.py", "app/setup_katago.py",
    "app/model_labels.py", "app/remote_compute.py", "app/compute_metrics.py",
    "app/go_analysis.cfg", "tools/remote_worker.py",
    "app/models/gomoku-checkpoints/manifest.json",
)
# Mixed training adds modules of its own; older checkouts simply do not ship them yet.
OPTIONAL_BUNDLE_FILES = (
    "app/training_profile.py", "app/training_selfplay.py",
    "app/training_update.py", "app/training_rating.py", "app/parallel_search.py",
    "app/training_continuous.py", "app/training_resume.py", "app/triton_fcn.py",
)
DEFAULT_GO_MODEL = "app/models/katago/g170e-b20c256x2-s5303129600-d1228401921.bin.gz"
DEFAULT_GO_SHA = "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"
# Non-interactive SSH often has a PATH without the shell rc that activates Conda.
# These are only candidate locations; each one is executed and version-checked
# before it is used.
HOME_PYTHON_NAMES = (
    "qixi/.venv/bin/python", ".venv/bin/python",
    "miniconda3/bin/python3", "miniconda/bin/python3",
    "anaconda3/bin/python3", "anaconda/bin/python3",
    "miniforge3/bin/python3", "mambaforge/bin/python3",
    "micromamba/bin/python3", "conda/bin/python3", ".conda/bin/python3",
    "miniconda3/bin/python", "anaconda3/bin/python", "miniforge3/bin/python",
)
SYSTEM_PYTHON_PATHS = (
    "/opt/conda/bin/python3", "/opt/miniconda3/bin/python3", "/opt/anaconda3/bin/python3",
    "/usr/local/bin/python3.13", "/usr/local/bin/python3.12", "/usr/local/bin/python3.11",
)
MAX_PYTHON_CANDIDATES = 12
CHECK_KEYS = ("analysis", "gomoku", "training", "contribution")


def validate_checks(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != set(CHECK_KEYS)
            or any(type(item) is not bool for item in value.values()) or not any(value.values())):
        raise ValueError("请选择需要检查的远程任务。")
    return dict(value)


def _preinstalled_analysis_profile(capabilities):
    """Validate a worker-discovered profile before any of it reaches the UI or argv."""
    if not isinstance(capabilities, dict) or capabilities.get("analysis") is not True:
        return None
    requirements = capabilities.get("requirements")
    if not isinstance(requirements, dict) or requirements.get("analysisProvider") != "preinstalled":
        return None
    profile_id = requirements.get("analysisProfileId")
    model_sha256 = requirements.get("analysisModelSha256")
    version = requirements.get("analysisVersion")
    threads = requirements.get("analysisSuggestedThreads")
    backend = requirements.get("analysisActiveBackend")
    if (not isinstance(profile_id, str) or not re.fullmatch(r"[a-f0-9]{24}", profile_id)
            or not isinstance(model_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", model_sha256)
            or not isinstance(version, str) or not re.fullmatch(r"v\d+\.\d+\.\d+", version)
            or type(threads) is not int or not 1 <= threads <= 64
            or backend not in ("cuda", "rocm", "opencl")):
        return None
    return {"id": profile_id, "modelSha256": model_sha256, "version": version,
            "suggestedThreads": threads, "backend": backend, "provider": "preinstalled"}


@dataclass(frozen=True)
class SSHAddress:
    host: str
    port: int
    username: str

    @property
    def label(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.username}@{host}:{self.port}"


def parse_ssh_command(command):
    """Accept a normal SSH login command, but never execute or pass through shell options."""
    if not isinstance(command, str) or not command.strip() or len(command) > 512:
        raise ValueError("请输入 SSH 命令，例如 ssh -p 22 user@example.com。")
    try:
        parts = shlex.split(command.strip(), posix=True)
    except ValueError:
        raise ValueError("SSH 命令的引号不匹配。") from None
    if parts and parts[0].lower() in ("ssh", "ssh.exe"):
        parts = parts[1:]
    port, username, target, port_set = 22, None, None, False
    i = 0
    while i < len(parts):
        item = parts[i]
        if item in ("-p", "-l"):
            i += 1
            if i >= len(parts):
                raise ValueError("SSH 命令缺少端口或用户名。")
            value = parts[i]
            if item == "-p":
                if port_set or not re.fullmatch(r"[0-9]{1,5}", value):
                    raise ValueError("SSH 端口无效或重复。")
                port = int(value)
                port_set = True
            else:
                if username is not None:
                    raise ValueError("SSH 用户名重复。")
                username = value
        elif item.startswith("-p") and len(item) > 2:
            if port_set or not re.fullmatch(r"[0-9]{1,5}", item[2:]):
                raise ValueError("SSH 端口无效或重复。")
            port = int(item[2:])
            port_set = True
        elif item.startswith("-") or target is not None:
            raise ValueError("只支持 ssh、用户名、主机和 -p 端口；请去掉其他选项或远程命令。")
        else:
            target = item
        i += 1
    if not target or not 1 <= port <= 65535:
        raise ValueError("SSH 主机或端口无效。")
    if "@" in target:
        if target.count("@") != 1 or username is not None:
            raise ValueError("SSH 用户名无效或重复。")
        username, target = target.split("@", 1)
    if target.startswith("[") and target.endswith("]"):
        target = target[1:-1]
    try:
        valid_host = bool(HOST.fullmatch(target)) if ":" not in target else bool(ipaddress.IPv6Address(target))
    except ValueError:
        valid_host = False
    if not username or not USER.fullmatch(username) or not valid_host:
        raise ValueError("SSH 用户名或主机格式无效。")
    return SSHAddress(target.lower(), port, username)


class HostKeyRequired(ValueError):
    def __init__(self, fingerprint):
        super().__init__("首次连接，请核对远程主机的 SHA-256 指纹。")
        self.fingerprint = fingerprint


class HostKeyChanged(RuntimeError):
    def __init__(self, actual, previous):
        super().__init__("SSH 主机指纹已变化，已拒绝连接。请向服务商核实新指纹。")
        self.fingerprint = actual
        self.previous = previous


class ConnectionTracker:
    """Short-lived connection progress and cancellation, with no credentials in snapshots."""
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}

    def _prune(self):
        now = time.monotonic()
        for key, item in list(self.items.items()):
            if not item["active"] and now - item["updated"] > 300:
                self.items.pop(key, None)

    def begin(self, token):
        with self.lock:
            self._prune()
            existing = self.items.get(token)
            if existing:
                raise RuntimeError("连接已取消。" if existing["cancel"].is_set() else "连接请求重复。")
            if len(self.items) >= 64:
                raise RuntimeError("连接请求过多，请稍后重试。")
            event = threading.Event()
            self.items[token] = {"cancel": event, "client": None, "active": True,
                                 "message": "正在建立 SSH 连接…", "updated": time.monotonic()}
            return event

    def update(self, token, message):
        with self.lock:
            item = self.items.get(token)
            if item and not item["cancel"].is_set():
                item["message"] = message
                item["updated"] = time.monotonic()

    def attach(self, token, client):
        with self.lock:
            item = self.items.get(token)
            if not item or item["cancel"].is_set():
                return False
            item["client"] = client
            return True

    def status(self, token):
        with self.lock:
            item = self.items.get(token)
            return {"message": item["message"] if item else "正在建立 SSH 连接…"}

    def cancel(self, token):
        with self.lock:
            self._prune()
            item = self.items.get(token)
            if not item:
                if len(self.items) >= 64:
                    return
                item = {"cancel": threading.Event(), "client": None, "active": False,
                        "message": "连接已取消。", "updated": time.monotonic()}
                self.items[token] = item
            item["cancel"].set()
            item["message"] = "正在取消连接…"
            item["updated"] = time.monotonic()
            client = item["client"]
        if client:
            try:
                client.close()
            except (OSError, EOFError):
                pass

    def finish(self, token):
        with self.lock:
            self.items.pop(token, None)

    def close(self):
        with self.lock:
            clients = []
            for item in self.items.values():
                item["cancel"].set()
                if item["client"]:
                    clients.append(item["client"])
            self.items.clear()
        for client in clients:
            try:
                client.close()
            except (OSError, EOFError):
                pass


def _fingerprint(key):
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _pins(path=PIN_FILE):
    result = {}
    if path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError("SSH 主机指纹目录不能是链接。")
    try:
        with path.open("r", encoding="utf-8") as source:
            for line in source:
                item = json.loads(line)
                host, port, fingerprint = item["host"], item["port"], item["fingerprint"]
                if not isinstance(host, str) or type(port) is not int or not FINGERPRINT.fullmatch(fingerprint):
                    raise ValueError()
                identity = (host, port)
                if "previousFingerprint" in item:
                    if identity not in result or result[identity] != item["previousFingerprint"]:
                        raise ValueError()
                elif identity in result and result[identity] != fingerprint:
                    raise ValueError()
                result[identity] = fingerprint
    except FileNotFoundError:
        pass
    except (ValueError, KeyError, TypeError, OSError):
        raise RuntimeError("已保存的 SSH 主机指纹记录无效，请检查当前工作树中的远程算力目录。") from None
    return result


def _remember(address, fingerprint, path=PIN_FILE, *, replacing=None):
    with PIN_LOCK:
        pins = _pins(path)
        previous = pins.get((address.host, address.port))
        if previous == fingerprint:
            return
        if previous != replacing:
            raise RuntimeError("SSH 主机指纹记录已变化，请重新连接并核对。")
        record = {"host": address.host, "port": address.port, "fingerprint": fingerprint}
        if replacing:
            record["previousFingerprint"] = replacing
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.parent.is_symlink():
            raise RuntimeError("SSH 主机指纹目录不能是链接。")
        with path.open("a", encoding="utf-8") as target:
            target.write(json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n")


def _connect(address, password, expected, *, attach=None, cancelled=None):
    import paramiko

    if not isinstance(password, str) or not password or len(password) > 512 or "\0" in password:
        raise ValueError("请输入 SSH 登录密码。")
    if expected is not None and (not isinstance(expected, str) or not FINGERPRINT.fullmatch(expected)):
        raise ValueError("SSH 主机指纹格式无效。")

    class VerifyKey(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client, hostname, key):
            actual = _fingerprint(key)
            if not expected:
                raise HostKeyRequired(actual)
            if not secrets.compare_digest(actual, expected):
                raise HostKeyChanged(actual, expected)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(VerifyKey())
    try:
        # Register before Paramiko begins negotiation so cancellation can close
        # an already-created transport. DNS/TCP setup may still need to time out.
        if (cancelled and cancelled.is_set()) or (attach and not attach(client)):
            raise RuntimeError("连接已取消。")
        if cancelled and cancelled.is_set():
            raise RuntimeError("连接已取消。")
        client.connect(address.host, port=address.port, username=address.username, password=password,
                       allow_agent=False, look_for_keys=False, timeout=12, banner_timeout=15, auth_timeout=20)
        if cancelled and cancelled.is_set():
            raise RuntimeError("连接已取消。")
        return client
    except HostKeyRequired:
        client.close()
        raise
    except paramiko.AuthenticationException:
        client.close()
        raise RuntimeError("SSH 登录失败，请检查用户名、密码及服务器是否允许密码登录。") from None
    except (socket.timeout, TimeoutError):
        client.close()
        raise RuntimeError("SSH 连接超时，请检查主机地址、端口和网络。") from None
    except (OSError, paramiko.SSHException) as exc:
        client.close()
        raise RuntimeError("SSH 连接失败，请检查地址、端口、网络及服务器 SSH 服务。") from None
    except BaseException:
        client.close()
        raise


def _mkdir(sftp, path):
    try:
        info = sftp.lstat(path)
    except OSError:
        sftp.mkdir(path, mode=0o700)
        info = sftp.lstat(path)
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("远程组件目录不是普通目录，请检查远程 ~/.qixi。")


def _mkdirs(sftp, base, relative):
    path = base.rstrip("/")
    for part in relative.split("/"):
        if part:
            path += "/" + part
            _mkdir(sftp, path)
    return path


def _manifest(include_model=False):
    names = [*BUNDLE_FILES, *(name for name in OPTIONAL_BUNDLE_FILES if (PROJECT / name).is_file())]
    if include_model and (PROJECT / DEFAULT_GO_MODEL).is_file():
        names.append(DEFAULT_GO_MODEL)
    digest = hashlib.sha256()
    files = []
    for name in names:
        path = PROJECT / name
        if not path.is_file() or path.is_symlink():
            raise RuntimeError("棋习远程组件或内置五子棋权重缺失，请检查当前应用目录。")
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if name == DEFAULT_GO_MODEL and checksum != DEFAULT_GO_SHA:
            continue
        digest.update((name + "\0" + checksum + "\n").encode("utf-8"))
        files.append((name, path))
    return digest.hexdigest(), files


def _exists(sftp, path):
    try:
        sftp.stat(path)
        return True
    except OSError:
        return False


def _upload(sftp, local, remote, progress=None, cancelled=None):
    # Remote names are new and exclusive. Incomplete transfers are left recoverable.
    with local.open("rb") as source, sftp.open(remote, "wx") as target:
        target.set_pipelined(True)
        while chunk := source.read(256 * 1024):
            if cancelled and cancelled.is_set():
                raise RuntimeError("连接已取消。")
            target.write(chunk)
            if progress:
                progress(len(chunk))


def _same_bundled_code(sftp, root, files):
    for name, local in files:
        if not name.endswith((".py", ".cfg", ".json")):
            continue
        try:
            with sftp.open(root + "/" + name, "r") as remote, local.open("rb") as source:
                if remote.read(2 * 1024 * 1024) != source.read(2 * 1024 * 1024):
                    return False
        except OSError:
            return False
    return True


def _deploy(client, *, force_new=False, include_model=False, progress=None, cancelled=None):
    import paramiko
    signature, files = _manifest() if include_model else _manifest(False)
    try:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(45)
            home = sftp.normalize(".")
            if home != "/":
                home = home.rstrip("/")
            if not home.startswith("/") or any(c in home for c in "\r\n\0"):
                raise RuntimeError("无法确定远程用户主目录。")
            workers = _mkdirs(sftp, home, ".qixi/workers")
            prefix = signature[:20]
            existing = sorted(name for name in sftp.listdir(workers)
                              if re.fullmatch(re.escape(prefix) + r"(?:-[a-f0-9]{8})?", name))
            fallback = None
            for name in (() if force_new else existing):
                root = workers + "/" + name
                marker = root + "/.qixi-ready"
                try:
                    with sftp.open(marker, "r") as stream:
                        if (stream.read(100).decode("ascii").strip() == signature
                                and _same_bundled_code(sftp, root, files)):
                            fallback = fallback or root
                            try:
                                with sftp.open(root + "/.qixi-model-ready", "r") as model:
                                    if model.read(100).decode("ascii").strip() == DEFAULT_GO_SHA:
                                        return root
                            except (OSError, UnicodeError):
                                pass
                except (OSError, UnicodeError):
                    continue
            if fallback:
                return fallback
            root = workers + "/" + prefix
            if _exists(sftp, root):
                root += "-" + uuid.uuid4().hex[:8]
            sftp.mkdir(root, mode=0o700)
            total = sum(local.stat().st_size for _, local in files)
            sent = 0

            def uploaded(size):
                nonlocal sent
                sent += size
                if progress:
                    progress(f"正在发送远程组件：{sent * 100 // max(total, 1)}%")

            for name, local in files:
                if cancelled and cancelled.is_set():
                    raise RuntimeError("连接已取消。")
                parent, filename = name.rsplit("/", 1)
                directory = _mkdirs(sftp, root, parent)
                _upload(sftp, local, directory + "/" + filename, uploaded, cancelled)
            if progress:
                progress("组件已发送，正在等待服务器确认…")
            with sftp.open(root + "/.qixi-ready", "wx") as marker:
                marker.write((signature + "\n").encode("ascii"))
            return root
    except RuntimeError:
        raise
    except (OSError, EOFError, paramiko.SSHException):
        raise RuntimeError("SSH 已连接，但远程组件上传失败；请检查 SFTP、写入权限和磁盘空间。") from None


def _python_path_ok(path):
    """Accept only a plain interpreter path, never shell syntax or traversal."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 512 or "\0" in path:
        return False
    parts = path.split("/")[1:]
    if len(parts) < 3 or parts[-2] != "bin" or not re.fullmatch(r"python(?:3(?:\.\d{1,2})?)?", parts[-1], re.ASCII):
        return False
    return all(re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", part, re.ASCII) and part not in (".", "..")
               for part in parts[:-2])


def _remote_command(root, mode, python="python3"):
    if not isinstance(root, str) or not REMOTE_DIR.fullmatch(root) or mode not in MODES:
        raise ValueError("远程组件路径或任务无效。")
    if python != "python3":
        managed = root.rsplit("/workers/", 1)[0] + "/managed/"
        allowed = re.escape(managed) + r"(?:python-[a-f0-9]{16}-[a-f0-9]{8}/python/bin/python3\.12|env-[a-f0-9]{16}-[a-f0-9]{8}/bin/python)\Z"
        if not isinstance(python, str) or not (re.fullmatch(allowed, python) or _python_path_ok(python)):
            raise ValueError("远程 Python 路径无效。")
    # Password sessions already chose and checked this interpreter, including PATH's python3.
    return "QIXI_REMOTE_PYTHON_LOCKED=1 " + shlex.quote(python) + " -u " + shlex.quote(root + "/tools/remote_worker.py") + " " + mode


def _managed_pythons(client, root):
    """Return complete Qixi environments in priority order."""
    managed = root.rsplit("/workers/", 1)[0] + "/managed"
    paths = []
    with client.open_sftp() as sftp:
        try:
            names = sftp.listdir(managed)
        except OSError:
            return paths
        for kind, suffix in (("env", "/bin/python"), ("python", "/python/bin/python3.12")):
            choices = sorted((n for n in names if re.fullmatch(kind + r"-[a-f0-9]{16}-[a-f0-9]{8}", n)), reverse=True)
            for name in choices:
                folder = managed + "/" + name
                try:
                    with sftp.open(folder + "/.qixi-ready", "r") as marker:
                        if marker.read(32).strip() != b"qixi-managed-v1":
                            continue
                    path = folder + suffix
                    if stat.S_ISREG(sftp.stat(path).st_mode):
                        paths.append(path)
                except OSError:
                    continue
    return paths


def _managed_python(client, root):
    return next(iter(_managed_pythons(client, root)), None)


def _missing_python_status():
    detail = ("未找到 Python 3.10 或更新版本（已检查棋习环境、PATH 和常见 Conda 路径），"
              "请点击下载安装。")
    return {"protocol": 1, "analysis": False, "gomoku": False, "training": False,
            "contribution": False, "cuda": False, "mixedTraining": False, "python": "",
            "requirements": {"python": False},
            "details": dict.fromkeys(("analysis", "gomoku", "training", "contribution"), detail)}


def _probe_python(client, path):
    """Run a candidate interpreter and return its version only if it is 3.10+."""
    import paramiko
    if path != "python3" and not _python_path_ok(path):
        return None
    try:
        stdin, stdout, stderr = client.exec_command(
            "QIXI_REMOTE_PYTHON_LOCKED=1 " + shlex.quote(path) + " -c "
            + shlex.quote("import sys;print('%d.%d' % sys.version_info[:2])"), timeout=15)
        stdin.close()
        output = stdout.read(33)
        stderr.read(2048)
        code = stdout.channel.recv_exit_status()
    except (OSError, EOFError, paramiko.SSHException):
        return None
    match = re.fullmatch(rb"(3)\.([0-9]{1,2})\n\Z", output)
    if code or not match or int(match.group(2)) < 10:
        return None
    return output.decode("ascii").strip()


def _python_candidates(client, root):
    """Enumerate bounded, verified candidates, including all ready Qixi environments."""
    candidates = _managed_pythons(client, root)[:4]
    with client.open_sftp() as sftp:
        try:
            home = sftp.normalize(".")
        except OSError:
            home = None
        paths = []
        if home and home.startswith("/") and not any(char in home for char in "\r\n\0"):
            base = home.rstrip("/") if home != "/" else home
            separator = "" if base == "/" else "/"
            paths = [base + separator + name for name in HOME_PYTHON_NAMES]
        paths.extend(SYSTEM_PYTHON_PATHS)
        env_roots = ["/opt/conda/envs"]
        if home and home.startswith("/") and not any(char in home for char in "\r\n\0"):
            base = home.rstrip("/")
            env_roots = [base + "/" + name for name in (
                ".conda/envs", "miniconda3/envs", "anaconda3/envs", "miniforge3/envs", "mambaforge/envs")]
            env_roots.append("/opt/conda/envs")
        for env_root in env_roots:
            try:
                names = sorted(sftp.listdir(env_root))[:MAX_PYTHON_CANDIDATES]
            except OSError:
                continue
            for name in names:
                if re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", name, re.ASCII) and name not in (".", ".."):
                    paths.append(env_root + "/" + name + "/bin/python")
        for path in paths:
            if len(candidates) >= MAX_PYTHON_CANDIDATES:
                break
            if path in candidates or not _python_path_ok(path):
                continue
            try:
                if stat.S_ISREG(sftp.stat(path).st_mode):
                    candidates.append(path)
            except OSError:
                continue
    return [path for path in candidates if _probe_python(client, path)]


def _detect_python(client, root):
    return next(iter(_python_candidates(client, root)), None)


def _image_python(client, root, checks, preferred=None):
    """Use the image first, then reuse an isolated environment prepared by Qixi."""
    checks = validate_checks(checks) or dict.fromkeys(CHECK_KEYS, True)
    needs_torch = checks["gomoku"] or checks["training"]
    best = None
    seen = set()

    def candidates():
        yield preferred
        yield "/root/miniconda3/bin/python"
        yield from _managed_pythons(client, root)[:4]

    for python in candidates():
        if not python or python in seen:
            continue
        seen.add(python)
        if not _probe_python(client, python):
            continue
        status = _check_worker(client, root, python, checks)
        if not status.get("autoDL"):
            raise RuntimeError("请使用 AutoDL 的 lightvector/KataGo 1.18.2 镜像。")
        if not needs_torch or (status["cuda"] and status["requirements"]["torchRun"]):
            return python, status
        if best is None or status["requirements"]["torchRun"]:
            best = python, status
    if best:
        return best
    status = _missing_python_status()
    status.update(autoDL=True, checked=checks)
    return "python3", status


def _checked_python(client, root, checks=None, *, preferred=None, prefer_gpu=True):
    """Prefer an existing working environment for the selected workloads."""
    checks = validate_checks(checks)
    needs_torch = bool(checks and (checks["gomoku"] or checks["training"]))
    probe = ({"analysis": False, "gomoku": checks["gomoku"],
              "training": checks["training"], "contribution": False} if needs_torch else checks)
    python = preferred or _detect_python(client, root) or "python3"
    try:
        result = _check_worker(client, root, python, probe)
    except RuntimeError:
        if python == "python3":
            raise
        python = "python3"
        result = _check_worker(client, root, python, probe)
    if not needs_torch:
        if (result.get("requirements") or {}).get("python") is False:
            for candidate in _python_candidates(client, root):
                if candidate == python:
                    continue
                try:
                    alternative = _check_worker(client, root, candidate, checks)
                except RuntimeError:
                    continue
                if (alternative.get("requirements") or {}).get("python") is not False:
                    return candidate, alternative
        return python, result

    def score(status):
        requirements = status.get("requirements") or {}
        runnable = requirements.get("torch") is True and requirements.get("torchRun") is not False
        return (int(runnable), int(runnable and status.get("cuda") is True))

    best_python, best_status, best_score = python, result, score(result)
    if not best_score[0] or (prefer_gpu and not best_score[1]):
        for candidate in [*_python_candidates(client, root), "python3"]:
            if candidate == python:
                continue
            try:
                candidate_status = _check_worker(client, root, candidate, probe)
            except RuntimeError:
                continue
            candidate_score = score(candidate_status)
            if candidate_score > best_score:
                best_python, best_status, best_score = candidate, candidate_status, candidate_score
            if best_score == (1, 1) or (best_score[0] and not prefer_gpu):
                break
    if checks == probe:
        return best_python, best_status
    return best_python, _check_worker(client, root, best_python, checks)


def _check_worker(client, root, python="python3", checks=None):
    import paramiko
    try:
        stdin, stdout, stderr = client.exec_command(_remote_command(root, "check", python), timeout=420)
        if checks is not None:
            stdin.write((json.dumps(validate_checks(checks), separators=(",", ":")) + "\n").encode("ascii"))
        stdin.close()
        output = stdout.read(4097)
        error = stderr.read(2049)
        code = stdout.channel.recv_exit_status()
        if code == 127 and python == "python3":
            return _missing_python_status()
        if code or len(output) > 4096:
            raise RuntimeError("SSH 已连接，但远程组件未能启动；请检查 Python 3.10+ 和远程运行环境。")
        value = json.loads(output)
        if value.get("protocol") != 1 or not all(type(value.get(k)) is bool for k in
                ("analysis", "gomoku", "training", "contribution", "cuda")):
            raise ValueError()
        if type(value.get("mixedTraining", False)) is not bool:
            raise ValueError()
        value.setdefault("mixedTraining", False)
        if type(value.get("continuousTraining", False)) is not bool:
            raise ValueError()
        value.setdefault("continuousTraining", False)
        return value
    except (OSError, EOFError, ValueError, TypeError, AttributeError, paramiko.SSHException):
        raise RuntimeError("SSH 已连接，但远程组件检查失败；请检查 Python 3.10+ 和远程运行环境。") from None


@dataclass(frozen=True)
class PasswordRemoteCompute:
    address: SSHAddress
    password: str = field(repr=False)
    fingerprint: str
    root: str
    python: str = "python3"
    checks: dict | None = field(default=None, repr=False, compare=False)
    capabilities: dict | None = field(default=None, repr=False, compare=False)
    kind = "password"

    @property
    def alias(self):
        return self.address.label

    @property
    def analysis_profile(self):
        return _preinstalled_analysis_profile(self.capabilities)

    def popen(self, mode, *, stderr=subprocess.DEVNULL, text=False, sync_model=None):
        if mode not in MODES:
            raise ValueError("未知的远程算力模式")
        profile = self.analysis_profile
        effective_mode = "analysis-preinstalled" if mode == "analysis" and profile else mode
        if effective_mode == "analysis" and sync_model is None:
            sync_model = {"file": Path(DEFAULT_GO_MODEL).name, "sha256": DEFAULT_GO_SHA, "kind": "go-default"}
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe" and python.with_name("python.exe").is_file():
            python = python.with_name("python.exe")
        process = subprocess.Popen([str(python), "-B", "-u", str(Path(__file__).resolve()), "--bridge"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                   text=text, encoding="utf-8" if text else None,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            message = json.dumps({"host": self.address.host, "port": self.address.port,
                                  "username": self.address.username, "password": self.password,
                                  "fingerprint": self.fingerprint, "root": self.root, "python": self.python,
                                  "mode": effective_mode,
                                  "syncModel": sync_model},
                                 ensure_ascii=True, separators=(",", ":")) + "\n"
            process.stdin.write(message if text else message.encode("ascii"))
            process.stdin.flush()
            if effective_mode == "analysis-preinstalled":
                profile_message = json.dumps({"profileId": profile["id"]},
                                             ensure_ascii=True, separators=(",", ":")) + "\n"
                process.stdin.write(profile_message if text else profile_message.encode("ascii"))
                process.stdin.flush()
        except BaseException:
            process.terminate()
            process.wait()
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    def _sync_model(self, filename, digest, kind, source=None):
        import paramiko
        default_go = kind == "go-default"
        if default_go and (filename != Path(DEFAULT_GO_MODEL).name or digest != DEFAULT_GO_SHA):
            raise ValueError("默认围棋模型标识无效。")
        remote_name = filename if default_go else _remote_model_name(filename, digest, kind)
        client = _connect(self.address, self.password, self.fingerprint)
        try:
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(45)
                folder = ("app/models/katago" if default_go else
                          "app/models/gomoku-custom" if kind == "gomoku" else "app/models/katago/custom")
                destdir = _mkdirs(sftp, self.root, folder)
                dest = destdir + "/" + remote_name
                if not _exists(sftp, dest):
                    folders = ("gomoku-checkpoints", "gomoku", "gomoku-custom") if kind == "gomoku" else ("katago/custom",)
                    local = None
                    if source is not None:
                        candidate = Path(source)
                        if candidate.is_file() and not candidate.is_symlink():
                            with candidate.open("rb") as stream:
                                if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                                    local = candidate
                    else:
                        candidates = ([PROJECT / DEFAULT_GO_MODEL] if default_go else
                                      [APP / "models" / item / filename for item in folders])
                        for candidate in candidates:
                            if candidate.is_file() and not candidate.is_symlink():
                                with candidate.open("rb") as stream:
                                    if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                                        local = candidate
                                        break
                    if local is None:
                        raise RuntimeError("本机找不到哈希匹配的模型；请在远程算力中准备或重新选择模型。")
                    temporary = dest + ".part-" + uuid.uuid4().hex[:8]
                    _upload(sftp, local, temporary)
                    try:
                        sftp.rename(temporary, dest)
                    except OSError:
                        if not _exists(sftp, dest):
                            raise
                    if default_go and not _exists(sftp, self.root + "/.qixi-model-ready"):
                        try:
                            with sftp.open(self.root + "/.qixi-model-ready", "wx") as marker:
                                marker.write((DEFAULT_GO_SHA + "\n").encode("ascii"))
                        except OSError:
                            if not _exists(sftp, self.root + "/.qixi-model-ready"):
                                raise
            return remote_name
        except (OSError, EOFError, paramiko.SSHException):
            raise RuntimeError("同步远程模型失败，请检查 SFTP、磁盘空间和写入权限。") from None
        finally:
            client.close()

    def _job(self, mode, payload, *, stderr=subprocess.DEVNULL):
        if mode != "gomoku":
            return RemoteCompute._job(self, mode, payload, stderr=stderr)
        filename, digest = payload.get("file"), payload.get("sha256")
        remote_name = _remote_model_name(filename, digest, "gomoku")
        process = self.popen(mode, stderr=stderr, sync_model={"file": filename, "sha256": digest, "kind": "gomoku"})
        try:
            _send(process, {**payload, "file": remote_name})
        except BaseException:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    def custom_analysis(self, filename, digest, *, stderr=subprocess.DEVNULL):
        remote_name = _remote_model_name(filename, digest, "go")
        profile = self.analysis_profile
        mode = "analysis-preinstalled-custom" if profile else "analysis-custom"
        process = self.popen(mode, stderr=stderr, text=True,
                             sync_model={"file": filename, "sha256": digest, "kind": "go"})
        try:
            payload = {"file": remote_name, "sha256": digest}
            if profile:
                payload["profileId"] = profile["id"]
            process.stdin.write(json.dumps(payload, ensure_ascii=True) + "\n")
            process.stdin.flush()
        except BaseException:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    @contextmanager
    def metrics_reader(self, cancelled):
        """Reuse one pinned SSH channel, independent of the training process."""
        import paramiko
        client = _connect(self.address, self.password, self.fingerprint, cancelled=cancelled)
        try:
            command = _remote_command(self.root, "metrics", self.python)
            stdin, stdout, _ = client.exec_command(command, timeout=7)

            def read():
                stdin.write(b"{}\n")
                stdin.flush()
                line = stdout.readline(1025)
                if not line or len(line) > 1024:
                    raise ValueError("远程采样没有返回有效数据")
                return json.loads(line)

            yield read
        except paramiko.SSHException:
            raise RuntimeError("远程监控连接中断") from None
        finally:
            client.close()

    def training(self, rounds, seed=None, seed_name=None, seed_rating=None, *, draft=False,
                 board_size=9, profile_id=None, training_sizes=None, random_seed=None,
                 simulation_visits=None, builtin_round=None):
        builtin_round = normalize_builtin_round(builtin_round)
        simulation_visits = normalize_simulation_visits(simulation_visits)
        sizes, random_seed = validate_training_request(
            rounds, board_size=board_size, profile_id=profile_id,
            training_sizes=training_sizes, random_seed=random_seed, target=self,
            simulation_visits=simulation_visits)
        if builtin_round is not None:
            if seed is not None:
                raise ValueError("起始模型来源无效")
            seed = APP / "models" / "gomoku-checkpoints" / f"round-{builtin_round:05d}.pt"
            if not seed.is_file() or seed.is_symlink():
                raise ValueError("本机缺少所选内置模型")
            seed_name = seed_name or f"内置第 {builtin_round} 轮"
        if seed is None:
            return RemoteCompute.training(self, rounds, draft=draft, board_size=board_size,
                                          profile_id=profile_id, training_sizes=sizes,
                                          random_seed=random_seed,
                                          simulation_visits=simulation_visits)
        seed = Path(seed)
        if (not seed.is_file() or seed.is_symlink() or seed.suffix.lower() != ".pt"
                or seed.stat().st_size > 32 * 1024 * 1024):
            raise ValueError("起始模型文件无效")
        with seed.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        remote_name = _remote_model_name(seed.name, digest, "gomoku")
        process = self.popen("training", sync_model={
            "file": seed.name, "sha256": digest, "kind": "gomoku", "path": str(seed)})
        try:
            _send(process, training_payload(
                rounds, seed="app/models/gomoku-custom/" + remote_name,
                seed_name=seed_name or seed.name, seed_rating=seed_rating, draft=draft,
                board_size=board_size, profile_id=profile_id, training_sizes=sizes,
                random_seed=random_seed, simulation_visits=simulation_visits))
        except BaseException:
            stop_process(process)
            process.stdin.close()
            process.stdout.close()
            raise
        return process

    def contribution(self, config):
        return RemoteCompute.contribution(self, config)


def _remote_model_name(filename, digest, kind):
    if kind not in ("gomoku", "go"):
        raise ValueError("远程模型类型无效。")
    endings = (".pt",) if kind == "gomoku" else (".bin", ".bin.gz")
    if not safe_model_filename(filename, endings) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("远程模型标识无效。")
    suffix = ".pt" if kind == "gomoku" else (".bin.gz" if filename.lower().endswith(".bin.gz") else ".bin")
    return digest + suffix


def connect_and_prepare(command, password, confirmed=None, *, replacing=None, progress=None, cancelled=None, attach=None, checks=None, image_only=False):
    def report(message):
        if cancelled and cancelled.is_set():
            raise RuntimeError("连接已取消。")
        if progress:
            progress(message)

    checks = validate_checks(checks)
    report("正在建立 SSH 连接…")
    address = parse_ssh_command(command)
    known = _pins().get((address.host, address.port))
    if replacing is not None:
        if not known or replacing != known or not confirmed or confirmed == known:
            raise RuntimeError("SSH 主机指纹记录已变化，请重新连接并核对。")
    elif known and confirmed and not secrets.compare_digest(known, confirmed):
        raise RuntimeError("SSH 主机指纹与之前记录不一致，请向服务器提供方核实。")
    expected = confirmed or known or None
    try:
        client = _connect(address, password, expected, attach=attach, cancelled=cancelled)
    except HostKeyChanged as error:
        if not known:
            raise HostKeyRequired(error.fingerprint) from None
        raise HostKeyChanged(error.fingerprint, known) from None
    try:
        report("SSH 已连接，正在准备远程组件…")
        if replacing:
            _remember(address, expected, replacing=replacing)
        else:
            _remember(address, expected)
        if image_only:
            report("正在核对 AutoDL · KataGo 1.18.2 镜像…")
            checks = checks or dict.fromkeys(CHECK_KEYS, True)
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                for name in ("bins/CUDA", "configs/default_gtp.cfg", "weights/b11c768nbttf.bin.gz"):
                    if not _exists(sftp, "/root/work/data/" + name):
                        raise RuntimeError(f"缺少 {name}，请用 lightvector/KataGo 1.18.2 镜像创建实例。")
        root = _deploy(client, progress=report, cancelled=cancelled)
        report("远程组件已准备，正在验证所选任务…")
        checker = _image_python if image_only else _checked_python
        python, result = checker(client, root, checks)
        report("远程环境检查完成。")
        return PasswordRemoteCompute(address, password, expected, root, python, checks, result), result
    finally:
        client.close()


class PreparedSessions:
    """Short-lived handoff from the HTTP worker to Tk; never expose stored passwords."""
    def __init__(self, ttl=300):
        self.ttl = ttl
        self.lock = threading.Lock()
        self.items = {}

    def add(self, target):
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.items[token] = (time.monotonic() + self.ttl, target)
        timer = threading.Timer(self.ttl, self.discard, args=(token,))
        timer.daemon = True
        timer.start()
        return token

    def get(self, token):
        if not isinstance(token, str) or len(token) > 100:
            raise ValueError("远程连接已失效，请重新连接。")
        with self.lock:
            item = self.items.get(token)
            if not item or item[0] <= time.monotonic():
                self.items.pop(token, None)
                raise ValueError("远程连接已失效，请重新连接。")
            return item[1]

    def discard(self, token):
        with self.lock:
            self.items.pop(token, None)

    def clear(self):
        with self.lock:
            self.items.clear()


def _read_bootstrap():
    # Do not read ahead: subsequent bytes belong to the remote worker's stdin.
    data = bytearray()
    while len(data) <= 16384:
        byte = os.read(sys.stdin.fileno(), 1)
        if not byte:
            break
        data.extend(byte)
        if byte == b"\n":
            break
    if not data.endswith(b"\n") or len(data) > 16384:
        raise ValueError("SSH 连接参数无效")
    return json.loads(data)


def _bridge():
    data = _read_bootstrap()
    address = SSHAddress(data["host"], data["port"], data["username"])
    if data.get("syncModel"):
        model = data["syncModel"]
        target = PasswordRemoteCompute(address, data["password"], data["fingerprint"], data["root"])
        target._sync_model(model["file"], model["sha256"], model["kind"], model.get("path"))
    client = _connect(address, data["password"], data["fingerprint"])
    try:
        command = _remote_command(data["root"], data["mode"], data.get("python", "python3"))
        channel = client.get_transport().open_session(timeout=20)
        channel.exec_command(command)

        def forward_input():
            try:
                while chunk := os.read(sys.stdin.fileno(), 65536):
                    channel.sendall(chunk)
            except (OSError, EOFError):
                pass
            finally:
                try:
                    channel.shutdown_write()
                except (OSError, EOFError):
                    pass

        threading.Thread(target=forward_input, daemon=True).start()
        while True:
            if channel.recv_ready():
                sys.stdout.buffer.write(channel.recv(65536))
                sys.stdout.buffer.flush()
            if channel.recv_stderr_ready():
                sys.stderr.buffer.write(channel.recv_stderr(65536))
                sys.stderr.buffer.flush()
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                return channel.recv_exit_status()
            if channel.closed and not channel.recv_ready() and not channel.recv_stderr_ready():
                return 1
            if not channel.recv_ready():
                time.sleep(0.02)
    finally:
        client.close()


if __name__ == "__main__" and sys.argv[1:] == ["--bridge"]:
    try:
        raise SystemExit(_bridge())
    except (OSError, ValueError, KeyError, RuntimeError, EOFError) as error:
        print("远程 SSH 任务未能启动：" + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1)
