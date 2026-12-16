"""检测并补齐棋习本机开发环境。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


def run_hidden(command, **kwargs):
    """Run a console helper without flashing a console window on Windows."""
    if os.name == "nt":
        kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return subprocess.run(command, **kwargs)


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from setup_katago import ASSETS as KATAGO_ASSETS, NETWORK as KATAGO_NETWORK
import paramiko_wheels


PYTHON_TARGET = (3, 12)  # 安装锁与随包 wheel 的目标版本
MIN_RUNTIME = (3, 10)
CPU_REQUIREMENTS = ROOT / "requirements.txt"
CUDA_REQUIREMENTS = ROOT / "requirements-cuda.txt"
PARAMIKO_REQUIREMENTS = ROOT / "requirements-paramiko.txt"
UI_DIR = ROOT / "app" / "ui"
UI_BUNDLE = UI_DIR / "glisse-controls.js"
MODELS_DIR = ROOT / "app" / "models" / "gomoku-checkpoints"
MODEL_MANIFEST = MODELS_DIR / "manifest.json"
GO_CONFIG = ROOT / "app" / "go_analysis.cfg"
CORE_PACKAGE_NAMES = ("numpy", "torch")
SSH_PACKAGE_NAMES = (
    "paramiko",
    "bcrypt",
    "cryptography",
    "invoke",
    "pynacl",
    "cffi",
    "pycparser",
)
PACKAGE_NAMES = (*CORE_PACKAGE_NAMES, *SSH_PACKAGE_NAMES)
NVIDIA_ADAPTER = re.compile(r"\b(?:nvidia|geforce|quadro|tesla|rtx)\b", re.IGNORECASE)
_UNSET = object()


PYTHON_PROBE = """
import importlib
import importlib.metadata as metadata
import importlib.util
import json
import os
import site
import sys


from pathlib import Path

app = Path(sys.argv[1])
sys.path.insert(0, str(app))
ssh_dir = app.parent / 'runtime' / 'gpu-ssh'
if sys.version_info[:2] == (3, 12) and ssh_dir.is_dir() and not sys.flags.isolated:
    sys.path.insert(1, str(ssh_dir))

def package_version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


result = {
    "version": list(sys.version_info[:3]),
    "userTorch": (not sys.flags.isolated and
                  (Path(site.getusersitepackages()) / 'torch' / '__init__.py').is_file()),
    "prefix": sys.prefix,
    "basePrefix": sys.base_prefix,
    "sitePackages": [],
    "packages": {},
    "tkinter": False,
    "venv": False,
    "ensurepip": False,
    "pip": False,
    "torchCuda": "",
    "cudaAvailable": False,
    "cudaDevices": [],
    "sshImports": {},
    "sshImportErrors": {},
}
site_packages = []
try:
    for path in sys.path:
        if not path or not os.path.isdir(path):
            continue
        if os.path.basename(path).casefold() != "site-packages":
            continue
        if path not in site_packages:
            site_packages.append(path)
except Exception:
    pass
result["sitePackages"] = site_packages
for module_name in ("venv", "ensurepip", "pip"):
    try:
        result[module_name] = importlib.util.find_spec(module_name) is not None
    except Exception:
        result[module_name] = False
for name in (
    "numpy", "torch",
    "paramiko", "bcrypt", "cryptography", "invoke", "pynacl", "cffi", "pycparser",
):
    version = package_version(name)
    if version:
        result["packages"][name] = version
ssh_modules = {
    "paramiko": "paramiko",
    "bcrypt": "bcrypt",
    "cryptography": "cryptography",
    "invoke": "invoke",
    "pynacl": "nacl",
    "cffi": "cffi",
    "pycparser": "pycparser",
}
for package_name, module_name in ssh_modules.items():
    if package_name not in result["packages"]:
        result["sshImports"][package_name] = False
        continue
    try:
        importlib.import_module(module_name)
        result["sshImports"][package_name] = True
    except Exception as exc:
        result["sshImports"][package_name] = False
        result["sshImportErrors"][package_name] = f"{type(exc).__name__}: {exc}"
if result["sshImports"].get("paramiko"):
    try:
        import paramiko
        paramiko.SSHClient()
    except Exception as exc:
        result["sshImports"]["paramiko"] = False
        result["sshImportErrors"]["paramiko"] = f"{type(exc).__name__}: {exc}"
try:
    import tkinter
    result["tkinter"] = True
except Exception as exc:
    result["tkinterError"] = f"{type(exc).__name__}: {exc}"
if "torch" in result["packages"] and sys.version_info[:2] >= (3, 10):
    try:
        import numpy as np
        import torch
        result["packages"].update(torch=str(torch.__version__), numpy=str(np.__version__))
        result["torchFile"] = str(torch.__file__)
        result["torchCuda"] = str(torch.version.cuda or "")
        import az, desk, web_host
        torch.set_num_threads(1)
        model, _ = az.load_net(app / 'models' / 'gomoku-checkpoints' / 'round-00200.pt')
        def predict(device):
            with torch.inference_mode():
                x = torch.from_numpy(np.zeros((1, 3, 15, 15), dtype=np.float32)).to(device)
                policy, value = model.to(device)(x)
                if (policy.shape != (1, 225) or value.numel() != 1 or
                        not np.isfinite(policy.cpu().numpy()).all() or not torch.isfinite(value).all()):
                    raise ValueError("invalid policy or value")
        predict('cpu')
        result["inferenceOk"] = True
    except Exception as exc:
        result["torchError"] = f"{type(exc).__name__}: {exc}"
    if result.get("inferenceOk") and result["torchCuda"]:
        try:
            if torch.cuda.is_available():
                predict('cuda')
                result["cudaDevices"] = [torch.cuda.get_device_name(0)]
                result["cudaAvailable"] = True
        except Exception as exc:
            result["cudaError"] = f"{type(exc).__name__}: {exc}"
print(json.dumps(result, ensure_ascii=True))
"""


SSH_IMPORT_PROBE = """
import importlib
import json

errors = {}
modules = {
    "paramiko": "paramiko",
    "bcrypt": "bcrypt",
    "cryptography": "cryptography",
    "invoke": "invoke",
    "pynacl": "nacl",
    "cffi": "cffi",
    "pycparser": "pycparser",
}
for package_name, module_name in modules.items():
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        errors[package_name] = f"{type(exc).__name__}: {exc}"
if "paramiko" not in errors:
    try:
        import paramiko
        paramiko.SSHClient()
    except Exception as exc:
        errors["paramiko"] = f"{type(exc).__name__}: {exc}"
