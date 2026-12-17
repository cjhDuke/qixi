"""轻量 Edge 应用窗口宿主与状态控制器，仅使用 Python 标准库。"""

from __future__ import annotations

import hmac
import http.client
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_env
import first_run

UI_STATIC_FILES = frozenset({
    "first-run.css",
    "first-run.js",
    "layout.css",
    "glass.css",
    "glisse-controls.js",
})
MAX_BODY = 16 * 1024
POLL_MS = 40
CSP_HEADER = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'"
)


def _edge_candidates():
    seen = set()
    for env_name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            for rel in (
                r"Microsoft\Edge\Application\msedge.exe",
                r"Microsoft\Edge Beta\Application\msedge.exe",
                r"Microsoft\Edge Dev\Application\msedge.exe",
            ):
                candidate = Path(base) / rel
                key = str(candidate).casefold()
                if key not in seen:
                    seen.add(key)
                    yield candidate
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for key_name in (
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
                    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
                ):
                    try:
                        with winreg.OpenKey(hive, key_name) as key:
                            candidate = Path(winreg.QueryValue(key, None))
                        key_text = str(candidate).casefold()
                        if key_text not in seen:
                            seen.add(key_text)
                            yield candidate
                    except OSError:
                        pass
        except (ImportError, OSError):
            pass


def _find_edge() -> str | None:
    for candidate in _edge_candidates():
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _inside_no_symlink(root: Path, candidate: Path) -> bool:
    try:
        root_resolved = root.resolve(strict=True)
        cand_resolved = candidate.resolve(strict=True)
        if not cand_resolved.is_relative_to(root_resolved) or not cand_resolved.is_file():
            return False
        cur = root_resolved
        for part in cand_resolved.relative_to(root_resolved).parts:
            cur = cur / part
            if cur.is_symlink():
                return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def _candidate_view(index: int, item: check_env.EnvironmentInspection) -> dict[str, object]:
    probe = item.probe
    if item.launch_ok:
        status, status_kind = "可用", "ready"
    elif item.local_ok:
        status, status_kind = "仅本地可用", "local"
    elif probe.inference_ok and item.tkinter_ok and not item.torch.ready:
        status, status_kind = "可切换 CPU", "cpu-switch"
    else:
        status, status_kind = "未通过", "error"

    lines = [str(item.python)]
    if probe.torch_file:
        lines.append(str(probe.torch_file))
    if probe.error:
        lines.append(str(probe.error))
    elif not probe.version or probe.version[:2] < check_env.MIN_RUNTIME:
        lines.append("需要 Python 3.10 或以上，自动安装使用 3.12。")
    elif not probe.tkinter:
        lines.append(probe.tkinter_error or "缺少 Tkinter。")
    else:
        lines.append(item.torch.message)
        if not item.models_ok or not item.ui_bundle_ok:
            lines.append("请检查内置模型和界面文件。")
        if item.local_ok and not item.launch_ok:
            lines.append("SSH 依赖未通过检查，可直接使用本地功能。")
            lines.extend(
                f"{name}: {error}" for name, error in probe.ssh_import_errors.items()
            )

    return {
        "index": index,
        "pythonVersion": ".".join(map(str, probe.version or ())) or "未知",
        "torchVersion": probe.packages.get("torch", "未知" if probe.error else "未安装"),
        "device": "CUDA" if item.torch.code == "cuda" else "CPU" if probe.inference_ok else "—",
        "status": status,
        "statusKind": status_kind,
        "sourceLabel": first_run.SOURCE_LABELS.get(item.python_source, item.python_source),
        "canUse": bool(item.launch_ok or item.local_ok),
        "canConfigureSsh": bool(
            item.local_ok and not item.launch_ok and check_env.version_matches(probe.version)
        ),
        "details": lines,
    }


