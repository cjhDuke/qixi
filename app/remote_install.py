"""User-initiated, isolated installation of remote compute dependencies."""
from dataclasses import replace
import hashlib
import io
import posixpath
import re
import secrets
import shlex
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile

from ssh_password import (DEFAULT_GO_MODEL, PROJECT, _checked_python, _image_python, _connect, _deploy, _detect_python,
                          _mkdirs, _probe_python, _python_candidates, validate_checks)


_GITHUB = "https://github.com/"
_MIRROR = "https://mirrors.lzu.edu.cn/github-release/"
ASSETS = {
    "python": (
        "astral-sh/python-build-standalone/releases/download/20260901/"
        "cpython-3.12.14%2B20260901-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "72748da13197c1fb161e3afeef20a6a385ff24f2165e6e2758e47008e7faba4c", 34143368,
        (_MIRROR + "astral-sh/python-build-standalone/20260901/"
         "cpython-3.12.14%2B20260901-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",),
    ),
    "analysis": ("lightvector/KataGo/releases/download/v1.16.3/katago-v1.16.3-opencl-linux-x64.zip",
                 "bd11a2378de71754c3152c0112e39be4c7c99cbb152657fec197de5fa4af0fef", 35725705, ()),
    "analysis-cuda121": (
        "lightvector/KataGo/releases/download/v1.16.3/katago-v1.16.3-cuda12.1-cudnn8.9.7-linux-x64.zip",
        "f09b952ebca7a72d243a211d9d16a58d65d57515091ec95692f7ebe74e252ec4", 35054719, ()),
    "analysis-cuda125": (
        "lightvector/KataGo/releases/download/v1.16.3/katago-v1.16.3-cuda12.5-cudnn8.9.7-linux-x64.zip",
        "a1bc721eca4dccd75dd2b41b5d2dcb1d267dec71999d5793dfb4f1f1913bbc57", 35150821, ()),
    "analysis-cuda128": (
        "lightvector/KataGo/releases/download/v1.16.3/katago-v1.16.3-cuda12.8-cudnn9.8.0-linux-x64.zip",
        "b2d28f3d80a6dbfa7ff01c9e6dc9326a32abcf32afe2b5ef085c52a36e32a10d", 35229357, ()),
    "model": ("lightvector/KataGo/releases/download/v1.4.5/g170e-b20c256x2-s5303129600-d1228401921.bin.gz",
              "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2", 87358203, ()),
    "opencl": ("lightvector/KataGo/releases/download/v1.18.1/katago-v1.18.1-opencl-linux-x64.zip",
               "81ecea81526adb412a392ec728dbdf9627e754df7cf1a7a3dbb8ef220182184a", 41325151, ()),
    "cuda132": ("lightvector/KataGo/releases/download/v1.18.2/katago-v1.18.2-cuda13.2-cudnn9.24.0-linux-x64.zip",
                "f75ad848543014c3ff8df6e9d378efc078c07d458c5e6def06bbb5df8accb169", 50896760,
                (_MIRROR + "lightvector/KataGo/LatestRelease/katago-v1.18.2-cuda13.2-cudnn9.24.0-linux-x64.zip",)),
    "cuda": ("lightvector/KataGo/releases/download/v1.18.2/katago-v1.18.2-cuda12.1-cudnn9.8.0-linux-x64.zip",
             "3e30b486b7bc38287eeead350aa832ff8ca50d1f0c0a83b5409cabf8a3bc9c5d", 50893347,
             (_MIRROR + "lightvector/KataGo/LatestRelease/katago-v1.18.2-cuda12.1-cudnn9.8.0-linux-x64.zip",)),
    "rocm": ("lightvector/KataGo/releases/download/v1.18.1/katago-v1.18.1-rocm7.2.4-linux-x64.zip",
             "599c3f121e33ac891ea1b205e7b4b41ad5f4ccf9f83421cb4fb738395718e453", 20848171, ()),
}
TORCH_INDEX = {
    "cu130": "https://download.pytorch.org/whl/cu130",
    "cpu": "https://download.pytorch.org/whl/cpu",
    "cuda": "https://download.pytorch.org/whl/cu124",
    "rocm": "https://download.pytorch.org/whl/rocm6.2",
}
TORCH_MIRROR = {
    "cu130": ("https://mirrors.aliyun.com/pytorch-wheels/cu130/", "2.12.1+cu130"),
    "cpu": ("https://mirrors.aliyun.com/pytorch-wheels/cpu/", "2.5.0+cpu"),
    "cuda": ("https://mirrors.aliyun.com/pytorch-wheels/cu124/", "2.5.0+cu124"),
    "rocm": ("https://mirrors.aliyun.com/pytorch-wheels/rocm6.2/", "2.5.0+rocm6.2"),
}
ANALYSIS_ASSETS = {
    "opencl": "analysis",
    "cuda121": "analysis-cuda121",
    "cuda125": "analysis-cuda125",
    "cuda128": "analysis-cuda128",
    "cuda121managed": "analysis-cuda121",
    "cuda128managed": "analysis-cuda128",
}