print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=True))
"""


@dataclass
class PythonProbe:
    executable: Path
    version: tuple[int, int, int] | None = None
    prefix: str = ""
    base_prefix: str = ""
    site_packages: list[str] = field(default_factory=list)
    packages: dict[str, str] = field(default_factory=dict)
    ssh_imports: dict[str, bool] = field(default_factory=dict)
    ssh_import_errors: dict[str, str] = field(default_factory=dict)
    tkinter: bool = False
    tkinter_error: str = ""
    venv_ok: bool = False
    ensurepip_ok: bool = False
    pip_ok: bool = False
    torch_cuda: str = ""
    cuda_available: bool = False
    cuda_devices: list[str] = field(default_factory=list)
    torch_error: str = ""
    cuda_error: str = ""
    torch_file: str = ""
    inference_ok: bool = False
    isolated: bool = False
    user_torch: bool = False
    error: str = ""


@dataclass(frozen=True)
class PythonCandidate:
    path: Path
    source: str


@dataclass(frozen=True)
class TorchStatus:
    code: str
    message: str
    ready: bool
    needs_install: bool = False


@dataclass
class Inspection:
    root: Path
    python: Path
    python_source: str
    probe: PythonProbe
    nvidia: list[str]
    force_cpu: bool
    use_cuda: bool
    expected: dict[str, str]
    missing: list[str]
    torch: TorchStatus
    models_ok: bool
    models_detail: str
    ui_bundle_ok: bool
    katago_missing: list[Path]
    node: tuple[str, str] | None
    npm: tuple[str, str] | None
    node_modules_ok: bool

    @property
    def python_ok(self) -> bool:
        return not self.probe.error and (
            version_matches(self.probe.version) or
            (self.probe.inference_ok and self.probe.version[:2] >= MIN_RUNTIME)
        )

    @property
    def local_ok(self) -> bool:
        """无 SSH 组件时仍可明确选择本地对弈，不能据此宣称远程就绪。"""
        return (self.python_ok and self.tkinter_ok and self.probe.inference_ok
                and self.models_ok and self.ui_bundle_ok and self.core_package_ok)

    @property
    def tkinter_ok(self) -> bool:
        return not self.probe.error and self.probe.tkinter

    @property
    def package_ok(self) -> bool:
        return not self.missing and self.torch.ready and not self.probe.torch_error

    @property
    def core_missing(self) -> list[str]:
        return [name for name in self.missing if name in CORE_PACKAGE_NAMES]

    @property
    def core_package_ok(self) -> bool:
        return not self.core_missing and self.torch.ready and not self.probe.torch_error

    @property
    def has_core_packages(self) -> bool:
        return (
            any(name in self.probe.packages for name in CORE_PACKAGE_NAMES)
            or bool(self.probe.torch_error)
        )

    @property
    def install_base_ok(self) -> bool:
        return (version_matches(self.probe.version) and self.python_ok and self.tkinter_ok
                and self.probe.venv_ok and self.probe.ensurepip_ok)

    @property
    def uses_project_venv(self) -> bool:
        return (
            self.python_source == "venv"
            or _normalized_path(self.python) == _normalized_path(venv_python(self.root))
        )

    @property
    def required_ok(self) -> bool:
        return (self.python_ok and self.tkinter_ok and self.package_ok
                and self.models_ok and self.ui_bundle_ok)

    @property
    def launch_ok(self) -> bool:
        return (self.python_ok and self.tkinter_ok and self.package_ok
                and self.models_ok and self.ui_bundle_ok)

    @property
    def needs_install(self) -> bool:
        if self.missing or self.torch.needs_install:
            return True
        return (self.python_source == "current"
                and self.probe.version is not None
                and not version_matches(self.probe.version))


def version_matches(version: tuple[int, ...] | None) -> bool:
    return version is not None and tuple(version[:2]) == PYTHON_TARGET


def parse_requirements(path: Path) -> dict[str, str]:
    return _parse_requirements(Path(path), ())


def _parse_requirements(path: Path, stack: tuple[Path, ...]) -> dict[str, str]:
    resolved = Path(path).resolve()
    if resolved in stack:
        raise ValueError(f"依赖锁文件存在循环引用：{path}")
    values: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-r"):
            if len(line) == 2 or not line[2:3].isspace():
                raise ValueError(f"依赖锁文件格式不受支持：{line}")
            nested = line[2:].strip().strip("\"'")
            if not nested:
                raise ValueError("依赖锁文件的 -r 缺少路径")
            nested_path = Path(path).parent / nested
            values.update(_parse_requirements(nested_path, (*stack, resolved)))
            continue
        if line.startswith("--extra-index-url") or line.startswith("-"):
            continue
        if "==" not in line:
            raise ValueError(f"依赖锁文件格式不受支持：{line}")
        name, version = (part.strip() for part in line.split("==", 1))
        values[name.lower().replace("_", "-")] = version
    return values


def parse_extra_index_urls(path: Path) -> list[str]:
    urls: list[str] = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return urls
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line.startswith("--extra-index-url"):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip() not in urls:
            urls.append(parts[1].strip())
    return urls


def base_version(version: str) -> str:
    return str(version).split("+", 1)[0]


def version_tuple(version: str) -> tuple[int, int, int] | None:
    match = re.match(r"^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(version))
    if not match:
        return None
    return tuple(int(part) if part is not None else 0 for part in match.groups())


def compatible_version(name: str, installed: str | None, expected: str) -> bool:
    if not installed:
        return False
    if installed == expected:
        return True
    current = version_tuple(installed)
    wanted = version_tuple(expected)
    if current is None or wanted is None:
        return False
    if name == "torch":
        return current[:2] == wanted[:2] and current >= wanted
    if name == "numpy":
        return (
            (current[0] == 1 and current[1] == 26 and current >= wanted)
            or (current[0] == 2 and current[1] == 0)
        )
    if name in SSH_PACKAGE_NAMES:
        return False
    return False


def missing_packages(installed: dict[str, str], expected: dict[str, str]) -> list[str]:
    missing = []
    for name, wanted in expected.items():
        current = installed.get(name)
        if not current:
            missing.append(name)
            continue
        if not compatible_version(name, current, wanted):
            missing.append(name)
    return missing


def ssh_import_ok(probe: PythonProbe, name: str) -> bool:
    if name not in probe.packages:
        return False
    if name in probe.ssh_imports:
        return bool(probe.ssh_imports[name])
    return True


def paramiko_lock_path(root: Path = ROOT) -> Path:
    candidate = Path(root) / "requirements-paramiko.txt"
    return candidate if candidate.is_file() else Path(PARAMIKO_REQUIREMENTS)


def paramiko_wheelhouse_path(root: Path = ROOT) -> Path:
    return Path(root) / "runtime" / "wheelhouse" / "paramiko"


def validate_bundled_paramiko(root: Path = ROOT) -> tuple[list[Path], list[str], Path, Path]:
    lock = paramiko_lock_path(root)
    wheelhouse = paramiko_wheelhouse_path(root)
    wheels, problems = paramiko_wheels.validate_wheelhouse(wheelhouse, lock)
    return wheels, problems, wheelhouse, lock


def is_offline_install(command: list[str] | tuple[str, ...]) -> bool:
    values = [str(part) for part in command]
    return "--no-index" in values and "--find-links" in values


def _path_inside(path: Path, parent: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except (OSError, ValueError):
        return False


def external_runtime_layer_paths(
    target_prefix: Path, source_probe: PythonProbe, *, windows: bool | None = None,
) -> tuple[list[str], list[str]]:
    if windows is None:
        windows = os.name == "nt"
    target = Path(target_prefix)
    sys_paths: list[str] = []
    for raw in source_probe.site_packages:
        candidate = Path(raw)
        if not candidate.is_dir() or _path_inside(candidate, target):
            continue
        value = str(candidate.resolve())
        if value not in sys_paths:
            sys_paths.append(value)
    dll_directories: list[str] = []
    if windows:
        prefixes: list[Path] = []
        for raw in (source_probe.prefix, source_probe.base_prefix):
            if raw:
                prefixes.append(Path(raw))
        for raw in sys_paths:
            candidate = Path(raw)
            if candidate.name.casefold() == "site-packages":
                prefixes.append(candidate.parent.parent)
        for prefix in prefixes:
            for folder in (prefix / "Library" / "bin", prefix / "DLLs", prefix):
                try:
                    if not folder.is_dir() or _path_inside(folder, target):
                        continue
                    value = str(folder.resolve())
                except OSError:
                    continue
                if value not in dll_directories:
                    dll_directories.append(value)
    return sys_paths, dll_directories


RUNTIME_LAYER_MODULE = """import json
import os
import sys
from pathlib import Path

_CONFIG = Path(__file__).with_name("qixi-external-runtime.json")
try:
    _PAYLOAD = json.loads(_CONFIG.read_text(encoding="utf-8"))
except (OSError, ValueError):
    _PAYLOAD = {}
for _ENTRY in _PAYLOAD.get("sysPaths", []):
    if isinstance(_ENTRY, str) and _ENTRY and _ENTRY not in sys.path:
        sys.path.append(_ENTRY)
if os.name == "nt":
    _DLL_HANDLES = []
    for _ENTRY in _PAYLOAD.get("dllDirectories", []):
        try:
            if isinstance(_ENTRY, str) and os.path.isdir(_ENTRY):
                _DLL_HANDLES.append(os.add_dll_directory(_ENTRY))
        except OSError:
            pass
