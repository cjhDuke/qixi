"""首次启动环境引导、进度解析与免检测标记回归。"""

import json
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
import check_env
import first_run


class FirstRunTests(unittest.TestCase):
    def make_repo_files(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        cpu = folder / "requirements.txt"
        cpu.write_text(
            "--extra-index-url https://download.pytorch.org/whl/cpu\n\n"
            "numpy==1.26.4\ntorch==2.5.0+cpu\nparamiko==5.1.0\n",
            encoding="utf-8",
        )
        cuda = folder / "requirements-cuda.txt"
        cuda.write_text(
            "--extra-index-url https://download.pytorch.org/whl/cu121\n\n"
            "numpy==1.26.4\ntorch==2.5.0+cu121\nparamiko==5.1.0\n",
            encoding="utf-8",
        )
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
                        "models": models, "ui": ui_bundle}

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

    def inspect(self, folder, packages, *, nvidia=(), force_cpu=False, **kwargs):
        runtime = folder / "runtime" / "python.exe"
        return check_env.inspect_environment(
            root=folder,
            python=runtime,
            python_source="runtime",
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

    def test_ready_environment_needs_no_install(self):
        folder, _ = self.make_repo_files()
        inspection = self.inspect(folder, {
            "numpy": "1.26.4", "torch": "2.5.0+cpu", "paramiko": "5.1.0",
        })
        plan = first_run.make_setup_plan(inspection, edition="cpu", force_cpu=True, root=folder)
        self.assertTrue(plan.ready)
        self.assertEqual(plan.commands, ())
        self.assertEqual(plan.error, "")
        self.assertEqual(plan.notice, "")

    def test_nvidia_plan_installs_cuda_requirements_into_project_venv(self):
        folder, files = self.make_repo_files()
        inspection = self.inspect(
            folder,
            {"numpy": "1.26.4", "torch": "2.5.0+cpu", "paramiko": "5.1.0"},
            nvidia=["NVIDIA GeForce RTX 4070"],
        )
        with patch.object(check_env, "find_python312", return_value=files["runtime"]):
            plan = first_run.make_setup_plan(
                inspection, edition="nvidia", inspections=[inspection], root=folder,
            )
        self.assertFalse(plan.ready)
        self.assertTrue(plan.commands)
        self.assertIn("requirements-cuda.txt", " ".join(plan.commands[-1]))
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
        self.assertIn("requirements.txt", " ".join(plan.commands[-1]))
        self.assertIn("200 MB", plan.size_text)

    def test_driver_failure_blocks_cuda_install_and_offers_cpu_mode(self):
        folder, _ = self.make_repo_files()
        inspection = self.inspect(
            folder,
            {"numpy": "1.26.4", "torch": "2.5.0+cu121", "paramiko": "5.1.0"},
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
            "numpy": "1.26.4", "torch": "2.5.0+cpu", "paramiko": "5.1.0",
        }, force_cpu=True)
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


if __name__ == "__main__":
    unittest.main()
