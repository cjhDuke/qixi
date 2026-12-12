"""管理 KataGo 官方分布式自对弈；凭据通过本机或加密连接的私有管道交付。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import threading
import time
from urllib.request import Request, urlopen
import uuid
import zipfile

from contribution_boards import ContributionBoards
from compute_metrics import ComputeMetrics


SERVER = "https://katagotraining.org/"
RELEASES_API = "https://api.github.com/repos/lightvector/KataGo/releases?per_page=30"
FALLBACK_RELEASE = {
    "tag": "v1.18.1",
    "url": "https://github.com/lightvector/KataGo/releases/download/v1.18.1/katago-v1.18.1-opencl-windows-x64.zip",
    "digest": "1710db1903ab921aa6837a9599c8474f8a59f057650217c5d9bc125ee393a9ff",
}
MAX_ARCHIVE_BYTES = 60 * 1024 * 1024
MAX_EXPANDED_BYTES = 200 * 1024 * 1024
ASSET_RE = re.compile(r"katago-(v\d+\.\d+\.\d+)-opencl-windows-x64\.zip\Z")
DOWNLOAD_PROGRESS = re.compile(r"\bDownloaded (\d{1,13}) / (\d{1,13}) bytes for model:")
PERFORMANCE = re.compile(
    r"\bPerformance: in the last (\d{1,8}(?:\.\d{1,6})?) seconds, played "
    r"(\d{1,12}) moves \((\d{1,8}(?:\.\d{1,6})?)/sec\) and "
    r"(\d{1,12}) nn evals \((\d{1,8}(?:\.\d{1,6})?)/sec\)"
)
HTTP_STATUS = re.compile(r"(?:Status Code:|HTTP/\S+)\s+([1-5][0-9]{2})(?:\s+(.*))?\Z")
ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
MAX_LOG_LINES = 96


MAX_SESSIONS = 20
MAX_SESSION_FILE_BYTES = 32768
SESSION_FILE = "contribution-history.json"
START_MODEL = re.compile(
    r"\bStarting game [0-9]+ \((training|rating)\) \(([A-Za-z0-9][A-Za-z0-9._-]{0,95}"
    r"(?: vs [A-Za-z0-9][A-Za-z0-9._-]{0,95})?)\)$"
)
SESSION_FIELDS = ("startedAt", "endedAt", "duration", "started", "completed", "trainingUploads", "ratingUploads", "trainingRows")


def _response_detail(body):
    if not body:
        return ""
    text = " ".join(body)[:500]
    if text.lstrip().startswith("<"):
        return "服务器返回了网页拦截响应"
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return text
    if not isinstance(value, dict):
        return ""
    detail = value.get("detail") or value.get("message") or value.get("error")
    return detail[:500] if isinstance(detail, str) else ""


VERSION_DENIED = "this version of katago is not enabled for distributed"


def _http_failure(status, body):
    detail = _response_detail(body)
    lower = detail.lower()
    if status == 400 and VERSION_DENIED in lower:
        match = re.search(r"version hash:\s*([a-f0-9]{16,40})", " ".join(body), re.I)
        revision = f"（{match[1]}）" if match else ""
        message = f"官方服务器未启用此 KataGo 贡献版本{revision}。请更新贡献引擎后重试。"
        return message, [f"HTTP 400：{message}"]
    if status == 401:
        message = "KataGo 官方服务器拒绝登录：用户名或密码错误，或账号尚未完成邮箱验证。"
    elif status == 403:
        message = "KataGo 官方服务器拒绝访问（HTTP 403）；请先在官网登录确认账号状态，并检查远程 IP 是否被 Cloudflare 拦截。"
    elif status == 429:
        message = "KataGo 官方服务器请求过于频繁（HTTP 429）；请稍后重新开始。"
    elif status >= 500:
        message = f"KataGo 官方服务器暂时不可用（HTTP {status}）；请稍后重新开始。"
    else:
        message = f"KataGo 官方服务器拒绝了贡献请求（HTTP {status}）。"
    if "not verified" in lower or "not activated" in lower or "verify" in lower:
        message = "KataGo 贡献账号尚未通过验证；请先在官网登录并完成邮箱验证。"
    elif "invalid username" in lower or ("password" in lower and status == 401):
        message = "KataGo 官方服务器拒绝登录：用户名或密码错误。"
    logs = [f"HTTP {status}：{message}"]
    if detail and "invalid username/password" not in lower:
        logs.append(f"服务器说明：{detail[:300]}")
    return message, logs


def _session_history(path):
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_SESSION_FILE_BYTES + 1)
        if len(raw) > MAX_SESSION_FILE_BYTES:
            return ()
        values = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return ()
    if not isinstance(values, list):
        return ()
    result = []
    for value in values[:MAX_SESSIONS]:
        if not isinstance(value, dict):
            continue
        session_id = value.get("id")
        if (not isinstance(session_id, str) or not re.fullmatch(r"[a-f0-9]{32}", session_id)
                or value.get("phase") not in ("stopped", "error")
                or value.get("execution") not in ("local", "remote")
                or any(type(value.get(key)) is not int or not 0 <= value[key] <= 10**12 for key in SESSION_FIELDS)
                or value["startedAt"] > value["endedAt"]):
            continue
        result.append({key: value[key] for key in ("id", "phase", "execution", *SESSION_FIELDS)})
    return tuple(result)


def data_root():
    # Keep downloads and generated games inside this checkout/distribution.
    return Path(__file__).resolve().parent / "models" / "katago-contribute"


def _request(url):
    return urlopen(Request(url, headers={"User-Agent": "Qixi-KataGo-Contributor", "Accept": "application/vnd.github+json"}), timeout=30)


def latest_opencl_release():
    """优先使用 GitHub 官方校验值；获取元数据失败时使用已核验的官方版本。"""
    try:
        with _request(RELEASES_API) as response:
            releases = json.loads(response.read(4 * 1024 * 1024))
        for release in releases:
            if release.get("draft") or release.get("prerelease"):
                continue
            for asset in release.get("assets", []):
                match = ASSET_RE.fullmatch(asset.get("name", ""))
                digest = asset.get("digest") or ""
                url = asset.get("browser_download_url") or ""
                if (match and release.get("tag_name") == match.group(1)
                        and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest)
                        and url == f"https://github.com/lightvector/KataGo/releases/download/{match.group(1)}/{asset['name']}"):
                    return {"tag": match.group(1), "url": url, "digest": digest[7:].lower()}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return dict(FALLBACK_RELEASE)


def _download_release(release):
    digest = hashlib.sha256()
    chunks, size = [], 0
    with _request(release["url"]) as response:
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_ARCHIVE_BYTES:
                raise ValueError("训练引擎下载文件过大")
            digest.update(chunk)
            chunks.append(chunk)
    if digest.hexdigest() != release["digest"]:
        raise ValueError("训练引擎 SHA-256 校验失败")
    return b"".join(chunks)


def _extract_release(archive_bytes, destination, release):
    """只将经过校验的 ZIP 解压到全新目录；不覆盖现有文件。"""
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        members = archive.infolist()
        if sum(item.file_size for item in members) > MAX_EXPANDED_BYTES:
            raise ValueError("训练引擎解压后过大")
        names = []
        for item in members:
            name = item.filename
            path = PurePosixPath(name)
            if (not name or "\\" in name or path.is_absolute() or ":" in name
                    or any(part in (".", "..") for part in path.parts)
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("训练引擎压缩包包含无效路径")
            names.append(path)
        if PurePosixPath("katago.exe") not in names:
            raise ValueError("训练引擎压缩包中没有 katago.exe")
        destination.mkdir(parents=True, exist_ok=False)
        for item, path in zip(members, names):
            target = destination.joinpath(*path.parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, target.open("xb") as output:
                    while chunk := source.read(256 * 1024):
                        output.write(chunk)
    with (destination / "qixi-installed.json").open("x", encoding="utf-8") as marker:
        json.dump({"tag": release["tag"], "backend": "OpenCL", "sha256": release["digest"]}, marker)
    return destination / "katago.exe"


def installed_engine(root):
    engines = root / "engines"
    if not engines.is_dir():
        return None
    candidates = []
    for marker in engines.glob("*/qixi-installed.json"):
        try:
            metadata = json.loads(marker.read_text(encoding="utf-8"))
            exe = marker.parent / "katago.exe"
            if metadata.get("backend") == "OpenCL" and exe.is_file():
                candidates.append((marker.stat().st_mtime_ns, exe))
        except (OSError, ValueError, TypeError):
            continue
    return max(candidates, default=(0, None))[1]


def _quoted(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _config(username, password, games, backend="opencl", device=None):
    if (type(username) is not str or not username.strip() or len(username) > 256
            or type(password) is not str or not password or len(password) > 256
            or any(ord(c) < 32 or ord(c) == 127 for c in username + password)):
        raise ValueError("请输入有效的 KataGo 用户名和密码。")
    if type(games) is not int or not 1 <= games <= 64:
        raise ValueError("同时对局数必须是 1 到 64 的整数。")
    keys = {"opencl": "openclDeviceToUse", "cuda": "cudaDeviceToUse",
            "rocm": "rocmDeviceToUse", "tensorrt": "trtDeviceToUse"}
    if type(backend) is not str or backend not in keys:
        raise ValueError("请选择训练引擎类型。")
    if device is not None and (type(device) is not int or not 0 <= device <= 255):
        raise ValueError("显卡编号须为 0 到 255 的整数，或留空自动选择。")
    value = (f"serverUrl = {SERVER}\nusername = {_quoted(username.strip())}\n"
             f"password = {_quoted(password)}\nmaxSimultaneousGames = {games}\nlogGamesAsJson = true\n")
    if device is not None:
        value += f"{keys[backend]} = {device}\n"
    return value.encode("utf-8")


class _ConfigPipe:
    """使用不可预测名称的 Windows 单客户端命名管道，避免密码落盘或出现在命令行。"""
    def __init__(self):
        if os.name != "nt":
            raise OSError("云端训练客户端仅支持 Windows。")
        self.name = r"\\.\pipe\qixi-katago-" + uuid.uuid4().hex
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                               wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
        self.kernel.CreateNamedPipeW.restype = wintypes.HANDLE
        self.kernel.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        self.kernel.ConnectNamedPipe.restype = wintypes.BOOL
        self.kernel.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        self.kernel.WriteFile.restype = wintypes.BOOL
        self.kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        self.kernel.FlushFileBuffers.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        # OUTBOUND | FIRST_PIPE_INSTANCE; byte stream, non-blocking, reject remote clients.
        self.handle = self.kernel.CreateNamedPipeW(self.name, 2 | 0x80000, 1 | 8, 1, 4096, 4096, 0, None)
        if self.handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def send(self, content, process):
        try:
            deadline = time.monotonic() + 20
            while process.poll() is None and time.monotonic() < deadline:
                connected = self.kernel.ConnectNamedPipe(self.handle, None)
                error = ctypes.get_last_error()
                if connected or error == 535:  # ERROR_PIPE_CONNECTED
                    sent = wintypes.DWORD()
                    if not self.kernel.WriteFile(self.handle, content, len(content), ctypes.byref(sent), None) or sent.value != len(content):
                        raise OSError("无法将配置发送给训练引擎")
                    self.kernel.FlushFileBuffers(self.handle)
                    return
                if error not in (231, 536):  # busy / listening
                    raise ctypes.WinError(error)
                time.sleep(0.03)
            if process.poll() is None:
                raise OSError("训练引擎未读取配置，请检查所选程序。")
        finally:
            self.close()


class CloudTraining:
    """跨 UI 共享的单实例安装、启动、停止和状态管理器。"""
    def __init__(self, root=None):
        self.root = Path(root) if root else data_root()
        self.lock = threading.RLock()
        self.process = None
        self.phase = "idle"
        self.message = "尚未开始训练。"
        self.lines = []
        self.uploaded = 0
        self.training_uploads = self.rating_uploads = self.training_rows = 0
        self.started = self.completed = 0
        self.performance = None
        self.model_name = None
        self.download = None
        self.execution = ""
        self.host_metrics = None
        self.session_start = None
        self._reader = None
        self.history_file = self.root / SESSION_FILE
        self.history = _session_history(self.history_file)
        self.history_save_failed = False
        self.boards = ContributionBoards()
        self.engine = installed_engine(self.root)

    def snapshot(self):
        with self.lock:
            return {"phase": self.phase, "message": self.message, "engine": str(self.engine or ""),
                    "logs": list(self.lines[-MAX_LOG_LINES:]), "uploaded": self.uploaded, "boards": self.boards.snapshot(),
                    "started": self.started, "completed": self.completed,
                    "trainingUploads": self.training_uploads, "ratingUploads": self.rating_uploads,
                    "trainingRows": self.training_rows,
                    "performance": self.performance, "download": self.download, "execution": self.execution,
                    "runId": self.session_start[0] if self.session_start else None,
                    "modelName": self.model_name,
                    "history": self.history, "historySaveFailed": self.history_save_failed}

    def _save_session(self):
        if self.session_start is None:
            return
        session_id, start_epoch, start_clock = self.session_start
        self.session_start = None
        summary = {"id": session_id, "phase": self.phase, "execution": self.execution,
                   "startedAt": start_epoch, "endedAt": max(start_epoch, int(time.time())),
                   "duration": max(0, int(time.monotonic() - start_clock)),
                   "started": self.started, "completed": self.completed, "trainingUploads": self.training_uploads,
                   "ratingUploads": self.rating_uploads, "trainingRows": self.training_rows}
        # Merge persisted entries from other completed windows when available.
        unique = {summary["id"]: summary}
        for entry in (*self.history, *_session_history(self.history_file)):
            unique.setdefault(entry["id"], entry)
        self.history = tuple(sorted(unique.values(), key=lambda entry: entry["endedAt"], reverse=True)[:MAX_SESSIONS])
        temporary = self.root / f".contribution-history-{session_id}.tmp"
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self.history, ensure_ascii=True), encoding="utf-8")
            temporary.replace(self.history_file)
            self.history_save_failed = False
        except OSError:
            self.history_save_failed = True
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def select_engine(self, path):
        with self.lock:
            if self.phase in ("installing", "starting", "running", "stopping"):
                raise ValueError("请先停止训练并等待安装完成。")
            exe = Path(path)
            if exe.suffix.lower() != ".exe" or not exe.is_file():
                raise ValueError("请选择有效的 KataGo 可执行文件。")
            self.engine = exe.resolve()
            self.phase, self.message = "idle", "已选择训练引擎。"
            self.lines = []

    def install(self):
        with self.lock:
            if self.phase in ("installing", "starting", "running", "stopping"):
                raise ValueError("请先停止训练并等待当前操作完成。")
            self.phase, self.message = "installing", "正在下载并校验官方 OpenCL 训练引擎…"
            self.lines = []
        threading.Thread(target=self._install_worker, daemon=True).start()

    def _install_worker(self):
        try:
            release = latest_opencl_release()
            archive = _download_release(release)
            directory = self.root / "engines" / (release["tag"] + "-opencl-" + uuid.uuid4().hex[:10])
            exe = _extract_release(archive, directory, release)
            with self.lock:
                self.engine = exe
                self.phase, self.message = "idle", f"官方 OpenCL {release['tag']} 安装完成。"
        except Exception as exc:
            with self.lock:
                self.phase, self.message = "error", "训练引擎安装失败，请检查网络后重试。"
                self.lines = [str(exc)[:400]]

    def start(self, username, password, games, backend="opencl", device=None, *, remote=None):
        content = _config(username, password, games, backend, device)
        with self.lock:
            if self.phase in ("installing", "starting", "running", "stopping"):
                raise ValueError("训练或安装正在进行。")
            pipe = None
            if remote is not None:
                process = remote.contribution(content)
            else:
                if not self.engine or not self.engine.is_file():
                    raise ValueError("请先安装或选择 KataGo 训练引擎。")
                self.root.mkdir(parents=True, exist_ok=True)
                pipe = _ConfigPipe()
                command = [str(self.engine), "contribute", "-config", pipe.name, "-base-dir", str(self.root / "data"),
                           "-delete-unused-models-after", "20000"]
                cacert = self.engine.parent / "cacert.pem"
                if cacert.is_file():
                    command += ["-cacerts", str(cacert)]
                try:
                    process = subprocess.Popen(command, cwd=str(self.root), stdin=subprocess.PIPE,
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except Exception:
                    pipe.close()
                    raise
            self.process = process
            self.execution = "remote" if remote is not None else "local"
            self.session_start = (uuid.uuid4().hex, int(time.time()), time.monotonic())
            self.host_metrics = ComputeMetrics(remote=remote, run_id=self.session_start[0], idle_timeout=5)
            self.phase, self.message = "starting", "正在连接官方服务器，首次运行可能需要下载模型及调校显卡。"
            self.lines, self.uploaded = [], 0
            self.training_uploads = self.rating_uploads = self.training_rows = 0
            self.started = self.completed = 0
            self.performance = self.download = self.model_name = None
            self.boards = ContributionBoards()
            if pipe is not None:
                threading.Thread(target=self._feed, args=(pipe, content, process), daemon=True).start()
            self._reader = threading.Thread(target=self._read, args=(process, username.strip(), password), daemon=True)
            self._reader.start()

    def _feed(self, pipe, content, process):
        try:
            pipe.send(content, process)
        except OSError as exc:
            with self.lock:
                if self.process is process:
                    self.lines.append(str(exc)[:400])
                    self.message = "训练引擎读取配置失败。"
            if process.poll() is None:
                process.terminate()

    def _read(self, process, username, password):
        code = -1
        response_status = None
        response_body = []
        reading_body = False
        last_failure = None
        denied = False

        def finish_response():
            nonlocal response_status, response_body, reading_body, last_failure
            if response_status is None:
                return
            message, logs = _http_failure(response_status, response_body)
            last_failure = message
            with self.lock:
                if self.process is process:
                    self.lines.extend(logs)
                    self.lines = self.lines[-MAX_LOG_LINES:]
                    if self.phase != "stopping":
                        self.message = message
            response_status = None
            response_body = []
            reading_body = False

        try:
            for raw in iter(process.stdout.readline, b""):
                line = ANSI_ESCAPE.sub("", raw.decode("utf-8", errors="replace")).strip()
                if VERSION_DENIED in line.lower():
                    if not denied:
                        denied = True
                        response_status = 400
                        response_body = [line]
                        finish_response()
                        try:
                            process.stdin.write(b"forcequit\n")
                            process.stdin.flush()
                        except (OSError, ValueError):
                            pass
                        threading.Thread(target=self._ensure_stopped, args=(process,), daemon=True).start()
                    continue
                if denied:
                    continue
                if not line:
                    if reading_body:
                        finish_response()
                    continue
                status_match = HTTP_STATUS.fullmatch(line)
                if status_match:
                    finish_response()
                    response_status = int(status_match[1])
                    reading_body = False
                    continue
                if response_status is not None:
                    if line.startswith("Header:"):
                        continue
                    if line == "Body:":
                        reading_body = True
                        continue
                    if reading_body:
                        response_body.append(line)
                        if line.startswith("{") or line.startswith("["):
                            finish_response()
                        continue
                    finish_response()
                if line.startswith("{"):
                    with self.lock:
                        if self.process is not process:
                            break
                        accepted = self.boards.accept(line)
                    if accepted:
                        continue  # Raw board JSON is not a user-visible log line.
                connected = "Connected to " in line
                completion = re.search(r"\bFinished game \d+ \((training|rating)\), (uploaded|skipping uploading) sgf ", line)
                uploaded = completion is not None and completion[2] == "uploaded"
                finished = completion is not None
                kind = completion[1] if finished else None
                row_count = re.search(r" \(([0-9]{1,10}) rows\)$", line) if uploaded and kind == "training" else None
                rows = int(row_count[1]) if row_count else None
                sgf_line = line if finished else ""
                started = bool(re.search(r"\bStarting game \d+ \((training|rating)\)", line))
                tuning = "Performing autotuning" in line or "Beginning GPU tuning" in line
                download = DOWNLOAD_PROGRESS.search(line)
                performance = PERFORMANCE.search(line)
                checking = line.endswith("Testing loaded net")
                checked = "Testing loaded net okay" in line or "Loaded new neural net " in line
                # Do not return secrets even if a nonstandard selected executable echoes its config.
                for secret in (password, _quoted(password)[1:-1], username, _quoted(username)[1:-1]):
                    if secret:
                        line = line.replace(secret, "***")
                # Official contribute.cpp prints the engine's model name(s) on this exact start log.
                # Use the already-redacted line; a matched secret becomes '*' and cannot enter modelName.
                model = START_MODEL.search(line) if started else None
                with self.lock:
                    if self.process is not process:
                        break
                    self.lines.append(line[:500])
                    self.lines = self.lines[-MAX_LOG_LINES:]
                    if connected and self.phase != "stopping":
                        self.phase, self.message = "running", "已连接官方服务器，正在等待训练任务或运行自我对弈。"
                    if download:
                        received, size = map(int, download.groups())
                        if 0 <= received <= size and size:
                            self.download = {"received": received, "total": size}
                            if not self.started and self.phase != "stopping":
                                self.message = "正在下载服务器指定的模型。"
                    if performance:
                        seconds, moves, move_rate, nn_evals, nn_rate = performance.groups()
                        self.performance = {"seconds": float(seconds), "moves": int(moves),
                                            "movesPerSecond": float(move_rate), "nnEvals": int(nn_evals),
                                            "nnEvalsPerSecond": float(nn_rate)}
                    if self.phase != "stopping" and not self.started:
                        if tuning:
                            self.message = "正在调校显卡，首次运行可能需要数分钟。"
                        if checking:
                            self.download = None
                            self.message = "正在进行模型自检；核显可能需要数分钟。"
                        if checked:
                            self.message = "模型已通过自检，正在准备开局。"
                    if started:
                        last_failure = None
                        self.started += 1
                        self.model_name = model[2] if model else None
                        if self.phase != "stopping":
                            self.phase, self.message = "running", "正在生成自我对弈数据，完成后由官方客户端上传。"
                    if finished:
                        self.completed += 1
                        self.boards.finish_from_log(sgf_line, uploaded, kind, rows)
                    if uploaded:
                        self.uploaded += 1
                        if kind == "training":
                            self.training_uploads += 1
                            self.training_rows += rows or 0
                        else:
                            self.rating_uploads += 1
                        if self.phase != "stopping":
                            label = "训练数据" if kind == "training" else "评级对局"
                            self.message = f"{label}已上传；可在官方贡献页面查看账号记录。"
            code = process.wait()
        except (OSError, ValueError):
            pass
        finally:
            finish_response()
            if process.stdout:
                process.stdout.close()
            if process.stdin:
                process.stdin.close()
        with self.lock:
            if self.process is process:
                was_stopping = self.phase == "stopping"
                self.process = None
                self.boards.stop_live()
                if (code == 0 and not denied) or was_stopping:
                    self.phase, self.message = "stopped", "训练已停止。"
                else:
                    self.phase = "error"
                    self.message = last_failure or f"训练进程已退出（代码 {code}），请查看下方日志。"
                if self.host_metrics:
                    self.host_metrics.close(wait=False)
                    self.host_metrics = None
                self._save_session()

    def stop(self, force=False):
        with self.lock:
            process = self.process
            if not process or process.poll() is not None:
                return
            self.phase = "stopping"
            self.message = "正在立即停止，未完成对局不会上传。" if force else "正在完成当前对局并上传；需要时可立即停止。"
            try:
                process.stdin.write(b"forcequit\n" if force else b"quit\n")
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                if force and process.poll() is None:
                    process.terminate()
        if force:
            threading.Thread(target=self._ensure_stopped, args=(process,), daemon=True).start()

    @staticmethod
    def _ensure_stopped(process):
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

    def close(self):
        self.stop(force=True)
        with self.lock:
            process, reader = self.process, self._reader
            if self.host_metrics:
                self.host_metrics.close(wait=False)
        if process and process.poll() is None:
            try:
                process.wait(timeout=9)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1)
