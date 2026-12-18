"""本机 Edge 应用窗口宿主；仅使用 Python 标准库。"""
from __future__ import annotations

import json
import http.client
import os
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import torch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from training_profile import CONTINUOUS_ID
from training import BOARD_SIZES, MAX_ROUNDS, RATING_ANCHOR, RATING_REFERENCE, BUILTINS, Training, builtin_models
from model_labels import imported_model_name, trained_model_name
from compute_metrics import ComputeMetrics
from remote_compute import (MIXED_PROFILE_ID, complete_training_snapshot,
                            continuous_training_supported, mixed_training_supported)
from training_evaluation import TrainingEvaluation, custom_checkpoint, trained_checkpoint
from web_desk import WebDesk

APP_ROOT = Path(__file__).resolve().parent
UI_ROOT = APP_ROOT / "ui"
REPORT_ROOT = APP_ROOT / "runs" / "local-4060"
CHECKPOINT_REPORT_ROOT = APP_ROOT / "runs" / "gomoku-v2-50-125-200"
STATIC_FILES = {"index.html", "layout.css", "glass.css", "desk.js", "board.js",
                "sound.js", "glisse-controls.js", "component-template.html", "training.js",
                "training-room.js", "training-eval.js"}
REPORT_FILES = {"metrics.csv", "evaluation-1.html", "evaluation-1.json", "gpu-samples.csv"}
CHECKPOINT_REPORT_FILES = {"head-to-head-50-125-200.json", "head-to-head-15x15-50-125-200.json"}
MAX_BODY = 64 * 1024
POLL_MS = 40
TRAINING_START_KEYS = (
    frozenset({"action", "rounds"}),
    frozenset({"action", "rounds", "builtin"}),
    frozenset({"action", "rounds", "runId"}),
    frozenset({"action", "rounds", "runId", "round"}),
    frozenset({"action", "rounds", "custom"}),
)


def training_start_options(body):
    """Return (profileId, boardSize); boardSize stays a legacy-only compatibility field."""
    profile = body.get("profileId", CONTINUOUS_ID)
    if profile not in (MIXED_PROFILE_ID, CONTINUOUS_ID):
        raise ValueError("训练方案无效，请更新棋习后重试。")
    board_size = body.get("boardSize")
    if board_size is not None and (type(board_size) is not int or board_size not in BOARD_SIZES):
        raise ValueError("训练棋盘尺寸须为 9 或 15。")
    return CONTINUOUS_ID, board_size


def training_snapshot(snapshot):
    """Expose mixed-training fields with defaults that older jobs never wrote."""
    return complete_training_snapshot(snapshot)


def begin_training(training, rounds, seed, seed_name, rating, board_size, profile_id=None,
                   simulation=False):
    """Start a job, passing the profile keyword only when a mixed task was requested."""
    if type(simulation) is not bool or (simulation and profile_id is None):
        raise ValueError("快速模拟须选择混训方案。")
    if simulation:
        return training.start(rounds, seed, seed_name + " · 快速模拟", rating, board_size,
                              profile_id=profile_id, simulation_visits=8)
    if profile_id is None:
        return training.start(rounds, seed, seed_name, rating, board_size)
    return training.start(rounds, seed, seed_name, rating, board_size, profile_id=profile_id)


def training_remote_error(training, profile_id):
    """Return a readable error when the selected remote cannot run mixed training."""
    if profile_id is None:
        return None
    remote = getattr(training, "remote", None)
    if (remote is not None and profile_id == CONTINUOUS_ID
            and not continuous_training_supported(remote)):
        return "远端工作端版本过旧，暂不支持连续混训，请更新 ~/qixi 后重试。"
    if (remote is not None and profile_id == MIXED_PROFILE_ID
            and not mixed_training_supported(remote)):
        return "远端工作端版本过旧，暂不支持多路数混训，请更新 ~/qixi 后重试。"
    return None