"""


def write_external_runtime_layer(
    target_prefix: Path, source_probe: PythonProbe, *, windows: bool | None = None,
) -> Path:
    if windows is None:
        windows = os.name == "nt"
    target_prefix = Path(target_prefix)
    version = source_probe.version or PYTHON_TARGET
    if windows:
        site_packages = target_prefix / "Lib" / "site-packages"
    else:
        site_packages = target_prefix / "lib" / f"python{version[0]}.{version[1]}" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    sys_paths, dll_directories = external_runtime_layer_paths(
        target_prefix, source_probe, windows=windows,
    )
    payload = {"sysPaths": sys_paths, "dllDirectories": dll_directories}
    config = site_packages / "qixi-external-runtime.json"
    config.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    (site_packages / "qixi_runtime_layer.py").write_text(
        RUNTIME_LAYER_MODULE, encoding="utf-8",
    )
    pth = site_packages / "qixi-external-runtime.pth"
    pth.write_text("import qixi_runtime_layer\n", encoding="utf-8")
    return pth


def external_layer_command(target_python: str | Path, source_python: str | Path) -> list[str]:
    return [
        str(target_python), "-B", "-X", "utf8",
        str(Path(__file__).resolve()),
        "--write-external-layer", str(source_python),
    ]


def venv_python(root: Path = ROOT) -> Path:
    return root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")


def runtime_python(root: Path = ROOT) -> Path:
    return root / ("runtime/python.exe" if os.name == "nt" else "runtime/bin/python")


def python_in_prefix(prefix: str | Path) -> Path:
    prefix = Path(prefix)
    return prefix / ("python.exe" if os.name == "nt" else "bin/python")


def pythonw_for(python: str | Path) -> Path:
    python = Path(python)
    if os.name == "nt":
        candidate = python.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return python


def _normalized_path(path: str | Path) -> str:
    candidate = Path(path).expanduser()
    try:
        return os.path.normcase(str(candidate.resolve()))
    except OSError:
        return os.path.normcase(str(candidate.absolute()))


def candidate_python(
    root: Path = ROOT, *, current: str | Path | None = None,
) -> tuple[Path, str]:
    for path, source in ((venv_python(root), "venv"), (runtime_python(root), "runtime")):
        if path.is_file():
            return path, source
    return Path(current or sys.executable), "current"


def parse_py_list_paths(text: str) -> list[Path]:
    paths = []
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r"^-V:\S+(?:\s+\*)?\s+(.+)$", line)
        if not match:
            continue
        value = match.group(1).strip()
        if value:
            paths.append(Path(value))
    return paths


def py_launcher_paths(
    *, which=shutil.which, run=run_hidden,
) -> list[Path]:
    if os.name != "nt":
        return []
    launcher = which("py")
    if not launcher:
        return []
    for args in (["--list-paths"], ["-0p"]):
        try:
            completed = run(
                [launcher, *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if completed.returncode == 0:
            paths = parse_py_list_paths(completed.stdout or "")
            if paths:
                return paths
    try:
        completed = run(
            [launcher, "-3.12", "-c", "import sys; print(sys.executable)"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if completed.returncode != 0:
        return []
    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    return [Path(lines[-1])] if lines else []


def _read_environment_list(path: Path) -> list[Path]:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [Path(line.strip()) for line in lines if line.strip() and not line.strip().startswith("#")]


def conda_python_paths(
    *, which=shutil.which, run=run_hidden,
) -> list[Path]:
    prefixes: list[Path] = []

    def add_prefix(value: str | Path | None) -> None:
        if value:
            prefixes.append(Path(value))

    add_prefix(os.environ.get("CONDA_PREFIX"))
    home = Path.home()
    for prefix in _read_environment_list(home / ".conda" / "environments.txt"):
        add_prefix(prefix)

    conda = os.environ.get("CONDA_EXE") or which("conda") or which("conda.exe")
    if conda:
        command = [conda, "env", "list", "--json"]
        if os.name == "nt" and Path(conda).suffix.lower() in {".bat", ".cmd"}:
            command = ["cmd.exe", "/c", *command]
        try:
            completed = run(
                command, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            completed = None
        if completed is not None and completed.returncode == 0:
            try:
                payload = json.loads(completed.stdout or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
            for prefix in payload.get("envs", []):
                add_prefix(prefix)

    if os.name == "nt":
        roots = []
        for env_name in ("LOCALAPPDATA", "USERPROFILE", "ProgramData"):
            base = os.environ.get(env_name)
            if base:
                roots.extend([
                    Path(base) / "miniconda3",
                    Path(base) / "anaconda3",
                    Path(base) / "miniforge3",
                    Path(base) / "mambaforge",
                ])
        for root in roots:
            add_prefix(root)
            envs = root / "envs"
            if envs.is_dir():
                try:
                    for child in envs.iterdir():
                        if child.is_dir():
                            add_prefix(child)
                except OSError:
                    pass
    else:
        for root in (
            home / "miniconda3", home / "anaconda3",
            home / "miniforge3", home / "mambaforge",
            Path("/opt/conda"), Path("/opt/miniconda3"), Path("/opt/anaconda3"),
        ):
            add_prefix(root)
            envs = root / "envs"
            if envs.is_dir():
                try:
                    for child in envs.iterdir():
                        if child.is_dir():
                            add_prefix(child)
                except OSError:
                    pass

    paths = []
    for prefix in prefixes:
        python = python_in_prefix(prefix)
        if python.is_file():
            paths.append(python)
    return paths


def uv_python_paths() -> list[Path]:
    roots = []
    configured = os.environ.get("UV_PYTHON_INSTALL_DIR")
    if configured:
        roots.append(Path(configured))
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            roots.append(Path(appdata) / "uv" / "python")
    else:
        roots.append(Path.home() / ".local" / "share" / "uv" / "python")
    paths = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.glob("cpython-3.*"))
        except OSError:
            continue
        for entry in entries:
            for candidate in (python_in_prefix(entry), entry / "bin/python3.12"):
                if candidate.is_file():
                    paths.append(candidate)
                    break
    return paths


def common_python_paths(*, which=shutil.which) -> list[Path]:
    paths: list[Path] = []
    for name in ("python3.12", "python3", "python"):
        found = which(name)
        if found:
            paths.append(Path(found))
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        program_files = os.environ.get("ProgramFiles")
        roots = [Path(local) / "Programs" / "Python"] if local else []
        if program_files:
            roots.append(Path(program_files))
        for root in roots:
            paths.extend(sorted(root.glob("Python3*/python.exe")))
        paths.append(Path(r"C:\Python312\python.exe"))
    else:
        for value in ("/usr/bin/python3.12", "/usr/local/bin/python3.12"):
            paths.append(Path(value))
    return paths


def specified_python(value: str | Path, root: Path = ROOT) -> PythonCandidate:
    path = Path(value).expanduser()
    if path.is_dir():
        options = [python_in_prefix(path), path / "Scripts/python.exe", path / "bin/python"]
        path = next((p for p in options if p.is_file()), options[0])
    if path.name.lower() == "pythonw.exe":
        path = path.with_name("python.exe")
    path = path.absolute()
    for executable, name in ((venv_python(root), "venv"), (runtime_python(root), "runtime")):
        if _normalized_path(path) == _normalized_path(executable):
            return PythonCandidate(path, name)
    return PythonCandidate(path, "explicit")


def discover_python_candidates(
    root: Path = ROOT, *, current: str | Path | None = None,
    explicit: str | Path | None = None,
    include_external: bool = True,
    which=shutil.which, run=run_hidden,
) -> list[PythonCandidate]:
    items: list[PythonCandidate] = []

    def add(path: str | Path | None, source: str) -> None:
        if path:
            candidate = Path(path).expanduser()
            if candidate.name.lower() == "pythonw.exe" and candidate.with_name("python.exe").is_file():
                candidate = candidate.with_name("python.exe")
            if candidate.is_file():
                if _normalized_path(candidate) == _normalized_path(venv_python(root)):
                    source = "venv"
                items.append(PythonCandidate(candidate, source))

    if explicit:
        selected = specified_python(explicit, root)
        add(selected.path, selected.source)
    add(venv_python(root), "venv")
    add(runtime_python(root), "runtime")
    add(current or sys.executable, "current")
    if include_external:
        if os.environ.get("VIRTUAL_ENV"):
            add(Path(os.environ["VIRTUAL_ENV"]) / ("Scripts/python.exe" if os.name == "nt" else "bin/python"), "path")
        for path in py_launcher_paths(which=which, run=run):
            add(path, "py-launcher")
        for path in conda_python_paths(which=which, run=run):
            add(path, "conda")
        for path in uv_python_paths():
            add(path, "uv")
        for path in common_python_paths(which=which):
            add(path, "path")

    seen = set()
    result = []
    for candidate in items:
        key = _normalized_path(candidate.path)
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result


def _python_subprocess_env(python: str | Path) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("TCL_LIBRARY", None)
    env.pop("TK_LIBRARY", None)
    executable = Path(python)
    if os.name == 'nt':
        prefix = executable.parent
        if (prefix / "Library" / "bin").is_dir():
            env["PATH"] = os.pathsep.join((str(prefix), str(prefix / "Library" / "bin"), env.get("PATH", "")))
    runtime = executable.parent
    if not (runtime / "tcl" / "tcl8.6").is_dir():
        runtime = None
        cfg = executable.parent.parent / "pyvenv.cfg"
        try:
            lines = cfg.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip().lower() == "home":
                candidate = Path(value.strip())
                if (candidate / "tcl" / "tcl8.6").is_dir():
                    runtime = candidate
                break
    if runtime is not None:
        env["TCL_LIBRARY"] = str(runtime / "tcl" / "tcl8.6")
        env["TK_LIBRARY"] = str(runtime / "tcl" / "tk8.6")
    return env


def probe_python(python: Path, *, run=run_hidden, isolated=True) -> PythonProbe:
    executable = Path(python)
    env = _python_subprocess_env(executable)
    try:
        completed = run(
            [str(executable), "-E", "-B", "-X", "utf8", *(["-s"] if isolated else []), "-c", PYTHON_PROBE, str(APP_DIR)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=90, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return PythonProbe(executable=executable, error=f"{type(exc).__name__}: {exc}")
    if completed.returncode != 0:
        detail = [line for line in (completed.stderr or completed.stdout or "").splitlines() if line.strip()]
        return PythonProbe(executable=executable,
                           error=detail[-1] if detail else f"退出码 {completed.returncode}")
    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    try:
        data = json.loads(lines[-1])
        raw_version = tuple(int(part) for part in data.get("version", []))[:3]
        version = raw_version if len(raw_version) == 3 else None
        return PythonProbe(
            executable=executable,
            version=version,
            prefix=str(data.get("prefix") or ""),
            base_prefix=str(data.get("basePrefix") or ""),
            site_packages=[
                str(value) for value in (data.get("sitePackages") or [])
                if isinstance(value, str) and value
            ],
            packages={str(key): str(value) for key, value in (data.get("packages") or {}).items()},
            ssh_imports={
                str(key): bool(value)
                for key, value in (data.get("sshImports") or {}).items()
            },
            ssh_import_errors={
                str(key): str(value)
                for key, value in (data.get("sshImportErrors") or {}).items()
            },
            tkinter=bool(data.get("tkinter")),
            tkinter_error=str(data.get("tkinterError") or ""),
            venv_ok=bool(data.get("venv")),
            ensurepip_ok=bool(data.get("ensurepip")),
            pip_ok=bool(data.get("pip")),
            torch_cuda=str(data.get("torchCuda") or ""),
            cuda_available=bool(data.get("cudaAvailable")),
            cuda_devices=[str(value) for value in (data.get("cudaDevices") or [])],
            torch_error=str(data.get("torchError") or ""),
            cuda_error=str(data.get("cudaError") or ""),
            inference_ok=bool(data.get("inferenceOk")),
            torch_file=str(data.get("torchFile") or ""),
            isolated=isolated,
            user_torch=bool(data.get("userTorch")),
        )
    except (IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return PythonProbe(executable=executable, error=f"环境探测输出无效：{exc}")


def interpreter_version(python: Path, *, run=run_hidden) -> tuple[int, int, int] | None:
    try:
        completed = run(
            [str(python), "-E", "-B", "-c",
             "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        parts = tuple(int(part) for part in lines[-1].split(".")[:3])
    except ValueError:
        return None
    return parts if len(parts) == 3 else None


def interpreter_has_tkinter(python: Path, *, run=run_hidden) -> bool:
    env = _python_subprocess_env(python)
    try:
        completed = run(
            [str(python), "-E", "-B", "-c", "import tkinter"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def interpreter_can_create_venv(python: Path, *, run=run_hidden) -> bool:
    env = _python_subprocess_env(python)
    try:
        completed = run(
            [str(python), "-E", "-B", "-c",
             "import importlib.util as u; "
             "print(int(bool(u.find_spec('venv') and u.find_spec('ensurepip'))))"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0 and (completed.stdout or "").strip().endswith("1")


def find_python312(
    current: str | Path, *, root: Path = ROOT,
    which=shutil.which, run=run_hidden,
) -> Path | None:
    current_path = Path(current)
    first_match = None
    tkinter_match = None
    current_version = interpreter_version(current_path, run=run)
    if version_matches(current_version):
        first_match = current_path
        if interpreter_has_tkinter(current_path, run=run):
            tkinter_match = current_path
            if interpreter_can_create_venv(current_path, run=run):
                return current_path
    candidates = discover_python_candidates(
        root, current=current_path, which=which, run=run,
    )
    for candidate in candidates:
        path = candidate.path
        if not path.is_file() or _normalized_path(path) == _normalized_path(current_path):
            continue
        if not version_matches(interpreter_version(path, run=run)):
            continue
        if first_match is None:
            first_match = path
        if not interpreter_has_tkinter(path, run=run):
            continue
        if tkinter_match is None:
            tkinter_match = path
        if interpreter_can_create_venv(path, run=run):
            return path
    return tkinter_match or first_match


def is_nvidia_adapter(name: str) -> bool:
    return isinstance(name, str) and bool(NVIDIA_ADAPTER.search(name))


def parse_nvidia_smi(text: str) -> list[str]:
    names = []
    for line in str(text).splitlines():
        name = line.split(",", 1)[0].strip()
        if name and name.lower() != "name":
            names.append(name)
    return names


def nvidia_smi_names(*, which=shutil.which, run=run_hidden) -> list[str]:
    candidates = [which("nvidia-smi")]
    if os.name == "nt":
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        candidates.extend([
            os.path.join(system_root, "System32", "nvidia-smi.exe"),
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ])
    executable = next((Path(path) for path in candidates if path and Path(path).is_file()), None)
    if executable is None:
        return []
    try:
        completed = run(
            [str(executable), "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_nvidia_smi(completed.stdout or "") if completed.returncode == 0 else []


def windows_display_adapters() -> list[str]:
    if os.name != "nt":
        return []
    try:
        import winreg
        key_path = (
            r"SYSTEM\CurrentControlSet\Control\Class"
            r"\{4d36e968-e325-11ce-bfc1-08002be10318}"
        )
        names = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as root:
            index = 0
            while True:
                try:
                    child = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if not child.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, child) as key:
                        value, _ = winreg.QueryValueEx(key, "DriverDesc")
                    if isinstance(value, str) and value.strip():
                        names.append(value.strip())
                except OSError:
                    continue
        return names
    except OSError:
        return []


def posix_display_adapters(*, run=run_hidden) -> list[str]:
    if Path("/proc/driver/nvidia/version").is_file():
        return ["NVIDIA GPU"]
    executable = shutil.which("lspci")
    if not executable:
        return []
    try:
        completed = run(
            [executable], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if completed.returncode != 0:
        return []
    names = []
    for line in (completed.stdout or "").splitlines():
        if "VGA compatible controller" in line or "3D controller" in line:
            names.append(line.split(":", 2)[-1].strip())
    return names


def display_adapters(*, which=shutil.which, run=run_hidden) -> list[str]:
    if os.name == "nt":
        return windows_display_adapters()
    return posix_display_adapters(run=run)


def detect_nvidia(
    *, smi_names=None, adapters=None, which=shutil.which, run=run_hidden,
) -> list[str]:
    if smi_names is None:
        smi_names = nvidia_smi_names(which=which, run=run)
    if adapters is None:
        adapters = display_adapters(which=which, run=run)
    found = []
    for name in [*smi_names, *adapters]:
        if is_nvidia_adapter(name) and name not in found:
            found.append(name)
    return found


def command_info(
    name: str, *, which=shutil.which, run=run_hidden,
) -> tuple[str, str] | None:
    executable = which(name)
    if not executable:
        return None
    version = ""
    try:
        completed = run(
            [executable, "--version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
        output = (completed.stdout or completed.stderr or "").strip()
        version = output.splitlines()[0] if output else ""
    except (OSError, subprocess.TimeoutExpired):
        pass
    return executable, version


def evaluate_torch(
    probe: PythonProbe,
    nvidia: list[str],
    cpu_requirements: dict[str, str],
    *,
    force_cpu: bool = False,
) -> TorchStatus:
    torch_version = probe.packages.get("torch")
    expected = cpu_requirements.get("torch", "2.5.0")
    expected_base = base_version(expected)
    gpu_name = nvidia[0] if nvidia else ""
    if probe.torch_error:
        return TorchStatus(
            "broken", f"PyTorch 导入或推理失败：{probe.torch_error}",
            ready=False, needs_install=True,
        )
    if not torch_version:
        if nvidia and not force_cpu:
            return TorchStatus(
                "needs-cuda",
                f"检测到 NVIDIA 显卡（{gpu_name}），尚未安装 PyTorch；建议安装 CUDA 版",
                ready=False, needs_install=True,
            )
        return TorchStatus(
            "needs-cpu", "尚未安装 PyTorch", ready=False, needs_install=True,
        )
    # Pins constrain installs. A real model forward pass validates other existing builds.
    if not probe.inference_ok and not compatible_version("torch", torch_version, expected):
        if nvidia and not force_cpu:
            return TorchStatus(
                "needs-cuda",
                f"检测到 NVIDIA 显卡（{gpu_name}），当前 PyTorch {torch_version} 不在兼容范围（{expected_base}.x）；建议安装 CUDA 版",
                ready=False, needs_install=True,
            )
        return TorchStatus(
            "wrong-version",
            f"PyTorch {torch_version} 不在兼容范围（{expected_base}.x）",
            ready=False, needs_install=True,
        )
    if nvidia and not force_cpu:
        if not probe.torch_cuda:
            return TorchStatus(
                "needs-cuda",
                f"检测到 NVIDIA 显卡（{gpu_name}），但当前 PyTorch {torch_version} 为 CPU 版",
                ready=False, needs_install=True,
            )
        if not probe.cuda_available:
            return TorchStatus(
                "driver",
                f"CUDA {probe.torch_cuda} 不可用：" + (probe.cuda_error or "请检查显卡驱动"),
                ready=False, needs_install=False,
            )
        devices = "、".join(probe.cuda_devices) or gpu_name or "CUDA 显卡"
        return TorchStatus(
            "cuda", f"GPU · CUDA（{devices}）", ready=True, needs_install=False,
        )
    if nvidia and force_cpu:
        return TorchStatus(
            "cpu-forced",
            f"已指定 --cpu，使用 CPU（PyTorch {torch_version}）",
            ready=True, needs_install=False,
        )
    if probe.torch_cuda:
        return TorchStatus(
            "cpu",
            f"未检测到 NVIDIA 显卡，使用 CPU（PyTorch {torch_version}，CUDA 构建）",
            ready=True, needs_install=False,
        )
    return TorchStatus(
        "cpu", f"CPU（PyTorch {torch_version}）", ready=True, needs_install=False,
    )


def check_gomoku_models(
    manifest_path: Path = MODEL_MANIFEST,
) -> tuple[bool, str]:
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        return False, "缺少模型清单 manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        return False, f"模型清单无法解析：{exc}"
    levels = manifest.get("levels") if isinstance(manifest, dict) else None
    if not isinstance(levels, dict) or not levels:
        return False, "模型清单没有内置权重条目"
    folder = manifest_path.parent.resolve()
    missing = []
    for record in levels.values():
        filename = record.get("file") if isinstance(record, dict) else None
        if not isinstance(filename, str) or not filename:
            missing.append("未命名权重")
            continue
        path = (manifest_path.parent / filename).resolve()
        if path.parent != folder or not path.is_file() or path.stat().st_size == 0:
            missing.append(filename)
    if missing:
        return False, "缺少内置权重：" + "、".join(missing)
    return True, f"manifest + {len(levels)} 个内置权重"


def katago_engine_path(assets: Path = KATAGO_ASSETS) -> Path:
    return assets / ("katago.exe" if os.name == "nt" else "katago")


def missing_katago_files(
    *, assets: Path = KATAGO_ASSETS, network: str | Path = KATAGO_NETWORK,
    config: Path = GO_CONFIG,
) -> list[Path]:
    candidates = [katago_engine_path(assets), assets / Path(network), Path(config)]
    return [path for path in candidates if not path.is_file() or path.stat().st_size == 0]


def inspect_environment(
    *, root: Path = ROOT, force_cpu: bool = False,
    python: Path | None = None, python_source: str | None = None,
    probe: PythonProbe | None = None, nvidia_adapters: list[str] | None = None,
    node_info=_UNSET, npm_info=_UNSET, run=run_hidden,
) -> Inspection:
    if python is None:
        python, python_source = candidate_python(root)
    elif python_source is None:
        selected = specified_python(python, root)
        python, python_source = selected.path, selected.source
    python = Path(python)
    if probe is None:
        probe = probe_python(python, run=run)
    if nvidia_adapters is None:
        nvidia_adapters = detect_nvidia(run=run)
    if probe.inference_ok and probe.cuda_available and not nvidia_adapters:
        nvidia_adapters = probe.cuda_devices or ["CUDA"]
    cpu_requirements = parse_requirements(CPU_REQUIREMENTS)
    cuda_requirements = (
        parse_requirements(CUDA_REQUIREMENTS)
        if CUDA_REQUIREMENTS.is_file() else None
    )
    use_cuda = bool(nvidia_adapters) and not force_cpu and cuda_requirements is not None
    expected = cuda_requirements if use_cuda else cpu_requirements
    torch = evaluate_torch(
        probe, nvidia_adapters, cpu_requirements,
        force_cpu=force_cpu or cuda_requirements is None,
    )
    installed = dict(probe.packages)
    if probe.torch_error:
        installed.pop("torch", None)
    missing = missing_packages(installed, expected)
    if probe.inference_ok:
        missing = [name for name in missing if name not in CORE_PACKAGE_NAMES]
    if (torch.needs_install or torch.code in ("broken", "wrong-version")) and "torch" not in missing:
        missing.append("torch")
    for name in SSH_PACKAGE_NAMES:
        if name in installed and name not in missing and not ssh_import_ok(probe, name):
            missing.append(name)
    missing = [name for name in PACKAGE_NAMES if name in missing]
    models_ok, models_detail = check_gomoku_models(MODEL_MANIFEST)
    ui_bundle_ok = UI_BUNDLE.is_file() and UI_BUNDLE.stat().st_size > 0
    if node_info is _UNSET:
        node_info = command_info("node", run=run)
    if npm_info is _UNSET:
        npm_info = command_info("npm", run=run)
    return Inspection(
        root=root,
        python=python,
        python_source=python_source,
        probe=probe,
        nvidia=list(nvidia_adapters),
        force_cpu=force_cpu,
        use_cuda=use_cuda,
        expected=expected,
        missing=missing,
        torch=torch,
        models_ok=models_ok,
        models_detail=models_detail,
        ui_bundle_ok=ui_bundle_ok,
        katago_missing=missing_katago_files(
            assets=KATAGO_ASSETS, network=KATAGO_NETWORK, config=GO_CONFIG,
        ),
        node=node_info,
        npm=npm_info,
        node_modules_ok=(UI_DIR / "node_modules" / "esbuild").is_dir(),
    )


def _inspect_candidates(
    candidates: list[PythonCandidate], *, root: Path, force_cpu: bool,
    nvidia_adapters: list[str], node_info, npm_info, run,
    stop_when_ready: bool = False,
) -> list[Inspection]:
    inspections = []
    for candidate in candidates:
        path = Path(candidate.path)
        if not path.is_file():
            continue
        probe = probe_python(path, run=run)
        if probe.user_torch and not probe.inference_ok and candidate.source != "venv":
            user = probe_python(path, run=run, isolated=False)
            if user.inference_ok or not probe.packages.get("torch"):
                probe = user
        inspections.append(inspect_environment(
            root=root,
            force_cpu=force_cpu,
            python=path,
            python_source=candidate.source,
            probe=probe,
            nvidia_adapters=nvidia_adapters,
            node_info=node_info,
            npm_info=npm_info,
            run=run,
        ))
        if stop_when_ready and inspections[-1].launch_ok:
            break
    return inspections


def _ready_inspection(inspections: list[Inspection]) -> Inspection | None:
    for inspection in inspections:
        if inspection.launch_ok:
            return inspection
    return None


def select_environment(
    *, root: Path = ROOT, current: str | Path | None = None,
    explicit: str | Path | None = None, force_cpu: bool = False,
    candidates: list[PythonCandidate] | None = None,
    check_dev_tools: bool = True,
    which=shutil.which, run=run_hidden,
) -> tuple[Inspection, list[Inspection]]:
    nvidia_adapters = detect_nvidia(which=which, run=run)
    if check_dev_tools:
        node_info = command_info("node", which=which, run=run)
        npm_info = command_info("npm", which=which, run=run)
    else:
        node_info = None
        npm_info = None
    inspections: list[Inspection] = []

    if candidates is not None:
        inspections.extend(_inspect_candidates(
            candidates, root=root, force_cpu=force_cpu,
            nvidia_adapters=nvidia_adapters, node_info=node_info,
            npm_info=npm_info, run=run,
        ))
    else:
        local = discover_python_candidates(
            root, current=current, explicit=explicit,
            include_external=False, which=which, run=run,
        )
        inspections.extend(_inspect_candidates(
            local, root=root, force_cpu=force_cpu,
            nvidia_adapters=nvidia_adapters, node_info=node_info,
            npm_info=npm_info, run=run, stop_when_ready=True,
        ))
        ready = _ready_inspection(inspections)
        if ready is not None:
            return ready, inspections
        external = discover_python_candidates(
            root, current=current, explicit=explicit,
            include_external=True, which=which, run=run,
        )
        seen = {_normalized_path(item.python) for item in inspections}
        remaining = [
            candidate for candidate in external
            if _normalized_path(candidate.path) not in seen
        ]
        inspections.extend(_inspect_candidates(
            remaining, root=root, force_cpu=force_cpu,
            nvidia_adapters=nvidia_adapters, node_info=node_info,
            npm_info=npm_info, run=run, stop_when_ready=True,
        ))

    ready = _ready_inspection(inspections)
    if ready is not None:
        return ready, inspections
    for inspection in inspections:
        if inspection.local_ok:
            return inspection, inspections
    for inspection in inspections:
        if (inspection.python_source == "venv" and inspection.python_ok
                and inspection.tkinter_ok
                and (inspection.core_package_ok or inspection.has_core_packages)):
            return inspection, inspections
    for inspection in inspections:
        if (inspection.core_package_ok and inspection.python_ok
                and inspection.tkinter_ok):
            return inspection, inspections
    for inspection in inspections:
        if (inspection.python_source == "venv" and inspection.python_ok
                and inspection.tkinter_ok):
            return inspection, inspections
    for inspection in inspections:
        if inspection.install_base_ok:
            return inspection, inspections
    for inspection in inspections:
        if inspection.python_ok and inspection.tkinter_ok:
            return inspection, inspections
    for inspection in inspections:
        if inspection.python_ok:
            return inspection, inspections
    if inspections:
        return inspections[0], inspections
    fallback = Path(current or sys.executable)
    missing = inspect_environment(
        root=root, force_cpu=force_cpu, python=fallback, python_source="current",
        probe=PythonProbe(executable=fallback, error="未找到可用的 Python 解释器"),
        nvidia_adapters=nvidia_adapters, node_info=node_info, npm_info=npm_info,
        run=run,
    )
    return missing, [missing]


def launch_interpreter(
    python: str | Path, *, source: str = "venv", root: Path = ROOT,
    probe: PythonProbe | None = None, cpu: bool = False,
) -> int:
    python = Path(python)
    executable = pythonw_for(python)
    env = _python_subprocess_env(python)
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(name, None)
    runtime = root / "runtime"
    if uses_runtime_tcl(python, source=source, root=root):
        env["TCL_LIBRARY"] = str(runtime / "tcl" / "tcl8.6")
        env["TK_LIBRARY"] = str(runtime / "tcl" / "tk8.6")
    extra = []
    if cpu:
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    if probe and version_matches(probe.version):
        ssh = runtime / "gpu-ssh"
        if ssh.is_dir() and not uses_runtime_tcl(python, source=source, root=root):
            extra.append(str(ssh))
    if env.get("QIXI_GPU_LAUNCH") == "1":
        triton = runtime / "gpu-triton"
        cc = triton / "triton/runtime/tcc/tcc.exe"
        if (not cpu and probe and probe.cuda_available and version_matches(probe.version)
                and base_version(probe.packages["torch"]).startswith("2.8.")
                and cc.is_file() and env.get("QIXI_TRITON") != "0"):
            extra.append(str(triton))
            env.update(CC=str(cc), CUDA_PATH=str(triton / "triton/backends/nvidia"),
                       TRITON_CACHE_DIR=str(root / "work/triton-cache"), QIXI_TRITON="1")
            env.setdefault("QIXI_SELFPLAY_ACTORS", "4")
        else:
            env["QIXI_TRITON"] = "0"
    command = [str(executable), "-E", "-B", "-X", "utf8"]
    if probe and probe.isolated:
        command.append("-s")
    if extra:
        # Keep -E even when project-local optional packages are used.
        command.extend(["-c", "import sys,runpy;sys.path[1:1]=" + repr(extra)
                        + ";runpy.run_path('desk.py',run_name='__main__')"])
    else:
        command.append("desk.py")
    options = {
        "cwd": str(root / "app"),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
        if executable.name.lower() != "pythonw.exe":
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        options["creationflags"] = flags
    else:
        options["start_new_session"] = True
    process = subprocess.Popen(command, **options)
    return int(process.pid)


def uses_runtime_tcl(
    python: str | Path, *, source: str = "venv", root: Path = ROOT,
) -> bool:
    if source == "runtime":
        return True
    if source != "venv":
        return False
    runtime = root / "runtime"
    try:
        cfg = (root / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return str(runtime.resolve()).casefold() in cfg.casefold()


def launch_app(inspection: Inspection, *, root: Path = ROOT) -> int:
    return launch_interpreter(
        inspection.python, source=inspection.python_source, root=root,
        probe=inspection.probe, cpu=inspection.force_cpu or not inspection.use_cuda,
    )


def _core_install_command(
    target: str, requirements_path: Path, expected: dict[str, str], names: list[str],
) -> list[str]:
    selected = [name for name in names if name in expected]
    if not selected:
        return []
    command = [target, "-m", "pip", "install"]
    if "torch" in selected:
        for url in parse_extra_index_urls(requirements_path):
            command.extend(["--extra-index-url", url])
    command.extend(f"{name}=={expected[name]}" for name in selected)
    return command


def _ssh_install_command(target: str, root: Path) -> tuple[list[str] | None, str]:
    wheels, problems, wheelhouse, lock = validate_bundled_paramiko(root)
    if wheels and not problems:
        return [
            target, "-m", "pip", "install",
            "--no-index",
            "--find-links", str(wheelhouse),
            "--only-binary=:all:",
            "--ignore-installed",
            "-r", str(lock),
        ], ""
    release_tree = (Path(root) / "release-profile.json").is_file()
    if release_tree or wheelhouse.exists():
        detail = "；".join(problems) or "未找到锁定的离线 wheel"
        return None, "随包 Paramiko 离线依赖不完整：" + detail
    if not Path(lock).is_file():
        return None, "缺少 requirements-paramiko.txt"
    return [target, "-m", "pip", "install", "-r", str(lock)], ""


def forced_ssh_install_command(
    target_python: str | Path, root: Path = ROOT,
) -> list[str] | None:
    wheels, problems, wheelhouse, lock = validate_bundled_paramiko(root)
    if problems or not wheels:
        return None
    return [
        str(target_python), "-m", "pip", "install",
        "--no-index",
        "--find-links", str(wheelhouse),
        "--only-binary=:all:",
        "--force-reinstall",
        "-r", str(lock),
    ]


def verify_ssh_stack(
    python: str | Path, *, run=run_hidden,
) -> tuple[bool, dict[str, str]]:
    executable = Path(python)
    if not executable.is_file():
        return False, {"python": f"目标解释器不存在：{executable}"}
    env = _python_subprocess_env(executable)
    try:
        completed = run(
            [str(executable), "-E", "-B", "-X", "utf8", "-c", SSH_IMPORT_PROBE],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, {"python": f"{type(exc).__name__}: {exc}"}
    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    if completed.returncode != 0 or not lines:
        detail = [line.strip() for line in (completed.stderr or "").splitlines() if line.strip()]
        return False, {"python": detail[-1] if detail else f"退出码 {completed.returncode}"}
    try:
        data = json.loads(lines[-1])
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        return False, {"python": f"导入验证输出无效：{exc}"}
    errors = {
        str(key): str(value)
        for key, value in (data.get("errors") or {}).items()
    }
    if data.get("ok") and not errors:
        return True, {}
    return False, errors or {"ssh": "Paramiko 导入验证未通过"}


def _missing_by_group(
    names: list[str],
) -> tuple[list[str], list[str]]:
    core_names = [name for name in names if name in CORE_PACKAGE_NAMES]
    ssh_names = [name for name in names if name in SSH_PACKAGE_NAMES]
    return core_names, ssh_names


def build_install_plan(
    inspection: Inspection, *, root: Path = ROOT, base_python: str | Path | None = None,
) -> tuple[list[list[str]], str]:
    driver_error = "CUDA 版 PyTorch 已安装但显卡驱动不可用；请更新 NVIDIA 驱动，或加 --cpu 使用 CPU。"
    if inspection.torch.code == "driver":
        return [], driver_error
    missing_assets = []
    if not inspection.models_ok:
        missing_assets.append(
            f"内置五子棋权重不完整（{inspection.models_detail}），"
            "请恢复 app/models/gomoku-checkpoints/ 下的跟踪文件"
        )
    if not inspection.ui_bundle_ok:
        missing_assets.append(
            "缺少 app/ui/glisse-controls.js，请恢复跟踪文件或运行 npm.cmd --prefix app/ui run build"
        )
    if missing_assets:
        return [], "；".join(missing_assets)
    if inspection.use_cuda and not CUDA_REQUIREMENTS.is_file():
        return [], "缺少 requirements-cuda.txt；NVIDIA 版无法准备 CUDA 依赖，请恢复发布包或改用 CPU 版。"
    requirements = CUDA_REQUIREMENTS if inspection.use_cuda else CPU_REQUIREMENTS
    if inspection.required_ok:
        return [], ""
    if inspection.probe.version and not version_matches(inspection.probe.version):
        return [], "自动安装仅支持 Python 3.12。请选择已通过推理验证的环境，或使用随包 3.12 安装。"
    if inspection.python_source == "venv":
        if not inspection.python_ok:
            return [], "项目 .venv 的 Python 不是 3.12；请将 .venv 移到回收站后重新运行 py -3.12 -B -X utf8 tools/check_env.py --install。"
        if not inspection.tkinter_ok:
            return [], "项目 .venv 缺少 Tcl/Tk；请重新创建包含 Tcl/Tk 的 CPython 3.12 虚拟环境。"
        target = str(inspection.python)
        commands = []
        if not inspection.probe.pip_ok:
            if not inspection.probe.ensurepip_ok:
                return [], "项目 .venv 缺少 pip/ensurepip；请将 .venv 移到回收站后重新安装。"
            commands.append([target, "-m", "ensurepip"])
        core_missing, ssh_missing = _missing_by_group(inspection.missing)
        if ("torch" in core_missing or inspection.torch.needs_install
                or inspection.torch.code in ("broken", "wrong-version")):
            commands.append(_core_install_command(
                target, requirements, inspection.expected, list(CORE_PACKAGE_NAMES),
            ))
        elif core_missing:
            commands.append(_core_install_command(
                target, requirements, inspection.expected, core_missing,
            ))
        if ssh_missing:
            ssh_command, error = _ssh_install_command(target, root)
            if error:
                return [], error
            if ssh_command:
                commands.append(ssh_command)
        return [command for command in commands if command], ""
    if inspection.python_source == "runtime" and not inspection.install_base_ok:
        return [], "随包轻量运行环境缺少 Tcl/Tk、venv 或 ensurepip；请补齐 runtime 后重新构建，或安装 CPython 3.12。"
    if version_matches(inspection.probe.version) and not inspection.probe.tkinter:
        return [], "当前 Python 缺少 Tcl/Tk；请安装包含 Tcl/Tk 的 CPython 3.12。"
    target = venv_python(root)
    reuse_external_core = bool(
        inspection.core_package_ok
        and inspection.python_source != "venv"
        and not (inspection.probe.inference_ok and not inspection.probe.isolated)
        and inspection.python_ok and inspection.tkinter_ok
    )
    if target.is_file():
        existing = probe_python(target)
        if (not existing.error and version_matches(existing.version)
                and existing.tkinter and (existing.pip_ok or existing.ensurepip_ok)):
            commands = []
            if not existing.pip_ok:
                commands.append([str(target), "-m", "ensurepip"])
            existing_has_core = (
                any(name in existing.packages for name in CORE_PACKAGE_NAMES)
                or bool(existing.torch_error)
            )
            if reuse_external_core and not existing_has_core:
                commands.append(external_layer_command(target, inspection.python))
                ssh_command, error = _ssh_install_command(str(target), root)
                if error:
                    return [], error
                if ssh_command:
                    commands.append(ssh_command)
                return commands, ""
            existing_missing = missing_packages(existing.packages, inspection.expected)
            if existing.inference_ok:
                existing_missing = [name for name in existing_missing if name not in CORE_PACKAGE_NAMES]
            core_missing, ssh_missing = _missing_by_group(existing_missing)
            existing_torch = evaluate_torch(
                existing, inspection.nvidia, parse_requirements(CPU_REQUIREMENTS),
                force_cpu=inspection.force_cpu,
            )
            if ("torch" in core_missing or existing_torch.needs_install
                    or existing_torch.code in ("broken", "wrong-version")):
                commands.append(_core_install_command(
                    str(target), requirements, inspection.expected, list(CORE_PACKAGE_NAMES),
                ))
            elif core_missing:
                commands.append(_core_install_command(
                    str(target), requirements, inspection.expected, core_missing,
                ))
            if ssh_missing:
                ssh_command, error = _ssh_install_command(str(target), root)
                if error:
                    return [], error
                if ssh_command:
                    commands.append(ssh_command)
            return [command for command in commands if command], ""
        return [], "项目 .venv 不可用；请将 .venv 移到回收站后重新运行 py -3.12 -B -X utf8 tools/check_env.py --install。"
    if (root / ".venv").exists():
        return [], "项目 .venv 不完整或不可用；请将 .venv 移到回收站后重新运行 py -3.12 -B -X utf8 tools/check_env.py --install。"
    interpreter = find_python312(base_python or inspection.python)
    if interpreter is None:
        return [], "未找到 CPython 3.12；请先安装 CPython 3.12，再运行 py -3.12 -B -X utf8 tools/check_env.py --install。"
    commands = [[str(interpreter), "-m", "venv", str(root / ".venv")]]
    if reuse_external_core:
        commands.append(external_layer_command(target, inspection.python))
    else:
        core_command = _core_install_command(
            str(target), requirements, inspection.expected, list(CORE_PACKAGE_NAMES),
        )
        if core_command:
            commands.append(core_command)
    _, ssh_missing = _missing_by_group(inspection.missing)
    if ssh_missing or reuse_external_core:
        ssh_command, error = _ssh_install_command(str(target), root)
        if error:
            return [], error
        if ssh_command:
            commands.append(ssh_command)
    return commands, ""


def format_command(command: list[str]) -> str:
    values = [str(part) for part in command]
    if os.name == "nt":
        return subprocess.list2cmdline(values)
    return shlex.join(values)


def _display_path(path: Path, root: Path = ROOT) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except ValueError:
        return str(path)


def _package_labels(names: list[str], use_cuda: bool) -> list[str]:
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
    return [labels.get(name, name) for name in names]


def render_report(
    inspection: Inspection, *, out=None, install_commands=(),
    install_error: str = "", candidate_count: int | None = None,
) -> None:
    out = out or sys.stdout

    def status(level: str, title: str, detail: str = "") -> None:
        print(f"[{level}] {title}" + (f"  {detail}" if detail else ""), file=out)

    print("棋习开发环境检查", file=out)
    source_labels = {
        "venv": "项目 .venv",
        "runtime": "随包轻量 runtime",
        "current": "当前解释器",
        "explicit": "显式指定",
        "py-launcher": "py 启动器",
        "conda": "Conda 环境",
        "uv": "uv 环境",
        "path": "PATH 环境",
    }
    if inspection.probe.error:
        status("缺失", "Python 运行时",
               f"{inspection.python} · {inspection.probe.error}")
    else:
        version = ".".join(str(part) for part in (inspection.probe.version or ()))
        source_label = source_labels.get(inspection.python_source, inspection.python_source)
        if inspection.python_ok:
            status("完成", f"Python {version}",
                   f"{inspection.python}（{source_label}）")
        else:
            status("缺失", f"Python {version}",
                   f"复用需 Python 3.10+ 并通过推理验证，自动安装需 3.12；当前 {inspection.python}（{source_label}）")
        status("完成" if inspection.tkinter_ok else "缺失", "Tcl/Tk",
               "tkinter 可用" if inspection.tkinter_ok else "当前 Python 缺少 tkinter")
        if inspection.python_source not in ("venv", "runtime") and inspection.python_ok:
            status("提示", "解释器复用",
                   f"复用本机 Python {version}（{source_label}），不修改该环境")
    if inspection.probe.torch_file:
        status("提示", "实际 PyTorch", inspection.probe.torch_file)
    if candidate_count and candidate_count > 1:
        status("提示", "候选环境", f"共发现 {candidate_count} 个候选解释器，已选择上述环境")

    if inspection.package_ok:
        versions = []
        for name in PACKAGE_NAMES:
            if name in inspection.probe.packages:
                versions.append(f"{name} {inspection.probe.packages[name]}")
        status("完成", "Python 依赖", "、".join(versions))
    else:
        missing_labels = _package_labels(inspection.missing, inspection.use_cuda)
        import_failed = any(
            name in inspection.missing and name in inspection.probe.ssh_import_errors
            for name in inspection.missing
        )
        prefix = "缺少、版本不兼容或无法导入：" if import_failed else "缺少或需更新："
        detail = prefix + ("、".join(missing_labels) if missing_labels else "PyTorch 环境未就绪")
        status("缺失", "Python 依赖", detail)
        if inspection.probe.packages:
            installed = "、".join(
                f"{name} {inspection.probe.packages[name]}"
                for name in PACKAGE_NAMES if name in inspection.probe.packages
            )
            if installed:
                print(f"       当前已安装：{installed}", file=out)
        if (inspection.python_source not in ("venv", "runtime")
                and inspection.python_ok and inspection.tkinter_ok):
            print("       当前外部环境只读复用；补齐依赖将安装到项目 .venv，不修改该环境。",
                  file=out)
        for name, error in inspection.probe.ssh_import_errors.items():
            if name in inspection.missing:
                print(f"       SSH 导入失败：{name} · {error}", file=out)
    if (not inspection.uses_project_venv and inspection.python_ok
            and inspection.tkinter_ok and inspection.core_package_ok
            and not inspection.package_ok):
        status("提示", "项目环境隔离",
               "外部环境只读复用 NumPy/PyTorch；缺失、版本不兼容或无法导入的 Paramiko 依赖从随包离线 wheel 安装到项目 .venv。")

    if inspection.torch.ready:
        status("完成", "本地算力", inspection.torch.message)
    elif inspection.torch.code == "needs-cuda":
        status("建议", "本地算力", inspection.torch.message)
    else:
        status("缺失", "本地算力", inspection.torch.message)

    status("完成" if inspection.models_ok else "缺失", "内置五子棋权重",
           inspection.models_detail)
    status("完成" if inspection.ui_bundle_ok else "缺失", "已编译界面",
           "app/ui/glisse-controls.js（无需先安装 node_modules）"
           if inspection.ui_bundle_ok else "缺少 app/ui/glisse-controls.js")

    if inspection.node:
        npm_text = f"npm {inspection.npm[1]}" if inspection.npm and inspection.npm[1] else (
            "npm 可用" if inspection.npm else "未找到 npm"
        )
        status("提示", "前端开发工具",
               f"Node.js {inspection.node[1] or '可用'} / {npm_text}；运行已编译界面不需要 Node")
    else:
        status("提示", "前端开发工具",
               "未检测到 Node.js；运行已编译界面不需要，修改前端源码时需要 Node.js 24")
    if inspection.node_modules_ok:
        status("完成", "前端构建依赖", "app/ui/node_modules")
    elif inspection.node:
        status("提示", "前端构建依赖",
               "未安装；修改前端源码前运行 npm.cmd --prefix app/ui ci")

    if not inspection.katago_missing:
        status("完成", "本地围棋引擎", "KataGo、配置与预训练网络已就绪")
    else:
        names = "、".join(_display_path(path, inspection.root)
                         for path in inspection.katago_missing)
        status("提示", "本地围棋引擎",
               f"缺少 {names}；不影响五子棋和本地双人，本地围棋 AI 需要补齐")
        python_label = str(inspection.python)
        setup_command = [python_label, "-B", "-X", "utf8", str(APP_DIR / "setup_katago.py")]
        print(f"       安装入口：{format_command(setup_command)}", file=out)
        print("       说明：app/setup_katago.py 安装 OpenCL 开发引擎；发布包请按 app/第三方说明.txt 准备 CPU Eigen 资源。",
              file=out)

    if install_error:
        status("缺失", "安装操作", install_error)
    elif install_commands:
        offline_install = any(is_offline_install(command) for command in install_commands)
        cuda_install = inspection.use_cuda and any(
            "requirements-cuda.txt" in str(part) or str(part).startswith("torch==")
            for command in install_commands for part in command
        )
        if cuda_install:
            print("       安装 CUDA 版 PyTorch wheel 约 2.34 GB，首次安装需要联网并留足磁盘空间。",
                  file=out)
        if offline_install:
            print("       Paramiko 及依赖将从随包离线 wheel 安装到项目虚拟环境 .venv，不访问网络。",
                  file=out)
        print("       安装到项目虚拟环境 .venv：", file=out)
        for command in install_commands:
            print(f"       {format_command(command)}", file=out)

    if inspection.node and not inspection.node_modules_ok:
        npm_command = "npm.cmd --prefix app/ui ci" if os.name == "nt" else "npm --prefix app/ui ci"
        print(f"[提示] 如需修改 app/ui/components.jsx，先执行：{npm_command}", file=out)

    if inspection.launch_ok:
        status("完成", "检查结果", "必需项已就绪。")
    else:
        status("缺失", "检查结果", "必需项尚未全部就绪。")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="检测棋习本机开发环境，必要时安装 Python 依赖到项目 .venv。")
    parser.add_argument("--python",
                        help="指定用于检测和复用的 Python 解释器路径，也可设置 QIXI_PYTHON")
    parser.add_argument("--install", action="store_true",
                        help="缺少 Python 依赖时直接安装到项目 .venv")
    parser.add_argument("--cpu", action="store_true",
                        help="即使检测到 NVIDIA 显卡也使用 CPU 版 PyTorch")
    parser.add_argument("--no-prompt", action="store_true",
                        help="只报告，不询问是否安装")
    parser.add_argument("--launch", action="store_true",
                        help="选择可用的本机或项目环境并启动棋习")
    parser.add_argument("--write-external-layer", metavar="SOURCE_PYTHON",
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.write_external_layer:
        source = Path(args.write_external_layer).expanduser()
        if not source.is_file():
            print(f"外部 Python 解释器不存在：{source}", file=sys.stderr)
            return 1
        source_probe = probe_python(source)
        if source_probe.error or not version_matches(source_probe.version):
            print("外部 Python 3.12 环境不可用，无法复用其 NumPy/PyTorch。", file=sys.stderr)
            return 1
        if _normalized_path(sys.prefix) == _normalized_path(sys.base_prefix):
            print("外部环境层只能由项目 .venv 的 Python 写入。", file=sys.stderr)
            return 1
        write_external_runtime_layer(Path(sys.prefix), source_probe)
        return 0
    explicit = args.python or os.environ.get("QIXI_PYTHON")
    candidates = None
    if explicit:
        candidate = specified_python(explicit)
        candidates = [candidate]
        if not candidate.path.is_file():
            print(f"指定的 Python 解释器不存在：{explicit}", file=sys.stderr)
            return 1
    inspection, candidates = select_environment(
        explicit=explicit, candidates=candidates, force_cpu=args.cpu,
        check_dev_tools=not args.launch,
    )
    if args.launch:
        if inspection.launch_ok or inspection.local_ok:
            if not inspection.launch_ok:
                print("SSH 组件未就绪，仅启动本地功能。", file=sys.stderr)
            try:
                launch_app(inspection)
            except OSError as exc:
                print(f"启动失败：{exc}", file=sys.stderr)
                return 1
            return 0
        install_commands, install_error = build_install_plan(inspection)
        render_report(
            inspection,
            install_commands=install_commands,
            install_error=install_error,
            candidate_count=len(candidates),
        )
        return 1
    install_commands: list[list[str]] = []
    install_error = ""
    if inspection.needs_install or not inspection.launch_ok:
        install_commands, install_error = build_install_plan(inspection)
    render_report(
        inspection,
        install_commands=install_commands,
        install_error=install_error,
        candidate_count=len(candidates),
    )
    if not install_commands:
        return 0 if inspection.launch_ok else 1
    proceed = args.install
    if not proceed and not args.no_prompt and sys.stdin.isatty():
        try:
            prompt = "是否现在安装到项目 .venv？[y/N] "
            answer = input(prompt).strip().lower()
        except EOFError:
            answer = ""
        proceed = answer in ("y", "yes", "是")
    if not proceed:
        return 0 if inspection.launch_ok else 1
    for command in install_commands:
        print(f"$ {format_command(command)}", flush=True)
        try:
            run_hidden(command, cwd=ROOT, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"安装失败：{exc}", file=sys.stderr)
            return 1
    target_python = venv_python(ROOT)
    if target_python.is_file():
        ok, ssh_errors = verify_ssh_stack(target_python)
        if not ok:
            retry = forced_ssh_install_command(target_python, ROOT)
            if retry is not None:
                print("目标 .venv 的 Paramiko 导入校验失败，正在使用随包完整 SSH 依赖覆盖…",
                      flush=True)
                try:
                    run_hidden(retry, cwd=ROOT, check=True)
                except (OSError, subprocess.CalledProcessError) as exc:
                    print(f"强制覆盖 SSH 依赖失败：{exc}", file=sys.stderr)
                    return 1
                ok, ssh_errors = verify_ssh_stack(target_python)
        if not ok:
            detail = "；".join(f"{name}: {error}" for name, error in ssh_errors.items())
            print(f"目标 .venv 的 Paramiko 导入校验未通过：{detail}", file=sys.stderr)
            return 1
    updated, updated_candidates = select_environment(force_cpu=args.cpu)
    render_report(updated, candidate_count=len(updated_candidates))
    return 0 if updated.launch_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
