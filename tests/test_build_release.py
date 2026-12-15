"""CPU 版与 NVIDIA 版发布包构建回归。"""

import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools"))
import build_offline_zip as builder


class BuildReleaseTests(unittest.TestCase):
    def make_tree(self, variants=("cpu",), *, extra_runtime=False):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        patches = patch.multiple(builder, ROOT=folder)
        patches.start()
        self.addCleanup(patches.stop)
        required = set()
        for variant in variants:
            required.update(builder._required_files(variant))
        for path in required:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        (folder / "runtime/python312._pth").write_text(
            "python312.zip\n.\nLib\nLib/site-packages\nimport site\n",
            encoding="utf-8",
        )
        pip_wheel = folder / "runtime/Lib/ensurepip/_bundled/pip-25.0.1-py3-none-any.whl"
        pip_wheel.parent.mkdir(parents=True, exist_ok=True)
        pip_wheel.write_bytes(b"pip-wheel")
        manifest = folder / "app/models/gomoku-checkpoints/manifest.json"
        manifest.write_text(
            json.dumps({
                "levels": {
                    str(round_index): {
                        "file": f"round-{round_index:05d}.pt",
                        "round": round_index,
                    }
                    for round_index in (20, 80, 200)
                },
            }),
            encoding="utf-8",
        )
        if extra_runtime:
            cache = folder / "runtime/Lib/site-packages/example/__pycache__/x.pyc"
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(b"cache")
            (folder / "runtime/Lib/site-packages/example-1.0.whl").write_bytes(b"wheel")
        return folder

    def test_cpu_build_includes_lightweight_runtime_katago_and_profile(self):
        folder = self.make_tree(("cpu",), extra_runtime=True)
        output = builder.build("cpu")
        self.assertEqual(output, folder / "dist" / "棋习-Windows-x64-CPU版.zip")
        with zipfile.ZipFile(output) as archive:
            names = set(archive.namelist())
            profile = json.loads(archive.read(
                "棋习-Windows-x64-CPU版/release-profile.json",
            ).decode("utf-8"))
        prefix = "棋习-Windows-x64-CPU版/"
        self.assertEqual(profile["edition"], "cpu")
        self.assertIn(prefix + "tools/first_run.py", names)
        self.assertIn(prefix + "tools/check_env.py", names)
        self.assertIn(prefix + "requirements-cuda.txt", names)
        self.assertIn(prefix + "app/parallel_search.py", names)
        self.assertIn(prefix + "app/ui/glisse-controls.js", names)
        self.assertIn(prefix + "app/models/katago/katago.exe", names)
        self.assertIn(prefix + "runtime/python.exe", names)
        self.assertIn(prefix + "runtime/Lib/venv/__init__.py", names)
        self.assertIn(
            prefix + "runtime/Lib/ensurepip/_bundled/pip-25.0.1-py3-none-any.whl",
            names,
        )
        self.assertIn(prefix + "runtime/Lib/tkinter/__init__.py", names)
        self.assertFalse(any("__pycache__" in name or name.endswith(".pyc")
                             for name in names))
        self.assertNotIn(prefix + "runtime/Lib/site-packages/example-1.0.whl", names)

    def test_nvidia_build_has_same_runtime_and_assets_with_nvidia_profile(self):
        folder = self.make_tree(("cpu", "nvidia"))
        output = builder.build("nvidia")
        self.assertEqual(output, folder / "dist" / "棋习-Windows-x64-NVIDIA版.zip")
        with zipfile.ZipFile(output) as archive:
            names = set(archive.namelist())
            profile = json.loads(archive.read(
                "棋习-Windows-x64-NVIDIA版/release-profile.json",
            ).decode("utf-8"))
        prefix = "棋习-Windows-x64-NVIDIA版/"
        self.assertEqual(profile, builder.release_profile("nvidia"))
        self.assertIn(prefix + "runtime/pythonw.exe", names)
        self.assertIn(prefix + "app/models/katago/katago.exe", names)
        self.assertIn(prefix + "tools/first_run.py", names)
        self.assertIn(prefix + "requirements.txt", names)
        self.assertIn(prefix + "requirements-cuda.txt", names)

    def test_runtime_with_pytorch_is_rejected(self):
        folder = self.make_tree(("cpu",))
        torch_init = folder / "runtime/Lib/site-packages/torch/__init__.py"
        torch_init.parent.mkdir(parents=True)
        torch_init.write_text("# torch", encoding="utf-8")
        with self.assertRaisesRegex(builder.BuildError, "PyTorch"):
            builder.build("cpu")

    def test_runtime_missing_bundled_pip_wheel_is_rejected(self):
        folder = self.make_tree(("cpu",))
        wheel = folder / "runtime/Lib/ensurepip/_bundled/pip-25.0.1-py3-none-any.whl"
        wheel.rename(wheel.with_suffix(".bak"))
        with self.assertRaisesRegex(builder.BuildError, r"pip-\*\.whl"):
            builder.build("cpu")

    def test_runtime_pth_must_expose_lib_and_site_packages(self):
        folder = self.make_tree(("cpu",))
        (folder / "runtime/python312._pth").write_text("python312.zip\n.\n", encoding="utf-8")
        with self.assertRaisesRegex(builder.BuildError, "Lib/site-packages"):
            builder.build("cpu")

    def test_runtime_pth_must_enable_site_for_venv_packages(self):
        folder = self.make_tree(("cpu",))
        (folder / "runtime/python312._pth").write_text(
            "python312.zip\n.\nLib\nLib/site-packages\n", encoding="utf-8",
        )
        with self.assertRaisesRegex(builder.BuildError, "import site"):
            builder.build("cpu")

    def test_builder_lists_cover_app_modules_and_ui_references(self):
        app_modules = {path.name for path in (PROJECT / "app").glob("*.py")}
        self.assertEqual(app_modules - set(builder.APP_FILES), set())
        index = (PROJECT / "app" / "ui" / "index.html").read_text(encoding="utf-8")
        referenced = set(re.findall(r'(?:src|href)="/ui/([^"]+)"', index))
        self.assertEqual(referenced - set(builder.UI_FILES), set())

    def test_unknown_variant_is_rejected(self):
        self.make_tree(("cpu",))
        with self.assertRaises(builder.BuildError):
            builder.build("unknown")


if __name__ == "__main__":
    unittest.main()