def _edge_candidates():
    seen = set()
    for env_name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            for rel in (r"Microsoft\Edge\Application\msedge.exe",
                        r"Microsoft\Edge Beta\Application\msedge.exe",
                        r"Microsoft\Edge Dev\Application\msedge.exe"):
                p = Path(base) / rel
                if str(p).casefold() not in seen:
                    seen.add(str(p).casefold())
                    yield p
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for key_name in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
                                 r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"):
                    try:
                        with winreg.OpenKey(hive, key_name) as key:
                            p = Path(winreg.QueryValue(key, None))
                        if str(p).casefold() not in seen:
                            seen.add(str(p).casefold())
                            yield p
                    except OSError:
                        pass
        except (ImportError, OSError):
            pass


def _find_edge():
    for candidate in _edge_candidates():
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _inside_no_symlink(root: Path, candidate: Path) -> bool:
    """Resolve a fixed-root file while rejecting symlink/junction traversal."""
    try:
        root = root.resolve(strict=True)
        candidate = candidate.resolve(strict=True)
        if not candidate.is_relative_to(root) or not candidate.is_file():
            return False
        cur = root
        for part in candidate.relative_to(root).parts:
            cur = cur / part
            if cur.is_symlink():
                return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def _safe_json(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return b'{"error":"state_unavailable"}'


def launch(root) -> bool:
    """启动本机 Edge 应用窗口；不可用时回滚并返回 False。"""
    def fallback():
        try:
            root.deiconify()
        except Exception:
            pass

    if os.environ.get("QIXI_LEGACY_UI") == "1":
        fallback()
        return False
    edge = _find_edge()
    if not edge:
        fallback()
        return False
    token = secrets.token_urlsafe(32)
    desk = None
    state_bytes = b'{"error":"starting"}'
    requests = queue.Queue()
    profile = None
    server = None
    process = None
    shutdown_lock = threading.Lock()
    closing = threading.Event()
    training = Training(device="cuda" if torch.cuda.is_available() else "cpu", manual_submit=True)
    evaluation = TrainingEvaluation(training)
    training_job_lock = threading.Lock()
    from ssh_password import ConnectionTracker, PreparedSessions
    from remote_install import InstallJobs
    remote_sessions = PreparedSessions()
    install_jobs = InstallJobs(remote_sessions)
    connection_tracker = ConnectionTracker()
    compute_checks = threading.BoundedSemaphore(3)

    class Handler(BaseHTTPRequestHandler):
        server_version = "QixiLocal/1"
        sys_version = ""

        def log_message(self, fmt, *args):
            pass

        def send(self, status, body, content_type="application/json; charset=utf-8", extra=()):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            for key, val in extra:
                self.send_header(key, val)
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return self.headers.get("Host", "").lower() == self.server.authority

        def valid_origin(self, required=False):
            origin = self.headers.get("Origin")
            if origin is None:
                return not required
            return origin == self.server.origin

        def authorized(self):
            return (self.valid_host() and self.valid_origin(required=True)
                    and secrets.compare_digest(self.headers.get("X-Qixi-Session", ""), token))

        def do_GET(self):
            if not self.valid_host():
                return self.send(421, b'{"error":"invalid_host"}')
            path = urlsplit(self.path).path
            if path == "/":
                page = UI_ROOT / "index.html"
                if not _inside_no_symlink(UI_ROOT, page):
                    return self.send(404, b'{"error":"not_found"}')
                try:
                    html = page.read_text(encoding="utf-8")
                except OSError:
                    return self.send(404, b'{"error":"not_found"}')
                meta = '<meta name="qixi-session" content="' + token + '">'
                if html.count("<!-- QIXI_SESSION -->") != 1:
                    return self.send(500, b'{"error":"invalid_ui"}')
                html = html.replace("<!-- QIXI_SESSION -->", meta)
                csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                return self.send(200, html.encode("utf-8"), "text/html; charset=utf-8", (("Content-Security-Policy", csp),))
            if path in ("/api/training", "/api/training-reports", "/api/training-evaluation", "/api/host-metrics"):
                if not self.valid_origin(False) or not secrets.compare_digest(self.headers.get("X-Qixi-Session", ""), token):
                    return self.send(403, b'{"error":"unauthorized"}')
                if path == "/api/host-metrics":
                    query = urlsplit(self.path).query
                    if query not in ("", "mode=go", "mode=gomoku"):
                        return self.send(400, _safe_json({"error": "监控任务无效。"}))
                    job = training if query == "mode=gomoku" else getattr(desk, "cloud_training", None)
                    metrics = getattr(job, "host_metrics", None)
                    snapshot = metrics.snapshot() if metrics else {"scope": "idle", "runId": None}
                elif path == "/api/training":
                    snapshot = {**training_snapshot(training.snapshot()), "builtins": builtin_models(),
                                "models": evaluation.models(), "ratingAnchor": RATING_ANCHOR}
                elif path == "/api/training-reports":
                    snapshot = {"runs": evaluation.reports(best_only=True)}
                else:
                    try:
                        params = parse_qs(urlsplit(self.path).query, strict_parsing=True, max_num_fields=2)
                        if len(params.get("runId", [])) != 1 or set(params) - {"runId", "round"} or not re.fullmatch(r"[a-f0-9]{12}", params["runId"][0]):
                            raise ValueError("需要有效的训练任务编号。")
                        index = params.get("round", [None])[0]
                        if index is not None and (not re.fullmatch(r"[1-9][0-9]{0,2}", index)
                                                  or int(index) > MAX_ROUNDS):
                            raise ValueError("无效的权重轮次。")
                        snapshot = evaluation.snapshot(params["runId"][0], int(index) if index else None)
                    except ValueError as error:
                        return self.send(400, _safe_json({"error": str(error)}))
                return self.send(200, _safe_json(snapshot))
            if path == "/api/state":
                if not self.valid_origin(False) or not secrets.compare_digest(self.headers.get("X-Qixi-Session", ""), token):
                    return self.send(403, b'{"error":"unauthorized"}')
                if desk is None:
                    return self.send(503, b'{"error":"starting"}')
                return self.send(200, state_bytes)
            if path.startswith("/ui/"):
                raw = unquote(path[len("/ui/"):])
                if not raw or "/" in raw or "\\" in raw or raw in (".", "..") or raw not in STATIC_FILES:
                    return self.send(404, b'{"error":"not_found"}')
                file = UI_ROOT / raw
                if not _inside_no_symlink(UI_ROOT, file):
                    return self.send(404, b'{"error":"not_found"}')
                mime = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8"}.get(file.suffix, "application/octet-stream")
                try:
                    return self.send(200, file.read_bytes(), mime)
                except OSError:
                    return self.send(404, b'{"error":"not_found"}')
            if path.startswith("/training-report/"):
                name = unquote(path[len("/training-report/"):])
                if not name or "/" in name or "\\" in name or name in (".", "..") or name not in CHECKPOINT_REPORT_FILES:
                    return self.send(404, b'{"error":"not_found"}')
                file = CHECKPOINT_REPORT_ROOT / name
                if not _inside_no_symlink(CHECKPOINT_REPORT_ROOT, file):
                    return self.send(404, b'{"error":"not_found"}')
                try:
                    return self.send(200, file.read_bytes(), "application/json; charset=utf-8")
                except OSError:
                    return self.send(404, b'{"error":"not_found"}')
            if path.startswith("/report-data/"):
                name = unquote(path[len("/report-data/"):])
                if name not in REPORT_FILES:
                    return self.send(404, b'{"error":"not_found"}')
                file = REPORT_ROOT / name
                if not _inside_no_symlink(REPORT_ROOT, file):
                    return self.send(404, b'{"error":"not_found"}')
                try:
                    mime = "text/html; charset=utf-8" if file.suffix == ".html" else "application/json; charset=utf-8" if file.suffix == ".json" else "text/csv; charset=utf-8"
                    return self.send(200, file.read_bytes(), mime)
                except OSError:
                    return self.send(404, b'{"error":"not_found"}')
            return self.send(404, b'{"error":"not_found"}')

        def do_POST(self):
            if not self.valid_host():
                return self.send(421, b'{"error":"invalid_host"}')
            if not self.authorized():
                return self.send(403, b'{"error":"unauthorized"}')
            try:
                length = self.headers.get("Content-Length", "")
                if not re.fullmatch(r"[0-9]{1,6}", length):
                    raise ValueError
                size = int(length)
                if size > MAX_BODY:
                    return self.send(413, b'{"error":"too_large"}')
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError
                if self.headers.get_content_type() != "application/json":
                    return self.send(415, b'{"error":"json_required"}')
                def unique_object(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("duplicate key")
                        result[key] = value
                    return result
                body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                                  parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                if not isinstance(body, dict):
                    raise ValueError
            except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
                return self.send(400, b'{"error":"invalid_json"}')
            path = urlsplit(self.path).path
            if path in ("/api/compute-connect-progress", "/api/compute-connect-cancel"):
                if (set(body) != {"progressId"} or type(body["progressId"]) is not str
                        or not re.fullmatch(r"[a-f0-9]{32}", body["progressId"])):
                    return self.send(400, _safe_json({"error": "连接请求无效。"}))
                if path.endswith("-cancel"):
                    connection_tracker.cancel(body["progressId"])
                    return self.send(200, _safe_json({"ok": True}))
                return self.send(200, _safe_json(connection_tracker.status(body["progressId"])))
            if path == "/api/compute-connect":
                required = {"command", "password", "fingerprint"}
                if (not required <= set(body) or set(body) - required - {"progressId", "checks", "previousFingerprint"}
                        or any(type(body[key]) is not str for key in set(body) - {"checks"})):
                    return self.send(400, _safe_json({"error": "请输入 SSH 命令和密码。"}))
                progress_id = body.get("progressId")
                if progress_id is not None and not re.fullmatch(r"[a-f0-9]{32}", progress_id):
                    return self.send(400, _safe_json({"error": "连接请求无效。"}))
                from ssh_password import HostKeyChanged, HostKeyRequired, connect_and_prepare
                if not compute_checks.acquire(blocking=False):
                    return self.send(429, _safe_json({"error": "连接测试繁忙，请稍后重试。"}))
                started_progress = False
                try:
                    cancel_event = connection_tracker.begin(progress_id) if progress_id else None
                    started_progress = bool(progress_id)
                    extra = {"checks": body["checks"]} if "checks" in body else {}
                    if "previousFingerprint" in body:
                        extra["replacing"] = body["previousFingerprint"]
                    target, capabilities = connect_and_prepare(
                        body["command"], body["password"], body["fingerprint"] or None,
                        progress=(lambda message: connection_tracker.update(progress_id, message)) if progress_id else None,
                        cancelled=cancel_event, image_only=True,
                        attach=(lambda client: connection_tracker.attach(progress_id, client)) if progress_id else None,
                        **extra)
                    token_id = remote_sessions.add(target)
                    return self.send(200, _safe_json({"sessionId": token_id, "host": target.alias,
                                                     "capabilities": capabilities}))
                except HostKeyChanged as error:
                    return self.send(409, _safe_json({"error": str(error), "fingerprint": error.fingerprint,
                                                     "previousFingerprint": error.previous}))
                except HostKeyRequired as error:
                    return self.send(409, _safe_json({"error": str(error), "fingerprint": error.fingerprint}))
                except ImportError:
                    return self.send(503, _safe_json({"error": "缺少 SSH 密码连接组件，请检查棋习运行环境。"}))
                except (OSError, RuntimeError, ValueError) as error:
                    return self.send(400, _safe_json({"error": str(error)}))
                except Exception:
                    return self.send(400, _safe_json({"error": "SSH 连接或远程组件准备失败，请检查远程环境。"}))
                finally:
                    if started_progress:
                        connection_tracker.finish(progress_id)
                    compute_checks.release()
            if path == "/api/compute-install":
                if (set(body) != {"sessionId", "component", "variant"}
                        or any(type(body[key]) is not str for key in body)):
                    return self.send(400, _safe_json({"error": "安装参数无效。"}))
                try:
                    target = remote_sessions.get(body["sessionId"])
                    job = install_jobs.start(target, body["component"], body["variant"])
                    return self.send(200, _safe_json({"jobId": job}))
                except (ValueError, RuntimeError) as error:
                    return self.send(400, _safe_json({"error": str(error)}))
            if path == "/api/compute-install-status":
                if set(body) != {"jobId"} or type(body["jobId"]) is not str:
                    return self.send(400, _safe_json({"error": "安装任务无效。"}))
                try:
                    return self.send(200, _safe_json(install_jobs.status(body["jobId"])))
                except ValueError as error:
                    return self.send(400, _safe_json({"error": str(error)}))
            if path == "/api/compute-refresh":
                if (set(body) not in ({"sessionId"}, {"sessionId", "checks"})
                        or type(body["sessionId"]) is not str):
                    return self.send(400, _safe_json({"error": "连接信息无效。"}))
                try:
                    from remote_install import recheck
                    extra = {"checks": body["checks"]} if "checks" in body else {}
                    target, capabilities = recheck(remote_sessions.get(body["sessionId"]), **extra)
                    token_id = remote_sessions.add(target)
                    remote_sessions.discard(body["sessionId"])
                    return self.send(200, _safe_json({"sessionId": token_id, "host": target.alias,
                                                     "capabilities": capabilities}))
                except (OSError, RuntimeError, ValueError) as error:
                    return self.send(400, _safe_json({"error": str(error)}))
                except Exception:
                    return self.send(400, _safe_json({"error": "重新检查失败，请检查服务器连接。"}))
            if path == "/api/training":
                try:
                    if (body.get("action") == "start"
                            and set(body) - {"boardSize", "profileId", "simulation"} in TRAINING_START_KEYS):
                        profile_id, requested_size = training_start_options(body)
                        board_size = requested_size if profile_id is None else None
                        remote_error = training_remote_error(training, profile_id)
                        if remote_error:
                            raise ValueError(remote_error)
                        with training_job_lock:
                            if evaluation.snapshot().get("status") in ("running", "stopping"):
                                raise ValueError("请等模型评估结束，或停止评估后再训练。")
                            seed = None
                            rating = RATING_ANCHOR
                            name = "从零训练 · 随机初始化"
                            if "builtin" in body:
                                number = body["builtin"]
                                if (type(number) is not int or
                                        not any(model["round"] == number for model in builtin_models())):
                                    raise ValueError("请选择有效的内置模型。")
                                seed = BUILTINS / f"round-{number:05}.pt"
                                if not seed.is_file() or seed.is_symlink():
                                    raise ValueError("缺少所选内置模型。")
                                chosen = next((model for model in builtin_models()
                                               if model["round"] == number), {})
                                name = chosen.get("name") or trained_model_name(None, None, number)
                                rating = chosen.get("rating") if chosen.get("rating") is not None else RATING_ANCHOR
                            elif "runId" in body:
                                report, seed = trained_checkpoint(training, body["runId"], body.get("round"))
                                number = body.get("round") or report.get("checkpointRound", report["completedRounds"])
                                chosen = next((model for model in evaluation.models()
                                               if model.get("runId") == report["id"]
                                               and model.get("round") == number), {})
                                name = report.get("label") or trained_model_name(
                                    report.get("finishedAt"), chosen.get("rating"), number)
                                rating = (chosen.get("rating") if chosen.get("rating") is not None
                                          else RATING_ANCHOR)
                            elif "custom" in body:
                                name = body["custom"]
                                seed = custom_checkpoint(name)
                                chosen = next((model for model in evaluation.models()
                                               if model.get("kind") == "custom"
                                               and model.get("file") == name), {})
                                seed_name = chosen.get("name") or imported_model_name(name, chosen.get("rating"))
                                rating = (chosen.get("rating") if chosen.get("rating") is not None
                                          else RATING_ANCHOR)
                            if board_size == 15 and "builtin" in body:
                                rating = RATING_REFERENCE
                            label = seed_name if "custom" in body else name
                            snapshot = begin_training(training, body["rounds"], seed, label,
                                                      rating, board_size, profile_id, body.get("simulation", False))
                    elif body == {"action": "stop"}:
                        snapshot = training.stop()
                    elif ((body.get("action") == "deleteRun" and set(body) == {"action", "runId"})
                          or (body.get("action") == "deleteModel" and set(body) == {"action", "runId", "round"}
                              and type(body["round"]) is int)):
                        with training_job_lock:
                            evaluation.recycle(body["runId"], body.get("round"))
                            snapshot = training.snapshot()
                    elif set(body) == {"action", "runId"} and body["action"] in ("submit", "discard"):
                        with training_job_lock:
                            snapshot = training.resolve_draft(body["runId"], body["action"] == "submit")
                    else:
                        raise ValueError("训练操作无效。")
                except OSError:
                    return self.send(400, _safe_json({"error": "操作失败，请检查训练目录权限和磁盘空间。"}))
                except ValueError as error:
                    return self.send(400, _safe_json({"error": str(error)}))
                return self.send(200, _safe_json(training_snapshot(snapshot)))
            if path == "/api/training-evaluation":
                try:
                    if (set(body) - {"round"} != {"action", "runId"} or type(body["runId"]) is not str
                            or ("round" in body and (type(body["round"]) is not int or not 1 <= body["round"] <= MAX_ROUNDS))):
                        raise ValueError("需要指定训练任务。")
                    if body["action"] == "start":
                        with training_job_lock:
                            snapshot = evaluation.start(body["runId"], body.get("round"))
                    elif body["action"] == "stop":
                        snapshot = evaluation.stop(body["runId"], body.get("round"))
                    else:
                        raise ValueError("评估操作无效。")
                except ValueError as error:
                    return self.send(400, _safe_json({"error": str(error)}))
                return self.send(200, _safe_json(snapshot))
            if path == "/api/close":
                if body:
                    return self.send(400, b'{"error":"invalid_body"}')
                if desk is None:
                    return self.send(503, b'{"error":"starting"}')
                requests.put(("close", {}, None))
                return self.send(200, state_bytes)
            if path != "/api/action":
                return self.send(404, b'{"error":"not_found"}')
            if set(body) != {"action", "args"} or not isinstance(body["action"], str) or not isinstance(body["args"], dict):
                return self.send(400, b'{"error":"invalid_body"}')
            if desk is None:
                return self.send(503, b'{"error":"starting"}')
            completion = threading.Event()
            response = {}
            requests.put((body["action"], body["args"], (completion, response)))
            # Dialog actions can legitimately remain open for an arbitrary time.
            completion.wait()
            if "error" in response:
                return self.send(response.get("status", 400), _safe_json({"error": response["error"]}))
            return self.send(200, response["state"])

    def drain_requests():
        if closing.is_set():
            return
        while True:
            try:
                action, args, waiter = requests.get_nowait()
            except queue.Empty:
                break
            try:
                if action == "close":
                    shutdown()
                    desk.close()
                    return
                result = desk.dispatch(action, args)
                if result is False:
                    raise ValueError
                snapshot = publish()
                answer = {"state": _safe_json({**snapshot, **result}) if result else state_bytes}
            except ValueError:
                answer = {"error": "invalid_action", "status": 400}
            except Exception:
                answer = {"error": "action_failed", "status": 400}
            if waiter:
                completion, response = waiter
                response.update(answer)
                completion.set()
        try:
            root.after(POLL_MS, drain_requests)
        except Exception:
            shutdown()

    def shutdown():
        with shutdown_lock:
            if closing.is_set():
                return
            closing.set()
            evaluation.close()
            training.close()
            install_jobs.close()
            connection_tracker.close()
            remote_sessions.clear()
        if server is not None:
            def stop_server():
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
        if profile:
            def remove_profile():
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    try:
                        shutil.rmtree(profile)
                        return
                    except OSError:
                        time.sleep(.15)
                # Profile is an owned temporary directory; failed cleanup is harmless.
            threading.Thread(target=remove_profile, daemon=True).start()

    try:
        server = _Server(("127.0.0.1", 0), Handler)
        server.timeout = .2
        port = server.server_address[1]
        server.authority = f"127.0.0.1:{port}"
        server.origin = "http://" + server.authority
        server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        server_thread.start()
        profile = tempfile.mkdtemp(prefix="qixi-edge-")
        resume_cuda = os.environ.get("QIXI_RESUME_CUDA") == "1"
        url = server.origin + ("/#training" if resume_cuda else "/")
        process = subprocess.Popen([edge, "--app=" + url, "--user-data-dir=" + profile,
                                    "--no-first-run", "--disable-background-mode",
                                    "--disable-background-networking"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   stdin=subprocess.DEVNULL, close_fds=True)
        # A browser executable may return immediately after handing off to another process.
        # Probe HTTP independently and require the launch process to remain alive or a
        # successful local response, so a normal Chromium handoff is not misclassified.
        deadline = time.monotonic() + 6
        healthy = False
        while time.monotonic() < deadline:
            if process.poll() not in (None, 0):
                break
            try:
                probe = http.client.HTTPConnection("127.0.0.1", port, timeout=.35)
                try:
                    probe.request("GET", "/", headers={"Host": server.authority})
                    response = probe.getresponse()
                    healthy = response.status == 200
                    response.read()
                finally:
                    probe.close()
                if healthy:
                    break
            except OSError:
                time.sleep(.08)
        if not healthy:
            raise RuntimeError("browser did not open local UI")
        # Check the next process poll before presenting the web host as successful.
        time.sleep(.25)
        if process.poll() is not None:
            raise RuntimeError("browser exited during startup")

        def publish():
            nonlocal state_bytes
            if desk is not None:
                snapshot = desk.snapshot()
                state_bytes = _safe_json(snapshot)
                return snapshot

        desk = WebDesk(root, publish, training=training, remote_sessions=remote_sessions)
        if resume_cuda:
            from training_resume import start_session
            try:
                start_session(training)
            except (OSError, ValueError, RuntimeError) as exc:
                training._update(phase="failed", error=f"续训未启动 · {exc}")
        publish()  # Initial immutable snapshot, created only on the Tk thread.
        root.after(POLL_MS, drain_requests)

        def monitor():
            while not closing.wait(.5):
                if process.poll() is not None:
                    requests.put(("close", {}, None))
                    return

        threading.Thread(target=monitor, daemon=True).start()
        # Root shutdown (including Tk close) always releases server/profile resources.
        try:
            old_protocol = root.protocol("WM_DELETE_WINDOW")
            def root_close():
                shutdown()
                if callable(old_protocol):
                    old_protocol()
                else:
                    desk.close()
            root.protocol("WM_DELETE_WINDOW", root_close)
        except Exception:
            pass
        return True
    except Exception:
        shutdown()
        fallback()
        return False