# Exact NVIDIA Linux wheels and SHA-256 values published on PyPI. Only shared
# libraries are extracted; no package is installed into the system Python.
_CUDA_WHEELS = {
    "cuda121managed": (
        ("CUDA 运行库", "eb/d5/c68b1d2cdfcc59e72e8a5949a37ddb22ae6cade80cd4a57a84d4c8b55472/nvidia_cuda_runtime_cu12-12.1.105-py3-none-manylinux1_x86_64.whl", "6e258468ddf5796e25f1dc591a31029fa317d97a0a94ed93468fc86301d61e40", 823596, "cuda_runtime", "libcudart.so.12"),
        ("cuBLAS", "37/6d/121efd7382d5b0284239f4ab1fc1590d86d34ed4a4a2fdb13b30ca8e5740/nvidia_cublas_cu12-12.1.3.1-py3-none-manylinux1_x86_64.whl", "ee53ccca76a6fc08fb9701aa95b6ceb242cdaab118c3bb152af4e579af792728", 410594774, "cublas", "libcublas.so.12"),
        ("CUDA 编译库", "b6/9f/c64c03f49d6fbc56196664d05dba14e3a561038a81a638eeb47f4d4cfd48/nvidia_cuda_nvrtc_cu12-12.1.105-py3-none-manylinux1_x86_64.whl", "339b385f50c309763ca65456ec75e17bbefcbbf2893f462cb8b90584cd27a1c2", 23671734, "cuda_nvrtc", "libnvrtc.so.12"),
        ("cuDNN", "79/fb/8071b1c82db9b38dccbd11dfaa16aaa4b239d2deff5af711d8b01467554f/nvidia_cudnn_cu12-8.9.7.29-py3-none-manylinux1_x86_64.whl", "adf4f59ed7a1341103822ed8df6e144f4d47ea8b10d9bf0ea0047ba738fd7b02", 704741186, "cudnn", "libcudnn.so.8"),
    ),
    "cuda128managed": (
        ("CUDA 运行库", "0d/9b/a997b638fcd068ad6e4d53b8551a7d30fe8b404d6f1804abf1df69838932/nvidia_cuda_runtime_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl", "adade8dcbd0edf427b7204d480d6066d33902cab2a4707dcfc48a2d0fd44ab90", 954765, "cuda_runtime", "libcudart.so.12"),
        ("cuBLAS", "dc/61/e24b560ab2e2eaeb3c839129175fb330dfcfc29e5203196e5541a4c44682/nvidia_cublas_cu12-12.8.4.1-py3-none-manylinux_2_27_x86_64.whl", "8ac4e771d5a348c551b2a426eda6193c19aa630236b418086020df5ba9667142", 594346921, "cublas", "libcublas.so.12"),
        ("CUDA 编译库", "05/6b/32f747947df2da6994e999492ab306a903659555dddc0fbdeb9d71f75e52/nvidia_cuda_nvrtc_cu12-12.8.93-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl", "a7756528852ef889772a84c6cd89d41dfa74667e24cca16bb31f8f061e3e9994", 88040029, "cuda_nvrtc", "libnvrtc.so.12"),
        ("cuDNN", "77/f0/8236c886a061d203e51247aec2b8e3a8f5350178251ab57237daf2140680/nvidia_cudnn_cu12-9.8.0.87-py3-none-manylinux_2_27_x86_64.whl", "d6b02cd0e3e24aa31d0193a8c39fec239354360d7d81055edddb69f35d53a4c8", 697999707, "cudnn", "libcudnn.so.9"),
    ),
}
_CUDA_WHEEL_SOURCES = ("https://files.pythonhosted.org/packages/",
                       "https://pypi.tuna.tsinghua.edu.cn/packages/",
                       "https://mirrors.aliyun.com/pypi/packages/")

_NETWORK_CHECK = """# QIXI_NETWORK_CHECK
import sys, urllib.request
request = urllib.request.Request(sys.argv[1], headers={"User-Agent": "Qixi-Remote-Setup/1"})
with urllib.request.urlopen(request, timeout=10):
    pass
"""
_PIP_TIMEOUT = """import subprocess, sys
try:
    result = subprocess.run(sys.argv[1:], timeout=900, check=False)
except subprocess.TimeoutExpired:
    sys.exit(124)
sys.exit(result.returncode)
"""


