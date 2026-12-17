"""首次启动环境引导、进度解析与免检测标记回归。"""

import json
import io
import queue
import sys
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
import check_env
import first_run


SSH_PACKAGES = {
    "paramiko": "5.1.0",
    "bcrypt": "5.1.0",
    "cryptography": "51.0.1",
    "invoke": "3.0.3",
    "pynacl": "1.6.2",
    "cffi": "2.1.1",
    "pycparser": "3.12",
}
PARAMIKO_LOCK = "".join(f"{name}=={version}\n" for name, version in SSH_PACKAGES.items())
PARAMIKO_WHEELS = (
    "paramiko-5.1.0-py3-none-any.whl",
    "bcrypt-5.1.0-cp39-abi3-win_amd64.whl",
    "cryptography-51.0.1-cp311-abi3-win_amd64.whl",
    "invoke-3.0.3-py3-none-any.whl",
    "pynacl-1.6.2-cp38-abi3-win_amd64.whl",
    "cffi-2.1.1-cp312-cp312-win_amd64.whl",
    "pycparser-3.12-py3-none-any.whl",
)


class FirstRunTests(unittest.TestCase):
    def test_vbs_launcher_removes_tcl_overrides_instead_of_setting_them_empty(self):
        text = (PROJECT / "启动棋习.vbs").read_text(encoding="utf-8")
        self.assertNotIn('env("TCL_LIBRARY") = ""', text)
        self.assertNotIn('env("TK_LIBRARY") = ""', text)
        self.assertIn('env.Remove "TCL_LIBRARY"', text)
        self.assertIn('env.Remove "TK_LIBRARY"', text)
        self.assertGreaterEqual(text.count("SetTclEnvironment"), 5)

    def make_repo_files(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        cpu = folder / "requirements.txt"
        cpu.write_text(
            "--extra-index-url https://download.pytorch.org/whl/cpu\n\n"
            "numpy==1.26.4\ntorch==2.5.0+cpu\n-r requirements-paramiko.txt\n",
            encoding="utf-8",
        )
        cuda = folder / "requirements-cuda.txt"
        cuda.write_text(
            "--extra-index-url https://download.pytorch.org/whl/cu121\n\n"
            "numpy==1.26.4\ntorch==2.5.0+cu121\n-r requirements-paramiko.txt\n",
            encoding="utf-8",
        )
        paramiko_lock = folder / "requirements-paramiko.txt"
        paramiko_lock.write_text(PARAMIKO_LOCK, encoding="utf-8")
        wheelhouse = folder / "runtime" / "wheelhouse" / "paramiko"
        wheelhouse.mkdir(parents=True)
        for wheel_name in PARAMIKO_WHEELS:
            (wheelhouse / wheel_name).write_bytes(b"wheel")
        models = folder / "models"
        models.mkdir()
        levels = {}
        for index in (20, 80, 200):
            filename = f"round-{index:05d}.pt"
            (models / filename).write_bytes(b"weight")
            levels[str(index)] = {"file": filename, "round": index}
        manifest = models / "manifest.json"
        manifest.write_text(json.dumps({"levels": levels}), encoding="utf-8")
        ui_bundle = folder / "glisse-controls.js"
        ui_bundle.write_text("// bundle", encoding="utf-8")
        katago = folder / "katago"
        katago.mkdir()
        engine = katago / ("katago.exe" if check_env.os.name == "nt" else "katago")
        engine.write_bytes(b"engine")
        network = katago / "network.bin.gz"
        network.write_bytes(b"network")
        config = folder / "go_analysis.cfg"
        config.write_text("maxVisits = 48\n", encoding="utf-8")
        patches = patch.multiple(
            check_env,
            ROOT=folder,
            APP_DIR=folder / "app",
            CPU_REQUIREMENTS=cpu,
            CUDA_REQUIREMENTS=cuda,
            UI_BUNDLE=ui_bundle,
            MODELS_DIR=models,
            MODEL_MANIFEST=manifest,
            KATAGO_ASSETS=katago,
            KATAGO_NETWORK=network.name,
            GO_CONFIG=config,
        )
        patches.start()
        self.addCleanup(patches.stop)
        runtime = folder / "runtime" / "python.exe"
        runtime.parent.mkdir(parents=True, exist_ok=True)
        runtime.write_bytes(b"python")
        return folder, {"cpu": cpu, "cuda": cuda, "runtime": runtime,
                        "models": models, "ui": ui_bundle,
                        "paramiko_lock": paramiko_lock, "wheelhouse": wheelhouse}

    def probe(self, packages, *, torch_cuda="", cuda_available=False):
        return check_env.PythonProbe(
            executable=Path("python.exe"),
            version=(3, 12, 10),
            packages=dict(packages),
            tkinter=True,
            venv_ok=True,
            ensurepip_ok=True,
            pip_ok=True,
            torch_cuda=torch_cuda,
            cuda_available=cuda_available,
            cuda_devices=["NVIDIA GeForce RTX 4070"] if cuda_available else [],
        )

    def inspect(
        self, folder, packages, *, nvidia=(), force_cpu=False, source="runtime", **kwargs,
    ):
        python = (
            folder / "runtime" / "python.exe"
            if source == "runtime" else check_env.venv_python(folder)
        )
        return check_env.inspect_environment(
            root=folder,
            python=python,
            python_source=source,
            probe=self.probe(packages, **kwargs),
            nvidia_adapters=list(nvidia),
            node_info=None,
            npm_info=None,
            force_cpu=force_cpu,
        )

    def test_release_profile_defaults_and_reads_cpu_or_nvidia(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.assertEqual(first_run.load_release_profile(folder)["edition"], "auto")
        (folder / first_run.PROFILE_NAME).write_text(
            json.dumps({"edition": "nvidia", "displayName": "NVIDIA 版"}),
            encoding="utf-8",
        )
        profile = first_run.load_release_profile(folder)
        self.assertEqual(profile["edition"], "nvidia")
        self.assertEqual(profile["displayName"], "NVIDIA 版")
        (folder / first_run.PROFILE_NAME).write_text(
            json.dumps({"edition": "unknown"}), encoding="utf-8",
        )
        self.assertEqual(first_run.load_release_profile(folder)["edition"], "auto")

    def test_first_run_window_geometry_stays_on_screen(self):
        for screen_width, screen_height in (
            (1920, 1080), (1366, 768), (1280, 720), (1024, 768), (800, 600),
        ):
            width, height, x, y = first_run.initial_window_geometry(
                screen_width, screen_height,
            )
            self.assertGreaterEqual(width, 600)
            self.assertGreaterEqual(height, 460)
            self.assertLessEqual(width, screen_width)
            self.assertLessEqual(height, screen_height)
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(x + width, screen_width)
            self.assertLessEqual(y + height, screen_height)

    def test_plan_page_keeps_install_button_visible_with_long_details(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = object.__new__(first_run.FirstRunApp)
        app.root = root
        app.root_dir = PROJECT
        app.edition = "cpu"
        app.force_cpu = True
        app.exit_code = 1
        app.events = queue.Queue()
        app.worker = None
        app.cancel = threading.Event()
        app.last_plan = None
        app.last_inspection = None
        app.progress_value = tk.DoubleVar(value=0)
        app.progress_text = tk.StringVar(value="0%")
        app.status_text = None
        app.detail_text = None
        app.progress_bar = None
        app._configure_window()
        plan = first_run.SetupPlan(
            edition="cpu", force_cpu=True, ready=False, no_nvidia=False,
            driver_blocked=False, cpu_fallback=False, notice="",
            headline="准备 CPU 版运行环境",
            summary="Python 3.12 · 随包轻量 runtime",
            missing_text="缺少或需更新：" + "、".join(SSH_PACKAGES),
            location_text="安装位置：.venv（不会修改其他 Conda 或系统 Python 环境）",
            size_text="将下载 CPU 版 PyTorch（约 200 MB）及依赖，首次安装需要联网。",
            error="", commands=(("python", "-m", "pip", "install"),),
            offline_install=False,
        )
        app.show_plan(plan)
        root.update_idletasks()
        root.update()

        def buttons(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == "TButton":
                    yield child
                yield from buttons(child)

        install = next(button for button in buttons(root)
                       if button.cget("text") == "自动安装并启动")
        bottom = install.winfo_rooty() - root.winfo_rooty() + install.winfo_height()
        self.assertLessEqual(bottom, root.winfo_height())

    def test_launcher_marker_is_utf16_and_preserves_runtime_tcl_mode(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        runtime = folder / "runtime"
        runtime.mkdir()
        venv = folder / ".venv"
        venv.mkdir()
        (venv / "pyvenv.cfg").write_text(
            f"home = {runtime}\ninclude-system-site-packages = false\n",
            encoding="utf-8",
        )
        pythonw = venv / "Scripts" / "pythonw.exe"
        pythonw.parent.mkdir(parents=True)
        pythonw.write_bytes(b"pythonw")
        marker = first_run.write_launcher_marker(
            pythonw.with_name("python.exe"), source="venv", root=folder, edition="cpu",
        )
        self.assertTrue(marker.read_bytes().startswith(b"\xff\xfe"))
        self.assertFalse(Path(marker.read_text(encoding="utf-16").splitlines()[0]).is_absolute())
        path, mode = first_run.read_launcher_marker(folder)
        self.assertEqual(Path(path), pythonw.resolve())
        self.assertEqual(mode, "runtime-tcl")

        external = folder / "conda" / "python.exe"
        external.parent.mkdir()
        external.write_bytes(b"python")
        first_run.write_launcher_marker(external, source="conda", root=folder, edition="nvidia")
        path, mode = first_run.read_launcher_marker(folder)
        self.assertEqual(Path(path), external.resolve())
        self.assertEqual(mode, "default")

    def test_explicit_gpu_override_wins_over_cache_and_works_for_other_names(self):
        folder, data = self.make_repo_files()
        first_run.write_launcher_marker(data["runtime"], source="runtime", root=folder)
        manual = folder / "深度学习 11" / "python.exe"
        manual.parent.mkdir()
        manual.touch()
        app = object.__new__(first_run.FirstRunApp)
        app.root_dir, app.choose = folder, False
        app.explicit = str(manual.with_name("pythonw.exe"))
        events = queue.Queue()
        with patch.object(check_env, "select_environment", return_value=(None, [])) as select:
            app._detect_worker(False, events)
        self.assertEqual(events.get_nowait()[0], "ok")
        self.assertEqual(select.call_args.kwargs["candidates"][0].path, manual)

    def test_saved_local_cpu_is_rechecked_and_replaced_when_broken(self):
        folder, data = self.make_repo_files()
        first_run.write_launcher_marker(data["runtime"], source="runtime", root=folder,
                                        local_only=True, force_cpu=True)
        ready = self.inspect(folder, {"numpy": "1.26.4", "torch": "2.5.0+cpu"}, force_cpu=True)
        ready.probe.inference_ok = True
        broken = self.inspect(folder, {})
        app = object.__new__(first_run.FirstRunApp)
        app.root_dir, app.choose, app.explicit = folder, False, None
        events = queue.Queue()
        with patch.dict(first_run.os.environ, {"QIXI_GPU_LAUNCH": "0"}), patch.object(
            check_env, "select_environment",
            side_effect=[(ready, [ready]), (broken, [broken]), (ready, [broken, ready])],
        ) as select:
            app._detect_worker(False, events)
            self.assertEqual(events.get_nowait(), ("saved", ready))
            self.assertTrue(select.call_args.kwargs["force_cpu"])
            app._detect_worker(False, events)
            self.assertEqual(events.get_nowait(), ("ok", ready, [broken, ready]))
            self.assertIsNone(select.call_args.kwargs["candidates"])

    def test_picker_identifies_local_environment_and_uses_selected_python(self):
        folder, _ = self.make_repo_files()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = object.__new__(first_run.FirstRunApp)
        app.root, app.edition, app.force_cpu = root, "auto", False
        ready = self.inspect(folder, {"numpy":"1.26.4", "torch":"2.5.0+cpu"})
        ready.probe.inference_ok = True
        broken = self.inspect(folder, {})
        app.candidates = [broken, ready]
        app.show_candidates(ready)
        root.update_idletasks()
        def children(widget):
            for w in widget.winfo_children():
                yield w
                yield from children(w)
        widgets = list(children(root))
        tree = next(w for w in widgets if w.winfo_class() == "Treeview")
        self.assertEqual(tree.set("1", "status"), "仅本地可用")
        self.assertEqual(tree.set("0", "status"), "未通过")
        use = next(w for w in widgets if w.winfo_class() == "TButton" and w.cget("text") == "使用此环境")
        with patch.object(app, "finish_ready") as finish:
            use.invoke()
            finish.assert_called_once_with(ready)

    def test_switching_cpu_reuses_inference_and_keeps_selection(self):
        folder, _ = self.make_repo_files()
        cpu = self.inspect(folder, {"numpy": "1.26.4", "torch": "2.5.0+cpu"}, nvidia=["RTX"])
        cpu.probe.inference_ok = True
        app = object.__new__(first_run.FirstRunApp)
        app.force_cpu = False
        app.candidates = [self.inspect(folder, {}), cpu]
        self.assertFalse(cpu.local_ok)
        with patch.object(app, "show_candidates") as show, patch.object(check_env, "probe_python") as probe:
            app.switch_device(1)
            self.assertTrue(app.candidates[1].local_ok)
            show.assert_called_once_with(app.candidates[1])
            app.switch_device(1)
            self.assertFalse(app.candidates[1].local_ok)
            probe.assert_not_called()

    def test_pip_progress_parser_and_status_lines(self):
        self.assertEqual(
            first_run.parse_pip_progress("Progress 1048576 of 2097152\n"),
            (1048576, 2097152),
        )
        self.assertEqual(
            first_run.parse_pip_progress("\x1b[32mProgress 5 of 10\x1b[0m"),
            (5, 10),
        )
        self.assertIsNone(first_run.parse_pip_progress("Progress 0 of 0"))
        self.assertIsNone(first_run.parse_pip_progress("Downloading torch"))
        self.assertIn("正在下载", first_run.describe_pip_line("Downloading torch-2.5.0.whl"))
        self.assertIn("正在安装依赖包", first_run.describe_pip_line(
            "Installing collected packages: torch, numpy",
        ))
        self.assertIn("依赖安装完成", first_run.describe_pip_line(
            "Successfully installed numpy-1.26.4 torch-2.5.0",
        ))
        self.assertIn("离线", first_run.describe_pip_line(
            "Looking in links: D:\\qixi\\runtime\\wheelhouse\\paramiko",
        ))
        self.assertIn("paramiko-5.1.0-py3-none-any.whl", first_run.describe_pip_line(
            "Processing D:\\qixi\\runtime\\wheelhouse\\paramiko\\"
            "paramiko-5.1.0-py3-none-any.whl (from -r requirements-paramiko.txt (line 1))",
        ))

    def test_install_commands_add_progress_flags_only_for_pip_install(self):
        python = "python.exe"
        pip_command = [python, "-m", "pip", "install", "-r", "requirements.txt"]
        decorated = first_run.decorate_install_command(pip_command)
        self.assertEqual(
            decorated[:8],
            [python, "-m", "pip", "install", "--progress-bar", "raw",
             "--disable-pip-version-check", "--no-input"],
        )
        self.assertEqual(first_run.decorate_install_command(decorated), decorated)
        ensurepip = [python, "-m", "ensurepip"]
        self.assertEqual(first_run.decorate_install_command(ensurepip), ensurepip)

    def test_progress_state_is_monotonic_and_handles_new_download_files(self):
        state = first_run.InstallProgressState(
            [["python", "-m", "venv", ".venv"],
             ["python", "-m", "pip", "install", "-r", "requirements-cuda.txt"]],
            expected_download_bytes=2000,
        )
        state.start_command(0)
        venv_done = 20 / (20 + 70) * first_run.PROGRESS_CAP
        self.assertAlmostEqual(state.finish_command(), venv_done)
        state.start_command(1)
        first = state.feed_line("Progress 500 of 1000")
        self.assertGreater(first["overall"], venv_done)
        second = state.feed_line("Progress 1000 of 1000")
        third = state.feed_line("Progress 200 of 400")
        self.assertGreaterEqual(third["overall"], second["overall"])
        self.assertEqual(state.completed_bytes, 1000)
        self.assertLessEqual(third["overall"], first_run.PROGRESS_CAP)
        completed = state.feed_line("Successfully installed torch-2.5.0+cu121")
        self.assertEqual(completed["kind"], "progress")
        self.assertLessEqual(state.finish_command(), first_run.PROGRESS_CAP)

    def test_offline_wheel_processing_advances_progress_by_file_size(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        wheelhouse = folder / "wheelhouse"
        wheelhouse.mkdir()
        first = wheelhouse / "paramiko-5.1.0-py3-none-any.whl"
        second = wheelhouse / "bcrypt-5.1.0-cp39-abi3-win_amd64.whl"
        first.write_bytes(b"a" * 100)
        second.write_bytes(b"b" * 300)
        state = first_run.InstallProgressState(
            [[sys.executable, "-m", "pip", "install", "--no-index",
              "--find-links", str(wheelhouse), "--ignore-installed",
              "-r", "requirements-paramiko.txt"]],
            expected_download_bytes=1,
        )
        state.start_command(0)
        one = state.feed_line(
            f"Processing {first} (from -r requirements-paramiko.txt (line 1))"
        )
        two = state.feed_line(
            f"Processing {second} (from -r requirements-paramiko.txt (line 2))"
        )
        self.assertEqual(one["kind"], "progress")
        self.assertEqual(two["kind"], "progress")
        self.assertGreater(two["overall"], one["overall"])
        self.assertEqual(state.completed_bytes, 400)

    def test_ready_environment_needs_no_install(self):
        folder, _ = self.make_repo_files()
        with patch.object(check_env, "CUDA_REQUIREMENTS", folder / "requirements-cuda.removed"):
            inspection = self.inspect(folder, {
                "numpy": "1.26.4", "torch": "2.5.0+cpu", **SSH_PACKAGES,
            }, source="venv", force_cpu=True)
        plan = first_run.make_setup_plan(inspection, edition="cpu", force_cpu=True, root=folder)
        self.assertTrue(plan.ready)
        self.assertEqual(plan.commands, ())
        self.assertEqual(plan.error, "")
        self.assertEqual(plan.notice, "")

    def test_compatible_external_environment_is_reused_without_install(self):
        folder, _ = self.make_repo_files()
        inspection = self.inspect(folder, {
            "numpy": "2.0.1", "torch": "2.5.1", **SSH_PACKAGES,
        }, source="runtime")
        plan = first_run.make_setup_plan(
            inspection, edition="cpu", force_cpu=True, root=folder,
        )
        self.assertTrue(plan.ready)
        self.assertEqual(plan.commands, ())
        self.assertEqual(plan.error, "")

    def test_nvidia_plan_installs_cuda_requirements_into_project_venv(self):
        folder, files = self.make_repo_files()
        inspection = self.inspect(
            folder,
            {"numpy": "1.26.4", "torch": "2.5.0+cpu", **SSH_PACKAGES},
            nvidia=["NVIDIA GeForce RTX 4070"],
        )
        with patch.object(check_env, "find_python312", return_value=files["runtime"]):
            plan = first_run.make_setup_plan(
                inspection, edition="nvidia", inspections=[inspection], root=folder,
            )
        self.assertFalse(plan.ready)
        self.assertTrue(plan.commands)
        self.assertTrue(any(
            "torch==2.5.0+cu121" in command for command in plan.commands
        ))
        self.assertTrue(any(
            "--extra-index-url" in command for command in plan.commands
        ))
        self.assertIn("2.34 GB", plan.size_text)
        self.assertIn(".venv", plan.location_text)
        self.assertFalse(plan.no_nvidia)

    def test_nvidia_package_without_card_offers_cpu_install(self):
        folder, files = self.make_repo_files()
        inspection = self.inspect(folder, {})
        with patch.object(check_env, "find_python312", return_value=files["runtime"]):
            plan = first_run.make_setup_plan(
                inspection, edition="nvidia", inspections=[inspection], root=folder,
            )
        self.assertFalse(plan.ready)
        self.assertTrue(plan.no_nvidia)
        self.assertTrue(plan.cpu_fallback)
        self.assertIn("未检测到 NVIDIA", plan.notice)
        self.assertTrue(any(
            "torch==2.5.0+cpu" in command for command in plan.commands
        ))
        self.assertTrue(any(
            check_env.is_offline_install(command) for command in plan.commands
        ))
        self.assertIn("200 MB", plan.size_text)

    def test_missing_paramiko_only_plans_offline_bundle_install(self):
        folder, files = self.make_repo_files()
        packages = {
            "numpy": "1.26.4", "torch": "2.5.0+cpu",
            **{name: version for name, version in SSH_PACKAGES.items() if name != "paramiko"},
        }
        inspection = self.inspect(folder, packages, force_cpu=True)
        with patch.object(check_env, "find_python312", return_value=files["runtime"]):
            plan = first_run.make_setup_plan(
                inspection, edition="cpu", force_cpu=True, root=folder,
            )
        self.assertFalse(plan.ready)
        self.assertTrue(plan.offline_install)
        self.assertIn("Paramiko", plan.missing_text)
        self.assertIn("不访问网络", plan.size_text)
        self.assertTrue(any(
            check_env.is_offline_install(command) for command in plan.commands
        ))
        self.assertFalse(any(
            first_run.command_module(command) == "pip"
            and not check_env.is_offline_install(command)
            for command in plan.commands
        ))

    def test_external_core_reuse_plan_mentions_layer_and_offline_paramiko(self):
        folder, files = self.make_repo_files()
        packages = {
            "numpy": "2.0.1", "torch": "2.5.1",
        }
        inspection = self.inspect(folder, packages, force_cpu=True)
        inspection.python_source = "conda"
        inspection.python = folder / "conda" / "SD" / "python.exe"
        inspection.probe.prefix = str(folder / "conda" / "SD")
        inspection.probe.site_packages = [
            str(folder / "conda" / "SD" / "Lib" / "site-packages"),
        ]
        with patch.object(check_env, "find_python312", return_value=files["runtime"]):
            plan = first_run.make_setup_plan(
                inspection, edition="cpu", force_cpu=True, root=folder,
            )
        self.assertTrue(plan.offline_install)
        self.assertTrue(any(
            "--write-external-layer" in command for command in plan.commands
        ))
        self.assertIn("复用本机", plan.location_text)
        self.assertIn("不访问网络", plan.size_text)

    def test_driver_failure_blocks_cuda_install_and_offers_cpu_mode(self):
        folder, _ = self.make_repo_files()
        inspection = self.inspect(
            folder,
            {"numpy": "1.26.4", "torch": "2.5.0+cu121", **SSH_PACKAGES},
            nvidia=["NVIDIA GeForce RTX 4070"],
            torch_cuda="12.1",
            cuda_available=False,
        )
        plan = first_run.make_setup_plan(
            inspection, edition="nvidia", inspections=[inspection], root=folder,
        )
        self.assertFalse(plan.ready)
        self.assertTrue(plan.driver_blocked)
        self.assertTrue(plan.cpu_fallback)
        self.assertEqual(plan.commands, ())
        self.assertIn("驱动", plan.notice)

    def test_missing_bundled_assets_are_reported_without_install_commands(self):
        folder, files = self.make_repo_files()
        files["ui"].unlink()
        inspection = self.inspect(folder, {})
        plan = first_run.make_setup_plan(
            inspection, edition="cpu", force_cpu=True, root=folder,
        )
        self.assertEqual(plan.commands, ())
        self.assertIn("glisse-controls.js", plan.error)

    def test_install_worker_streams_pip_progress_lines_and_verifies_environment(self):
        folder, _ = self.make_repo_files()
        inspection = self.inspect(folder, {
            "numpy": "1.26.4", "torch": "2.5.0+cpu", **SSH_PACKAGES,
        }, force_cpu=True, source="venv")
        script = (
            "print('Downloading demo-package', flush=True);"
            "print('Progress 5242880 of 10485760', flush=True);"
            "print('Progress 10485760 of 10485760', flush=True);"
            "print('Successfully installed demo-package', flush=True)"
        )
        events = queue.Queue()
        worker = first_run.InstallWorker(
            [[sys.executable, "-u", "-c", script]],
            inspection,
            root=folder,
            force_cpu=True,
            events=events,
            cancel=threading.Event(),
        )
        with patch.object(
            check_env, "select_environment", return_value=(inspection, [inspection]),
        ):
            worker.run()
        received = []
        while not events.empty():
            received.append(events.get_nowait())
        kinds = [event[0] for event in received]
        self.assertEqual(kinds[-1], "success")
        self.assertIn("status", kinds)
        details = [event[2] for event in received if event[0] == "progress"]
        self.assertTrue(any("当前文件" in detail and "累计已下载" in detail
                            for detail in details))
        self.assertTrue(any("依赖安装完成" in detail for detail in details))

    def test_install_worker_forces_full_ssh_stack_after_import_failure(self):
        folder, _ = self.make_repo_files()
        target = check_env.venv_python(folder)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"python")
        inspection = self.inspect(
            folder,
            {"numpy": "1.26.4", "torch": "2.5.0+cpu", **SSH_PACKAGES},
            force_cpu=True,
            source="venv",
        )
        events = queue.Queue()
        worker = first_run.InstallWorker(
            [[sys.executable, "-u", "-c", "print('Successfully installed demo', flush=True)"]],
            inspection,
            root=folder,
            force_cpu=True,
            events=events,
            cancel=threading.Event(),
        )
        retry_command = [
            sys.executable, "-u", "-c",
            "print('Successfully installed paramiko-5.1.0', flush=True)",
        ]
        with (
            patch.object(
                check_env, "verify_ssh_stack",
                side_effect=[(False, {"paramiko": "OSError: DLL load failed"}), (True, {})],
            ) as verify,
            patch.object(
                check_env, "forced_ssh_install_command", return_value=retry_command,
            ) as forced,
            patch.object(
                check_env, "select_environment", return_value=(inspection, [inspection]),
            ),
        ):
            worker.run()
        received = []
        while not events.empty():
            received.append(events.get_nowait())
        self.assertEqual(received[-1][0], "success")
        self.assertEqual(forced.call_count, 1)
        self.assertEqual(verify.call_count, 2)
        self.assertTrue(any(
            event[0] == "stage" and "导入校验失败" in event[1]
            for event in received
        ))


import first_run_web
import urllib.request
import urllib.error
import http.client


class WebFirstRunTests(unittest.TestCase):
    def test_controller_and_web_host(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        ui_dir = folder / "app" / "ui"
        ui_dir.mkdir(parents=True)
        (ui_dir / "first-run.html").write_text("<html><body>__QIXI_SESSION__</body></html>", encoding="utf-8")
        for name in first_run_web.UI_STATIC_FILES:
            (ui_dir / name).write_text("/* static */", encoding="utf-8")

        profile = {"edition": "cpu", "displayName": "CPU 版"}
        controller = first_run_web.FirstRunController(profile, root_dir=folder)
        self.assertEqual(controller.edition, "cpu")
        
        # Test snapshot
        snap = controller.snapshot()
        self.assertIn("phase", snap)
        self.assertIn("edition", snap)

        # Test handle_action select_candidate
        res = controller.handle_action({"action": "select_candidate", "index": 0})
        self.assertIn("selectedIndex", res)

        # Test handler with mock request / wfile
        token = "test-token-123"
        authority = "127.0.0.1:8080"
        origin = "http://127.0.0.1:8080"

        handler_cls = first_run_web.make_handler(controller, ui_dir, token, authority, origin)

        # Helper to invoke request
        def invoke(method, path, headers=None, body=None):
            req_body = body.encode("utf-8") if isinstance(body, str) else (body or b"")
            req_lines = [f"{method} {path} HTTP/1.1"]
            hdrs = {"Host": authority, "X-Qixi-Session": token, "Origin": origin}
            if headers:
                hdrs.update(headers)
            if req_body:
                hdrs["Content-Length"] = str(len(req_body))
            for k, v in hdrs.items():
                req_lines.append(f"{k}: {v}")
            req_lines.append("")
            req_lines.append("")
            req_data = "\r\n".join(req_lines).encode("utf-8") + req_body

            rfile = io.BytesIO(req_data)
            wfile = io.BytesIO()
            
            class DummySocket:
                def makefile(self, mode, *args, **kwargs):
                    if "r" in mode:
                        return rfile
                    return wfile
                def sendall(self, data):
                    wfile.write(data)
                def close(self):
                    pass

            class DummyServer:
                server_address = ("127.0.0.1", 8080)

            class TestableHandler(handler_cls):
                def __init__(self):
                    self.server = DummyServer()
                    self.request = DummySocket()
                    self.client_address = ("127.0.0.1", 12345)
                    try:
                        self.setup()
                        self.handle()
                    finally:
                        self.finish()

            handler = TestableHandler()
            return wfile.getvalue()

        # 1. GET /
        raw = invoke("GET", "/")
        self.assertIn(b"200 OK", raw)
        self.assertIn(b"test-token-123", raw)

        # 2. GET /ui/first-run.css
        raw = invoke("GET", "/ui/first-run.css")
        self.assertIn(b"200 OK", raw)
        self.assertIn(b"/* static */", raw)

        # 3. GET /api/state without auth
        raw = invoke("GET", "/api/state", headers={"X-Qixi-Session": "bad"})
        self.assertIn(b"403", raw)

        # 4. GET /api/state with valid auth
        raw = invoke("GET", "/api/state")
        self.assertIn(b"200 OK", raw)
        self.assertIn(b"phase", raw)

        # 5. POST /api/action
        raw = invoke("POST", "/api/action", body=json.dumps({"action": "select_candidate", "index": 0}))
        self.assertIn(b"200 OK", raw)
        self.assertIn(b"selectedIndex", raw)

        # 6. Path traversal is blocked
        raw = invoke("GET", "/ui/../first-run.html")
        self.assertIn(b"404", raw)

    def test_controller_real_inspections_switch_cpu_and_launch(self):
        helper = FirstRunTests()
        helper.addCleanup = self.addCleanup
        helper.enterContext = self.enterContext
        folder, _ = helper.make_repo_files()
        python_path = folder / "conda" / "python.exe"
        python_path.parent.mkdir(parents=True, exist_ok=True)
        python_path.write_bytes(b"python")

        cpu_probe = check_env.PythonProbe(
            executable=python_path,
            version=(3, 12, 6),
            packages={"numpy": "1.26.4", "torch": "2.5.0+cpu", **SSH_PACKAGES},
            tkinter=True,
            venv_ok=True,
            ensurepip_ok=True,
            pip_ok=True,
            inference_ok=True,
            ssh_import_errors={},
            torch_file=str(folder / "torch" / "__init__.py"),
        )
        local_gpu_probe = check_env.PythonProbe(
            executable=python_path,
            version=(3, 12, 14),
            packages={"numpy": "1.26.4", "torch": "2.11.0+cu128"},
            torch_cuda="12.8",
            cuda_available=True,
            tkinter=True,
            venv_ok=True,
            ensurepip_ok=True,
            pip_ok=True,
            inference_ok=True,
            ssh_import_errors={"paramiko": "No module named 'paramiko'"},
            torch_file=str(folder / "torch-gpu" / "__init__.py"),
        )
        nvidia = ["NVIDIA GeForce RTX 4060 Laptop GPU"]
        cpu_item = check_env.inspect_environment(
            root=folder, force_cpu=False, python=python_path, python_source="conda",
            probe=cpu_probe, nvidia_adapters=nvidia, node_info=None, npm_info=None,
        )
        gpu_item = check_env.inspect_environment(
            root=folder, force_cpu=False, python=python_path, python_source="conda",
            probe=local_gpu_probe, nvidia_adapters=nvidia, node_info=None, npm_info=None,
        )

        exited = []
        controller = first_run_web.FirstRunController(
            {"edition": "auto", "displayName": "开发版"},
            root_dir=folder,
            on_exit=lambda: exited.append(True),
        )
        controller.candidates = [cpu_item, gpu_item]
        controller._show_candidates(gpu_item)

        snap = controller.snapshot()
        self.assertEqual(snap["phase"], "candidates")
        self.assertEqual(snap["selectedIndex"], 1)
        self.assertEqual(snap["candidates"][0]["status"], "可切换 CPU")
        self.assertEqual(snap["candidates"][0]["statusKind"], "cpu-switch")
        self.assertEqual(snap["candidates"][1]["status"], "仅本地可用")
        self.assertEqual(snap["candidates"][1]["statusKind"], "local")
        self.assertTrue(snap["candidates"][1]["canConfigureSsh"])

        # Switch to CPU detection mode: first item becomes ready
        switched = controller.handle_action({"action": "switch_device", "index": 0})
        self.assertTrue(switched["forceCpu"])
        self.assertEqual(switched["candidates"][0]["status"], "可用")
        self.assertEqual(switched["candidates"][0]["statusKind"], "ready")

        # Configure SSH opens plan page
        plan_snap = controller.handle_action({"action": "configure_ssh", "index": 1})
        self.assertEqual(plan_snap["phase"], "plan")
        self.assertIsNotNone(plan_snap["plan"])

        # Launch ready environment
        controller._show_candidates(controller.candidates[0])
        with patch.object(check_env, "launch_app") as launch_mock:
            launched = controller.handle_action({"action": "use_candidate", "index": 0})
        self.assertEqual(launched["phase"], "launching")
        self.assertEqual(controller.exit_code, 0)
        launch_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
