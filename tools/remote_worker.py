#!/usr/bin/env python3
"""Fixed, SSH-only remote Qixi worker. Install on a trusted Linux compute host."""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))
MAX_FRAME = 4_000_000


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


def katago(mode):
    candidate = ROOT / "bin" / ("katago-contribute" if mode == "contribution" else "katago-analysis")
    result = str(candidate) if candidate.is_file() else shutil.which("katago")
    if not result:
        raise FileNotFoundError("未安装 KataGo 引擎")
    return result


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
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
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
    fd = os.memfd_create("qixi-katago-config", os.MFD_CLOEXEC)
    command = [exe, "contribute", "-config", f"/proc/self/fd/{fd}", "-base-dir", str(base),
               "-delete-unused-models-after", "20000"]
    cert = Path(exe).resolve().parent / "cacert.pem"
    if cert.is_file():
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
                if hashlib.file_digest(stream, "sha256").hexdigest() == sha:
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


def check():
    try:
        import torch
        from az import Network
        torch_ok = callable(Network)
        cuda = bool(torch.cuda.is_available())
    except (ImportError, OSError):
        torch_ok = cuda = False
    def found(mode):
        try:
            return bool(katago(mode))
        except FileNotFoundError:
            return False
    from setup_katago import NETWORK
    net = APP / "models" / "katago" / NETWORK
    emit({"protocol": 1, "analysis": found("analysis") and net.is_file(),
          "contribution": found("contribution") and hasattr(os, "memfd_create"),
          "gomoku": torch_ok and (APP / "models" / "gomoku-checkpoints" / "manifest.json").is_file(),
          "training": torch_ok and (APP / "training.py").is_file(), "cuda": cuda})


def main():
    modes = {"analysis": analysis, "analysis-custom": lambda: analysis(custom=True),
             "contribution": contribution, "training": training, "gomoku": gomoku, "check": check}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        return 2
    # Honor a dedicated venv when present without any extra SSH command interpolation.
    python = ROOT / ".venv" / "bin" / "python"
    if python.is_file() and Path(sys.executable) != python:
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