# A transfer slower than 64 KiB/s for a full 20-second window would take
# over 22 minutes for the largest bundled asset.  Bound the last source as
# well as mirrors so a trickling connection does not wait indefinitely.
_DOWNLOAD_SPEED_WINDOW = 20
_DOWNLOAD_MIN_BPS = 64 * 1024
_DOWNLOAD_MAX_SECONDS = 30 * 60

_REMOTE_FETCH = r'''
import hashlib, os, sys, time, urllib.request, zipfile
url, path, expected, size = sys.argv[1:]
size = int(size)
headers = {"User-Agent": "Qixi-Remote-Setup/1"}
try:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="HEAD"), timeout=15) as check:
        if check.status != 200:
            raise ValueError("network")
    digest = hashlib.sha256()
    count = 0
    started = last = window_start = time.monotonic()
    window_count = 0
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as source, open(path, "xb") as out:
        while True:
            # HTTPResponse.read() may wait to fill the whole buffer even if
            # a connection only trickles bytes; read1() allows timely checks.
            chunk = source.read1(256 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > size:
                raise ValueError("size")
            digest.update(chunk)
            out.write(chunk)
            now = time.monotonic()
            if now - last >= 1:
                print("QIXI_PROGRESS:" + str(min(100, count * 100 // size)), flush=True)
                last = now
            if now - window_start >= 12:
                if (count - window_count) / (now - window_start) < 128 * 1024:
                    raise ValueError("slow")
                window_start, window_count = now, count
    if count != size or digest.hexdigest() != expected:
        raise ValueError("checksum")
    with zipfile.ZipFile(path) as archive:
        names = set()
        for info in archive.infolist():
            name = info.filename.rstrip("/")
            if (not name or name.startswith("/") or "\\" in name or "\0" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))
                    or name in names or ((info.external_attr >> 16) & 0o170000) == 0o120000):
                raise ValueError("archive")
            names.add(name)
        if "katago" not in names:
            raise ValueError("archive")
    print("QIXI_PROGRESS:100", flush=True)
except Exception:
    print("QIXI_REMOTE_DOWNLOAD_FAILED", file=sys.stderr, flush=True)
    sys.exit(1)
'''


# Stream to the isolated server directory; wheel contents are used only after
# both the exact size and pinned digest have been verified.
_REMOTE_CUDA_WHEEL = r'''
import hashlib, os, re, shutil, sys, time, urllib.request, zipfile
url, path, expected, size, library_dir, package, required = sys.argv[1:]
size = int(size)
stage = "download"
try:
    headers = {"User-Agent": "Qixi-Remote-Setup/1"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="HEAD"), timeout=15) as check:
        if check.status != 200:
            raise ValueError("network")
    if shutil.disk_usage(os.path.dirname(path)).free < size + 128 * 1024 * 1024:
        raise ValueError("disk")
    count = 0
    digest = hashlib.sha256()
    last = window_start = time.monotonic()
    window_count = 0
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as source, open(path, "xb") as out:
        while True:
            chunk = source.read1(256 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > size:
                raise ValueError("size")
            digest.update(chunk)
            out.write(chunk)
            now = time.monotonic()
            if now - last >= 1:
                print("QIXI_PROGRESS:" + str(min(100, count * 100 // size)), flush=True)
                last = now
            if now - window_start >= 12:
                if (count - window_count) / (now - window_start) < 128 * 1024:
                    raise ValueError("slow")
                window_start, window_count = now, count
    if count != size or digest.hexdigest() != expected:
        raise ValueError("checksum")
    stage = "extract"
    print("QIXI_EXTRACTING", flush=True)
    with zipfile.ZipFile(path) as archive:
        prefix = "nvidia/" + package + "/lib/"
        entries = []
        names = set()
        for entry in archive.infolist():
            if not entry.filename.startswith(prefix):
                continue
            name = entry.filename[len(prefix):]
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+\.so(?:\.[A-Za-z0-9_.+-]+)?", name):
                continue
            if name in names or ((entry.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError("archive")
            names.add(name)
            entries.append(entry)
        total = sum(entry.file_size for entry in entries)
        if required not in names or total > 4 * 1024 ** 3:
            raise ValueError("archive")
        if shutil.disk_usage(os.path.dirname(path)).free < total + 64 * 1024 * 1024:
            raise ValueError("disk")
        os.makedirs(library_dir, mode=0o700, exist_ok=True)
        for entry in entries:
            with archive.open(entry) as source, open(os.path.join(library_dir, entry.filename[len(prefix):]), "xb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
    print("QIXI_PROGRESS:100", flush=True)
except Exception as error:
    print("QIXI_CUDA_SETUP_FAILED:" + str(error), file=sys.stderr, flush=True)
    sys.exit(2 if stage == "extract" or str(error) == "disk" or getattr(error, "errno", None) == 28 else 1)
'''


