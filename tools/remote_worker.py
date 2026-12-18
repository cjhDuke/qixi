#!/usr/bin/env python3
"""Fixed, SSH-only remote Qixi worker. Install on a trusted Linux compute host."""
import base64
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))
MAX_FRAME = 4_000_000
MFD_CLOEXEC = getattr(os, "MFD_CLOEXEC", 0x0001)
_KATAGO_ENVIRONMENTS = {}
_KATAGO_VARIANTS = {}
_PREINSTALLED_PROFILE = re.compile(r"[a-f0-9]{24}\Z", re.ASCII)
_ANALYSIS_VERSION = (1, 16, 3)


def _libc_memfd_create(name):
    """Conda/older-glibc CPython builds may not export os.memfd_create."""
    import ctypes
    for library in (None, "libc.so.6"):
        try:
            libc = ctypes.CDLL(library, use_errno=True)
            create = libc.memfd_create
        except (OSError, AttributeError, TypeError, ValueError):
            continue
        create.argtypes = [ctypes.c_char_p, ctypes.c_uint]
        create.restype = ctypes.c_int
        fd = create(name.encode("utf-8"), MFD_CLOEXEC)
        if fd < 0:
            number = ctypes.get_errno()
            raise OSError(number, os.strerror(number))
        return fd
    raise OSError(errno.ENOSYS, "libc 不提供 memfd_create")


def memfd_create(name):
    """Create an anonymous file even when this Python omits the os wrapper."""
    native = getattr(os, "memfd_create", None)
    if native is not None:
        return native(name, MFD_CLOEXEC)
    return _libc_memfd_create(name)


def memfd_available():
    try:
        fd = memfd_create("qixi-memfd-check")
    except (OSError, AttributeError, TypeError, ValueError):
        return False
    os.close(fd)
    return True


def read_frame(limit=MAX_FRAME):
    line = sys.stdin.buffer.readline(limit + 1)
    if not line:
        return None
    if len(line) > limit:
        raise ValueError("请求过大")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("请求格式无效")
    return value


def read_exec_frame(limit=1024):
    # Do not read ahead: after exec, KataGo must receive any following query bytes.
    data = bytearray()
    while len(data) <= limit:
        byte = os.read(sys.stdin.fileno(), 1)
        if not byte:
            break
        data.extend(byte)
        if byte == b"\n":
            break
    if not data or len(data) > limit or data[-1:] != b"\n":
        raise ValueError("请求格式无效")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("请求格式无效")
    return value


def emit(obj):
    print(json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":")), flush=True)


def model_sha256(stream):
    # hashlib.file_digest is unavailable in Python 3.10 on many Linux hosts.
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _is_appimage(path):
    """AppImage files are ELF executables with an AI\\x01/AI\\x02 marker."""
    try:
        with open(path, "rb") as stream:
            header = stream.read(11)
    except OSError:
        return False
    return header[:4] == b"\x7fELF" and header[8:11] in (b"AI\x01", b"AI\x02")


def _appimage_launcher(root):
    for candidate in (root / "AppRun", root / "usr/bin/katago", root / "usr/bin/AppRun"):
        if candidate.is_file():
            return candidate
    for name in ("AppRun", "katago"):
        for candidate in root.rglob(name):
            if candidate.is_file():
                return candidate
    return None


def _appimage_key(source):
    info = source.stat()
    value = f"{source}|{info.st_size}|{info.st_mtime_ns}|{getattr(info, 'st_ino', 0)}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def _extract_appimage(source, managed=None):
    """Run an AppImage without FUSE by extracting its embedded squashfs once."""
    managed = managed or Path.home() / ".qixi" / "managed"
    managed.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = _appimage_key(source)
    target = managed / ("appimage-" + key)
    ready = target / ".qixi-ready"
    cached = target / "squashfs-root"
    if ready.is_file() and cached.is_dir():
        launcher = _appimage_launcher(cached)
        if launcher is not None:
            return str(launcher)
    work = Path(tempfile.mkdtemp(prefix="appimage-", dir=str(managed)))
    result = subprocess.run([str(source), "--appimage-extract"], cwd=str(work),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=90, check=False)
    root = work / "squashfs-root"
    output = result.stdout.decode("utf-8", "replace").strip()
    if result.returncode or not root.is_dir():
        raise RuntimeError("AppImage 免 FUSE 解包失败：" + (output[-300:] or "无法读取解包结果"))
    launcher = _appimage_launcher(root)
    if launcher is None:
        raise RuntimeError("AppImage 解包后未找到可执行入口。")
    relative = launcher.relative_to(root)
    os.chmod(launcher, 0o755)
    if target.exists():
        target = managed / ("appimage-" + key + "-" + uuid.uuid4().hex[:8])
    work.rename(target)
    with (target / ".qixi-ready").open("w", encoding="ascii") as marker:
        marker.write(key + "\n")
    return str(target / "squashfs-root" / relative)


def _resolve_appimage(path, managed=None, env=None):
    """Prefer a direct AppImage run, then fall back to a no-FUSE extraction."""
    source = Path(path).resolve()
    if not _is_appimage(source):
        return path
    try:
        result = subprocess.run([str(source), "version"], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=15, check=False, env=env)
        output = result.stdout.decode("utf-8", "replace")
        if result.returncode == 0 and "katago" in output.lower():
            return path
        lower = output.lower()
        if not any(word in lower for word in ("fuse", "appimage", "squashfs", "mount")):
            return path
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        return _extract_appimage(source, managed)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("AppImage 免 FUSE 解包失败：" + str(exc)) from None