def _plan_view(plan: first_run.SetupPlan) -> dict[str, object]:
    sections: list[dict[str, str]] = []
    if plan.notice:
        sections.append({"label": "注意事项", "text": plan.notice})
    if plan.missing_text:
        sections.append({"label": "缺失项", "text": plan.missing_text})
    if plan.location_text:
        sections.append({"label": "安装位置", "text": plan.location_text})
    if plan.size_text:
        sections.append({"label": "下载与体量", "text": plan.size_text})
    if plan.error:
        sections.append({"label": "无法自动安装", "text": plan.error})
    if plan.ready:
        sections.append({"label": "后续说明", "text": "启动成功后记录所选解释器，下次优先验证。"})
    elif plan.commands:
        sections.append({"label": "后续说明", "text": "安装成功后会自动启动棋习，下次优先验证所选解释器。"})

    primary_action: str | None = None
    primary_label = ""
    can_retry = False
    if plan.ready and plan.notice:
        primary_action = "continue_cpu"
        primary_label = "继续使用 CPU 启动"
    elif plan.driver_blocked and not plan.force_cpu:
        primary_action = "detect_cpu"
        primary_label = "以 CPU 模式继续"
    elif plan.commands:
        primary_action = "install"
        primary_label = "以 CPU 模式安装并启动" if plan.no_nvidia else "自动安装并启动"
    elif plan.error:
        can_retry = True

    return {
        "headline": plan.headline,
        "summary": plan.summary,
        "ready": plan.ready,
        "notice": plan.notice,
        "sections": sections,
        "primaryAction": primary_action,
        "primaryLabel": primary_label,
        "canRetry": can_retry,
    }