def _cancelled(cancel):
    if cancel.is_set():
        raise RuntimeError("安装已中断，未完成的隔离目录会保留。")


def _download(key, report, cancel):
    path, expected, size, mirrors = ASSETS[key]
    sources = (_GITHUB + path, *mirrors)
    for index, url in enumerate(sources):
        _cancelled(cancel)
        try:
            report("正在检查下载网络…" if index == 0 else "官方下载较慢，正在尝试镜像…")
            headers = {"User-Agent": "Qixi-Remote-Setup/1"}
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method="HEAD"), timeout=15) as check:
                if check.status != 200:
                    raise OSError("download unavailable")
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as source:
                data = bytearray()
                digest = hashlib.sha256()
                start = last = window_start = time.monotonic()
                window_count = 0
                while True:
                    _cancelled(cancel)
                    # Return after one buffered/socket read so slow transfers
                    # and cancellation can be noticed without waiting to fill
                    # the entire 256 KiB buffer.
                    chunk = source.read1(256 * 1024)
                    _cancelled(cancel)
                    now = time.monotonic()
                    if now - start > _DOWNLOAD_MAX_SECONDS:
                        raise RuntimeError("下载超过 30 分钟，请检查本机网络和代理后重试。")
                    if not chunk:
                        break
                    data.extend(chunk)
                    digest.update(chunk)
                    if len(data) > size:
                        raise ValueError("安装包大小不匹配。")
                    if now - last >= 1:
                        report(f"正在下载：{min(100, len(data) * 100 // size)}%")
                        last = now
                    window = now - window_start
                    # With another source available, retain the earlier, more
                    # aggressive switch after 8 seconds. The final source gets
                    # the gentler 20-second threshold before reporting failure.
                    threshold_time = 8 if index + 1 < len(sources) else _DOWNLOAD_SPEED_WINDOW
                    threshold_rate = 512 * 1024 if index + 1 < len(sources) else _DOWNLOAD_MIN_BPS
                    if window >= threshold_time:
                        if (len(data) - window_count) / window < threshold_rate:
                            if index + 1 < len(sources):
                                raise OSError("download slow")
                            raise RuntimeError("下载速度持续低于 64 KiB/s，请检查本机网络和代理后重试。")
                        window_start, window_count = now, len(data)
            if len(data) != size or digest.hexdigest() != expected:
                raise ValueError("安装包校验失败，请稍后重试。")
            return bytes(data)
        except (OSError, urllib.error.URLError, ValueError) as error:
            if cancel.is_set():
                _cancelled(cancel)
            if index + 1 == len(sources):
                if isinstance(error, ValueError):
                    raise
                raise RuntimeError("下载失败，请检查本机网络和代理后重试。") from None
    raise RuntimeError("没有可用的下载源。")


def _safe_archive_name(name):
    return (isinstance(name, str) and bool(name) and not name.startswith("/")
            and "\\" not in name and "\0" not in name
            and all(part not in ("", ".", "..") for part in name.rstrip("/").split("/")))


def _validate_python_archive(data):
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            members = archive.getmembers()
            if not members or len(members) > 20000:
                raise ValueError()
            for item in members:
                if not _safe_archive_name(item.name) or not item.name.startswith("python/"):
                    raise ValueError()
                if not (item.isfile() or item.isdir() or item.issym()):
                    raise ValueError()
                if item.issym():
                    dest = posixpath.normpath(posixpath.join(posixpath.dirname(item.name), item.linkname))
                    if item.linkname.startswith("/") or not dest.startswith("python/"):
                        raise ValueError()
            if not any(item.name == "python/bin/python3.12" and item.isfile() for item in members):
                raise ValueError()
    except (OSError, tarfile.TarError, ValueError):
        raise RuntimeError("Python 安装包内容无效。") from None


