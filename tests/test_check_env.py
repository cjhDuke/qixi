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


def probe(
    *,
    packages=None,
    tkinter=True,
    torch_cuda="",
    cuda_available=False,
    cuda_devices=(),
    torch_error="",
    version=(3, 12, 10),
    error="",
):
    return check_env.PythonProbe(
        executable=Path("python.exe"),
        version=version,
        packages=dict(packages) if packages is not None else {
            "numpy": "1.26.4",
            "torch": "2.5.0+cpu",
            "paramiko": "5.1.0",
        },
        tkinter=tkinter,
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
        self.assertEqual(cpu["torch"], "2.5.0+cpu")
        self.assertEqual(cuda["torch"], "2.5.0+cu121")
        installed = {
            "numpy": "1.26.4",
            "torch": "2.5.0+cu121",
            "paramiko": "5.1.0",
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
        self.assertEqual(commands[0][-2:], ["-r", str(files["cuda"])])
        output = io.StringIO()
        check_env.render_report(report, out=output, install_commands=commands)
        text = output.getvalue()
        self.assertIn("requirements-cuda.txt", text)
        self.assertIn("2.34 GB", text)

    def test_existing_venv_only_installs_missing_non_torch_packages(self):
        folder, _ = self.make_repo_files()
        current = probe(packages={
            "torch": "2.5.0+cpu", "paramiko": "5.1.0",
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
        self.assertEqual(
            commands[1],
            [str(check_env.venv_python(folder)), "-m", "pip", "install",
             "-r", str(files["cpu"])],
        )

    def test_ready_local_python_is_reused_when_optional_assets_are_missing(self):
        folder, files = self.make_repo_files()
        report = check_env.inspect_environment(
            root=folder,
            python=folder / "Python312" / "python.exe",
            python_source="current",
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
            python=folder / "Python312" / "python.exe",
            python_source="current",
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
            python=folder / "Python312" / "python.exe",
            python_source="current",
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
            "packages": {"numpy": "1.26.4", "torch": "2.5.0+cu121",
                         "paramiko": "5.1.0"},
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

    def test_find_python312_reuses_current_interpreter(self):
        version_result = SimpleNamespace(returncode=0, stdout="3.12.10\n", stderr="")
        current = Path("C:/Python312/python.exe")
        found = check_env.find_python312(
            current, run=lambda *args, **kwargs: version_result,
        )
        self.assertEqual(found, current)


if __name__ == "__main__":
    unittest.main()
