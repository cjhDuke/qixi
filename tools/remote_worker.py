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


def _resolve_appimage(path, managed=None):
    """Prefer a direct AppImage run, then fall back to a no-FUSE extraction."""
    source = Path(path).resolve()
    if not _is_appimage(source):
        return path
    try:
        result = subprocess.run([str(source), "version"], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=15, check=False)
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


def katago(mode):
    name = "katago-contribute" if mode == "contribution" else "katago-analysis"
    managed = Path.home() / ".qixi" / "managed"
    kind = "contribution" if mode == "contribution" else "analysis"
    downloaded = sorted(managed.glob("katago-" + kind + "-*"),
                        key=lambda folder: tuple(folder.name.rsplit("-", 2)[-2:]), reverse=True)
    downloaded = [folder / "katago" for folder in downloaded
                  if folder.is_dir() and (folder / ".qixi-ready").is_file()]
    candidates = (*downloaded, ROOT / "bin" / name, Path.home() / "qixi" / "bin" / name)
    result = next((str(path) for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)
    result = result or shutil.which("katago")
    if not result:
        raise FileNotFoundError("未安装 KataGo 引擎")
    return _resolve_appimage(result)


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
    version = subprocess.run([exe, "version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             check=False, timeout=12)
    if version.returncode or not re.search(rb"(?m)^KataGo " + re.escape(VERSION.encode("ascii")) + rb"(?:\s|$)", version.stdout):
        raise ValueError("围棋分析引擎版本与棋谱标识不匹配")
    os.execv(exe, [exe, "analysis", "-config", str(APP / "go_analysis.cfg"),
                    "-model", str(net), "-override-config", "homeDataDir=cache"])


def _control(callback, disconnected):
    try:
        for line in iter(lambda: sys.stdin.buffer.readline(80), b""):
            if line.strip() in (b"quit", b"forcequit"):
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


def training():
    from training import Training

    payload = read_frame(1024) or {}
    rounds = payload.get("rounds")
    if type(rounds) is not int or not 1 <= rounds <= 20:
        raise ValueError("训练轮数无效")
    job = Training(output=APP / "runs" / "local-training", device=compute_device())
    job.start(rounds)
    reader = threading.Thread(target=_control, args=(lambda _: job.stop(), job.stop), daemon=True)
    reader.start()
    previous = None
    while True:
        state = job.snapshot()
        if state != previous:
            try:
                emit(state)
            except BrokenPipeError:
                job.stop()
                # The disconnected client cannot read telemetry; cancel the job.
                os._exit(1)
            previous = state
        if state["phase"] in ("finished", "failed", "cancelled"):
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
    return str(value or "")


def _analysis_backend(cuda_version, cudnn_version):
    cuda = _version_pair(cuda_version)[:2]
    cudnn = _version_pair(cudnn_version)[:2]
    if cuda == (12, 8) and cudnn == (9, 8):
        return "cuda128"
    if cuda == (12, 5) and cudnn == (8, 9):
        return "cuda125"
    if cuda == (12, 1) and cudnn == (8, 9):
        return "cuda121"
    return ""


def check():
    if sys.version_info < (3, 10):
        detail = "Python 版本过旧，请下载安装 Python 3.12。"
        emit({"protocol": 1, "analysis": False, "gomoku": False, "training": False,
              "contribution": False, "cuda": False, "python": ".".join(map(str, sys.version_info[:3])),
              "requirements": {"python": False},
              "details": dict.fromkeys(("analysis", "gomoku", "training", "contribution"), detail)})
        return
    try:
        import torch
        from az import Network
        torch_ok = callable(Network)
    except (ImportError, OSError, RuntimeError, AttributeError, TypeError, ValueError):
        torch_ok = cuda = False
        cuda_version = cudnn_version = ""
    else:
        try:
            cuda = bool(torch.cuda.is_available())
        except (OSError, RuntimeError, AttributeError):
            cuda = False
        cuda_version = cudnn_version = ""
        if cuda:
            try:
                cuda_version = str(getattr(torch.version, "cuda", "") or "")
            except (AttributeError, TypeError, ValueError):
                pass
            try:
                cudnn_version = _cudnn_text(torch.backends.cudnn.version())
            except (AttributeError, TypeError, ValueError, RuntimeError):
                pass
    def version(mode):
        try:
            exe = katago(mode)
            result = subprocess.run([exe, "version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=10, check=False)
            return result.stdout.decode("utf-8", "replace"), result.returncode == 0, True
        except (OSError, subprocess.TimeoutExpired):
            return "", False, False
        except RuntimeError as exc:
            return str(exc), False, True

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
    from setup_katago import NETWORK, VERSION
    net = APP / "models" / "katago" / NETWORK
    analysis_version, analysis_running, analysis_present = version("analysis")
    contribution_version, contribution_running, contribution_present = version("contribution")
    model_ok = False
    if net.is_file():
        try:
            with net.open("rb") as stream:
                model_ok = model_sha256(stream) == "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"
        except OSError:
            pass
    analysis_engine = bool(analysis_running and re.search(
        r"(?m)^KataGo " + re.escape(VERSION) + r"(?:\s|$)", analysis_version))
    analysis_ok = analysis_engine and model_ok
    match = re.search(r"(?m)^KataGo v(\d+)\.(\d+)\.(\d+)(?:\s|$)", contribution_version)
    contribution_engine = bool(contribution_running and match and tuple(map(int, match.groups())) >= (1, 18, 0)
                               and "support contributing" in contribution_version.lower())
    memfd_ok = memfd_available()
    contribution_ok = contribution_engine and memfd_ok
    analysis_backend = _analysis_backend(cuda_version, cudnn_version)
    gomoku_ok = torch_ok and (APP / "models" / "gomoku-checkpoints" / "manifest.json").is_file()
    training_ok = torch_ok and (APP / "training.py").is_file()
    emit({"protocol": 1, "analysis": analysis_ok, "contribution": contribution_ok,
          "gomoku": gomoku_ok, "training": training_ok, "cuda": cuda,
          "cudaVersion": cuda_version, "cudnnVersion": cudnn_version,
          "python": ".".join(map(str, sys.version_info[:3])),
          "requirements": {"python": True, "analysisEngine": analysis_engine,
              "analysisInstalled": analysis_present, "goModel": model_ok,
              "contributionEngine": contribution_engine, "contributionInstalled": contribution_present,
              "torch": torch_ok, "memfd": memfd_ok, "analysisBackend": analysis_backend},
          "details": {
              "analysis": "可用" if analysis_ok else ("缺少或无法校验默认围棋权重。" if analysis_engine and not model_ok
                  else engine_problem(analysis_version, analysis_present, f"需要 KataGo {VERSION} 围棋分析引擎。")),
              "contribution": "可用" if contribution_ok else ("服务器缺少 Linux memfd 支持。" if contribution_engine
                  else engine_problem(contribution_version, contribution_present, "需要支持 contribute 的官方 KataGo 1.18.0 或更新版本。")),
              "gomoku": "可用" if gomoku_ok else "需要可导入的 PyTorch、NumPy 和内置五子棋权重",
              "training": "可用" if training_ok else "需要可导入的 PyTorch 和 NumPy",
          }})


def main():
    modes = {"analysis": analysis, "analysis-custom": lambda: analysis(custom=True),
             "contribution": contribution, "training": training, "gomoku": gomoku, "check": check}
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