def _validate_katago_archive(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set()
            for info in archive.infolist():
                name = info.filename.rstrip("/")
                if not _safe_archive_name(name) or name in names or ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError()
                names.add(name)
            if "katago" not in names:
                raise ValueError()
    except (OSError, zipfile.BadZipFile, ValueError):
        raise RuntimeError("KataGo 安装包内容无效。") from None


def _run(client, command, cancel, timeout=120, on_line=None):
    channel = client.get_transport().open_session(timeout=20)
    try:
        channel.exec_command(command)
        channel.shutdown_write()
        end = time.monotonic() + timeout
        output = bytearray()
        pending = bytearray()
        while True:
            _cancelled(cancel)
            if time.monotonic() > end:
                raise RuntimeError("远程安装超时，请检查服务器网络和磁盘空间。")
            for is_stdout, ready, receive in ((True, channel.recv_ready, channel.recv),
                                               (False, channel.recv_stderr_ready, channel.recv_stderr)):
                if ready():
                    data = receive(16384)
                    output.extend(data)
                    if on_line and is_stdout:
                        pending.extend(data)
                        while b"\n" in pending:
                            line, _, remainder = pending.partition(b"\n")
                            pending[:] = remainder
                            on_line(line.decode("utf-8", "replace"))
                        if len(pending) > 4096:
                            del pending[:-4096]
                    if len(output) > 32768:
                        del output[:-32768]
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                return channel.recv_exit_status(), bytes(output).decode("utf-8", "replace")
            if channel.closed and not channel.recv_ready() and not channel.recv_stderr_ready():
                return 1, ""
            time.sleep(0.05)
    finally:
        channel.close()


def _run_required(client, command, cancel, message, timeout=120):
    code, output = _run(client, command, cancel, timeout)
    if code:
        detail = ""
        lowered = output.lower()
        if "no space left" in lowered:
            detail = "服务器磁盘空间不足。"
        elif "permission denied" in lowered:
            detail = "服务器用户目录没有足够的权限。"
        elif "temporary failure in name resolution" in lowered or "name or service not known" in lowered:
            detail = "服务器无法解析下载地址。"
        raise RuntimeError(message + detail)
    return output


def _network_available(client, python, url, cancel):
    command = (shlex.quote(python) + " -c " + shlex.quote(_NETWORK_CHECK)
               + " " + shlex.quote(url))
    try:
        code, _ = _run(client, command, cancel, 20)
        return code == 0
    except RuntimeError:
        _cancelled(cancel)
        return False


def _remote_platform(client, cancel):
    value = _run_required(client, "uname -s; uname -m", cancel, "无法检测服务器系统。")
    lines = {line.strip() for line in value.splitlines()}
    if "Linux" not in lines or "x86_64" not in lines:
        raise RuntimeError("自动安装目前支持 Linux x86_64；此服务器需手动安装对应架构的软件。")


def _new_directory(sftp, root, kind):
    base = root.rsplit("/workers/", 1)[0]
    managed = _mkdirs(sftp, base, "managed")
    folder = managed + "/" + kind + "-" + f"{time.time_ns():016x}"[-16:] + "-" + uuid.uuid4().hex[:8]
    sftp.mkdir(folder, mode=0o700)
    return folder


def _upload(sftp, path, data, report, cancel):
    with sftp.open(path, "wx") as out:
        out.set_pipelined(True)
        last = time.monotonic()
        for offset in range(0, len(data), 256 * 1024):
            _cancelled(cancel)
            out.write(data[offset:offset + 256 * 1024])
            now = time.monotonic()
            if now - last >= 1:
                report(f"正在传送到服务器：{min(100, offset * 100 // len(data))}%")
                last = now


def _ready(sftp, folder):
    with sftp.open(folder + "/.qixi-ready", "wx") as marker:
        marker.write(b"qixi-managed-v1\n")


def _install_python(client, root, report, cancel):
    code, _ = _run(client, "command -v tar", cancel)
    if code:
        raise RuntimeError("服务器缺少 tar，无法解压 Python；请先安装 tar。")
    data = _download("python", report, cancel)
    _validate_python_archive(data)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        folder = _new_directory(sftp, root, "python")
        archive = folder + "/python.tar.gz"
        _upload(sftp, archive, data, report, cancel)
        report("正在服务器上解压并检查 Python…")
        _run_required(client, "tar -xzf " + shlex.quote(archive) + " -C " + shlex.quote(folder),
                      cancel, "服务器无法解压 Python，请检查 tar 和磁盘空间。", 300)
        python = folder + "/python/bin/python3.12"
        _run_required(client, shlex.quote(python) + " -c 'import ssl,ensurepip; print(123)'", cancel,
                      "Python 无法运行；请检查服务器 glibc 和系统依赖。")
        _ready(sftp, folder)
    return python


def _install_cuda_runtime(client, target, folder, variant, report, cancel):
    """Prepare pinned NVIDIA libraries beside one managed analysis engine."""
    wheels = _CUDA_WHEELS[variant]
    library_dir = folder + "/runtime/lib"
    for number, (label, path, checksum, size, package, required) in enumerate(wheels, 1):
        checksum_failed = False
        for source_index, base in enumerate(_CUDA_WHEEL_SOURCES):
            _cancelled(cancel)
            report((f"正在检查并下载独立 {label}（{number}/{len(wheels)}）…" if source_index == 0
                    else f"下载较慢或不可用，正在尝试 {label} 镜像…"))
            archive = folder + f"/runtime-{number}-{source_index}.whl"
            args = (base + path, archive, checksum, str(size), library_dir, package, required)
            command = (shlex.quote(target.python) + " -u -c " + shlex.quote(_REMOTE_CUDA_WHEEL) + " "
                       + " ".join(shlex.quote(value) for value in args))

            def on_line(line):
                match = re.fullmatch(r"QIXI_PROGRESS:(\d{1,3})", line.strip())
                if match:
                    report(f"服务器正在下载 {label}（{number}/{len(wheels)}）：{min(100, int(match.group(1)))}%")
                elif line.strip() == "QIXI_EXTRACTING":
                    report(f"正在校验并解压独立 {label}（{number}/{len(wheels)}）…")

            try:
                code, output = _run(client, command, cancel, 1830, on_line)
            except RuntimeError:
                _cancelled(cancel)
                code, output = 1, ""
            if code == 0:
                break
            if code == 2:
                detail = "服务器磁盘空间不足。" if "disk" in output.lower() or "no space left" in output.lower() else "运行库解压或校验失败。"
                raise RuntimeError("无法准备独立 CUDA 运行库：" + detail)
            checksum_failed |= "QIXI_CUDA_SETUP_FAILED:checksum" in output
        else:
            if checksum_failed:
                raise RuntimeError(f"{label} 下载包校验未通过，已停止使用该文件。")
            raise RuntimeError(f"服务器无法从官方源或镜像下载 {label}，请检查网络后重试。")


def _install_katago(client, target, component, variant, report, cancel):
    key = ANALYSIS_ASSETS[variant] if component == "analysis" else variant
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        folder = _new_directory(sftp, target.root, "katago-" + component + "-" + variant)
        path, checksum, size, _ = ASSETS[key]
        archive = folder + "/katago-remote.zip"
        arguments = (_GITHUB + path, archive, checksum, str(size))
        command = (shlex.quote(target.python) + " -u -c " + shlex.quote(_REMOTE_FETCH) + " "
                   + " ".join(shlex.quote(value) for value in arguments))
        report("正在尝试由服务器直接下载 KataGo…")

        def on_line(line):
            match = re.fullmatch(r"QIXI_PROGRESS:(\d{1,3})", line.strip())
            if match:
                report(f"服务器正在下载 KataGo：{min(100, int(match.group(1)))}%")

        try:
            code, _ = _run(client, command, cancel, 900, on_line)
        except RuntimeError:
            _cancelled(cancel)
            code = 1
        if code:
            _cancelled(cancel)
            report("服务器无法直接下载，正在改用本机下载并上传…")
            data = _download(key, report, cancel)
            _validate_katago_archive(data)
            archive = folder + "/katago-local.zip"
            _upload(sftp, archive, data, report, cancel)
        report("正在服务器上解压 KataGo…")
        script = "import sys,zipfile;zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])"
        command = (shlex.quote(target.python) + " -c " + shlex.quote(script) + " "
                   + shlex.quote(archive) + " " + shlex.quote(folder))
        _run_required(client, command, cancel, "无法解压 KataGo，请检查服务器 Python 和磁盘空间。", 300)
        sftp.chmod(folder + "/katago", 0o700)
        if component == "analysis" and variant in _CUDA_WHEELS:
            _install_cuda_runtime(client, target, folder, variant, report, cancel)
        _ready(sftp, folder)


def _install_model(client, target, report, cancel):
    local = PROJECT / DEFAULT_GO_MODEL
    data = None
    if local.is_file() and not local.is_symlink() and local.stat().st_size == ASSETS["model"][2]:
        report("正在校验本机默认围棋模型…")
        with local.open("rb") as source:
            candidate = source.read(ASSETS["model"][2] + 1)
        if len(candidate) == ASSETS["model"][2] and hashlib.sha256(candidate).hexdigest() == ASSETS["model"][1]:
            data = candidate
    if data is None:
        data = _download("model", report, cancel)
    report("正在准备独立的远程组件目录…")
    root = _deploy(client, force_new=True, include_model=False)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        directory = _mkdirs(sftp, root, "app/models/katago")
        _upload(sftp, directory + "/" + local.name, data, report, cancel)
        with sftp.open(root + "/.qixi-model-ready", "wx") as marker:
            marker.write((ASSETS["model"][1] + "\n").encode("ascii"))
    return root


def _install_gomoku(client, target, variant, report, cancel):
    preferred = getattr(target, "python", None) or _detect_python(client, target.root)
    candidates = [preferred] if preferred else []
    python = None

    def supports_venv(candidate):
        version = _probe_python(client, candidate)
        if not version or not ((3, 10) <= tuple(map(int, version.split("."))) <= (3, 12)):
            return False
        try:
            code, _ = _run(client, shlex.quote(candidate) + " -c 'import venv, ensurepip, ssl'", cancel, 30)
            return code == 0
        except RuntimeError:
            _cancelled(cancel)
            return False

    if preferred and supports_venv(preferred):
        python = preferred
    else:
        for candidate in [*_python_candidates(client, target.root), "python3"]:
            if candidate not in candidates and supports_venv(candidate):
                python = candidate
                break
    if not python:
        report("未找到适合安装五子棋依赖的 Python，正在准备独立 Python 3.12…")
        python = _install_python(client, target.root, report, cancel)
    with client.open_sftp() as sftp:
        folder = _new_directory(sftp, target.root, "env")
        report("正在创建独立的五子棋环境…")
        _run_required(client, shlex.quote(python) + " -m venv " + shlex.quote(folder), cancel,
                      "无法创建 Python 环境，请检查服务器磁盘空间。", 300)
        env_python = folder + "/bin/python"
        prefix = shlex.quote(env_python) + " -m pip --isolated install --no-input --no-cache-dir --timeout 30 --retries 2 "
        report("正在检查服务器下载网络并安装 NumPy…")
        code = 1
        if _network_available(client, env_python, "https://pypi.org/simple/numpy/", cancel):
            code, _ = _run(client, prefix + "numpy==1.26.4", cancel, 900)
        if code:
            report("官方源不可用，正在尝试 NumPy 镜像…")
            if not _network_available(client, env_python, "https://pypi.tuna.tsinghua.edu.cn/simple/numpy/", cancel):
                raise RuntimeError("服务器无法连接 NumPy 官方源和镜像，请检查网络。")
            _run_required(client, prefix + "--index-url https://pypi.tuna.tsinghua.edu.cn/simple numpy==1.26.4",
                          cancel, "安装 NumPy 失败，请检查服务器网络和磁盘空间。", 900)
        report("正在检查 PyTorch 下载网络，安装可能需要较长时间和数 GB 空间…")
        code = 1
        if _network_available(client, env_python, TORCH_INDEX[variant] + "/torch/", cancel):
            # The remote wrapper terminates and waits for pip before a mirror attempt.
            timed = shlex.quote(env_python) + " -u -c " + shlex.quote(_PIP_TIMEOUT) + " " + prefix
            version = "2.12.1+cu130" if variant == "cu130" else "2.5.0"
            code, _ = _run(client, timed + "--index-url " + TORCH_INDEX[variant] + " torch==" + version, cancel, 930)
        if code:
            _cancelled(cancel)
            mirror, version = TORCH_MIRROR[variant]
            report("PyTorch 官方源不可用或下载过慢，正在尝试镜像…")
            if not _network_available(client, env_python, mirror, cancel):
                raise RuntimeError("服务器无法连接 PyTorch 官方源和镜像，请检查网络。")
            _run_required(client, prefix + "--index-url https://pypi.tuna.tsinghua.edu.cn/simple --find-links "
                          + mirror + " torch==" + version, cancel,
                          "安装 PyTorch 失败，请检查服务器网络、显卡方案和磁盘空间。", 3600)
        _run_required(client, shlex.quote(env_python) + " -c 'import numpy,torch; print(123)'", cancel,
                      "五子棋依赖安装后无法导入。", 120)
        _ready(sftp, folder)
    return env_python


def install(target, component, variant, report, cancel):
    """Install only the component explicitly selected by the user."""
    choices = {"python": {""}, "model": {""}, "analysis": set(ANALYSIS_ASSETS),
               "contribution": {"opencl", "cuda", "rocm", "cuda132"}, "gomoku": set(TORCH_INDEX)}
    if component not in choices or variant not in choices[component]:
        raise ValueError("安装项目或显卡后端无效。")
    client = _connect(target.address, target.password, target.fingerprint)
    try:
        client.get_transport().set_keepalive(20)
        _remote_platform(client, cancel)
        # Refresh the deployed worker when the local bundle changed, then run
        # every install against the current code instead of a stale copy.
        target = replace(target, root=_deploy(client))
        if component == "python":
            python = _install_python(client, target.root, report, cancel)
            target = replace(target, python=python)
        elif component == "model":
            target = replace(target, root=_install_model(client, target, report, cancel))
        elif component in ("analysis", "contribution"):
            _install_katago(client, target, component, variant, report, cancel)
        else:
            python = _install_gomoku(client, target, variant, report, cancel)
            target = replace(target, python=python)
        report("正在重新检查远程环境…")
        if (getattr(target, "capabilities", None) or {}).get("autoDL"):
            python, status = _image_python(client, target.root, target.checks, target.python)
        else:
            python, status = _checked_python(client, target.root, getattr(target, "checks", None),
                                             preferred=target.python, prefer_gpu=False)
        target = replace(target, python=python, capabilities=status)
        return target, status
    finally:
        client.close()


def recheck(target, checks=None):
    previous = getattr(target, "checks", None)
    if checks is not None:
        target = replace(target, checks=validate_checks(checks))
    client = _connect(target.address, target.password, target.fingerprint)
    try:
        target = replace(target, root=_deploy(client))
        if (getattr(target, "capabilities", None) or {}).get("autoDL"):
            python, status = _image_python(client, target.root, target.checks, target.python)
            return replace(target, python=python, capabilities=status), status
        already_checked_torch = bool(previous and (previous["gomoku"] or previous["training"]))
        python, status = _checked_python(client, target.root, getattr(target, "checks", None),
                                         preferred=target.python if previous is not None else None,
                                         prefer_gpu=not already_checked_torch)
        return replace(target, python=python, capabilities=status), status
    finally:
        client.close()


class InstallJobs:
    def __init__(self, sessions):
        self.sessions = sessions
        self.lock = threading.Lock()
        self.jobs = {}
        self.closed = False

    def start(self, target, component, variant):
        choices = {"python": {""}, "model": {""}, "analysis": set(ANALYSIS_ASSETS),
                   "contribution": {"opencl", "cuda", "rocm", "cuda132"}, "gomoku": set(TORCH_INDEX)}
        if (not isinstance(component, str) or not isinstance(variant, str)
                or component not in choices or variant not in choices[component]):
            raise ValueError("安装项目或显卡后端无效。")
        if (getattr(target, "capabilities", None) or {}).get("autoDL"):
            if (component, variant) not in (("python", ""), ("gomoku", "cu130"), ("contribution", "cuda132")):
                raise ValueError("AutoDL 仅支持补齐 Python、CUDA 版五子棋依赖和官方贡献引擎。")
        identity = (target.address.host, target.address.port, target.address.username)
        token = secrets.token_urlsafe(24)
        cancel = threading.Event()
        with self.lock:
            if self.closed:
                raise RuntimeError("棋习正在关闭。")
            if any(item["identity"] == identity and item["state"] == "running" for item in self.jobs.values()):
                raise RuntimeError("这台服务器已有安装任务，请等待完成。")
            for old in list(self.jobs):
                if len(self.jobs) < 32:
                    break
                if self.jobs[old]["state"] != "running":
                    del self.jobs[old]
            if len(self.jobs) >= 32:
                raise RuntimeError("安装任务过多，请等待已有任务完成。")
            self.jobs[token] = {"state": "running", "message": "正在准备安装…", "identity": identity,
                                "cancel": cancel, "result": None}

        def report(message):
            with self.lock:
                if token in self.jobs:
                    self.jobs[token]["message"] = message

        def run():
            try:
                updated, status = install(target, component, variant, report, cancel)
                _cancelled(cancel)
                session_id = self.sessions.add(updated)
                result = {"sessionId": session_id, "host": updated.alias, "capabilities": status}
                with self.lock:
                    self.jobs[token].update(state="finished", message="安装完成，已重新检查。", result=result)
            except (ValueError, RuntimeError) as error:
                retry = None if cancel.is_set() else {"sessionId": self.sessions.add(target)}
                with self.lock:
                    self.jobs[token].update(state="failed", message=str(error), result=retry)
            except Exception:
                retry = None if cancel.is_set() else {"sessionId": self.sessions.add(target)}
                with self.lock:
                    self.jobs[token].update(state="failed", message="远程安装失败，请检查网络、权限和磁盘空间。", result=retry)

        threading.Thread(target=run, daemon=True).start()
        return token

    def status(self, token):
        if not isinstance(token, str) or len(token) > 100:
            raise ValueError("安装任务不存在。")
        with self.lock:
            item = self.jobs.get(token)
            if not item:
                raise ValueError("安装任务不存在。")
            return {"state": item["state"], "message": item["message"], "result": item["result"]}

    def close(self):
        with self.lock:
            self.closed = True
            for item in self.jobs.values():
                if item["state"] == "running":
                    item["cancel"].set()
