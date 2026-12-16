"""开发环境检测与按需依赖安装逻辑回归。"""

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
import check_env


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


def probe(
    *,
    packages=None,
    tkinter=True,
    venv_ok=True,
    ensurepip_ok=True,
    pip_ok=True,
    torch_cuda="",
    cuda_available=False,
    cuda_devices=(),
    torch_error="",
    ssh_imports=None,
    ssh_import_errors=None,
    version=(3, 12, 10),
    error="",
):
    return check_env.PythonProbe(
        executable=Path("python.exe"),
        version=version,
        packages=dict(packages) if packages is not None else {
            "numpy": "1.26.4",
            "torch": "2.5.0+cpu",
            **SSH_PACKAGES,
        },
        ssh_imports=dict(ssh_imports) if ssh_imports is not None else {},
        ssh_import_errors=dict(ssh_import_errors) if ssh_import_errors is not None else {},
        tkinter=tkinter,
        venv_ok=venv_ok,
        ensurepip_ok=ensurepip_ok,
        pip_ok=pip_ok,
        torch_cuda=torch_cuda,
        cuda_available=cuda_available,
        cuda_devices=list(cuda_devices),
        torch_error=torch_error,
        error=error,
    )


class CheckEnvTests(unittest.TestCase):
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
        manifest.write_text(
            json.dumps({"levels": levels}, ensure_ascii=False), encoding="utf-8",
        )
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
        return folder, {
            "cpu": cpu, "cuda": cuda, "models": models, "manifest": manifest,
            "ui": ui_bundle, "katago": katago, "engine": engine,
            "network": network, "config": config,
            "paramiko_lock": paramiko_lock, "wheelhouse": wheelhouse,
        }

    def inspect(self, folder, current_probe, *, nvidia=(), source="venv", force_cpu=False):
        python = folder / ".venv" / "Scripts" / "python.exe"
        return check_env.inspect_environment(
            root=folder,
            python=python,
            python_source=source,
            probe=current_probe,
            nvidia_adapters=list(nvidia),
            node_info=None,
            npm_info=None,
            force_cpu=force_cpu,
        )

    def test_requirement_locks_share_non_torch_versions(self):
        cpu = check_env.parse_requirements(PROJECT / "requirements.txt")
        cuda = check_env.parse_requirements(PROJECT / "requirements-cuda.txt")
        self.assertEqual(cpu["numpy"], cuda["numpy"])
        self.assertEqual(cpu["paramiko"], cuda["paramiko"])
        self.assertEqual(cpu["cryptography"], "51.0.1")
        self.assertEqual(cuda["cffi"], "2.1.1")
        self.assertEqual(cpu["torch"], "2.5.0+cpu")
        self.assertEqual(cuda["torch"], "2.5.0+cu121")
        installed = {
            "numpy": "1.26.4",
            "torch": "2.5.0+cu121",
            **SSH_PACKAGES,
        }
        self.assertEqual(check_env.missing_packages(installed, cpu), [])
        installed["torch"] = "2.4.1"
        self.assertEqual(
            check_env.missing_packages(installed, cuda),
            ["torch"],
        )

    def test_torch_status_distinguishes_cpu_cuda_and_driver(self):
        requirements = {
            "numpy": "1.26.4", "torch": "2.5.0+cpu", "paramiko": "5.1.0",
        }
        status = check_env.evaluate_torch(probe(), [], requirements)
        self.assertEqual(status.code, "cpu")
        self.assertTrue(status.ready)
        self.assertFalse(status.needs_install)

        nvidia = ["NVIDIA GeForce RTX 4070"]
        status = check_env.evaluate_torch(probe(), nvidia, requirements)
        self.assertEqual(status.code, "needs-cuda")
        self.assertFalse(status.ready)
        self.assertTrue(status.needs_install)

        cuda_probe = probe(torch_cuda="12.1", cuda_available=True,
                           cuda_devices=["NVIDIA GeForce RTX 4070"])
        cuda_probe.packages["torch"] = "2.5.0+cu121"
        status = check_env.evaluate_torch(cuda_probe, nvidia, requirements)
        self.assertEqual(status.code, "cuda")
        self.assertTrue(status.ready)

        cuda_probe.cuda_available = False
        status = check_env.evaluate_torch(cuda_probe, nvidia, requirements)
        self.assertEqual(status.code, "driver")
        self.assertFalse(status.ready)
        self.assertFalse(status.needs_install)

        status = check_env.evaluate_torch(probe(), nvidia, requirements, force_cpu=True)
        self.assertEqual(status.code, "cpu-forced")
        self.assertTrue(status.ready)

        status = check_env.evaluate_torch(
            probe(torch_error="RuntimeError: broken"), [], requirements,
        )
        self.assertEqual(status.code, "broken")
        self.assertTrue(status.needs_install)

    def test_nvidia_detection_ignores_amd_and_extracts_names(self):
        self.assertFalse(check_env.is_nvidia_adapter("AMD Radeon 780M Graphics"))
        self.assertTrue(check_env.is_nvidia_adapter("NVIDIA GeForce RTX 4060 Laptop GPU"))
        self.assertEqual(
            check_env.parse_nvidia_smi(
                "NVIDIA GeForce RTX 4070, 551.23\nNVIDIA RTX A4000, 551.23\n"
            ),
            ["NVIDIA GeForce RTX 4070", "NVIDIA RTX A4000"],
        )
        self.assertEqual(
            check_env.detect_nvidia(
                smi_names=[],
                adapters=["AMD Radeon 780M Graphics", "NVIDIA GeForce RTX 4070"],
            ),
            ["NVIDIA GeForce RTX 4070"],
        )

    def test_models_and_katago_missing_files_are_reported(self):
        _, files = self.make_repo_files()
        ok, detail = check_env.check_gomoku_models(files["manifest"])
        self.assertTrue(ok)
        self.assertIn("3", detail)
        (files["models"] / "round-00080.pt").unlink()
        ok, detail = check_env.check_gomoku_models(files["manifest"])
        self.assertFalse(ok)
        self.assertIn("round-00080.pt", detail)

        missing = check_env.missing_katago_files(
            assets=files["katago"], network=files["network"].name, config=files["config"],
        )
        self.assertEqual(missing, [])
        files["engine"].unlink()
        missing = check_env.missing_katago_files(
            assets=files["katago"], network=files["network"].name, config=files["config"],
        )
        self.assertEqual(missing, [files["engine"]])

    def test_cpu_environment_is_reused_without_install(self):
        folder, _ = self.make_repo_files()
        report = self.inspect(folder, probe())
        self.assertTrue(report.required_ok)
        self.assertFalse(report.needs_install)
        self.assertEqual(report.missing, [])
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertEqual(error, "")
        with patch.object(check_env, "CUDA_REQUIREMENTS", folder / "requirements-cuda.removed"):
            cpu_report = self.inspect(
                folder, probe(), nvidia=["NVIDIA GeForce RTX 4070"], force_cpu=True,
            )
        self.assertTrue(cpu_report.required_ok)
        self.assertFalse(cpu_report.use_cuda)
        self.assertEqual(cpu_report.expected["torch"], "2.5.0+cpu")
        commands, error = check_env.build_install_plan(cpu_report, root=folder)
        self.assertEqual(commands, [])
        self.assertEqual(error, "")

    def test_nvidia_with_cpu_torch_plans_cuda_install_only_in_venv(self):
        folder, files = self.make_repo_files()
        report = self.inspect(
            folder, probe(), nvidia=["NVIDIA GeForce RTX 4070"],
        )
        self.assertFalse(report.required_ok)
        self.assertTrue(report.needs_install)
        self.assertTrue(report.use_cuda)
        self.assertIn("torch", report.missing)
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][:4], [str(report.python), "-m", "pip", "install"])
        self.assertIn("--extra-index-url", commands[0])
        self.assertIn("torch==2.5.0+cu121", commands[0])
        self.assertIn("numpy==1.26.4", commands[0])
        output = io.StringIO()
        check_env.render_report(report, out=output, install_commands=commands)
        text = output.getvalue()
        self.assertIn("torch==2.5.0+cu121", text)
        self.assertIn("2.34 GB", text)

    def test_existing_venv_only_installs_missing_non_torch_packages(self):
        folder, _ = self.make_repo_files()
        current = probe(packages={
            "torch": "2.5.0+cpu", **SSH_PACKAGES,
        })
        report = self.inspect(folder, current)
        self.assertFalse(report.required_ok)
        self.assertEqual(report.missing, ["numpy"])
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(
            commands,
            [[str(report.python), "-m", "pip", "install", "numpy==1.26.4"]],
        )

    def test_missing_project_venv_is_created_with_python_312(self):
        folder, files = self.make_repo_files()
        current = probe(packages={})
        report = check_env.inspect_environment(
            root=folder,
            python=folder / "Python312" / "python.exe",
            python_source="current",
            probe=current,
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        base = folder / "Python312" / "python.exe"
        with patch.object(check_env, "find_python312", return_value=base) as finder:
            commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(error, "")
        finder.assert_called_once_with(base)
        self.assertEqual(commands[0], [str(base), "-m", "venv", str(folder / ".venv")])
        self.assertIn("torch==2.5.0+cpu", commands[1])
        self.assertIn("--extra-index-url", commands[1])
        self.assertTrue(any("--no-index" in command for command in commands))
        self.assertTrue(any(str(files["paramiko_lock"]) in command for command in commands))

    def test_project_venv_is_reused_when_optional_assets_are_missing(self):
        folder, files = self.make_repo_files()
        venv_python = folder / ".venv" / "Scripts" / "python.exe"
        report = check_env.inspect_environment(
            root=folder,
            python=venv_python,
            python_source="venv",
            probe=probe(),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        self.assertTrue(report.required_ok)
        self.assertFalse(report.needs_install)

        files["ui"].unlink()
        report = check_env.inspect_environment(
            root=folder,
            python=venv_python,
            python_source="venv",
            probe=probe(),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        self.assertFalse(report.required_ok)
        with patch.object(check_env, "find_python312") as finder:
            commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("glisse-controls.js", error)
        finder.assert_not_called()

        (files["models"] / "round-00200.pt").unlink()
        report = check_env.inspect_environment(
            root=folder,
            python=venv_python,
            python_source="venv",
            probe=probe(),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("round-00200.pt", error)

    def test_current_python_with_broken_cuda_driver_does_not_create_venv(self):
        folder, _ = self.make_repo_files()
        cuda_probe = probe(
            packages={"numpy": "1.26.4", "torch": "2.5.0+cu121", "paramiko": "5.1.0"},
            torch_cuda="12.1",
            cuda_available=False,
        )
        report = check_env.inspect_environment(
            root=folder,
            python=folder / "Python312" / "python.exe",
            python_source="current",
            probe=cuda_probe,
            nvidia_adapters=["NVIDIA GeForce RTX 4070"],
            node_info=None,
            npm_info=None,
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("驱动", error)

    def test_probe_uses_candidate_environment_and_detects_cuda(self):
        payload = {
            "version": [3, 12, 10],
            "prefix": r"C:\Python312",
            "basePrefix": r"C:\Python312",
            "sitePackages": [r"C:\Python312\Lib\site-packages"],
            "packages": {"numpy": "1.26.4", "torch": "2.5.0+cu121",
                         "paramiko": "5.1.0"},
            "sshImports": {"paramiko": False, "bcrypt": True},
            "sshImportErrors": {"paramiko": "OSError: DLL load failed"},
            "tkinter": True,
            "torchCuda": "12.1",
            "cudaAvailable": True,
            "cudaDevices": ["NVIDIA GeForce RTX 4070"],
        }
        result = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        probed = check_env.probe_python(Path("python.exe"), run=lambda *args, **kwargs: result)
        self.assertEqual(probed.version, (3, 12, 10))
        self.assertTrue(probed.cuda_available)
        self.assertEqual(probed.torch_cuda, "12.1")
        self.assertEqual(probed.cuda_devices, ["NVIDIA GeForce RTX 4070"])
        self.assertEqual(probed.packages["torch"], "2.5.0+cu121")
        self.assertFalse(probed.ssh_imports["paramiko"])
        self.assertEqual(
            probed.ssh_import_errors["paramiko"], "OSError: DLL load failed",
        )
        self.assertEqual(probed.prefix, r"C:\Python312")
        self.assertEqual(probed.site_packages, [r"C:\Python312\Lib\site-packages"])

    def test_default_console_probes_hide_windows_console(self):
        result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch.object(check_env.subprocess, "run", return_value=result) as run:
            self.assertTrue(check_env.interpreter_has_tkinter(Path("python.exe")))
        if check_env.os.name == "nt":
            self.assertTrue(
                run.call_args.kwargs["creationflags"]
                & check_env.subprocess.CREATE_NO_WINDOW
            )
        else:
            self.assertNotIn("creationflags", run.call_args.kwargs)

    def test_find_python312_reuses_current_interpreter(self):
        version_result = SimpleNamespace(returncode=0, stdout="3.12.10\n", stderr="")
        current = Path("C:/Python312/python.exe")
        found = check_env.find_python312(
            current, run=lambda *args, **kwargs: version_result,
        )
        self.assertEqual(found, current)

    def test_compatible_versions_accept_local_pytorch_and_numpy_ranges(self):
        self.assertTrue(check_env.compatible_version("torch", "2.5.1", "2.5.0+cpu"))
        self.assertTrue(check_env.compatible_version("torch", "2.5.0+cu121", "2.5.0+cpu"))
        self.assertFalse(check_env.compatible_version("torch", "2.6.0", "2.5.0+cpu"))
        self.assertTrue(check_env.compatible_version("numpy", "2.0.1", "1.26.4"))
        self.assertTrue(check_env.compatible_version("numpy", "1.26.4", "1.26.4"))
        self.assertFalse(check_env.compatible_version("numpy", "2.1.0", "1.26.4"))
        self.assertTrue(check_env.compatible_version("paramiko", "5.1.0", "5.1.0"))
        self.assertFalse(check_env.compatible_version("paramiko", "5.0.0", "5.1.0"))
        self.assertTrue(check_env.compatible_version("bcrypt", "5.1.0", "5.1.0"))
        self.assertFalse(check_env.compatible_version("bcrypt", "5.0.0", "5.1.0"))

    def test_runtime_reuse_requires_working_forward_outside_install_pins(self):
        folder, _ = self.make_repo_files()
        for minor, torch in [(10, "2.2.2"), (11, "2.5.1"), (12, "2.8.0+cu126"), (13, "2.9.0")]:
            with self.subTest(minor=minor):
                p = probe(version=(3, minor, 0), packages={"numpy": "2.1.2", "torch": torch, **SSH_PACKAGES})
                self.assertFalse(self.inspect(folder, p).launch_ok)
                p.inference_ok = True
                found = self.inspect(folder, p, source="conda")
                self.assertTrue(found.launch_ok)
                self.assertEqual(check_env.build_install_plan(found, root=folder), ([], ""))
                self.assertEqual(found.install_base_ok, minor == 12)
                p.inference_ok = False
                p.torch_error = "RuntimeError: Numpy is not available"
                self.assertFalse(self.inspect(folder, p).launch_ok)

    def test_other_minor_can_play_locally_without_installing_cp312_wheels(self):
        folder, _ = self.make_repo_files()
        p = probe(version=(3, 10, 1), packages={"numpy": "1.26.4", "torch": "2.2.2"})
        p.inference_ok = True
        found = self.inspect(folder, p, source="conda")
        self.assertTrue(found.local_ok)
        self.assertFalse(found.launch_ok)
        commands, reason = check_env.build_install_plan(found, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("3.12", reason)

    def test_isolation_matches_probe_and_launch_and_preserves_user_only_torch(self):
        folder, _ = self.make_repo_files()
        python = folder / "other env" / "python.exe"
        python.parent.mkdir()
        python.touch()
        for user_only in (False, True):
            calls = []
            def run(command, **kwargs):
                calls.append(command)
                works = not user_only or "-s" not in command
                payload = dict(version=[3,12,1], tkinter=True, userTorch=True, inferenceOk=works,
                               packages={"numpy":"1.26.4", "torch":"2.8.0", **SSH_PACKAGES} if works else {})
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            with patch.object(check_env, "detect_nvidia", return_value=[]):
                found, _ = check_env.select_environment(
                    root=folder, candidates=[check_env.PythonCandidate(python, "conda")],
                    check_dev_tools=False, run=run)
            self.assertIn("-s", calls[0])
            self.assertEqual(len(calls), 2 if user_only else 1)
            self.assertTrue(found.launch_ok)
            with patch.object(check_env.subprocess, "Popen") as launch:
                check_env.launch_app(found, root=folder)
            self.assertEqual("-s" in launch.call_args.args[0], not user_only)

    def test_cuda_inference_failure_can_use_cpu_without_changing_system_environment(self):
        folder, _ = self.make_repo_files()
        p = probe(torch_cuda="12.1")
        p.inference_ok = True
        p.cuda_error = "No compatible device"
        self.assertIn(p.cuda_error, self.inspect(folder, p, nvidia=["NVIDIA"]).torch.message)
        cpu = self.inspect(folder, p, nvidia=["NVIDIA"], force_cpu=True)
        self.assertTrue(cpu.launch_ok)
        with patch.object(check_env.subprocess, "Popen") as launch:
            check_env.launch_app(cpu, root=folder)
        self.assertEqual(launch.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], "-1")

    def test_parse_py_list_paths_extracts_registered_pythons(self):
        text = (
            " -V:3.12 *        C:\\Python312\\python.exe\n"
            " -V:3.10          C:\\Program Files\\Python310\\python.exe\n"
            " -V:Astral/CPython3.12.15 C:\\Users\\a\\uv\\python\\python.exe\n"
        )
        self.assertEqual(
            check_env.parse_py_list_paths(text),
            [
                Path(r"C:\Python312\python.exe"),
                Path(r"C:\Program Files\Python310\python.exe"),
                Path(r"C:\Users\a\uv\python\python.exe"),
            ],
        )

    def test_conda_discovery_reads_registered_environments_without_scanning_all(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        first = folder / "conda-a"
        second = folder / "conda-b"
        for prefix in (first, second):
            prefix.mkdir(parents=True)
            (prefix / ("python.exe" if check_env.os.name == "nt" else "bin/python")).parent.mkdir(
                parents=True, exist_ok=True,
            )
            (prefix / ("python.exe" if check_env.os.name == "nt" else "bin/python")).write_bytes(b"python")
        listing = folder / ".conda" / "environments.txt"
        listing.parent.mkdir(parents=True)
        listing.write_text(f"{first}\n{second}\n", encoding="utf-8")
        home_patch = patch("pathlib.Path.home", return_value=folder)
        env_patch = patch.dict(check_env.os.environ, {"CONDA_PREFIX": "", "CONDA_EXE": ""})
        run_patch = patch.object(check_env.subprocess, "run")
        with home_patch, env_patch, run_patch as run:
            paths = check_env.conda_python_paths(which=lambda name: None)
        run.assert_not_called()
        expected = [
            prefix / ("python.exe" if check_env.os.name == "nt" else "bin/python")
            for prefix in (first, second)
        ]
        self.assertEqual(paths, expected)

    def test_discover_candidates_orders_explicit_venv_current_conda_and_path(self):
        folder, _ = self.make_repo_files()
        explicit = folder / "explicit" / "python.exe"
        venv = folder / ".venv" / "Scripts" / "python.exe"
        current = folder / "current" / "python.exe"
        launcher = folder / "launcher" / "python.exe"
        conda = folder / "conda" / "python.exe"
        path_python = folder / "path" / "python.exe"
        for path in (explicit, venv, current, launcher, conda, path_python):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"python")
        with (
            patch.object(check_env, "py_launcher_paths", return_value=[launcher]),
            patch.object(check_env, "conda_python_paths", return_value=[conda]),
            patch.object(check_env, "uv_python_paths", return_value=[]),
            patch.object(check_env, "common_python_paths", return_value=[path_python, conda]),
        ):
            candidates = check_env.discover_python_candidates(
                folder, current=current, explicit=explicit,
            )
        self.assertEqual(
            [(item.source, item.path) for item in candidates],
            [
                ("explicit", explicit),
                ("venv", venv),
                ("current", current),
                ("py-launcher", launcher),
                ("conda", conda),
                ("path", path_python),
            ],
        )

    def test_external_conda_environment_with_pytorch_is_reused(self):
        folder, _ = self.make_repo_files()
        venv = folder / ".venv" / "Scripts" / "python.exe"
        conda = folder / "conda" / "SD" / "python.exe"
        for path in (venv, conda):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"python")
        conda_probe = probe(
            packages={"numpy": "2.0.1", "torch": "2.5.1", **SSH_PACKAGES},
            ssh_imports={name: True for name in SSH_PACKAGES},
        )
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(
                check_env, "probe_python",
                side_effect=lambda path, **kwargs: conda_probe if Path(path) == conda else probe(packages={}),
            ),
        ):
            selected, seen = check_env.select_environment(
                root=folder,
                candidates=[
                    check_env.PythonCandidate(venv, "venv"),
                    check_env.PythonCandidate(conda, "conda"),
                ],
            )
        self.assertEqual(selected.python, conda)
        self.assertEqual(selected.python_source, "conda")
        self.assertTrue(selected.core_package_ok)
        self.assertTrue(selected.package_ok)
        self.assertTrue(selected.required_ok)
        self.assertTrue(selected.launch_ok)
        self.assertEqual(selected.missing, [])
        self.assertEqual(len(seen), 2)
        commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(commands, [])

    def test_external_paramiko_import_failure_falls_back_to_offline_venv(self):
        folder, files = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        imports = {name: True for name in SSH_PACKAGES}
        imports["paramiko"] = False
        conda_probe = probe(
            packages={"numpy": "2.0.1", "torch": "2.5.1", **SSH_PACKAGES},
            ssh_imports=imports,
            ssh_import_errors={"paramiko": "OSError: DLL load failed"},
        )
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(check_env, "probe_python", return_value=conda_probe),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[check_env.PythonCandidate(conda, "conda")],
            )
        self.assertFalse(selected.launch_ok)
        self.assertTrue(selected.core_package_ok)
        self.assertEqual(selected.missing, ["paramiko"])
        with patch.object(check_env, "find_python312", return_value=conda):
            commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertTrue(any("--write-external-layer" in command for command in commands))
        self.assertTrue(any("--no-index" in command for command in commands))
        self.assertIn(str(files["wheelhouse"]), " ".join(commands[-1]))

    def test_external_incompatible_paramiko_version_falls_back_to_offline_venv(self):
        folder, _ = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        packages = {"numpy": "2.0.1", "torch": "2.5.1", **SSH_PACKAGES}
        packages["paramiko"] = "5.0.0"
        conda_probe = probe(
            packages=packages,
            ssh_imports={name: True for name in SSH_PACKAGES},
        )
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(check_env, "probe_python", return_value=conda_probe),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[check_env.PythonCandidate(conda, "conda")],
            )
        self.assertFalse(selected.launch_ok)
        self.assertEqual(selected.missing, ["paramiko"])
        with patch.object(check_env, "find_python312", return_value=conda):
            commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertTrue(any("--write-external-layer" in command for command in commands))
        self.assertTrue(any("--no-index" in command for command in commands))

    def test_external_environment_missing_paramiko_reuses_core_and_installs_offline(self):
        folder, files = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        conda_probe = probe(packages={
            "numpy": "2.0.1", "torch": "2.5.1",
        })
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(check_env, "probe_python", return_value=conda_probe),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[check_env.PythonCandidate(conda, "conda")],
            )
        self.assertFalse(selected.launch_ok)
        self.assertFalse(selected.required_ok)
        self.assertEqual(selected.missing, list(check_env.SSH_PACKAGE_NAMES))
        self.assertTrue(selected.core_package_ok)
        with patch.object(check_env, "find_python312", return_value=conda) as finder:
            commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(commands[0], [str(conda), "-m", "venv", str(folder / ".venv")])
        self.assertTrue(any("--write-external-layer" in command for command in commands))
        offline = commands[-1]
        self.assertIn("--no-index", offline)
        self.assertIn("--find-links", offline)
        self.assertIn(str(files["wheelhouse"]), offline)
        self.assertEqual(offline[-2:], ["-r", str(files["paramiko_lock"])])
        finder.assert_called_once_with(conda)

    def test_existing_project_venv_is_install_target_without_recreating(self):
        folder, _ = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        venv = folder / ".venv" / "Scripts" / "python.exe"
        venv.parent.mkdir(parents=True)
        venv.write_bytes(b"python")
        conda_probe = probe(packages={"numpy": "2.0.1", "torch": "2.5.1"})
        venv_probe = probe(packages={"numpy": "1.26.4", "torch": "2.5.0+cpu"})
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(
                check_env, "probe_python",
                side_effect=lambda path, **kwargs: conda_probe if Path(path) == conda else venv_probe,
            ),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[check_env.PythonCandidate(conda, "conda")],
            )
        with patch.object(check_env, "probe_python", return_value=venv_probe):
            commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(len(commands), 1)
        self.assertIn("--no-index", commands[0])
        self.assertIn("--find-links", commands[0])
        self.assertEqual(
            commands[0][-2:], ["-r", str(folder / "requirements-paramiko.txt")],
        )

    def test_select_environment_prefers_external_pytorch_over_bare_runtime(self):
        folder, _ = self.make_repo_files()
        runtime = folder / "runtime" / "python.exe"
        conda = folder / "conda" / "SD" / "python.exe"
        for path in (runtime, conda):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"python")
        runtime_probe = probe(packages={})
        conda_probe = probe(packages={"numpy": "2.0.1", "torch": "2.5.1"})
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(
                check_env, "probe_python",
                side_effect=lambda path, **kwargs: (
                    conda_probe if Path(path) == conda else runtime_probe
                ),
            ),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[
                    check_env.PythonCandidate(runtime, "runtime"),
                    check_env.PythonCandidate(conda, "conda"),
                ],
            )
        self.assertEqual(selected.python, conda)
        self.assertEqual(selected.python_source, "conda")
        self.assertTrue(selected.core_package_ok)

    def test_existing_empty_venv_reuses_external_core_via_layer(self):
        folder, _ = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        venv = folder / ".venv" / "Scripts" / "python.exe"
        for path in (conda, venv):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"python")
        conda_probe = probe(packages={"numpy": "2.0.1", "torch": "2.5.1"})
        venv_probe = probe(packages={})
        with (
            patch.object(check_env, "detect_nvidia", return_value=[]),
            patch.object(check_env, "command_info", return_value=None),
            patch.object(
                check_env, "probe_python",
                side_effect=lambda path, **kwargs: (
                    conda_probe if Path(path) == conda else venv_probe
                ),
            ),
        ):
            selected, _ = check_env.select_environment(
                root=folder,
                candidates=[
                    check_env.PythonCandidate(venv, "venv"),
                    check_env.PythonCandidate(conda, "conda"),
                ],
            )
        self.assertEqual(selected.python, conda)
        with patch.object(check_env, "probe_python", return_value=venv_probe):
            commands, error = check_env.build_install_plan(selected, root=folder)
        self.assertEqual(error, "")
        self.assertTrue(any("--write-external-layer" in command for command in commands))
        self.assertTrue(any("--no-index" in command for command in commands))
        self.assertFalse(any("venv" in command for command in commands))

    def test_corrupt_release_wheelhouse_is_rejected_without_online_fallback(self):
        folder, files = self.make_repo_files()
        (folder / "release-profile.json").write_text(
            json.dumps({"edition": "cpu"}), encoding="utf-8",
        )
        (files["wheelhouse"] / PARAMIKO_WHEELS[0]).unlink()
        conda = folder / "conda" / "SD" / "python.exe"
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        report = check_env.inspect_environment(
            root=folder,
            python=conda,
            python_source="conda",
            probe=probe(packages={"numpy": "2.0.1", "torch": "2.5.1"}),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("离线依赖不完整", error)

    def test_missing_paramiko_uses_offline_wheelhouse_and_reports_no_network(self):
        folder, _ = self.make_repo_files()
        installed = {"numpy": "1.26.4", "torch": "2.5.0+cpu"}
        installed.update({
            name: version for name, version in SSH_PACKAGES.items() if name != "paramiko"
        })
        report = self.inspect(folder, probe(packages=installed))
        self.assertEqual(report.missing, ["paramiko"])
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(len(commands), 1)
        self.assertTrue(check_env.is_offline_install(commands[0]))
        output = io.StringIO()
        check_env.render_report(report, out=output, install_commands=commands)
        self.assertIn("不访问网络", output.getvalue())

    def test_external_runtime_layer_writes_paths_and_dll_directories(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        source = folder / "external"
        target = folder / ".venv"
        site_packages = source / "Lib" / "site-packages"
        for path in (
            site_packages,
            source / "Library" / "bin",
            source / "DLLs",
            target / "Lib" / "site-packages",
        ):
            path.mkdir(parents=True, exist_ok=True)
        source_probe = probe()
        source_probe.prefix = str(source)
        source_probe.base_prefix = str(source)
        source_probe.site_packages = [
            str(site_packages),
            str(target / "Lib" / "site-packages"),
        ]
        pth = check_env.write_external_runtime_layer(target, source_probe, windows=True)
        self.assertTrue(pth.is_file())
        self.assertIn("import qixi_runtime_layer", pth.read_text(encoding="utf-8"))
        target_site = target / "Lib" / "site-packages"
        payload = json.loads(
            (target_site / "qixi-external-runtime.json").read_text(encoding="utf-8")
        )
        self.assertEqual(payload["sysPaths"], [str(site_packages.resolve())])
        self.assertIn(str((source / "Library" / "bin").resolve()), payload["dllDirectories"])
        self.assertIn(str((source / "DLLs").resolve()), payload["dllDirectories"])
        self.assertNotIn(str(target.resolve()), payload["dllDirectories"])

    def test_verify_ssh_stack_reports_import_errors_and_forced_command(self):
        folder, files = self.make_repo_files()
        python = folder / ".venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"python")
        failing = SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "ok": False,
                "errors": {"paramiko": "OSError: DLL load failed"},
            }),
            stderr="",
        )
        ok, errors = check_env.verify_ssh_stack(
            python, run=lambda *args, **kwargs: failing,
        )
        self.assertFalse(ok)
        self.assertEqual(errors, {"paramiko": "OSError: DLL load failed"})
        succeeding = SimpleNamespace(
            returncode=0, stdout=json.dumps({"ok": True, "errors": {}}), stderr="",
        )
        ok, errors = check_env.verify_ssh_stack(
            python, run=lambda *args, **kwargs: succeeding,
        )
        self.assertTrue(ok)
        self.assertEqual(errors, {})
        command = check_env.forced_ssh_install_command(python, folder)
        self.assertIsNotNone(command)
        self.assertIn("--force-reinstall", command)
        self.assertIn("--no-index", command)
        self.assertEqual(command[-2:], ["-r", str(files["paramiko_lock"])])

    def test_launch_app_uses_selected_pythonw_and_clean_environment(self):
        folder, _ = self.make_repo_files()
        conda = folder / "conda" / "SD" / "python.exe"
        pythonw = conda.with_name("pythonw.exe")
        conda.parent.mkdir(parents=True)
        conda.write_bytes(b"python")
        pythonw.write_bytes(b"pythonw")
        report = self.inspect(folder, probe())
        report.python = conda
        report.python_source = "conda"
        completed = SimpleNamespace(pid=4321)
        with (
            patch.dict(check_env.os.environ, {
                "PYTHONHOME": "bad", "PYTHONPATH": "bad",
                "TCL_LIBRARY": "bad", "TK_LIBRARY": "bad",
            }, clear=False),
            patch.object(check_env.subprocess, "Popen", return_value=completed) as popen,
        ):
            pid = check_env.launch_app(report, root=folder)
        self.assertEqual(pid, 4321)
        command = popen.call_args.args[0]
        options = popen.call_args.kwargs
        self.assertEqual(command[:5], [str(pythonw), "-E", "-B", "-X", "utf8"])
        self.assertEqual(options["cwd"], str(folder / "app"))
        self.assertNotIn("PYTHONHOME", options["env"])
        self.assertNotIn("PYTHONPATH", options["env"])
        self.assertNotIn("TCL_LIBRARY", options["env"])
        self.assertNotIn("TK_LIBRARY", options["env"])

    def test_main_launch_uses_selected_environment(self):
        folder, _ = self.make_repo_files()
        report = self.inspect(folder, probe())
        with (
            patch.object(check_env, "select_environment", return_value=(report, [report])),
            patch.object(check_env, "launch_app", return_value=1234) as launcher,
        ):
            code = check_env.main(["--launch", "--no-prompt"])
        self.assertEqual(code, 0)
        launcher.assert_called_once_with(report)

    def test_main_launch_refuses_missing_paramiko(self):
        folder, _ = self.make_repo_files()
        report = self.inspect(
            folder, probe(packages={"numpy": "1.26.4", "torch": "2.5.0+cpu"}),
        )
        with (
            patch.object(check_env, "select_environment", return_value=(report, [report])),
            patch.object(check_env, "launch_app") as launcher,
            patch("sys.stdout", io.StringIO()),
        ):
            code = check_env.main(["--launch", "--no-prompt"])
        self.assertEqual(code, 1)
        launcher.assert_not_called()

    def test_runtime_without_ensurepip_cannot_bootstrap_install(self):
        folder, _ = self.make_repo_files()
        report = check_env.inspect_environment(
            root=folder,
            python=folder / "runtime" / "python.exe",
            python_source="runtime",
            probe=probe(packages={}, ensurepip_ok=False),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("ensurepip", error)

    def test_incomplete_project_venv_is_not_recreated_silently(self):
        folder, _ = self.make_repo_files()
        (folder / ".venv").mkdir()
        report = check_env.inspect_environment(
            root=folder,
            python=folder / "runtime" / "python.exe",
            python_source="runtime",
            probe=probe(packages={}),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(commands, [])
        self.assertIn("不完整", error)

    def test_runtime_install_creates_project_venv_then_installs_requirements(self):
        folder, files = self.make_repo_files()
        runtime = folder / "runtime" / "python.exe"
        report = check_env.inspect_environment(
            root=folder,
            python=runtime,
            python_source="runtime",
            probe=probe(packages={}),
            nvidia_adapters=[],
            node_info=None,
            npm_info=None,
        )
        with patch.object(check_env, "find_python312", return_value=runtime) as finder:
            commands, error = check_env.build_install_plan(
                report, root=folder, base_python=runtime,
            )
        self.assertEqual(error, "")
        finder.assert_called_once_with(runtime)
        self.assertEqual(commands[0], [str(runtime), "-m", "venv", str(folder / ".venv")])
        self.assertIn("torch==2.5.0+cpu", commands[1])
        self.assertTrue(any("--no-index" in command for command in commands))

    def test_existing_venv_without_pip_bootstraps_ensurepip_first(self):
        folder, files = self.make_repo_files()
        report = self.inspect(
            folder, probe(packages={}, pip_ok=False, ensurepip_ok=True),
        )
        commands, error = check_env.build_install_plan(report, root=folder)
        self.assertEqual(error, "")
        self.assertEqual(commands[0], [str(report.python), "-m", "ensurepip"])
        self.assertIn("torch==2.5.0+cpu", commands[1])
        self.assertTrue(any("--no-index" in command for command in commands))

    def test_find_python312_prefers_tkinter_and_venv_capable_interpreter(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        current = folder / "current" / "python.exe"
        first = folder / "first" / "python.exe"
        second = folder / "second" / "python.exe"
        for path in (current, first, second):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"python")
        candidates = [
            check_env.PythonCandidate(first, "path"),
            check_env.PythonCandidate(second, "conda"),
        ]
        with (
            patch.object(check_env, "interpreter_version", return_value=(3, 12, 10)),
            patch.object(
                check_env, "interpreter_has_tkinter",
                side_effect=lambda path, **kwargs: path in (first, second),
            ),
            patch.object(
                check_env, "interpreter_can_create_venv",
                side_effect=lambda path, **kwargs: path == second,
            ),
            patch.object(check_env, "discover_python_candidates", return_value=candidates),
        ):
            found = check_env.find_python312(current)
        self.assertEqual(found, second)

    def test_uses_runtime_tcl_detects_runtime_backed_venv(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        runtime = folder / "runtime"
        runtime.mkdir()
        venv = folder / ".venv"
        venv.mkdir()
        (venv / "pyvenv.cfg").write_text(
            f"home = {runtime}\ninclude-system-site-packages = false\n",
            encoding="utf-8",
        )
        python = venv / "Scripts" / "python.exe"
        self.assertTrue(check_env.uses_runtime_tcl(python, source="venv", root=folder))
        self.assertTrue(
            check_env.uses_runtime_tcl(runtime / "python.exe", source="runtime", root=folder),
        )
        external = folder / "conda" / "python.exe"
        self.assertFalse(check_env.uses_runtime_tcl(external, source="conda", root=folder))

    def test_main_rejects_missing_explicit_python(self):
        missing = Path("definitely-not-a-python-executable")
        with patch("sys.stderr", io.StringIO()):
            self.assertEqual(check_env.main(["--python", str(missing)]), 1)


if __name__ == "__main__":
    unittest.main()
