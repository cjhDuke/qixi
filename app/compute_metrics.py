"""Lazy, local host compute telemetry. Never infer a percentage from app activity."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import shutil
import subprocess
import sys
import threading
import time


WINDOWS_COUNTER = r"\GPU Engine(*)\Utilization Percentage"
PDH_FMT_DOUBLE = 0x00000200
PDH_MORE_DATA = 0x800007D2
MAX_PDH_BYTES = 2 * 1024 * 1024


class _CounterData(ctypes.Union):
    _fields_ = [("double_value", ctypes.c_double), ("large_value", ctypes.c_longlong)]


class _CounterValue(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("data", _CounterData)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _CounterValue)]


ENGINE = re.compile(r"^pid_[0-9]+_(luid_0x[0-9a-f]+_0x[0-9a-f]+_phys_[0-9]+_eng_[0-9]+)_engtype_[a-z0-9_]+$",
                    re.IGNORECASE)
GPU_SOURCES = {"windows-gpu-engine": "busiest-engine", "nvidia-smi": "busiest-device"}


def _windows_cpu():
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None

    def ticks(value):
        return (value.dwHighDateTime << 32) | value.dwLowDateTime

    return ticks(kernel) + ticks(user), ticks(idle)


def _proc_cpu(line):
    words = line.split()
    if not words or words[0] != "cpu" or len(words) < 5:
        return None
    try:
        values = [int(field) for field in words[1:9]]
    except ValueError:
        return None
    if min(values) < 0:
        return None
    # guest/guest_nice are already included in user/nice, and iowait isn't active execution.
    return sum(values), values[3] + (values[4] if len(values) > 4 else 0)


def _host_cpu():
    try:
        if sys.platform == "win32":
            return _windows_cpu()
        if sys.platform.startswith("linux"):
            with open("/proc/stat", encoding="ascii") as source:
                return _proc_cpu(source.readline(256))
    except (OSError, UnicodeError):
        return None
    return None


def _cpu_percent(before, after):
    if before is None or after is None:
        return None
    total, idle = after[0] - before[0], after[1] - before[1]
    if total <= 0 or not 0 <= idle <= total:
        return None
    return round(100 * (total - idle) / total, 1)


def _engine_percent(samples):
    engine_totals = {}
    for name, amount in samples:
        match = ENGINE.fullmatch(name) if name else None
        if match is None or not 0 <= amount <= 100:
            continue
        engine = match[1].lower()
        engine_totals[engine] = engine_totals.get(engine, 0) + amount
    # Windows exposes busy time per process and engine. Sum processes sharing the exact
    # engine first, then report only the busiest engine; averaging would hide saturation.
    return round(min(100, max(engine_totals.values())), 1) if engine_totals else None


def _windows_gpu():
    # PDH is built into Windows. AddEnglishCounter avoids localized object names.
    pdh = ctypes.WinDLL("pdh")
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    size, count = wintypes.DWORD(), wintypes.DWORD()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)):
        return None
    try:
        if pdh.PdhAddEnglishCounterW(query, WINDOWS_COUNTER, 0, ctypes.byref(counter)):
            return None
        if pdh.PdhCollectQueryData(query):
            return None
        # Rate counters need two observations over a real interval.
        time.sleep(0.30)
        if pdh.PdhCollectQueryData(query):
            return None
        read = pdh.PdhGetFormattedCounterArrayW
        status = read(counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if status & 0xFFFFFFFF != PDH_MORE_DATA or not 0 < size.value <= MAX_PDH_BYTES:
            return None
        storage = ctypes.create_string_buffer(size.value)
        if read(counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), storage):
            return None
        if count.value * ctypes.sizeof(_CounterItem) > min(size.value, len(storage)):
            return None
        items = (_CounterItem * count.value).from_buffer(storage)
        # PDH_CSTATUS_VALID_DATA and PDH_CSTATUS_NEW_DATA respectively.
        return _engine_percent((item.name, item.value.data.double_value) for item in items
                               if item.value.status in (0, 1))
    finally:
        pdh.PdhCloseQuery(query)


def _nvidia_percent(output):
    values = [int(line) for value in output.splitlines()
              if (line := value.strip()).isascii() and line.isdigit() and len(line) <= 3 and int(line) <= 100]
    return max(values) if values else None


def _probe(args):
    try:
        probe = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, encoding="ascii", errors="replace", timeout=2.5,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return probe.stdout[:1_000_000]


def _host_gpu():
    if sys.platform == "win32":
        try:
            amount = _windows_gpu()
        except (OSError, ValueError):
            amount = None
        if amount is not None:
            return amount, "windows-gpu-engine"
    executable = shutil.which("nvidia-smi")
    if executable:
        amount = _nvidia_percent(_probe([executable, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"]))
        if amount is not None:
            return amount, "nvidia-smi"
    return None, None


class ComputeMetrics:
    """Start on the first snapshot request, pause after no demand, and close explicitly."""
    def __init__(self, *, cpu=_host_cpu, gpu=_host_gpu, interval=1.0, gpu_interval=5.0, idle_timeout=12.0):
        self._cpu = cpu
        self._gpu = gpu
        self._interval = interval
        self._gpu_interval = gpu_interval
        self._idle_timeout = idle_timeout
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._last_request = 0.0
        self._worker = None
        self._reset()

    def _reset(self):
        self._state = {"scope": "local-host", "sampledAt": None, "cpuPercent": None,
                       "gpuPercent": None, "gpuSource": None, "gpuScope": None, "gpuSampledAt": None}

    def snapshot(self):
        with self._lock:
            self._last_request = time.monotonic()
            if self._worker is None and not self._closed.is_set():
                self._reset()
                self._worker = threading.Thread(target=self._run, name="qixi-compute-metrics", daemon=True)
                self._worker.start()
            return dict(self._state)

    def _run(self):
        previous = self._cpu()
        last_gpu_probe = float("-inf")
        try:
            while not self._closed.wait(self._interval):
                now = time.monotonic()
                with self._lock:
                    if now - self._last_request >= self._idle_timeout:
                        break
                after = self._cpu()
                value = _cpu_percent(previous, after)
                previous = after
                with self._lock:
                    self._state.update(cpuPercent=value, sampledAt=time.time())
                if now - last_gpu_probe >= self._gpu_interval and not self._closed.is_set():
                    amount, source = self._gpu()
                    last_gpu_probe = time.monotonic()
                    with self._lock:
                        self._state.update(gpuPercent=amount, gpuSource=source, gpuScope=GPU_SOURCES.get(source),
                                           gpuSampledAt=time.time() if amount is not None else None)
        finally:
            with self._lock:
                self._worker = None

    def close(self):
        self._closed.set()
        with self._lock:
            worker = self._worker
        if worker is not None:
            worker.join(timeout=4)
