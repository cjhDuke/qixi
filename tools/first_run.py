"""探测可用环境，按需安装依赖，优先复验上次选择的解释器。"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_env


PROFILE_NAME = "release-profile.json"
MARKER_NAME = ".qixi-launcher.txt"
EDITION_LABELS = {"cpu": "CPU 版", "nvidia": "NVIDIA 版", "auto": "开发版"}
SOURCE_LABELS = {
    "venv": "项目 .venv",
    "runtime": "随包轻量 runtime",
    "current": "当前解释器",
    "explicit": "指定解释器",
    "py-launcher": "py 启动器",
    "conda": "Conda 环境",
    "uv": "uv 环境",
    "path": "PATH 环境",
}
MIB = 1024 * 1024
GIB = 1024 * MIB
PIP_PROGRESS = re.compile(r"^\s*Progress\s+(\d+)\s+of\s+(\d+)\s*$", re.IGNORECASE)
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PROGRESS_CAP = 0.95


def initial_window_geometry(screen_width, screen_height):
    """Choose a centered first-run window that leaves room for the action buttons."""
    screen_width = max(320, int(screen_width))
    screen_height = max(240, int(screen_height))
    width = min(760, screen_width, max(600, screen_width - 80))
    height = min(680, screen_height, max(460, screen_height - 140))
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // 3)
    return width, height, x, y


@dataclass(frozen=True)
class SetupPlan:
    edition: str
    force_cpu: bool
    ready: bool
    no_nvidia: bool
    driver_blocked: bool
    cpu_fallback: bool
    notice: str
    headline: str
    summary: str
    missing_text: str
    location_text: str
    size_text: str
    error: str
    commands: tuple[tuple[str, ...], ...] = ()
    offline_install: bool = False


@dataclass
class InstallProgressState:
    commands: list[list[str]]
    expected_download_bytes: int
    overall_value: float = 0.0
    command_index: int = 0
    command_expected_bytes: int = 0
    completed_bytes: int = 0
    current_received: int | None = None
    current_total: int | None = None
    weights: tuple[int, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.weights = tuple(command_weight(command) for command in self.commands)

    def _bounds(self, index: int) -> tuple[float, float]:
        total = sum(self.weights) or 1
        base = sum(self.weights[:index]) / total * PROGRESS_CAP
        span = self.weights[index] / total * PROGRESS_CAP
        return base, span

    def start_command(self, index: int) -> float:
        self.command_index = index
        self.command_expected_bytes = command_download_bytes(
            self.commands[index], self.expected_download_bytes,
        )
        self.completed_bytes = 0
        self.current_received = None
        self.current_total = None
        base, _ = self._bounds(index)
        self.overall_value = max(self.overall_value, base)
        return self.overall_value

    def finish_command(self) -> float:
        base, span = self._bounds(self.command_index)
        self.overall_value = max(self.overall_value, base + span)
        return self.overall_value

    def feed_line(self, line: str) -> dict[str, object] | None:
        progress = parse_pip_progress(line)
        if progress:
            received, total = progress
            if (self.current_received is not None and self.current_total is not None
                    and received < self.current_received):
                self.completed_bytes += self.current_total
            self.current_received = received
            self.current_total = total
            downloaded = self.completed_bytes + received
            fraction = min(0.98, downloaded / max(1, self.command_expected_bytes))
            base, span = self._bounds(self.command_index)
            self.overall_value = max(
                self.overall_value,
                min(PROGRESS_CAP, base + span * (0.05 + 0.90 * fraction)),
            )
            detail = (
                f"当前文件 {format_size(received)} / {format_size(total)}"
                f" · 累计已下载 {format_size(downloaded)}"
            )
            return {"kind": "progress", "overall": self.overall_value, "detail": detail}
        clean = strip_ansi(line).strip()
        wheel = processed_wheel(clean)
        if wheel is not None:
            try:
                size = wheel.stat().st_size
            except OSError:
                size = 0
            if size > 0:
                self.completed_bytes += size
                self.current_received = None
                self.current_total = None
                fraction = min(0.98, self.completed_bytes / max(1, self.command_expected_bytes))
                base, span = self._bounds(self.command_index)
                self.overall_value = max(
                    self.overall_value,
                    min(PROGRESS_CAP, base + span * (0.05 + 0.90 * fraction)),
                )
                detail = (
                    f"离线准备 {wheel.name} · 累计 {format_size(self.completed_bytes)}"
                    f" / {format_size(self.command_expected_bytes)}"
                )
                return {"kind": "progress", "overall": self.overall_value, "detail": detail}
        description = describe_pip_line(line)
        if not description:
            return None
        if clean.startswith(("Installing collected packages", "Successfully installed")):
            within = 1.0 if clean.startswith("Successfully installed") else 0.92
            base, span = self._bounds(self.command_index)
            self.overall_value = max(
                self.overall_value,
                min(PROGRESS_CAP, base + span * within),
            )
            return {"kind": "progress", "overall": self.overall_value, "detail": description}
        return {"kind": "status", "detail": description}


def load_release_profile(root: Path = ROOT) -> dict[str, object]:
    path = Path(root) / PROFILE_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        payload = {}
    edition = str(payload.get("edition", "auto")).lower() if isinstance(payload, dict) else "auto"
    if edition not in ("cpu", "nvidia"):
        edition = "auto"
    display_name = str(payload.get("displayName") or "") if isinstance(payload, dict) else ""
    return {
        "schema": 1,
        "edition": edition,
        "displayName": display_name or EDITION_LABELS[edition],
    }


def write_launcher_marker(
    python: str | Path, *, source: str, root: Path = ROOT, edition: str = "auto",
    local_only: bool = False, force_cpu: bool = False,
) -> Path:
    executable = check_env.pythonw_for(python)
    mode = "runtime-tcl" if check_env.uses_runtime_tcl(
        python, source=source, root=root,
    ) else "default"
    try:
        executable_text = str(Path(executable).resolve())
    except OSError:
        executable_text = str(executable.absolute())
    resolved = Path(executable_text)
    if resolved.is_relative_to(Path(root).resolve()):
        executable_text = str(resolved.relative_to(Path(root).resolve()))
    content = f"{executable_text}\r\n{mode}\r\n{edition}\r\n"
    if local_only or force_cpu:
        content += ("local" if local_only else "full") + ("-cpu" if force_cpu else "") + "\r\n"
    marker = Path(root) / MARKER_NAME
    marker.write_bytes(content.encode("utf-16"))
    return marker


def read_launcher_marker(root: Path = ROOT) -> tuple[str, str] | None:
    preference = _launcher_preference(root)
    return preference[:2] if preference else None


def _launcher_preference(root: Path) -> tuple[str, str, str] | None:
    marker = Path(root) / MARKER_NAME
    try:
        data = marker.read_bytes()
    except OSError:
        return None
    try:
        text = data.decode("utf-16") if data.startswith((b"\xff\xfe", b"\xfe\xff")) else data.decode("utf-8-sig")
    except UnicodeError:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    executable = Path(lines[0])
    if not executable.is_absolute():
        executable = (root / executable).resolve()
        if not executable.is_relative_to(root.resolve()):
            return None
    return str(executable), lines[1], lines[3] if len(lines) >= 4 else ""


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE.sub("", str(text))


def parse_pip_progress(line: str) -> tuple[int, int] | None:
    match = PIP_PROGRESS.match(strip_ansi(line).strip())
    if not match:
        return None
    current, total = int(match.group(1)), int(match.group(2))
    if total <= 0:
        return None
    return current, total


def _shorten(text: str, limit: int = 96) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def processed_wheel(line: str) -> Path | None:
    if not line.startswith("Processing "):
        return None
    value = line[11:].split(" (from ", 1)[0].strip().strip("\"'")
    if not value.casefold().endswith(".whl"):
        return None
    path = Path(value)
    return path if path.is_file() else None


def command_download_bytes(command: list[str] | tuple[str, ...], fallback: int) -> int:
    values = [str(part) for part in command]
    if check_env.is_offline_install(values):
        total = 0
        for index, value in enumerate(values):
            if value == "--find-links" and index + 1 < len(values):
                directory = Path(values[index + 1])
                try:
                    total = sum(
                        path.stat().st_size
                        for path in directory.glob("*.whl") if path.is_file()
                    )
                except OSError:
                    total = 0
                break
        return max(1, total)
    if command_module(command) == "pip":
        return max(1, int(fallback))
    return 1


def describe_pip_line(line: str) -> str:
    clean = strip_ansi(line).strip()
    if not clean or parse_pip_progress(clean):
        return ""
    if clean.startswith("Looking in indexes"):
        return "正在连接 Python 包索引…"
    if clean.startswith("Looking in links"):
        return "正在读取随包离线依赖…"
    if clean.startswith("Collecting "):
        return _shorten("正在解析依赖：" + clean[11:])
    if clean.startswith("Processing "):
        value = clean[11:].split(" (from ", 1)[0].strip().strip("\"'")
        name = Path(value).name if value else ""
        return _shorten("正在准备离线安装：" + (name or value))
    if clean.startswith("Downloading "):
        return _shorten("正在下载：" + clean[12:])
    if clean.startswith("Using cached "):
        return _shorten("使用本地缓存：" + clean[13:])
    if clean.startswith("Requirement already satisfied"):
        return "已有依赖满足版本要求"
    if clean.startswith("Building wheel"):
        return "正在构建依赖包…"
    if clean.startswith("Installing collected packages"):
        return "正在安装依赖包…"
    if clean.startswith("Successfully installed "):
        return "依赖安装完成"
    if clean.lower().startswith(("error:", "fatal:")):
        return _shorten(clean)
    return ""


def format_size(size: int) -> str:
    value = max(0, int(size))
    if value >= GIB:
        return f"{value / GIB:.2f} GiB"
    if value >= MIB:
        return f"{value / MIB:.1f} MiB"
    return f"{value / 1024:.0f} KiB"


def decorate_install_command(command: list[str] | tuple[str, ...]) -> list[str]:
    values = [str(part) for part in command]
    for index in range(len(values) - 2):
        if values[index] == "-m" and values[index + 1] == "pip" and values[index + 2] == "install":
            if "--progress-bar" not in values:
                values[index + 3:index + 3] = [
                    "--progress-bar", "raw",
                    "--disable-pip-version-check",
                    "--no-input",
                ]
            break
    return values


def command_module(command: list[str] | tuple[str, ...]) -> str:
    values = [str(part) for part in command]
    for index in range(len(values) - 1):
        if values[index] == "-m":
            return values[index + 1]
    return ""


def command_weight(command: list[str] | tuple[str, ...]) -> int:
    module = command_module(command)
    if module == "venv":
        return 20
    if module == "ensurepip":
        return 10
    if module == "pip":
        return 70
    return 10


def install_stage_label(command: list[str] | tuple[str, ...]) -> str:
    values = [str(part) for part in command]
    if "--write-external-layer" in values:
        return "正在配置复用本机 NumPy/PyTorch 环境"
    if check_env.is_offline_install(values):
        return "正在从随包离线 wheel 安装 Paramiko"
    module = command_module(command)
    if module == "venv":
        return "正在创建项目虚拟环境 .venv"
    if module == "ensurepip":
        return "正在准备 pip"
    if module == "pip":
        return "正在下载并安装 Python 依赖"
    return "正在执行安装步骤"


def package_labels(names: list[str], use_cuda: bool) -> str:
    labels = {
        "numpy": "NumPy",
        "torch": "PyTorch（CUDA 版）" if use_cuda else "PyTorch",
        "paramiko": "Paramiko",
        "bcrypt": "bcrypt",
        "cryptography": "cryptography",
        "invoke": "invoke",
        "pynacl": "PyNaCl",
        "cffi": "cffi",
        "pycparser": "pycparser",
    }
    return "、".join(labels.get(name, name) for name in names)


def estimate_download_bytes(
    commands: list[list[str]] | tuple[tuple[str, ...], ...], inspection,
) -> int:
    online = 0
    offline = 0
    for command in commands:
        values = [str(part) for part in command]
        if check_env.is_offline_install(values):
            offline += command_download_bytes(values, 1)
            continue
        if command_module(values) != "pip":
            continue
        joined = " ".join(values).casefold()
        if "requirements-cuda.txt" in joined or "torch==2.5.0+cu121" in joined:
            online = max(online, int(2.4 * GIB))
        elif "requirements.txt" in joined or "torch==2.5.0+cpu" in joined:
            online = max(online, int(220 * MIB))
        elif any(value.startswith("torch==") for value in values):
            online = max(online, int(220 * MIB))
        else:
            online = max(online, int(4 * MIB))
    return max(1, online + offline)


def command_installs_torch(command: list[str] | tuple[str, ...]) -> bool:
    values = [str(part) for part in command]
    if command_module(values) != "pip" or check_env.is_offline_install(values):
        return False
    joined = " ".join(values).casefold()
    return (
        "requirements-cuda.txt" in joined
        or "requirements.txt" in joined
        or any(value.startswith("torch==") for value in values)
    )


def _summary_for(inspection, candidate_count: int) -> str:
    if inspection.probe.error:
        python_text = f"Python：未找到可用解释器（{inspection.probe.error}）"
    else:
        version = ".".join(str(part) for part in (inspection.probe.version or ()))
        source = SOURCE_LABELS.get(inspection.python_source, inspection.python_source)
        python_text = f"Python {version} · {source}\n{inspection.python}"
    parts = [python_text, f"本地算力：{inspection.torch.message}"]
    if candidate_count > 1:
        parts.append(f"已检查 {candidate_count} 个候选解释器")
    return "\n".join(parts)


def make_setup_plan(
    inspection, *, edition: str = "auto", force_cpu: bool = False,
    inspections: list | tuple = (), candidate_count: int = 0,
    root: Path = ROOT,
) -> SetupPlan:
    label = EDITION_LABELS.get(edition, EDITION_LABELS["auto"])
    driver_blocked = (
        inspection.torch.code == "driver"
        or any(
            item.torch.code == "driver" and item.nvidia
            for item in inspections
        )
    )
    no_nvidia = edition == "nvidia" and not inspection.nvidia and not force_cpu
    notice = ""
    if no_nvidia:
        notice = "未检测到 NVIDIA 显卡。建议使用 CPU 版；也可以继续以 CPU 模式安装和运行。"
    elif edition == "nvidia" and driver_blocked and not force_cpu:
        notice = (
            "检测到 NVIDIA 显卡，但 CUDA 版 PyTorch 当前无法使用显卡驱动。"
            "请更新 NVIDIA 驱动，或选择以 CPU 模式继续。"
        )
    summary = _summary_for(inspection, candidate_count)
    missing_text = ""
    if not inspection.launch_ok and inspection.missing:
        import_failed = any(
            name in inspection.missing and name in inspection.probe.ssh_import_errors
            for name in inspection.missing
        )
        prefix = "缺少、版本不兼容或无法导入：" if import_failed else "缺少或需更新："
        missing_text = prefix + package_labels(inspection.missing, inspection.use_cuda)
    commands: list[list[str]] = []
    error = ""
    if not inspection.launch_ok and not (driver_blocked and not force_cpu):
        commands, error = check_env.build_install_plan(inspection, root=root)
    location_text = ""
    size_text = ""
    if commands:
        reuses_external = any(
            "--write-external-layer" in [str(part) for part in command]
            for command in commands
        )
        has_offline = any(check_env.is_offline_install(command) for command in commands)
        downloads_core = any(command_installs_torch(command) for command in commands)
        if reuses_external:
            location_text = (
                f"安装位置：{Path(root) / '.venv'}；复用本机 {inspection.python} "
                "的 NumPy/PyTorch，仅补充 Paramiko 离线依赖，不修改外部环境。"
            )
        else:
            location_text = f"安装位置：{Path(root) / '.venv'}（不会修改其他 Conda 或系统 Python 环境）"
        if downloads_core and inspection.use_cuda:
            size_text = (
                "将下载 CUDA 版 PyTorch（约 2.34 GB）及其依赖，首次安装需要联网，通常需要几分钟。"
            )
            if has_offline:
                size_text += "Paramiko 依赖使用随包离线 wheel，不额外联网。"
        elif downloads_core:
            size_text = "将下载 CPU 版 PyTorch（约 200 MB）及依赖，首次安装需要联网。"
            if has_offline:
                size_text += "Paramiko 依赖使用随包离线 wheel，不额外联网。"
        elif has_offline:
            size_text = "将从随包内置的离线 wheel 安装 Paramiko 及其依赖到 .venv，不访问网络。"
        else:
            size_text = "将补装缺少的 Python 依赖，下载量较小，需要联网。"
    offline_install = bool(commands) and not any(
        command_module(command) == "pip" and not check_env.is_offline_install(command)
        for command in commands
    )
    headline = f"{label}环境已就绪" if inspection.launch_ok else f"准备 {label} 运行环境"
    return SetupPlan(
        edition=edition,
        force_cpu=force_cpu,
        ready=bool(inspection.launch_ok),
        no_nvidia=no_nvidia,
        driver_blocked=bool(driver_blocked),
        cpu_fallback=bool(no_nvidia or (driver_blocked and not force_cpu)),
        notice=notice,
        headline=headline,
        summary=summary,
        missing_text=missing_text,
        location_text=location_text,
        size_text=size_text,
        error=error,
        commands=tuple(tuple(command) for command in commands),
        offline_install=offline_install,
    )


class InstallWorker(threading.Thread):
    def __init__(
        self, commands, inspection, *, root: Path, force_cpu: bool,
        events: queue.Queue, cancel: threading.Event,
    ) -> None:
        super().__init__(daemon=True)
        self.commands = [list(command) for command in commands]
        self.inspection = inspection
        self.root = Path(root)
        self.force_cpu = force_cpu
        self.events = events
        self.cancel = cancel
        self._process_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self.tail: list[str] = []

    def request_cancel(self) -> None:
        self.cancel.set()
        with self._process_lock:
            process = self._process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def _run_command(
        self, command: list[str], state: InstallProgressState, index: int,
        *, progress_offset: float = 0.0, progress_scale: float = 1.0,
    ) -> int:
        env = dict(os.environ)
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
            env.pop(name, None)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        process = subprocess.Popen(
            command,
            cwd=str(self.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        with self._process_lock:
            self._process = process
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                if self.cancel.is_set():
                    self.request_cancel()
                    break
                line = raw.rstrip("\r\n")
                if line:
                    self.tail.append(line)
                    if len(self.tail) > 80:
                        del self.tail[:-80]
                update = state.feed_line(line)
                if update:
                    if update["kind"] == "progress":
                        overall = progress_offset + float(update["overall"]) * progress_scale
                        self.events.put((
                            "progress", min(PROGRESS_CAP, overall), str(update["detail"]),
                        ))
                    else:
                        self.events.put(("status", str(update["detail"])))
            returncode = process.wait()
            return -999 if self.cancel.is_set() else returncode
        finally:
            with self._process_lock:
                self._process = None
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            if process.stdout is not None:
                process.stdout.close()

    def run(self) -> None:
        try:
            state = InstallProgressState(
                self.commands, estimate_download_bytes(self.commands, self.inspection),
            )
            for index, original in enumerate(self.commands):
                if self.cancel.is_set():
                    self.events.put(("cancelled",))
                    return
                state.start_command(index)
                self.events.put((
                    "stage", install_stage_label(original), state.overall_value,
                ))
                command = decorate_install_command(original)
                returncode = self._run_command(command, state, index)
                if self.cancel.is_set() or returncode == -999:
                    self.events.put(("cancelled",))
                    return
                if returncode != 0:
                    detail = "\n".join(self.tail[-12:]) if self.tail else "没有命令输出"
                    self.events.put((
                        "error",
                        f"安装命令失败（退出码 {returncode}）：\n{detail}",
                    ))
                    return
                overall = state.finish_command()
                self.events.put(("progress", overall, "当前步骤已完成"))
            target_python = check_env.venv_python(self.root)
            if target_python.is_file():
                self.events.put((
                    "progress", 0.92, "正在验证目标 .venv 的 Paramiko 实际导入…",
                ))
                imported, ssh_errors = check_env.verify_ssh_stack(target_python)
                if not imported:
                    retry_command = check_env.forced_ssh_install_command(
                        target_python, self.root,
                    )
                    if retry_command is not None:
                        self.events.put((
                            "stage",
                            "Paramiko 导入校验失败，正在用随包完整 SSH 依赖覆盖",
                            0.90,
                        ))
                        retry_state = InstallProgressState(
                            [retry_command],
                            estimate_download_bytes([retry_command], self.inspection),
                        )
                        retry_state.start_command(0)
                        returncode = self._run_command(
                            decorate_install_command(retry_command), retry_state, 0,
                            progress_offset=0.90,
                            progress_scale=0.06 / PROGRESS_CAP,
                        )
                        if self.cancel.is_set() or returncode == -999:
                            self.events.put(("cancelled",))
                            return
                        if returncode != 0:
                            detail = "\n".join(self.tail[-12:]) if self.tail else "没有命令输出"
                            self.events.put((
                                "error",
                                f"强制覆盖 SSH 依赖失败（退出码 {returncode}）：\n{detail}",
                            ))
                            return
                        self.events.put((
                            "progress", 0.96, "完整 SSH 依赖已覆盖，正在重新验证导入…",
                        ))
                        imported, ssh_errors = check_env.verify_ssh_stack(target_python)
                if not imported:
                    detail = "；".join(
                        f"{name}: {error}" for name, error in ssh_errors.items()
                    )
                    self.events.put((
                        "error", "目标 .venv 的 Paramiko 导入校验未通过：" + detail,
                    ))
                    return
            self.events.put(("progress", 0.97, "正在验证 Python、PyTorch 与 Paramiko 环境…"))
            updated, candidates = check_env.select_environment(
                root=self.root,
                current=sys.executable,
                force_cpu=self.force_cpu,
                check_dev_tools=False,
            )
            if not updated.launch_ok:
                plan = make_setup_plan(
                    updated, edition="auto", force_cpu=self.force_cpu,
                    inspections=candidates, candidate_count=len(candidates), root=self.root,
                )
                detail = plan.summary
                if plan.missing_text:
                    detail += "\n" + plan.missing_text
                if updated.torch.code == "driver":
                    detail += "\nCUDA 当前不可用；请更新 NVIDIA 驱动，或重新启动后选择 CPU 模式。"
                self.events.put(("error", "安装完成，但环境验证仍未通过：\n" + detail))
                return
            self.events.put(("success", updated))
        except Exception as exc:
            self.events.put(("error", f"{type(exc).__name__}: {exc}"))


class FirstRunApp:
    def __init__(self, root: tk.Tk, profile: dict[str, object], *, root_dir: Path = ROOT) -> None:
        self.root = root
        self.profile = profile
        self.root_dir = Path(root_dir)
        self.edition = str(profile["edition"])
        self.force_cpu = self.edition == "cpu"
        self.choose = os.environ.get("QIXI_SELECT_PYTHON") == "1"
        self.explicit = os.environ.get("QIXI_PYTHON")
        if os.environ.get("QIXI_GPU_LAUNCH") == "1":
            self.explicit = os.environ.get("QIXI_CUDA_PYTHONW") or self.explicit
        self.candidates = []
        self.exit_code = 1
        self.events: queue.Queue = queue.Queue()
        self.worker: InstallWorker | None = None
        self.cancel = threading.Event()
        self.last_plan: SetupPlan | None = None
        self.last_inspection = None
        self.progress_value = tk.DoubleVar(value=0)
        self.progress_bar: ttk.Progressbar | None = None
        self.progress_text = tk.StringVar(value="0%")
        self.status_text: tk.StringVar | None = None
        self.detail_text: tk.StringVar | None = None
        self._configure_window()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(100, self.detect)

    def _configure_window(self) -> None:
        self.root.title("棋习 · 运行环境")
        width, height, x, y = initial_window_geometry(
            self.root.winfo_screenwidth(), self.root.winfo_screenheight(),
        )
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(min(620, width), min(460, height))
        self.wrap_length = max(420, width - 110)
        self.root.configure(bg="#f6f1e8")
        self.root.option_add("*Font", ("Microsoft YaHei UI", 10))
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Qixi.Horizontal.TProgressbar",
            troughcolor="#e5ddd0",
            background="#a45132",
            bordercolor="#e5ddd0",
            lightcolor="#a45132",
            darkcolor="#a45132",
            thickness=14,
        )
        style.configure(
            "Qixi.TButton",
            padding=(16, 8),
            background="#b45a39",
            foreground="#ffffff",
            borderwidth=0,
        )
        style.map(
            "Qixi.TButton",
            background=[("active", "#98482c"), ("disabled", "#c9b7aa")],
            foreground=[("disabled", "#f4eee8")],
        )
        style.configure("Quiet.TButton", padding=(14, 8))
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(250, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _clear(self) -> None:
        for child in self.root.winfo_children():
            child.destroy()
        self.progress_bar = None
        self.status_text = None
        self.detail_text = None

    def _frame(self) -> tk.Frame:
        return tk.Frame(self.root, bg="#f6f1e8", padx=28, pady=22)

    def _title(self, parent: tk.Widget, text: str) -> None:
        tk.Label(
            parent, text=text, bg="#f6f1e8", fg="#2f2924",
            font=("Microsoft YaHei UI", 16, "bold"), anchor="w", justify="left",
        ).pack(fill="x", pady=(0, 14))

    def _message(self, parent: tk.Widget, variable: tk.StringVar | None = None, text: str = "") -> tk.StringVar:
        value = variable or tk.StringVar(value=text)
        tk.Label(
            parent, textvariable=value, bg="#f6f1e8", fg="#4a4038",
            font=("Microsoft YaHei UI", 10), anchor="w", justify="left",
            wraplength=getattr(self, "wrap_length", 600),
        ).pack(fill="x", pady=(0, 10))
        return value

    def _detail_box(self, parent: tk.Widget, text: str) -> tk.Text:
        container = tk.Frame(parent, bg="#fffdf8", highlightthickness=1,
                             highlightbackground="#ded4c5", highlightcolor="#ded4c5")
        container.pack(fill="both", expand=True, pady=(0, 4))
        widget = tk.Text(
            container, height=7, wrap="word", bg="#fffdf8", fg="#3e3731",
            relief="flat", bd=0, padx=12, pady=10,
            font=("Microsoft YaHei UI", 10),
        )
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=widget.yview)
        widget.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        self.detail_text = None
        return widget

    def _buttons(self, parent: tk.Widget, items: list[tuple[str, object, str]]) -> None:
        row = tk.Frame(parent, bg="#f6f1e8")
        row.pack(fill="x", side="bottom", pady=(16, 0))
        for text, command, kind in reversed(items):
            style = "Qixi.TButton" if kind == "primary" else "Quiet.TButton"
            ttk.Button(row, text=text, command=command, style=style).pack(side="right", padx=(8, 0))

    def detect(self, force_cpu: bool | None = None) -> None:
        if force_cpu is not None:
            self.force_cpu = bool(force_cpu)
        self.events = queue.Queue()
        self._clear()
        frame = self._frame()
        frame.pack(fill="both", expand=True)
        self._buttons(frame, [("退出", self.root.destroy, "quiet")])
        self._title(frame, f"{EDITION_LABELS[self.edition]} · 运行环境检测")
        self.status_text = self._message(
            frame, text="正在检测本机 Python 与 PyTorch 环境…",
        )
        self.detail_text = self._message(
            frame,
            text="会依次检查项目 .venv、随包运行环境、当前解释器、Conda、uv、py 启动器和 PATH。",
        )
        self.progress_bar = ttk.Progressbar(
            frame, mode="indeterminate", style="Qixi.Horizontal.TProgressbar",
        )
        self.progress_bar.pack(fill="x", pady=(8, 12))
        self.progress_bar.start(12)
        threading.Thread(
            target=self._detect_worker, args=(self.force_cpu, self.events), daemon=True,
        ).start()
        self.root.after(80, self._poll_detection)

    def _detect_worker(self, force_cpu: bool, events: queue.Queue) -> None:
        try:
            cache = None if self.choose or self.explicit else _launcher_preference(self.root_dir)
            explicit = self.explicit or (cache[0] if cache else None)
            if cache and cache[2] and os.environ.get("QIXI_GPU_LAUNCH") != "1":
                previous = check_env.specified_python(cache[0], self.root_dir)
                if previous.path.is_file():
                    saved, _ = check_env.select_environment(
                        root=self.root_dir, candidates=[previous], check_dev_tools=False,
                        force_cpu=force_cpu or cache[2].endswith("-cpu"),
                    )
                    if saved.launch_ok or (cache[2].startswith("local") and saved.local_ok):
                        events.put(("saved", saved))
                        return
            candidates = None
            if self.explicit:
                selected = check_env.specified_python(self.explicit, self.root_dir)
                if not selected.path.is_file():
                    raise ValueError(f"找不到指定解释器 {selected.path}")
                candidates = [selected]
            elif self.choose:
                candidates = check_env.discover_python_candidates(self.root_dir, current=sys.executable)
            inspection, inspections = check_env.select_environment(
                root=self.root_dir, current=sys.executable, explicit=explicit,
                candidates=candidates, force_cpu=force_cpu, check_dev_tools=False,
            )
            events.put(("ok", inspection, inspections))
        except Exception as exc:
            events.put(("error", f"{type(exc).__name__}: {exc}"))

    def _poll_detection(self) -> None:
        try:
            event = self.events.get_nowait()
        except queue.Empty:
            self.root.after(80, self._poll_detection)
            return
        if event[0] == "error":
            self.show_message("环境检测失败", event[1],
                              [("手动选择", self.select_file), ("重新检测", self.rescan)])
            return
        if event[0] == "saved":
            self.finish_ready(event[1])
            return
        _, inspection, inspections = event
        self.candidates = inspections
        if self.choose or not inspection.launch_ok:
            self.show_candidates(inspection)
            return
        self.show_inspection(inspection)

    def show_inspection(self, inspection):
        inspections = [inspection]
        self.last_inspection = inspection
        plan = make_setup_plan(
            inspection,
            edition=self.edition,
            force_cpu=self.force_cpu,
            inspections=inspections,
            candidate_count=len(inspections),
            root=self.root_dir,
        )
        self.last_plan = plan
        if plan.ready and not plan.notice:
            if self.progress_bar is not None:
                self.progress_bar.stop()
            self.finish_ready(inspection)
            return
        self.show_plan(plan)

    def select_file(self):
        name = filedialog.askopenfilename(parent=self.root, title="选择 Python 解释器",
                                          filetypes=[("Python", ("python.exe", "pythonw.exe"))])
        if name:
            self.explicit = name
            self.choose = True
            self.detect()

    def rescan(self):
        self.explicit = None
        self.choose = True
        self.detect()

    def switch_device(self, index: int) -> None:
        # 每次探测都包含 CPU 和可用的 CUDA 推理，切换算力只需重新判定。
        self.force_cpu = not self.force_cpu
        self.candidates = [
            check_env.inspect_environment(
                root=item.root, force_cpu=self.force_cpu,
                python=item.python, python_source=item.python_source,
                probe=item.probe, nvidia_adapters=item.nvidia, node_info=None, npm_info=None,
            )
            for item in self.candidates
        ]
        self.show_candidates(self.candidates[index])

    def show_candidates(self, preferred):
        self._clear()
        frame = self._frame()
        frame.pack(fill="both", expand=True)
        self._title(frame, "选择 Python 运行环境")
        pane = tk.Frame(frame, bg="#f6f1e8")
        pane.pack(fill="x", pady=(0, 10))
        table = ttk.Treeview(pane, columns=("python", "torch", "device", "status"),
                             show="headings", selectmode="browse", height=7)
        for key, title, width in (("python", "Python", 95), ("torch", "PyTorch", 150),
                                  ("device", "算力", 95), ("status", "检测结果", 200)):
            table.heading(key, text=title)
            table.column(key, width=width, minwidth=65)
        scroll = ttk.Scrollbar(pane, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="x")
        details = self._detail_box(frame, "")
        for i, item in enumerate(self.candidates):
            p = item.probe
            status = ("可用" if item.launch_ok else "仅本地可用" if item.local_ok else
                      "可切换 CPU" if p.inference_ok and item.tkinter_ok and not item.torch.ready
                      else "未通过")
            table.insert("", "end", iid=str(i), values=(
                ".".join(map(str, p.version or ())) or "未知",
                p.packages.get("torch", "未知" if p.error else "未安装"),
                "CUDA" if item.torch.code == "cuda" else "CPU" if p.inference_ok else "—", status))

        def selected():
            return self.candidates[int(table.selection()[0])]

        def refresh(event=None):
            if not table.selection():
                return
            item = selected()
            p = item.probe
            lines = [str(item.python)]
            if p.torch_file:
                lines.append(p.torch_file)
            if p.error:
                lines.append(p.error)
            elif not p.version or p.version[:2] < check_env.MIN_RUNTIME:
                lines.append("需要 Python 3.10 或以上，自动安装使用 3.12。")
            elif not p.tkinter:
                lines.append(p.tkinter_error or "缺少 Tkinter。")
            else:
                lines.append(item.torch.message)
                if not item.models_ok or not item.ui_bundle_ok:
                    lines.append("请检查内置模型和界面文件。")
                if item.local_ok and not item.launch_ok:
                    lines.append("SSH 依赖未通过检查，可直接使用本地功能。")
                    lines.extend(f"{name}: {error}" for name, error in p.ssh_import_errors.items())
            details.configure(state="normal")
            details.delete("1.0", "end")
            details.insert("1.0", "\n".join(lines))
            details.configure(state="disabled")
            if item.local_ok and not item.launch_ok and check_env.version_matches(p.version):
                ssh.pack(side="right", padx=2)
            else:
                ssh.pack_forget()
            main.configure(text="使用此环境" if item.launch_ok or item.local_ok else "查看处理方案")

        def use():
            if table.selection():
                item = selected()
                if item.launch_ok or item.local_ok:
                    self.finish_ready(item)
                else:
                    self.show_inspection(item)

        row = tk.Frame(frame, bg="#f6f1e8")
        row.pack(side="bottom", fill="x", before=pane)
        ssh = ttk.Button(row, text="配置 SSH", style="Quiet.TButton",
                         command=lambda: self.show_inspection(selected()))
        main = ttk.Button(row, command=use, style="Qixi.TButton")
        main.pack(side="right")
        buttons = [("手动选择", self.select_file), ("重新检测", self.rescan)]
        if self.edition != "cpu":
            buttons.append(("自动算力" if self.force_cpu else "以 CPU 检测",
                            lambda: self.switch_device(int(table.selection()[0]))))
        for text, action in buttons:
            ttk.Button(row, text=text, command=action, style="Quiet.TButton").pack(side="left", padx=3)
        table.bind("<<TreeviewSelect>>", refresh)
        table.bind("<Return>", lambda event: use())
        idx = str(self.candidates.index(preferred))
        table.selection_set(idx)
        table.see(idx)
        refresh()

    def show_plan(self, plan: SetupPlan) -> None:
        self._clear()
        frame = self._frame()
        frame.pack(fill="both", expand=True)
        buttons: list[tuple[str, object, str]] = [("退出", self.root.destroy, "quiet")]
        if plan.ready and plan.notice:
            buttons.insert(0, ("继续使用 CPU 启动", self._continue_ready, "primary"))
        elif plan.driver_blocked and not plan.force_cpu:
            buttons.insert(0, ("以 CPU 模式继续", lambda: self.detect(force_cpu=True), "primary"))
        elif plan.commands:
            label = "以 CPU 模式安装并启动" if plan.no_nvidia else "自动安装并启动"
            buttons.insert(0, (label, lambda: self.start_install(plan), "primary"))
        elif plan.error:
            buttons.insert(0, ("重新检测", lambda: self.detect(self.force_cpu), "quiet"))
        buttons.append(("选择环境", self.rescan, "quiet"))
        self._buttons(frame, buttons)
        self._title(frame, plan.headline)
        self.status_text = self._message(frame, text=plan.summary)
        details = []
        if plan.notice:
            details.append(plan.notice)
        if plan.missing_text:
            details.append(plan.missing_text)
        if plan.location_text:
            details.append(plan.location_text)
        if plan.size_text:
            details.append(plan.size_text)
        if plan.error:
            details.append("无法自动安装：" + plan.error)
        if plan.ready:
            details.append("启动成功后记录所选解释器，下次优先验证。")
        elif plan.commands:
            details.append("安装成功后会自动启动棋习，下次优先验证所选解释器。")
        self._detail_box(frame, "\n\n".join(details) or "没有需要处理的问题。")

    def _continue_ready(self) -> None:
        if self.last_inspection is not None:
            self.finish_ready(self.last_inspection)

    def finish_ready(self, inspection) -> None:
        try:
            check_env.launch_app(inspection, root=self.root_dir)
            try:
                write_launcher_marker(
                    inspection.python,
                    source=inspection.python_source,
                    root=self.root_dir,
                    edition=self.edition,
                    local_only=not inspection.launch_ok,
                    force_cpu=inspection.force_cpu and self.edition != "cpu",
                )
            except OSError:
                pass
        except OSError as exc:
            self.show_error("无法启动棋习", f"{type(exc).__name__}: {exc}")
            return
        self.exit_code = 0
        self.root.destroy()

    def start_install(self, plan: SetupPlan) -> None:
        if self.last_inspection is None:
            return
        self._clear()
        self.cancel.clear()
        self.progress_value.set(0)
        self.progress_text.set("0%")
        frame = self._frame()
        frame.pack(fill="both", expand=True)
        self.install_buttons = tk.Frame(frame, bg="#f6f1e8")
        self.install_buttons.pack(fill="x", side="bottom", pady=(16, 0))
        self.cancel_button = ttk.Button(
            self.install_buttons, text="取消安装", command=self.cancel_install,
            style="Quiet.TButton",
        )
        self.cancel_button.pack(side="right")
        self._title(frame, "正在准备棋习运行环境")
        self.status_text = self._message(frame, text="准备开始安装…")
        install_detail = (
            "安装过程不需要联网；点击取消或关闭窗口会中止本次安装。"
            if plan.offline_install
            else "请保持网络连接；点击取消或关闭窗口会中止本次安装。"
        )
        self.detail_text = self._message(
            frame, text=install_detail,
        )
        bar_row = tk.Frame(frame, bg="#f6f1e8")
        bar_row.pack(fill="x", pady=(8, 10))
        self.progress_bar = ttk.Progressbar(
            bar_row, mode="determinate", maximum=100, variable=self.progress_value,
            style="Qixi.Horizontal.TProgressbar",
        )
        self.progress_bar.pack(side="left", fill="x", expand=True)
        tk.Label(
            bar_row, textvariable=self.progress_text, width=7, anchor="e",
            bg="#f6f1e8", fg="#4a4038",
        ).pack(side="left", padx=(10, 0))
        self.events = queue.Queue()
        self.worker = InstallWorker(
            plan.commands, self.last_inspection, root=self.root_dir,
            force_cpu=self.force_cpu, events=self.events, cancel=self.cancel,
        )
        self.worker.start()
        self.root.after(80, self._poll_install)

    def _set_progress(self, overall: float, detail: str | None = None) -> None:
        percent = max(0.0, min(100.0, float(overall) * 100.0))
        self.progress_value.set(percent)
        self.progress_text.set(f"{percent:.0f}%")
        if detail and self.detail_text is not None:
            self.detail_text.set(detail)

    def _poll_install(self) -> None:
        try:
            event = self.events.get_nowait()
        except queue.Empty:
            self.root.after(80, self._poll_install)
            return
        kind = event[0]
        if kind == "stage":
            if self.status_text is not None:
                self.status_text.set(event[1])
            self._set_progress(event[2])
            self.root.after(80, self._poll_install)
        elif kind == "progress":
            self._set_progress(event[1], event[2])
            self.root.after(80, self._poll_install)
        elif kind == "status":
            if self.detail_text is not None:
                self.detail_text.set(event[1])
            self.root.after(80, self._poll_install)
        elif kind == "cancelled":
            self.worker = None
            self.show_message(
                "已取消安装",
                "没有写入环境就绪标记，下次启动会重新检测并提示安装。",
                [("重新检测", lambda: self.detect(self.force_cpu)), ("退出", self.root.destroy)],
            )
        elif kind == "error":
            self.worker = None
            self.show_error("安装失败", event[1])
        elif kind == "success":
            self.worker = None
            self._set_progress(1.0, "环境已就绪，正在启动棋习…")
            if self.status_text is not None:
                self.status_text.set("环境已就绪，正在启动棋习…")
            self.root.update_idletasks()
            self.root.after(150, lambda: self.finish_ready(event[1]))

    def cancel_install(self) -> None:
        if self.worker is None:
            return
        if self.cancel_button is not None:
            self.cancel_button.configure(state="disabled")
        if self.detail_text is not None:
            self.detail_text.set("正在取消安装…")
        self.cancel.set()
        self.worker.request_cancel()

    def show_error(self, title: str, message: str) -> None:
        self.show_message(
            title,
            message,
            [("重新检测", lambda: self.detect(self.force_cpu)), ("退出", self.root.destroy)],
        )

    def show_message(self, title: str, message: str, buttons: list[tuple[str, object]]) -> None:
        self._clear()
        frame = self._frame()
        frame.pack(fill="both", expand=True)
        row = tk.Frame(frame, bg="#f6f1e8")
        row.pack(fill="x", side="bottom", pady=(12, 0))
        for index, (label, command) in enumerate(buttons):
            style = "Qixi.TButton" if index == 0 else "Quiet.TButton"
            ttk.Button(row, text=label, command=command, style=style).pack(
                side="right", padx=(8, 0),
            )
        self._title(frame, title)
        text = tk.Text(
            frame, height=10, wrap="word", bg="#fffdf8", fg="#3e3731",
            relief="flat", padx=12, pady=10, font=("Microsoft YaHei UI", 10),
        )
        text.insert("1.0", message)
        text.configure(state="disabled")
        text.pack(fill="both", expand=True, pady=(0, 8))

    def on_close(self) -> None:
        if self.worker is not None:
            self.cancel_install()
            return
        self.root.destroy()


def main() -> int:
    import first_run_web
    root = tk.Tk()
    profile = load_release_profile(ROOT)
    exit_code = first_run_web.run_web_first_run(root, profile, root_dir=ROOT)
    if exit_code is not None:
        return exit_code
    root.deiconify()
    app = FirstRunApp(root, profile, root_dir=ROOT)
    root.mainloop()
    return app.exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        try:
            messagebox.showerror("棋习启动失败", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        raise