class FirstRunController:
    def __init__(
        self,
        profile: dict[str, object],
        *,
        root_dir: Path | str = first_run.ROOT,
        on_request_file=None,
        on_exit=None,
    ) -> None:
        self.profile = profile
        self.root_dir = Path(root_dir)
        self.on_request_file = on_request_file
        self.on_exit = on_exit

        self._lock = threading.RLock()
        self.edition = str(profile.get("edition", "auto")).lower()
        if self.edition not in first_run.EDITION_LABELS:
            self.edition = "auto"
        self.edition_label = str(
            profile.get("displayName") or first_run.EDITION_LABELS[self.edition]
        )
        self.force_cpu = self.edition == "cpu"
        self.choose = os.environ.get("QIXI_SELECT_PYTHON") == "1"
        self.explicit = os.environ.get("QIXI_PYTHON")
        if os.environ.get("QIXI_GPU_LAUNCH") == "1":
            self.explicit = os.environ.get("QIXI_CUDA_PYTHONW") or self.explicit

        self.candidates: list[check_env.EnvironmentInspection] = []
        self.selected_index = 0
        self.last_inspection: check_env.EnvironmentInspection | None = None
        self.last_plan: first_run.SetupPlan | None = None
        self.exit_code = 1

        self.phase = "detecting"
        self.title = f"{first_run.EDITION_LABELS[self.edition]} · 运行环境检测"
        self.status = "正在检测本机 Python 与 PyTorch 环境…"
        self.detail = "会依次检查项目 .venv、随包运行环境、当前解释器、Conda、uv、py 启动器和 PATH。"

        self.worker: first_run.InstallWorker | None = None
        self.cancel = threading.Event()
        self.install_progress = 0.0
        self.install_stage = ""
        self.install_detail = ""
        self.install_cancelling = False
        self.install_offline = False
        self.message_payload: dict[str, object] | None = None
        self._detect_seq = 0

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            candidates = [
                _candidate_view(index, item)
                for index, item in enumerate(self.candidates)
            ]
            selected = self.selected_index
            if candidates and not (0 <= selected < len(candidates)):
                selected = 0

            plan_dict = _plan_view(self.last_plan) if self.phase == "plan" and self.last_plan else None
            install_dict = None
            if self.phase == "installing":
                percent = int(round(max(0.0, min(1.0, self.install_progress)) * 100))
                install_dict = {
                    "progress": max(0.0, min(1.0, float(self.install_progress))),
                    "percent": percent,
                    "stage": self.install_stage,
                    "detail": self.install_detail,
                    "cancelling": self.install_cancelling,
                    "offline": self.install_offline,
                }
            message_dict = dict(self.message_payload) if self.phase == "message" and self.message_payload else None

            return {
                "phase": self.phase,
                "edition": self.edition,
                "editionLabel": self.edition_label,
                "forceCpu": self.force_cpu,
                "canToggleCpu": self.edition != "cpu",
                "title": self.title,
                "status": self.status,
                "detail": self.detail,
                "selectedIndex": selected,
                "candidates": candidates,
                "plan": plan_dict,
                "install": install_dict,
                "message": message_dict,
            }

    def start_detect(self, force_cpu: bool | None = None) -> None:
        with self._lock:
            if force_cpu is not None:
                self.force_cpu = bool(force_cpu)
            self._detect_seq += 1
            seq = self._detect_seq
            self.phase = "detecting"
            self.title = f"{first_run.EDITION_LABELS[self.edition]} · 运行环境检测"
            self.status = "正在检测本机 Python 与 PyTorch 环境…"
            self.detail = "会依次检查项目 .venv、随包运行环境、当前解释器、Conda、uv、py 启动器和 PATH。"
            self.message_payload = None
            target_force_cpu = self.force_cpu
            choose = self.choose
            explicit_value = self.explicit

        def worker() -> None:
            try:
                cache = None if choose or explicit_value else first_run._launcher_preference(self.root_dir)
                explicit = explicit_value or (cache[0] if cache else None)
                if cache and cache[2] and os.environ.get("QIXI_GPU_LAUNCH") != "1":
                    previous = check_env.specified_python(cache[0], self.root_dir)
                    if previous.path.is_file():
                        saved, _ = check_env.select_environment(
                            root=self.root_dir,
                            candidates=[previous],
                            check_dev_tools=False,
                            force_cpu=target_force_cpu or cache[2].endswith("-cpu"),
                        )
                        if saved.launch_ok or (cache[2].startswith("local") and saved.local_ok):
                            with self._lock:
                                if seq != self._detect_seq:
                                    return
                                self.finish_ready(saved)
                            return

                candidates = None
                if explicit_value:
                    selected = check_env.specified_python(explicit_value, self.root_dir)
                    if not selected.path.is_file():
                        raise ValueError(f"找不到指定解释器 {selected.path}")
                    candidates = [selected]
                elif choose:
                    candidates = check_env.discover_python_candidates(
                        self.root_dir, current=sys.executable,
                    )
                inspection, inspections = check_env.select_environment(
                    root=self.root_dir,
                    current=sys.executable,
                    explicit=explicit,
                    candidates=candidates,
                    force_cpu=target_force_cpu,
                    check_dev_tools=False,
                )
            except Exception as exc:
                with self._lock:
                    if seq != self._detect_seq:
                        return
                    self._set_message(
                        "环境检测失败",
                        f"{type(exc).__name__}: {exc}",
                        [
                            {"id": "select_file", "label": "手动选择", "primary": True},
                            {"id": "rescan", "label": "重新检测", "primary": False},
                        ],
                    )
                return

            with self._lock:
                if seq != self._detect_seq:
                    return
                self.candidates = list(inspections)
                if choose or not inspection.launch_ok:
                    self._show_candidates(inspection)
                else:
                    self.show_inspection(inspection)

        threading.Thread(target=worker, daemon=True).start()

    def _show_candidates(self, preferred: check_env.EnvironmentInspection) -> None:
        self.phase = "candidates"
        self.title = "选择 Python 运行环境"
        self.status = ""
        self.detail = ""
        self.message_payload = None
        try:
            self.selected_index = self.candidates.index(preferred)
        except ValueError:
            self.selected_index = 0

    def show_inspection(self, inspection: check_env.EnvironmentInspection) -> None:
        self.last_inspection = inspection
        plan = first_run.make_setup_plan(
            inspection,
            edition=self.edition,
            force_cpu=self.force_cpu,
            inspections=[inspection],
            candidate_count=1,
            root=self.root_dir,
        )
        self.last_plan = plan
        if plan.ready and not plan.notice:
            self.finish_ready(inspection)
            return
        self.phase = "plan"
        self.title = plan.headline
        self.status = plan.summary
        self.detail = ""
        self.message_payload = None

    def _set_message(self, title: str, body: str, actions: list[dict[str, object]]) -> None:
        self.phase = "message"
        self.title = title
        self.status = ""
        self.detail = ""
        self.message_payload = {
            "title": title,
            "body": body,
            "actions": actions,
        }

    def finish_ready(self, inspection: check_env.EnvironmentInspection) -> None:
        try:
            check_env.launch_app(inspection, root=self.root_dir)
            try:
                first_run.write_launcher_marker(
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
            self._set_message(
                "无法启动棋习",
                f"{type(exc).__name__}: {exc}",
                [
                    {"id": "detect", "label": "重新检测", "primary": True},
                    {"id": "exit", "label": "退出", "primary": False},
                ],
            )
            return

        self.exit_code = 0
        self.phase = "launching"
        self.title = "正在启动棋习"
        self.status = "环境已就绪，正在启动棋习…"
        self.detail = str(inspection.python)
        self.message_payload = None

        if self.on_exit:
            def notify_exit() -> None:
                time.sleep(0.25)
                try:
                    self.on_exit()
                except Exception:
                    pass
            threading.Thread(target=notify_exit, daemon=True).start()

    def start_install(self, plan: first_run.SetupPlan) -> None:
        if self.last_inspection is None:
            return
        self.cancel.clear()
        self.phase = "installing"
        self.title = "正在准备棋习运行环境"
        self.status = "准备开始安装…"
        self.install_progress = 0.0
        self.install_stage = "准备开始安装…"
        self.install_detail = (
            "安装过程不需要联网；点击取消或关闭窗口会中止本次安装。"
            if plan.offline_install
            else "请保持网络连接；点击取消或关闭窗口会中止本次安装。"
        )
        self.install_cancelling = False
        self.install_offline = bool(plan.offline_install)
        self.message_payload = None

        events: queue.Queue = queue.Queue()
        worker = first_run.InstallWorker(
            plan.commands,
            self.last_inspection,
            root=self.root_dir,
            force_cpu=self.force_cpu,
            events=events,
            cancel=self.cancel,
        )
        self.worker = worker
        worker.start()

        def consume() -> None:
            while True:
                event = events.get()
                kind = event[0]
                with self._lock:
                    if kind == "stage":
                        self.install_stage = str(event[1])
                        self.install_progress = max(0.0, min(1.0, float(event[2])))
                    elif kind == "progress":
                        self.install_progress = max(0.0, min(1.0, float(event[1])))
                        if event[2]:
                            self.install_detail = str(event[2])
                    elif kind == "status":
                        if event[1]:
                            self.install_detail = str(event[1])
                    elif kind == "cancelled":
                        self.worker = None
                        self.install_cancelling = False
                        self._set_message(
                            "已取消安装",
                            "没有写入环境就绪标记，下次启动会重新检测并提示安装。",
                            [
                                {"id": "detect", "label": "重新检测", "primary": True},
                                {"id": "exit", "label": "退出", "primary": False},
                            ],
                        )
                        return
                    elif kind == "error":
                        self.worker = None
                        self.install_cancelling = False
                        self._set_message(
                            "安装失败",
                            str(event[1]),
                            [
                                {"id": "detect", "label": "重新检测", "primary": True},
                                {"id": "exit", "label": "退出", "primary": False},
                            ],
                        )
                        return
                    elif kind == "success":
                        self.worker = None
                        self.install_cancelling = False
                        self.install_progress = 1.0
                        self.install_stage = "环境已就绪，正在启动棋习…"
                        self.install_detail = "环境已就绪，正在启动棋习…"
                        self.finish_ready(event[1])
                        return

        threading.Thread(target=consume, daemon=True).start()

    def cancel_install(self) -> None:
        with self._lock:
            worker = self.worker
            if worker is None:
                return
            self.install_cancelling = True
            self.install_detail = "正在取消安装…"
            self.cancel.set()
        worker.request_cancel()

    def handle_action(self, body: dict[str, object]) -> dict[str, object]:
        action = str(body.get("action", "") or "")

        if action == "select_file":
            chosen = self.on_request_file() if self.on_request_file else None
            if chosen:
                with self._lock:
                    self.explicit = str(chosen)
                    self.choose = True
                self.start_detect()
            return self.snapshot()

        with self._lock:
            if action == "select_candidate":
                raw_index = body.get("index", self.selected_index)
                if isinstance(raw_index, int) and 0 <= raw_index < len(self.candidates):
                    self.selected_index = raw_index

            elif action == "use_candidate":
                raw_index = body.get("index", self.selected_index)
                idx = raw_index if isinstance(raw_index, int) else self.selected_index
                if 0 <= idx < len(self.candidates):
                    self.selected_index = idx
                    item = self.candidates[idx]
                    if item.launch_ok or item.local_ok:
                        self.finish_ready(item)
                    else:
                        self.show_inspection(item)

            elif action == "configure_ssh":
                raw_index = body.get("index", self.selected_index)
                idx = raw_index if isinstance(raw_index, int) else self.selected_index
                if 0 <= idx < len(self.candidates):
                    self.selected_index = idx
                    self.show_inspection(self.candidates[idx])

            elif action == "rescan":
                self.explicit = None
                self.choose = True
                self.start_detect()

            elif action == "switch_device":
                if self.edition != "cpu" and self.candidates:
                    raw_index = body.get("index", self.selected_index)
                    idx = raw_index if isinstance(raw_index, int) and 0 <= raw_index < len(self.candidates) else self.selected_index
                    self.force_cpu = not self.force_cpu
                    self.candidates = [
                        check_env.inspect_environment(
                            root=item.root,
                            force_cpu=self.force_cpu,
                            python=item.python,
                            python_source=item.python_source,
                            probe=item.probe,
                            nvidia_adapters=item.nvidia,
                            node_info=None,
                            npm_info=None,
                        )
                        for item in self.candidates
                    ]
                    self._show_candidates(self.candidates[idx])

            elif action == "plan_primary":
                plan = self.last_plan
                if plan is not None:
                    if plan.ready and plan.notice and self.last_inspection is not None:
                        self.finish_ready(self.last_inspection)
                    elif plan.driver_blocked and not plan.force_cpu:
                        self.start_detect(force_cpu=True)
                    elif plan.commands:
                        self.start_install(plan)

            elif action == "detect":
                force_cpu = body.get("forceCpu")
                self.start_detect(force_cpu=None if force_cpu is None else bool(force_cpu))

            elif action == "cancel_install":
                self.cancel_install()

            elif action == "exit":
                if self.worker is not None:
                    self.cancel_install()
                else:
                    self.exit_code = 1
                    if self.on_exit:
                        threading.Thread(target=self.on_exit, daemon=True).start()

        return self.snapshot()


def make_handler(
    controller: FirstRunController,
    ui_root: Path,
    token: str,
    authority: str,
    origin: str,
):
    ui_root = Path(ui_root)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, object]) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _authorized(self, *, require_origin: bool) -> bool:
            if self.headers.get("Host", "") != authority:
                return False
            session = self.headers.get("X-Qixi-Session", "")
            if not session or not hmac.compare_digest(session, token):
                return False
            req_origin = self.headers.get("Origin", "")
            if require_origin:
                if req_origin != origin:
                    return False
            elif req_origin and req_origin != origin:
                return False
            return True

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path in ("/", "/first-run.html"):
                html_path = ui_root / "first-run.html"
                if not _inside_no_symlink(ui_root, html_path):
                    self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")
                    return
                content = html_path.read_text(encoding="utf-8").replace("__QIXI_SESSION__", token)
                self._send_bytes(200, "text/html; charset=utf-8", content.encode("utf-8"))
                return

            if path.startswith("/ui/"):
                name = path[4:]
                if name in UI_STATIC_FILES:
                    target = ui_root / name
                    if _inside_no_symlink(ui_root, target):
                        ext = target.suffix.lower()
                        ctype = (
                            "text/css; charset=utf-8" if ext == ".css"
                            else "application/javascript; charset=utf-8" if ext == ".js"
                            else "application/octet-stream"
                        )
                        self._send_bytes(200, ctype, target.read_bytes())
                        return
                self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")
                return

            if path == "/api/state":
                if not self._authorized(require_origin=False):
                    self._send_json(403, {"error": "forbidden"})
                    return
                self._send_json(200, controller.snapshot())
                return

            self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if path != "/api/action":
                self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")
                return
            if not self._authorized(require_origin=True):
                self._send_json(403, {"error": "forbidden"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "invalid_length"})
                return
            if length < 0 or length > MAX_BODY:
                self._send_json(413, {"error": "payload_too_large"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"error": "invalid_json"})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"error": "invalid_body"})
                return
            self._send_json(200, controller.handle_action(body))

    return Handler