def _support_file(exe, name):
    folder = Path(exe).resolve().parent
    candidates = [folder / name, folder / "usr/bin" / name, folder / "usr/share" / name]
    current = folder
    for _ in range(3):
        current = current.parent
        candidates.append(current / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for parent in folder.parents:
        if parent.name == "squashfs-root":
            for candidate in parent.rglob(name):
                if candidate.is_file():
                    return candidate
            break
    return None


def _analysis_environment(executable):
    """Use a managed CUDA runtime only for the engine it was installed with."""
    folder = Path(executable).resolve().parent
    managed = (Path.home() / ".qixi" / "managed").resolve()
    libraries = folder / "runtime" / "lib"
    if (folder.parent != managed or not folder.name.startswith("katago-analysis-")
            or not (folder / ".qixi-ready").is_file() or not libraries.is_dir()):
        return None
    env = os.environ.copy()
    previous = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = str(libraries) + ((":" + previous) if previous else "")
    return env


def _autodl_data():
    home = Path.home()
    data = home / "work/data"
    if (home / "autodl-tmp").is_dir() or (data / "bins/CUDA").is_file():
        return data
    return None


# Official v1.18.2 Linux CUDA 13.2 release. The image build reports the same
# version but its Git revision is rejected by the distributed training server.
CONTRIBUTION_REVISION = "fd0723fdbc0e9d82cf269c9630af8c27c57c07c4"
CONTRIBUTION_SHA256 = "4645f1d09ede880c4c680601fdba91da1e24b4db6edb56bd4b7fad0352c184f3"


def _image_contribution():
    managed = Path.home() / ".qixi/managed"
    for folder in sorted(managed.glob("katago-contribution-cuda132-*"), reverse=True):
        engine = folder / "katago"
        if not (folder / ".qixi-ready").is_file() or not engine.is_file():
            continue
        with engine.open("rb") as stream:
            if model_sha256(stream) != CONTRIBUTION_SHA256:
                continue
        exe = _resolve_appimage(str(engine), managed=folder)
        result = subprocess.run([exe, "version"], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=15, check=False)
        output = result.stdout.decode("utf-8", "replace")
        if (result.returncode or "Git revision: " + CONTRIBUTION_REVISION not in output
                or "Using CUDA backend" not in output or "support contributing" not in output):
            raise RuntimeError("官方贡献引擎构建或运行环境不匹配，请检查显卡驱动。")
        return exe
    raise FileNotFoundError("请在远程算力中补齐官方贡献引擎。")


def katago(mode):
    data = _autodl_data()
    if data:
        if mode == "contribution":
            return _image_contribution()
        engine = data / "bins/CUDA"
        if not engine.is_file() or not os.access(engine, os.X_OK):
            raise FileNotFoundError("请使用 AutoDL 的 lightvector/KataGo 1.18.2 镜像")
        return str(engine)
    name = "katago-contribute" if mode == "contribution" else "katago-analysis"
    managed = Path.home() / ".qixi" / "managed"
    kind = "contribution" if mode == "contribution" else "analysis"
    downloaded = sorted(managed.glob("katago-" + kind + "-*"),
                        key=lambda folder: tuple(folder.name.rsplit("-", 2)[-2:]), reverse=True)
    downloaded = [folder / "katago" for folder in downloaded
                  if folder.is_dir() and (folder / ".qixi-ready").is_file()]
    explicit = (ROOT / "bin" / name, Path.home() / "qixi" / "bin" / name)
    if mode == "contribution":
        candidates = [
            *((path, "explicit") for path in explicit),
            *((path, "preinstalled") for path in _preinstalled_executables()),
            *((path, "managed") for path in downloaded),
            ((shutil.which("katago"), "path"),),
        ]
        result = _select_contribution_executable(candidates)
    else:
        candidates = (*downloaded, *explicit, *_preinstalled_executables())
        result = next((str(path) for path in candidates
                       if path.is_file() and os.access(path, os.X_OK)), None)
        result = result or shutil.which("katago")
    if not result:
        raise FileNotFoundError("未安装 KataGo 引擎")
    env = _analysis_environment(result) if mode == "analysis" else None
    resolved = _resolve_appimage(result, env=env) if env is not None else _resolve_appimage(result)
    if env is not None:
        _KATAGO_ENVIRONMENTS[resolved] = env
    if mode == "analysis":
        match = re.fullmatch(r"katago-analysis-(opencl|cuda121|cuda125|cuda128|cuda121managed|cuda128managed|cuda121partial|cuda128partial)-[a-f0-9]{16}-[a-f0-9]{8}",
                             Path(result).parent.name)
        if match:
            _KATAGO_VARIANTS[resolved] = match.group(1)
    return resolved


def _version_tuple(value):
    match = re.search(r"(?m)^KataGo\s+v?(\d+)\.(\d+)\.(\d+)(?:\s|$)", str(value or ""))
    return tuple(map(int, match.groups())) if match else ()


def _version_text(value):
    match = re.search(r"(?m)^KataGo\s+(v\d+\.\d+\.\d+)(?:\s|$)", str(value or ""))
    return match.group(1) if match else ""


def _select_contribution_executable(candidates):
    """Choose an official contributing build whose backend matches the visible GPU."""
    prepared = []
    for item in candidates:
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        path, provider = item
        if not path:
            continue
        path = Path(path)
        if path.is_file() and os.access(path, os.X_OK):
            prepared.append((path, provider))
    if not prepared:
        return None

    gpu_names = _nvidia_gpu_names()
    vendor = "nvidia" if gpu_names else _gpu_vendor()
    backend_priority = (
        {"cuda": 4, "rocm": 1, "opencl": 0}
        if vendor == "nvidia" else
        {"rocm": 4, "opencl": 1, "cuda": 0}
        if vendor == "amd" else
        {"cuda": 2, "rocm": 2, "opencl": 2}
    )
    provider_priority = {"explicit": 3, "preinstalled": 2, "managed": 1, "path": 0}
    working = []
    for path, provider in prepared:
        try:
            resolved = _resolve_appimage(path)
            result = subprocess.run([str(resolved), "version"], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired, RuntimeError):
            continue
        output = result.stdout.decode("utf-8", "replace")
        version = _version_tuple(output)
        if (result.returncode or version < (1, 18, 0)
                or "support contributing" not in output.lower()):
            continue
        backend = _preinstalled_backend(resolved, output)
        working.append((backend_priority.get(backend, -1), provider_priority.get(provider, 0),
                        version, str(path), str(resolved)))
    if working:
        return max(working)[-1]
    return str(prepared[0][0])


def _nvidia_gpu_names():
    """Return only devices that the NVIDIA driver can actually enumerate."""
    executable = shutil.which("nvidia-smi")
    if not executable:
        return []
    commands = (
        [executable, "--query-gpu=name", "--format=csv,noheader"],
        [executable, "-L"],
    )
    for command in commands:
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=6, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode:
            continue
        output = result.stdout[:32768].decode("utf-8", "replace")
        if "no devices" in output.lower():
            continue
        names = []
        for line in output.splitlines():
            name = line.strip()
            if name.lower().startswith("gpu "):
                if ":" in name:
                    name = name.split(":", 1)[1].strip()
                name = re.sub(r"\s+\(UUID:.*\)\s*$", "", name, flags=re.IGNORECASE)
            if name and name not in names:
                names.append(name)
        if names:
            return names[:16]
    return []


def _analysis_threads(gpu_name):
    """Use a conservative single-analysis profile for the small Qixi network."""
    name = str(gpu_name or "").upper()
    if any(model in name for model in ("B200", "H200", "H100", "A100", "5090")):
        return 32
    if any(model in name for model in ("4090", "4080", "3090", "3080")):
        return 24
    if any(model in name for model in ("A10", "A6000", "L40", "L4", "2080", "2070")):
        return 16
    return 8


def _preinstalled_backend(path, output):
    marker = (str(path) + "\n" + str(output or "")).lower()
    if any(value in marker for value in ("cuda", "cudnn", "libcublas")):
        return "cuda"
    if any(value in marker for value in ("rocm", "hip", "libamd")):
        return "rocm"
    if "opencl" in marker:
        return "opencl"
    return ""


def _bounded_files(folder, endings, *, limit=64, depth=2):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    result = []
    base_depth = len(folder.parts)
    try:
        for root, folders, files in os.walk(folder, followlinks=False):
            current = Path(root)
            if len(current.parts) - base_depth >= depth:
                folders[:] = []
            folders.sort()
            for name in sorted(files):
                path = current / name
                if path.is_file() and name.lower().endswith(endings):
                    result.append(path)
                    if len(result) >= limit:
                        return result
    except OSError:
        return result
    return result


def _preinstalled_executables():
    home = Path.home()
    direct = (
        home / "qixi/bin/katago-analysis",
        home / "qixi/bin/katago",
        home / "work/data/bins/katago",
        home / "work/data/bins/CUDA",
        home / "work/data/bins/cuda",
        home / "katago/katago",
        home / "KataGo/katago",
        shutil.which("katago"),
    )
    result = []
    for item in direct:
        if not item:
            continue
        path = Path(item)
        if path.is_file() and os.access(path, os.X_OK) and path not in result:
            result.append(path)
        elif path.is_dir():
            for candidate in _bounded_files(path, ("katago", "cuda"), limit=8, depth=3):
                if os.access(candidate, os.X_OK) and candidate not in result:
                    result.append(candidate)
    for folder in (home / "work/data/bins", home / "katago/bin", home / "KataGo/bin"):
        for candidate in _bounded_files(folder, ("katago", "cuda"), limit=8, depth=2):
            if os.access(candidate, os.X_OK) and candidate not in result:
                result.append(candidate)
    return result[:12]


def _preinstalled_configs():
    home = Path.home()
    direct = (
        home / "work/data/configs/default_gtp.cfg",
        home / "work/data/configs/default_analysis.cfg",
        home / "work/data/configs/analysis.cfg",
        home / "qixi/configs/default_gtp.cfg",
    )
    result = [path for path in direct if path.is_file()]
    for path in _bounded_files(home / "work/data/configs", (".cfg",), limit=32, depth=2):
        if path not in result:
            result.append(path)
    return result[:32]


def _preinstalled_models():
    home = Path.home()
    direct = tuple((home / "work/data/weights").glob("*.bin")) + tuple(
        (home / "work/data/weights").glob("*.bin.gz"))
    result = [path for path in direct if path.is_file()]
    for path in _bounded_files(home / "work/data/weights", (".bin", ".bin.gz"), limit=32, depth=2):
        if path not in result:
            result.append(path)
    return result[:32]


def _referenced_score(path, script):
    name = path.name.lower()
    absolute = str(path).lower()
    return (100 if absolute in script else 0) + (30 if name in script else 0)


def _preinstalled_profile(gpu_names=None):
    """Discover the image's KataGo without accepting paths from the UI."""
    data = _autodl_data()
    if data:
        engine = data / "bins/CUDA"
        config = data / "configs/default_gtp.cfg"
        model = data / "weights/b11c768nbttf.bin.gz"
        if not all(path.is_file() for path in (engine, config, model)):
            return None
        executables, configs, models = [engine], [config], [model]
    else:
        executables = _preinstalled_executables()
        if not executables:
            return None
        configs = _preinstalled_configs()
        models = _preinstalled_models()
        if not configs or not models:
            return None
        try:
            script = (Path.home() / "ssh.sh").read_text(encoding="utf-8", errors="replace")[:65536].lower()
        except OSError:
            script = ""
        configs.sort(key=lambda path: (_referenced_score(path, script),
                                       path.name != "default_gtp.cfg", -len(str(path))), reverse=True)
        models.sort(key=lambda path: (_referenced_score(path, script), path.stat().st_mtime_ns),
                    reverse=True)
    output = ""
    executable = None
    for candidate in executables:
        try:
            result = subprocess.run([str(candidate), "version"], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=12, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        text = result.stdout.decode("utf-8", "replace")
        version = _version_tuple(text)
        if data and (version != (1, 18, 2) or "Using CUDA backend" not in text):
            return None
        if result.returncode == 0 and version >= _ANALYSIS_VERSION:
            executable, output = candidate.resolve(), text
            break
    if executable is None:
        return None
    config = configs[0].resolve()
    model = models[0].resolve()
    if gpu_names is None:
        gpu_names = _nvidia_gpu_names()
    backend = _preinstalled_backend(executable, output)
    if gpu_names and not backend:
        return None
    model_hash = ""
    if gpu_names:
        try:
            with model.open("rb") as stream:
                model_hash = model_sha256(stream)
        except OSError:
            return None
    identity = []
    for path in (executable, config, model):
        info = path.stat()
        identity.append(f"{path}|{info.st_size}|{info.st_mtime_ns}")
    identity.append(model_hash)
    profile_id = hashlib.sha256("\n".join(identity).encode("utf-8")).hexdigest()[:24] if model_hash else ""
    return {
        "id": profile_id,
        "executable": str(executable),
        "config": str(config),
        "model": str(model),
        "version": _version_text(output),
        "modelSha256": model_hash,
        "backend": backend,
        "gpuName": gpu_names[0] if gpu_names else "",
        "suggestedThreads": _analysis_threads(gpu_names[0] if gpu_names else ""),
        "gpuReady": bool(gpu_names and model_hash and profile_id),
    }


def analysis_preinstalled(custom=False):
    """Run a fingerprint-checked engine that was already installed by the host image."""
    from remote_compute import safe_model_filename

    payload = read_exec_frame()
    profile_id = payload.get("profileId")
    if type(profile_id) is not str or not _PREINSTALLED_PROFILE.fullmatch(profile_id):
        raise ValueError("预装 KataGo 配置标识无效")
    profile = _preinstalled_profile()
    if not profile or not profile["gpuReady"] or profile["id"] != profile_id:
        raise ValueError("预装 KataGo 配置已变化或当前没有可用 GPU，请重新检查远程环境")
    if custom:
        name, digest = payload.get("file"), payload.get("sha256")
        if (not safe_model_filename(name, (".bin", ".bin.gz")) or type(digest) is not str
                or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("围棋权重标识无效")
        folder = APP / "models" / "katago" / "custom"
        net = folder / name
        if net.is_symlink() or net.resolve().parent != folder.resolve() or not net.is_file():
            raise ValueError("围棋权重路径无效")
        with net.open("rb") as stream:
            if model_sha256(stream) != digest:
                raise ValueError("围棋分析权重哈希不匹配")
    else:
        net = Path(profile["model"])
    threads = profile["suggestedThreads"]
    override = (f"homeDataDir={ROOT / 'cache'},numAnalysisThreads=1,"
                f"numSearchThreads={threads},nnMaxBatchSize={max(8, threads)}")
    os.chdir(ROOT)
    exe = profile["executable"]
    args = [exe, "analysis", "-config", profile["config"], "-model", str(net),
            "-override-config", override]
    os.execv(exe, args)


def analysis(custom=False):
    from setup_katago import NETWORK, VERSION
    from remote_compute import safe_model_filename

    if custom:
        payload = read_exec_frame()
        name, digest = payload.get("file"), payload.get("sha256")
        if (not safe_model_filename(name, (".bin", ".bin.gz")) or not isinstance(digest, str)
                or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("围棋权重标识无效")
        folder = APP / "models" / "katago" / "custom"
        net = folder / name
        if net.is_symlink() or net.resolve().parent != folder.resolve():
            raise ValueError("围棋权重路径无效")
    else:
        net = APP / "models" / "katago" / NETWORK
        digest = "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"
    if not net.is_file():
        raise FileNotFoundError("缺少围棋分析权重")
    with net.open("rb") as stream:
        if model_sha256(stream) != digest:
            raise ValueError("围棋分析权重哈希不匹配")
    os.chdir(ROOT)
    exe = katago("analysis")
    env = _KATAGO_ENVIRONMENTS.get(exe)
    version = subprocess.run([exe, "version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             check=False, timeout=12, env=env)
    if version.returncode or not re.search(rb"(?m)^KataGo " + re.escape(VERSION.encode("ascii")) + rb"(?:\s|$)", version.stdout):
        raise ValueError("围棋分析引擎版本与棋谱标识不匹配")
    args = [exe, "analysis", "-config", str(APP / "go_analysis.cfg"),
            "-model", str(net), "-override-config", "homeDataDir=cache"]
    if env is None:
        os.execv(exe, args)
    else:
        os.execve(exe, args, env)


def _control(callback, disconnected, heartbeat=None):
    try:
        for line in iter(lambda: sys.stdin.buffer.readline(80), b""):
            if heartbeat is not None and line.strip() == b"ping":
                heartbeat.set()
            elif line.strip() in (b"quit", b"forcequit"):
                callback(line.strip())
    finally:
        disconnected()


def contribution():
    # Linux anonymous file descriptor: credentials are never passed on argv or persisted.
    # This is distinct from stdin so KataGo still accepts quit/forcequit on stdin.
    init = read_frame(12000) or {}
    config = base64.b64decode(init["config"], validate=True)
    if len(config) > 8192 or not config.startswith(b"serverUrl = https://katagotraining.org/\n"):
        raise ValueError("官方贡献配置无效")
    base = ROOT / "contribution-data"
    base.mkdir(mode=0o700, exist_ok=True)
    exe = katago("contribution")
    fd = memfd_create("qixi-katago-config")
    command = [exe, "contribute", "-config", f"/proc/self/fd/{fd}", "-base-dir", str(base),
               "-delete-unused-models-after", "20000"]
    cert = _support_file(exe, "cacert.pem")
    if cert is not None:
        command += ["-cacerts", str(cert)]
    try:
        os.write(fd, config)
        os.lseek(fd, 0, os.SEEK_SET)
        process = subprocess.Popen(command, cwd=base, stdin=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, pass_fds=(fd,))
    finally:
        os.close(fd)

    def send(message):
        try:
            process.stdin.write(message + b"\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def lost():
        send(b"forcequit")
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()

    reader = threading.Thread(target=_control, args=(send, lost), daemon=True)
    reader.start()
    try:
        code = process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    sys.stdout.flush()
    sys.stderr.flush()
    # A daemon may be blocked reading the SSH stdin pipe during interpreter shutdown.
    os._exit(code if 0 <= code < 256 else 1)


def compute_device():
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


def _training_triton_available():
    """Compile one small kernel before enabling the full Triton training path."""
    try:
        import torch
        import triton  # noqa: F401
        import triton_fcn
        value = torch.zeros(
            (1, 16, 8, 8), dtype=torch.float16, device="cuda",
        ).contiguous(memory_format=torch.channels_last)
        mask = torch.ones(
            (1, 1, 8, 8), dtype=torch.float16, device="cuda",
        )
        triton_fcn.activate(value, mask)
        torch.cuda.synchronize()
        return True
    except Exception:
        return False


def _configure_training_runtime():
    """Use the same CUDA training defaults as the Windows desktop launcher."""
    if compute_device() != "cuda":
        return
    import torch
    torch.set_num_threads(1)
    if os.environ.get("QIXI_TRITON") is not None:
        return
    if _training_triton_available():
        os.environ["QIXI_TRITON"] = "1"


def _training_seed(payload):
    from training import RATING_MAX, RATING_MIN

    seed = payload.get("seed")
    builtin = payload.get("builtinSeed")
    if builtin is not None:
        if seed is not None or type(builtin) is not int or not 1 <= builtin <= 99999:
            raise ValueError("起始模型来源无效")
        folder = (APP / "models" / "gomoku-checkpoints").resolve()
        candidate = folder / f"round-{builtin:05d}.pt"
        if candidate.is_symlink() or not candidate.is_file() or candidate.resolve().parent != folder:
            raise ValueError("远端缺少所选内置模型，请更新 ~/qixi")
        name = payload.get("seedName") or f"内置第 {builtin} 轮"
        if (not isinstance(name, str) or not name or not name.isprintable()
                or len(name) > 300 or "/" in name or "\\" in name):
            raise ValueError("起始模型名称无效")
        rating = payload.get("seedRating")
        if rating is not None and (type(rating) is not int or not RATING_MIN <= rating <= RATING_MAX):
            raise ValueError("起始模型评分无效")
        return candidate, name, rating
    if seed is None:
        if "seedName" in payload or "seedRating" in payload:
            raise ValueError("起始模型参数不完整")
        return None, None, None
    if (not isinstance(seed, str) or not seed or len(seed) > 300
            or "\x00" in seed or "\\" in seed or Path(seed).is_absolute()):
        raise ValueError("起始模型路径无效")
    candidate = ROOT / seed
    folder = (ROOT / "app" / "models" / "gomoku-custom").resolve()
    try:
        path = candidate.resolve(strict=True)
    except OSError:
        raise ValueError("找不到起始模型") from None
    if (candidate.is_symlink() or path.parent != folder
            or path.suffix.lower() != ".pt" or not path.is_file()):
        raise ValueError("起始模型路径无效")
    name = payload.get("seedName")
    if name is None:
        name = path.name
    if (not isinstance(name, str) or not name or not name.isprintable()
            or len(name) > 300 or "/" in name or "\\" in name):
        raise ValueError("起始模型名称无效")
    rating = payload.get("seedRating")
    if rating is not None and (type(rating) is not int or not RATING_MIN <= rating <= RATING_MAX):
        raise ValueError("起始模型评分无效")
    return path, name, rating


def _mixed_training():
    """True only when this checkout ships the multi-size profile and training loop."""
    try:
        from training_profile import PROFILE_ID, TRAINING_SIZES
    except ImportError:
        return False
    return (PROFILE_ID == "gomoku-mixed-v1"
            and tuple(TRAINING_SIZES) == (9, 10, 11, 12, 13, 14, 15))


def _continuous_training():
    try:
        from training_profile import CONTINUOUS_ID, TRAINING_SIZES
        import training_continuous
    except ImportError:
        return False
    return (CONTINUOUS_ID == "gomoku-continuous-v1"
            and tuple(TRAINING_SIZES) == (9, 10, 11, 12, 13, 14, 15)
            and callable(getattr(training_continuous, "run_session", None)))


def _watch_training_connection(heartbeat, expired, timeout=90):
    # 旧客户端不发心跳。首次收到 ping 后才启用超时保护。
    heartbeat.wait()
    while True:
        heartbeat.clear()
        if not heartbeat.wait(timeout):
            expired()
            return


def training():
    from training import BOARD_SIZES, DEFAULT_BOARD_SIZE, Training

    payload = read_frame(4096) or {}
    rounds = payload.get("rounds")
    if type(rounds) is not int or not 1 <= rounds <= 20:
        raise ValueError("训练轮数无效")
    profile_id = payload.get("profileId")
    sizes = None
    random_seed = None
    if profile_id is None:
        board_size = payload.get("boardSize", DEFAULT_BOARD_SIZE)
        if type(board_size) is not int or board_size not in BOARD_SIZES:
            raise ValueError("训练棋盘尺寸无效")
    else:
        from remote_compute import (CONTINUOUS_PROFILE_ID, MIXED_PROFILE_ID,
                                    CONTINUOUS_ROUNDS_MIN, CONTINUOUS_ROUNDS_STEP,
                                    normalize_simulation_visits, normalize_training_sizes)
        if profile_id not in (MIXED_PROFILE_ID, CONTINUOUS_PROFILE_ID):
            raise ValueError("训练方案无效")
        if profile_id == CONTINUOUS_PROFILE_ID and (
                rounds < CONTINUOUS_ROUNDS_MIN or rounds % CONTINUOUS_ROUNDS_STEP):
            raise ValueError(
                f"连续混训轮数须为 {CONTINUOUS_ROUNDS_STEP} 的倍数"
                f"（{CONTINUOUS_ROUNDS_MIN}–20）")
        if profile_id == CONTINUOUS_PROFILE_ID and not _continuous_training():
            raise ValueError("远程工作端版本过旧，不支持连续混训，请更新 ~/qixi 后重试")
        if profile_id == MIXED_PROFILE_ID and not _mixed_training():
            raise ValueError("远程工作端版本过旧，不支持多路数混训，请更新 ~/qixi 后重试")
        sizes = normalize_training_sizes(payload.get("trainingSizes"))
        random_seed = payload.get("randomSeed")
        if random_seed is not None and (type(random_seed) is not int or not 0 <= random_seed < 2 ** 63):
            raise ValueError("训练随机种子无效")
        simulation_visits = normalize_simulation_visits(payload.get("simulationVisits"))
        board_size = None
    seed, seed_name, seed_rating = _training_seed(payload)
    draft = payload.get("draft") is True
    _configure_training_runtime()
    job = Training(output=APP / "runs" / "local-training", device=compute_device(),
                   manual_submit=draft, rng_seed=random_seed)
    if profile_id is None:
        job.start(rounds, seed, seed_name, seed_rating, board_size)
    else:
        job.start(rounds, seed, seed_name, seed_rating, None, profile_id=profile_id,
                  simulation_visits=simulation_visits)
    heartbeat = threading.Event()
    # 即使工作线程卡在已断开的 SSH 输出管道上，也能释放本进程的 GPU 资源。
    threading.Thread(target=_watch_training_connection,
                     args=(heartbeat, lambda: os._exit(1)), daemon=True).start()
    reader = threading.Thread(target=_control, args=(lambda _: job.stop(), job.stop, heartbeat), daemon=True)
    reader.start()
    previous = None
    while True:
        state = job.snapshot()
        if profile_id is not None:
            size = state.get("boardSize")
            if type(size) is not int or size not in sizes:
                job.stop()
                job.close()
                raise ValueError("训练棋盘尺寸无效")
            state = {**state, "profileId": state.get("profileId") or profile_id,
                     "trainingSizes": state.get("trainingSizes") or list(sizes)}
        if state != previous:
            try:
                emit(state)
            except BrokenPipeError:
                job.stop()
                job.close()
                # The disconnected client cannot read telemetry; cancel the job.
                os._exit(1)
            previous = state
        if state["phase"] in ("finished", "failed", "cancelled"):
            try:
                if draft and state["phase"] != "failed":
                    if state.get("reportError"):
                        raise ValueError("无法准备远程训练结果")
                    index = state.get("checkpointRound")
                    if index:
                        path = job.pending_weight
                        with path.open("rb") as source:
                            print(f"weight {index} {path.stat().st_size}", flush=True)
                            shutil.copyfileobj(source, sys.stdout.buffer)
                    print("done", flush=True)
            finally:
                job.close()
            sys.stdout.flush()
            os._exit(1 if state["phase"] == "failed" else 0)
        time.sleep(0.15)


def _model(file, sha):
    from az import load_net
    from remote_compute import safe_model_filename

    if (not safe_model_filename(file, (".pt",))
            or type(sha) is not str or not re.fullmatch(r"[a-f0-9]{64}", sha)):
        raise ValueError("权重标识无效")
    for name in ("gomoku-checkpoints", "gomoku", "gomoku-custom"):
        folder = APP / "models" / name
        path = folder / file
        if not path.is_symlink() and path.resolve().parent == folder.resolve() and path.is_file():
            with path.open("rb") as stream:
                if model_sha256(stream) == sha:
                    return load_net(path, compute_device())[0]
    raise FileNotFoundError("未找到哈希匹配的五子棋权重")


def _position(item, forbidden="off"):
    from rules import Position, normalize_forbidden
    board, turn = item
    if (not isinstance(board, list) or len(board) not in (81, 225)
            or any(type(x) is not int or x not in (-1, 0, 1) for x in board)
            or type(turn) is not int or turn not in (-1, 1)):
        raise ValueError("五子棋局面无效")
    return Position("gomoku", tuple(board), turn, forbidden=normalize_forbidden(forbidden))


def _node(node, depth, *, expand=True):
    from az import best
    if depth == 0 and expand:
        # Every root candidate is needed for ranking and visit shares.
        children = {p: _node(n, 1, expand=n.count > 0) for p, n in node.children.items()}
    elif expand and node.children and depth < 6:
        # Keep only the principal path under each candidate, sufficient for variation().
        point = best(node)
        child = node.children[point]
        children = {point: _node(child, depth + 1, expand=child.count > 0)}
    else:
        children = {}
    return [node.count, node.prior, max(-1, min(1, node.value)), children]


def gomoku():
    import numpy as np
    import torch
    from az import searches

    init = read_frame(1024) or {}
    net = _model(init.get("file"), init.get("sha256"))
    device = next(net.parameters()).device
    while True:
        req = read_frame()
        if req is None:
            return
        if req.get("type") == "search":
            positions, visits = req["positions"], req["visits"]
            max_time, exploration = req.get("maxTime", 0), req.get("exploration", 1.5)
            modes = req.get("forbidden", "off")
            if type(modes) is str:
                modes = [modes] * len(positions)
            if (not isinstance(positions, list) or len(positions) > 64
                    or type(visits) is not int or not 1 <= visits <= 100000
                    or type(max_time) not in (int, float) or not math.isfinite(max_time) or not 0 <= max_time <= 600
                    or type(exploration) not in (int, float) or not math.isfinite(exploration) or not 0.1 <= exploration <= 5
                    or not isinstance(modes, list) or len(modes) != len(positions)
                    or any(mode not in ("off", "black", "both", False) for mode in modes)):
                raise ValueError("五子棋搜索参数无效")
            result = searches(net, [_position(p, mode) for p, mode in zip(positions, modes)], visits,
                              max_time=max_time, exploration=exploration)
            emit({"protocol": 2, "forbidden": True, "roots": [_node(node, 0) for node in result]})
        elif req.get("type") == "predict":
            n = req["n"]
            if type(n) is not int or not 1 <= n <= 2048:
                raise ValueError("五子棋推理批量无效")
            bits = base64.b64decode(req["bits"], validate=True)
            if len(bits) != (n * 243 + 7) // 8:
                raise ValueError("五子棋推理棋盘数据无效")
            unpacked = np.unpackbits(np.frombuffer(bits, dtype=np.uint8), count=n * 243)
            with torch.inference_mode():
                planes = torch.from_numpy(unpacked.reshape(n, 3, 9, 9)).to(device=device, dtype=torch.float32)
                logits, values = net(planes)
            emit({"logits": logits.cpu().tolist(), "values": values.cpu().tolist()})
        else:
            raise ValueError("未知五子棋请求")


def _version_pair(value):
    match = re.match(r"\s*(\d+)(?:\.(\d+))?", str(value or ""))
    if not match:
        return ()
    return tuple(int(part) for part in match.groups() if part is not None)


def _cudnn_text(value):
    if isinstance(value, int) and value >= 10000:
        return f"{value // 10000}.{value // 100 % 100}.{value % 100}"
    if isinstance(value, int) and value >= 1000:
        return f"{value // 1000}.{value // 100 % 10}.{value % 100}"
    return str(value or "")


def _analysis_backend(cuda_version, cudnn_version):
    cuda = _version_pair(cuda_version)[:2]
    cudnn = str(cudnn_version).strip()
    if cuda == (12, 8) and cudnn == "9.8.0":
        return "cuda128"
    if cuda == (12, 5) and cudnn == "8.9.7":
        return "cuda125"
    if cuda == (12, 1) and cudnn == "8.9.7":
        return "cuda121"
    return ""


CHECK_KEYS = ("analysis", "gomoku", "training", "contribution")


def _check_selection(value):
    if value is None:
        return dict.fromkeys(CHECK_KEYS, True)
    if (not isinstance(value, dict) or set(value) != set(CHECK_KEYS)
            or any(type(item) is not bool for item in value.values())):
        raise ValueError("远程检查任务无效")
    return dict(value)


def _gpu_vendor():
    """Find a device without relying on a particular Python environment."""
    for command, vendor, marker in (
        ("nvidia-smi", "nvidia", "gpu"),
        ("rocminfo", "amd", "gfx"),
        ("lspci", "", ""),
    ):
        executable = shutil.which(command)
        if not executable:
            continue
        args = [executable, "-L"] if command == "nvidia-smi" else [executable]
        try:
            result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        output = result.stdout[:32768].decode("utf-8", "replace").lower()
        if result.returncode:
            continue
        if vendor and marker in output:
            return vendor
        if command == "lspci":
            for line in output.splitlines():
                if not any(word in line for word in ("vga", "3d controller", "display controller")):
                    continue
                if "nvidia" in line:
                    return "nvidia"
                if "amd" in line or "advanced micro devices" in line or "radeon" in line:
                    return "amd"
                if "intel" in line:
                    return "intel"
    return ""


def _system_analysis_backend():
    """Only recommend a CUDA package when system libraries and a device are visible."""
    import ctypes
    try:
        driver = ctypes.CDLL("libcuda.so.1")
        if driver.cuInit(0) != 0:
            return ""
        count = ctypes.c_int()
        if driver.cuDeviceGetCount(ctypes.byref(count)) != 0 or count.value < 1:
            return ""
        runtime = ctypes.CDLL("libcudart.so.12")
        version = ctypes.c_int()
        if runtime.cudaRuntimeGetVersion(ctypes.byref(version)) != 0:
            return ""
        cuda = f"{version.value // 1000}.{version.value % 1000 // 10}"
        for name in ("libcudnn.so.9", "libcudnn.so.8"):
            try:
                library = ctypes.CDLL(name)
                library.cudnnGetVersion.restype = ctypes.c_size_t
                backend = _analysis_backend(cuda, _cudnn_text(library.cudnnGetVersion()))
                if backend:
                    return backend
            except (OSError, AttributeError, TypeError, ValueError):
                continue
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    return ""


def _isolated_system_analysis_backend():
    """Do not load system CUDA/cuDNN into the process that later imports torch."""
    env = os.environ.copy()
    env["QIXI_REMOTE_PYTHON_LOCKED"] = "1"
    try:
        result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "analysis-probe"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15, check=False, env=env)
        backend = result.stdout.decode("ascii", "replace").strip()
        return backend if result.returncode == 0 and backend in {"cuda121", "cuda125", "cuda128"} else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _managed_cuda_backend():
    """Choose an isolated NVIDIA runtime using the driver and first visible GPU."""
    import ctypes
    try:
        driver = ctypes.CDLL("libcuda.so.1")
        count, version, device = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        major, minor = ctypes.c_int(), ctypes.c_int()
        if (driver.cuInit(0) or driver.cuDeviceGetCount(ctypes.byref(count)) or count.value < 1
                or driver.cuDriverGetVersion(ctypes.byref(version))
                or driver.cuDeviceGet(ctypes.byref(device), 0)
                or driver.cuDeviceGetAttribute(ctypes.byref(major), 75, device.value)
                or driver.cuDeviceGetAttribute(ctypes.byref(minor), 76, device.value)):
            return ""
        capability = (major.value, minor.value)
        supported_121 = {(5, 0), (6, 0), (6, 1), (7, 0), (7, 5), (8, 0), (8, 6), (8, 9), (9, 0)}
        if version.value >= 12010 and capability in supported_121:
            return "cuda121managed"
        if version.value >= 12080 and capability in {(10, 0), (12, 0)}:
            return "cuda128managed"
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    return ""


# An OpenCL loader alone does not imply that an available GPU exists. Run the
# vendor ICD in a separate process so a broken driver cannot take down checking.
_OPENCL_GPU_PROBE = r"""
import ctypes as c, re, sys
try:
    cl = c.CDLL("libOpenCL.so.1")
    cl.clGetPlatformIDs.argtypes = [c.c_uint, c.POINTER(c.c_void_p), c.POINTER(c.c_uint)]
    cl.clGetDeviceIDs.argtypes = [c.c_void_p, c.c_ulong, c.c_uint, c.POINTER(c.c_void_p), c.POINTER(c.c_uint)]
    cl.clGetDeviceInfo.argtypes = [c.c_void_p, c.c_uint, c.c_size_t, c.c_void_p, c.POINTER(c.c_size_t)]
    count = c.c_uint()
    if cl.clGetPlatformIDs(0, None, c.byref(count)) or not 0 < count.value <= 128:
        sys.exit(1)
    platforms = (c.c_void_p * count.value)()
    if cl.clGetPlatformIDs(count.value, platforms, None):
        sys.exit(1)
    for platform in platforms:
        count = c.c_uint()
        if cl.clGetDeviceIDs(platform, 4, 0, None, c.byref(count)) or not 0 < count.value <= 128:
            continue
        devices = (c.c_void_p * count.value)()
        if cl.clGetDeviceIDs(platform, 4, count.value, devices, None):
            continue
        for device in devices:
            available, version = c.c_uint(), c.create_string_buffer(256)
            if (cl.clGetDeviceInfo(device, 0x1027, c.sizeof(available), c.byref(available), None)
                    or not available.value
                    or cl.clGetDeviceInfo(device, 0x102F, len(version), version, None)):
                continue
            match = re.match(rb"OpenCL (\d+)\.(\d+)", version.value)
            if match and tuple(map(int, match.groups())) >= (1, 2):
                sys.exit(0)
except Exception:
    pass
sys.exit(1)
"""


def _opencl_gpu_available():
    try:
        result = subprocess.run([sys.executable, "-B", "-c", _OPENCL_GPU_PROBE],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=10, check=False)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _analysis_failure_detail(lines):
    text = "\n".join(lines)
    lower = text.lower()
    if "cannot specify both numsearchthreadsperanalysisthread and numsearchthreads" in lower:
        return "围棋配置同时指定了两种搜索线程参数；请更新远程棋习组件后重新检查。"
    if "cuda error" in lower or "cuda driver" in lower:
        return "CUDA 推理失败；请核对显卡驱动、显存和 CUDA 运行库。"
    if "out of memory" in lower or "cuda_error_out_of_memory" in lower:
        return "CUDA 显存不足；请降低搜索线程或 NN 批大小。"
    for line in reversed(lines):
        strip = line.strip()
        if "error" in strip.lower() or "what()" in strip.lower():
            return "KataGo 启动分析失败：" + strip[:240]
    return "围棋推理未返回有效结果，请检查显卡驱动与运行库。"


def _test_go_analysis(exe, net, *, config=None, threads=None):
    """Run one small analysis, without changing games or submitting a task."""
    import queue
    query = {"id": "qixi-check", "boardXSize": 9, "boardYSize": 9,
             "rules": "chinese-ogs", "komi": 7.5, "moves": [], "maxVisits": 1}
    process = None
    try:
        override = "homeDataDir=cache"
        if threads is not None:
            override += (f",numAnalysisThreads=1,numSearchThreads={threads},"
                         f"nnMaxBatchSize={max(8, threads)}")
        process = subprocess.Popen(
            [exe, "analysis", "-config", str(config or (APP / "go_analysis.cfg")), "-model", str(net),
             "-override-config", override], cwd=str(ROOT), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            env=_KATAGO_ENVIRONMENTS.get(exe))
        responses = queue.Queue(maxsize=1)
        output_lines = []

        def read_response():
            try:
                for line in process.stdout:
                    output_lines.append(line)
                    if len(output_lines) > 120:
                        del output_lines[:40]
                    try:
                        value = json.loads(line)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(value, dict) and value.get("id") == "qixi-check":
                        responses.put(value)
                        return
            finally:
                if responses.empty():
                    responses.put(None)

        reader = threading.Thread(target=read_response, daemon=True)
        reader.start()
        process.stdin.write(json.dumps(query) + "\n")
        process.stdin.flush()
        try:
            result = responses.get(timeout=300)
        except queue.Empty:
            return False, "简短围棋推理检查超时，尚不能确认引擎可用。"
        if not result or result.get("error") or not isinstance(result.get("rootInfo"), dict):
            return False, _analysis_failure_detail(output_lines)
        return True, "已通过简短围棋推理。"
    except (OSError, ValueError, BrokenPipeError):
        return False, "围棋推理无法启动，请检查显卡驱动与运行库。"
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()


def _test_torch(torch, Network, use_cuda, training):
    """Exercise the same network and device choice as the requested workload."""
    try:
        device = "cuda" if use_cuda else "cpu"
        net = Network(width=4, blocks=1).to(device)
        batch = torch.zeros((2, 3, 9, 9), dtype=torch.float32, device=device)
        if training:
            net.train()
            policy, value = net(batch)
            (policy.sum() + value.sum()).backward()
        else:
            net.eval()
            with torch.no_grad():
                policy, value = net(batch)
        if use_cuda:
            torch.cuda.synchronize()
        return True
    except (OSError, RuntimeError, AttributeError, TypeError, ValueError):
        return False


def _contribution_network():
    import socket
    try:
        with socket.create_connection(("katagotraining.org", 443), timeout=5):
            return True
    except OSError:
        return False


def _contribution_backend_failure(output):
    lower = str(output or "").lower()
    if "cl_platform_not_found" in lower:
        return "贡献引擎选择了 OpenCL 版，但服务器没有可用的 OpenCL 平台；请改用 CUDA 或 ROCm 版。"
    if "out of memory" in lower or "cuda_error_out_of_memory" in lower:
        return "贡献引擎后端显存不足，无法加载官方 tiny net。"
    if any(name in lower for name in ("libcuda.so", "libcublas", "libcudnn", "libcudart")):
        return "贡献引擎缺少匹配的 CUDA 运行库或显卡驱动。"
    if any(name in lower for name in ("libamdhip", "libhsa", "hip error")):
        return "贡献引擎缺少匹配的 ROCm 运行库或显卡驱动。"
    return "贡献引擎后端自检失败；请检查显卡驱动和引擎版本。"


def _test_contribution_backend(exe):
    """Load a local network once so contribution checks include the real GPU backend."""
    data = _autodl_data()
    if data:
        config = data / "configs/default_gtp.cfg"
        models = [data / "weights/b11c768nbttf.bin.gz"]
        if not config.is_file() or not models[0].is_file():
            return False, "缺少镜像预装配置或权重，请重新创建 KataGo 1.18.2 实例。"
    else:
        configs = _preinstalled_configs()
        config = configs[0] if configs else _support_file(exe, "default_gtp.cfg")
        models = _preinstalled_models()
    if not models:
        try:
            from setup_katago import NETWORK
            local = APP / "models" / "katago" / NETWORK
            if local.is_file():
                models = [local]
        except (ImportError, OSError):
            models = []
    if config is None or not models:
        return None, "贡献引擎版本可用；当前主机没有本地模型，后端将在官网下发 tiny net 后验证。"
    override = f"homeDataDir={ROOT / 'cache'},numSearchThreads=1,ponderingEnabled=false"
    try:
        result = subprocess.run(
            [str(exe), "gtp", "-config", str(config), "-model", str(models[0]),
             "-override-config", override],
            input=b"quit\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return False, "贡献引擎后端自检超时；显卡驱动或运行库可能不可用。"
    except OSError:
        return False, "贡献引擎无法启动；请检查可执行权限和运行库。"
    output = result.stdout.decode("utf-8", "replace")
    if result.returncode == 0 and "GTP ready" in output:
        return True, "已通过真实 GPU 后端和模型加载自检。"
    return False, _contribution_backend_failure(output)


def check(selection=None):
    selected = _check_selection(selection)
    if sys.version_info < (3, 10):
        detail = "Python 版本过旧，请下载安装 Python 3.12。"
        emit({"protocol": 1, "analysis": False, "gomoku": False, "training": False,
              "contribution": False, "cuda": False, "mixedTraining": False,
              "python": ".".join(map(str, sys.version_info[:3])),
              "checked": selected, "requirements": {"python": False},
              "details": dict.fromkeys(CHECK_KEYS, detail)})
        return
    autodl = bool(_autodl_data())
    image_error = "请使用 AutoDL 的 lightvector/KataGo 1.18.2 镜像，检查 CUDA 引擎、配置和权重。"
    need_torch = selected["gomoku"] or selected["training"]
    gpu_names = _nvidia_gpu_names() if any(selected.values()) else []
    vendor = "nvidia" if gpu_names else (_gpu_vendor() if any(selected.values()) else "")
    preinstalled = _preinstalled_profile(gpu_names) if selected["analysis"] else None
    # Probe separately so neither system nor PyTorch libraries contaminate each other.
    analysis_backend = ((preinstalled or {}).get("backend") or
                        (_isolated_system_analysis_backend() if selected["analysis"] and not autodl else ""))
    managed_backend = _managed_cuda_backend() if selected["analysis"] and not preinstalled and not autodl else ""
    opencl_gpu = _opencl_gpu_available() if selected["analysis"] and not autodl else False
    if selected["analysis"] and not analysis_backend:
        analysis_backend = managed_backend or ("opencl" if opencl_gpu else "")
    torch_ok = cuda = False
    torch_run = None
    cuda_version = cudnn_version = hip_version = ""
    if need_torch:
        try:
            import torch
            from az import Network
            torch_ok = callable(Network)
        except (ImportError, OSError, RuntimeError, AttributeError, TypeError, ValueError):
            pass
        else:
            try:
                cuda = bool(torch.cuda.is_available())
            except (OSError, RuntimeError, AttributeError):
                cuda = False
            if cuda:
                try:
                    cuda_version = str(getattr(torch.version, "cuda", "") or "")
                    hip_version = str(getattr(torch.version, "hip", "") or "")
                except (AttributeError, TypeError, ValueError):
                    pass
                try:
                    cudnn_version = _cudnn_text(torch.backends.cudnn.version())
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    pass
                vendor = "amd" if hip_version else (vendor or ("nvidia" if cuda_version else ""))
            if torch_ok:
                torch_run = _test_torch(torch, Network, cuda, selected["training"])

    def version(mode):
        try:
            exe = katago(mode)
            result = subprocess.run([exe, "version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=10, check=False,
                                    env=_KATAGO_ENVIRONMENTS.get(exe) if mode == "analysis" else None)
            return result.stdout.decode("utf-8", "replace"), result.returncode == 0, True, exe
        except (OSError, subprocess.TimeoutExpired):
            return "", False, False, ""
        except RuntimeError as exc:
            return str(exc), False, True, ""

    def engine_problem(output, present, fallback):
        if not present:
            return fallback
        lower = output.lower()
        if "libopencl.so" in lower:
            return "引擎已安装，但服务器缺少 OpenCL 运行库或显卡驱动。"
        if any(name in lower for name in ("libcuda.so", "libcudnn", "libcudart", "libamdhip", "libhsa")):
            return "引擎已安装，但服务器缺少匹配的 CUDA/ROCm 运行库或显卡驱动。"
        if "解包" in output or ("fuse" in lower and "appimage" in lower):
            return "引擎是 AppImage，直接挂载失败，自动解包也未能运行；请检查磁盘空间和文件权限。"
        return "已找到引擎，但无法运行或版本不匹配；请检查驱动与运行库。"

    analysis_engine = analysis_present = model_ok = False
    analysis_ok = False
    analysis_run = None
    analysis_detail = "未检查"
    analysis_active_backend = ""
    analysis_provider = ""
    analysis_version = ""
    analysis_model_sha256 = ""
    analysis_profile_id = ""
    analysis_suggested_threads = None
    analysis_gpu_ready = None
    if selected["analysis"]:
        from setup_katago import NETWORK, VERSION
        if preinstalled:
            analysis_provider = "preinstalled"
            analysis_present = analysis_engine = True
            analysis_version = preinstalled["version"]
            analysis_model_sha256 = preinstalled["modelSha256"]
            analysis_profile_id = preinstalled["id"]
            analysis_suggested_threads = preinstalled["suggestedThreads"]
            analysis_gpu_ready = preinstalled["gpuReady"]
            analysis_active_backend = preinstalled["backend"] or analysis_backend
            model_ok = bool(analysis_model_sha256)
            if not analysis_gpu_ready:
                analysis_detail = ("已发现镜像预装的 KataGo %s，但当前没有可见的 NVIDIA GPU；"
                                   "不会把它误判为可运行。" % (analysis_version or ""))
            elif not model_ok:
                analysis_detail = "预装 KataGo 的模型尚未通过哈希校验。"
            else:
                analysis_run, analysis_detail = _test_go_analysis(
                    preinstalled["executable"], preinstalled["model"],
                    config=preinstalled["config"], threads=analysis_suggested_threads)
                analysis_ok = analysis_run
                if analysis_run:
                    analysis_detail = (
                        "已通过镜像预装 KataGo %s 的简短推理；%s，建议 %d 个搜索线程。"
                        % (analysis_version, preinstalled["gpuName"],
                           analysis_suggested_threads))
        elif autodl:
            analysis_detail = image_error
        else:
            net = APP / "models" / "katago" / NETWORK
            output, running, analysis_present, exe = version("analysis")
            analysis_version = _version_text(output)
            analysis_active_backend = _KATAGO_VARIANTS.get(exe, "")
            analysis_provider = "managed" if analysis_present else ""
            if net.is_file():
                try:
                    with net.open("rb") as stream:
                        model_ok = model_sha256(stream) == "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"
                except OSError:
                    pass
            analysis_engine = bool(running and re.search(
                r"(?m)^KataGo " + re.escape(VERSION) + r"(?:\s|$)", output))
            if not analysis_engine:
                analysis_detail = engine_problem(output, analysis_present, f"需要 KataGo {VERSION} 围棋分析引擎。")
            elif not model_ok:
                analysis_detail = "引擎版本已检查；默认模型待同步，尚未验证围棋推理。"
            else:
                analysis_run, analysis_detail = _test_go_analysis(exe, net)
                analysis_ok = analysis_run

    contribution_engine = contribution_present = contribution_ok = False
    contribution_version = contribution_backend = ""
    memfd_ok = network_ok = None
    contribution_detail = "未检查"
    if selected["contribution"]:
        output, running, contribution_present, contribution_exe = version("contribution")
        match = re.search(r"(?m)^KataGo v(\d+)\.(\d+)\.(\d+)(?:\s|$)", output)
        contribution_engine = bool(running and match and tuple(map(int, match.groups())) >= (1, 18, 0)
                                   and "support contributing" in output.lower())
        contribution_version = _version_text(output)
        contribution_backend = _preinstalled_backend(contribution_exe, output)
        memfd_ok = memfd_available()
        contribution_backend_ok = None
        if autodl and not contribution_present:
            contribution_detail = "镜像自带构建未获官网启用，请点击「补齐缺失依赖」安装官方贡献引擎。"
        elif autodl and (not contribution_engine or contribution_version != "v1.18.2"
                       or "Using CUDA backend" not in output):
            contribution_engine = False
            contribution_detail = "官方贡献引擎校验失败，请检查 CUDA 驱动和运行库。"
        elif autodl and not gpu_names:
            contribution_detail = "请以有卡模式启动 AutoDL 实例后重新检查。"
        elif not contribution_engine:
            contribution_detail = engine_problem(output, contribution_present, "需要支持 contribute 的官方 KataGo 1.18.0 或更新版本。")
        elif not memfd_ok:
            contribution_detail = "服务器缺少 Linux memfd 支持。"
        else:
            contribution_backend_ok, backend_detail = _test_contribution_backend(contribution_exe)
            network_ok = _contribution_network()
            contribution_ok = bool(network_ok and contribution_backend_ok is not False)
            if contribution_backend_ok is False:
                contribution_detail = backend_detail
            elif not network_ok:
                contribution_detail = "引擎已检查，但无法连接贡献官网的 443 端口。"
            elif contribution_backend_ok is True:
                contribution_detail = backend_detail + "官网连接和 memfd 检查通过；账号登录与实际贡献尚未验证。"
            else:
                contribution_detail = backend_detail + "官网连接和 memfd 检查通过。"

    gomoku_manifest = (APP / "models" / "gomoku-checkpoints" / "manifest.json").is_file() if selected["gomoku"] else False
    training_file = (APP / "training.py").is_file() if selected["training"] else False
    if autodl and need_torch and not (cuda and gpu_names):
        torch_run = False
    gomoku_ok = bool(selected["gomoku"] and torch_ok and torch_run and gomoku_manifest)
    training_ok = bool(selected["training"] and torch_ok and torch_run and training_file)
    torch_detail = ("已通过简短网络运算" + ("和反向传播。" if selected["training"] else "。") if torch_run
                    else "PyTorch 已导入，但计算设备的简短运算未通过。" if torch_ok
                    else "需要可导入的 PyTorch 和 NumPy。")
    if autodl and need_torch and not gpu_names:
        torch_detail = "请以有卡模式启动 AutoDL 实例后重新检查。"
    elif autodl and need_torch and not cuda:
        torch_detail = "需补齐 CUDA 版 PyTorch 和 NumPy。"
    try:
        free_bytes = shutil.disk_usage(ROOT).free
    except OSError:
        free_bytes = None
    emit({"protocol": 1, "autoDL": autodl, "gpuVisible": bool(gpu_names), "analysis": analysis_ok, "contribution": contribution_ok,
          "gomoku": gomoku_ok, "training": training_ok, "cuda": cuda, "mixedTraining": _mixed_training(),
          "continuousTraining": _continuous_training(),
          "cudaVersion": cuda_version, "cudnnVersion": cudnn_version, "hipVersion": hip_version,
          "gpuVendor": vendor, "diskFreeBytes": free_bytes, "checked": selected,
          "python": ".".join(map(str, sys.version_info[:3])),
          "requirements": {"python": True, "analysisEngine": analysis_engine if selected["analysis"] else None,
              "analysisInstalled": analysis_present if selected["analysis"] else None,
              "analysisRun": analysis_run, "goModel": model_ok if selected["analysis"] else None,
              "contributionEngine": contribution_engine if selected["contribution"] else None,
              "contributionInstalled": contribution_present if selected["contribution"] else None,
              "contributionRevision": CONTRIBUTION_REVISION if autodl and contribution_engine else None,
              "contributionVersion": contribution_version if selected["contribution"] else None,
              "contributionBackend": contribution_backend if selected["contribution"] else None,
              "contributionRun": contribution_backend_ok if selected["contribution"] else None,
              "contributionNetwork": network_ok, "torch": torch_ok if need_torch else None,
              "torchRun": torch_run, "memfd": memfd_ok, "analysisBackend": analysis_backend,
              "analysisOpenclGpu": opencl_gpu if selected["analysis"] else None,
              "analysisManagedBackend": managed_backend,
              "analysisActiveBackend": analysis_active_backend,
              "analysisProvider": analysis_provider if selected["analysis"] else None,
              "analysisVersion": analysis_version if selected["analysis"] else None,
              "analysisModelSha256": analysis_model_sha256 if selected["analysis"] else None,
              "analysisSuggestedThreads": analysis_suggested_threads,
              "analysisProfileId": analysis_profile_id if selected["analysis"] else None,
              "analysisGpuReady": analysis_gpu_ready},
          "details": {"analysis": analysis_detail, "contribution": contribution_detail,
              "gomoku": ("缺少五子棋模型清单。" if torch_run and not gomoku_manifest else torch_detail)
                        if selected["gomoku"] else "未检查",
              "training": ("缺少远程训练组件。" if torch_run and not training_file else torch_detail)
                          if selected["training"] else "未检查"}})


def metrics():
    from compute_metrics import instance_samples

    samples = instance_samples()
    while read_frame(32) == {}:
        emit(next(samples))


def main():
    modes = {"analysis": analysis, "analysis-custom": lambda: analysis(custom=True),
             "analysis-preinstalled": analysis_preinstalled,
             "analysis-preinstalled-custom": lambda: analysis_preinstalled(custom=True),
             "contribution": contribution, "training": training, "gomoku": gomoku,
             "check": lambda: check(read_frame(1024)), "metrics": metrics,
             "analysis-probe": lambda: print(_system_analysis_backend())}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        return 2
    # Honor a dedicated venv when present without any extra SSH command interpolation.
    candidates = (ROOT / ".venv" / "bin" / "python", Path.home() / "qixi" / ".venv" / "bin" / "python")
    python = next((path for path in candidates if path.is_file()), None)
    if python and not os.environ.get("QIXI_REMOTE_PYTHON_LOCKED") and os.path.abspath(sys.executable) != os.path.abspath(str(python)):
        os.execv(str(python), [str(python), "-u", str(Path(__file__).resolve()), sys.argv[1]])
    try:
        modes[sys.argv[1]]()
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError, OverflowError,
            RecursionError, subprocess.TimeoutExpired) as exc:
        if sys.argv[1] == "gomoku":
            emit({"error": type(exc).__name__})
        else:
            print("Qixi worker: 启动或运行失败 (" + type(exc).__name__ + ")", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