def run_web_first_run(root, profile: dict[str, object], *, root_dir: Path = first_run.ROOT) -> int | None:
    """尝试使用 Edge 应用窗口运行首次启动引导；不可用时返回 None 以回退 Tk。"""
    if os.environ.get("QIXI_LEGACY_UI") == "1":
        return None
    edge = _find_edge()
    if not edge:
        return None
    ui_root = Path(root_dir) / "app" / "ui"
    if not (ui_root / "first-run.html").is_file():
        return None

    token = secrets.token_urlsafe(32)
    ui_tasks: queue.Queue = queue.Queue()
    shutdown_lock = threading.Lock()
    closing = threading.Event()
    server = None
    process = None
    profile_dir = None

    def request_file_from_tk() -> str | None:
        done = threading.Event()
        holder: dict[str, str | None] = {"path": None}
        ui_tasks.put(("select_file", done, holder))
        done.wait()
        return holder["path"]

    def request_exit() -> None:
        ui_tasks.put(("close", None, None))

    controller = FirstRunController(
        profile,
        root_dir=root_dir,
        on_request_file=request_file_from_tk,
        on_exit=request_exit,
    )

    def shutdown() -> None:
        with shutdown_lock:
            if closing.is_set():
                return
            closing.set()
        if controller.worker is not None:
            controller.cancel_install()
        if server is not None:
            def stop_server() -> None:
                try:
                    server.shutdown()
                finally:
                    server.server_close()
            threading.Thread(target=stop_server, daemon=True).start()
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        if profile_dir:
            def remove_profile() -> None:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    try:
                        shutil.rmtree(profile_dir)
                        return
                    except OSError:
                        time.sleep(0.15)
            threading.Thread(target=remove_profile, daemon=True).start()

    try:
        server = _Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        server.timeout = 0.2
        port = server.server_address[1]
        authority = f"127.0.0.1:{port}"
        origin = "http://" + authority
        server.RequestHandlerClass = make_handler(controller, ui_root, token, authority, origin)
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True,
        ).start()

        profile_dir = tempfile.mkdtemp(prefix="qixi-firstrun-edge-")
        width, height, _, _ = first_run.initial_window_geometry(
            root.winfo_screenwidth(), root.winfo_screenheight(),
        )
        width = min(920, max(width + 120, 780))
        height = min(700, max(height + 20, 560))
        url = origin + "/"
        process = subprocess.Popen(
            [
                edge,
                "--app=" + url,
                "--user-data-dir=" + profile_dir,
                f"--window-size={width},{height}",
                "--no-first-run",
                "--disable-background-mode",
                "--disable-background-networking",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )

        deadline = time.monotonic() + 6
        healthy = False
        while time.monotonic() < deadline:
            if process.poll() not in (None, 0):
                break
            try:
                probe = http.client.HTTPConnection("127.0.0.1", port, timeout=0.35)
                try:
                    probe.request("GET", "/", headers={"Host": authority})
                    response = probe.getresponse()
                    healthy = response.status == 200
                    response.read()
                finally:
                    probe.close()
                if healthy:
                    break
            except OSError:
                time.sleep(0.08)
        if not healthy:
            raise RuntimeError("browser did not open local UI")
        time.sleep(0.25)
        if process.poll() is not None:
            raise RuntimeError("browser exited during startup")

        controller.start_detect()

        def monitor() -> None:
            while not closing.wait(0.35):
                if process.poll() is not None:
                    ui_tasks.put(("close", None, None))
                    return

        threading.Thread(target=monitor, daemon=True).start()

        def drain_ui_tasks() -> None:
            while True:
                try:
                    kind, done, holder = ui_tasks.get_nowait()
                except queue.Empty:
                    break
                if kind == "close":
                    shutdown()
                    try:
                        root.destroy()
                    except Exception:
                        pass
                    return
                if kind == "select_file":
                    import tkinter as tk
                    from tkinter import filedialog
                    dialog_parent = None
                    try:
                        dialog_parent = tk.Toplevel(root)
                        dialog_parent.withdraw()
                        dialog_parent.attributes("-topmost", True)
                        path = filedialog.askopenfilename(
                            parent=dialog_parent,
                            title="选择 Python 解释器",
                            filetypes=[("Python", ("python.exe", "pythonw.exe"))],
                        )
                        holder["path"] = path or None
                    except Exception:
                        holder["path"] = None
                    finally:
                        if dialog_parent is not None:
                            try:
                                dialog_parent.destroy()
                            except Exception:
                                pass
                        done.set()
            if not closing.is_set():
                try:
                    root.after(POLL_MS, drain_ui_tasks)
                except Exception:
                    shutdown()

        root.after(POLL_MS, drain_ui_tasks)
        root.mainloop()
        shutdown()
        return controller.exit_code
    except Exception:
        shutdown()
        return None
