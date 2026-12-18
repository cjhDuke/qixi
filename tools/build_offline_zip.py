"""Build curated Windows x64 CPU and NVIDIA distribution ZIPs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import paramiko_wheels

PACKAGES = {
    "cpu": "棋习-Windows-x64-CPU版",
    "nvidia": "棋习-Windows-x64-NVIDIA版",
}
EDITION_LABELS = {"cpu": "CPU版", "nvidia": "NVIDIA版"}
PROFILE_NAME = "release-profile.json"

REMOTE_FILES = (
    "tools/remote_worker.py",
    "tools/check_env.py",
    "tools/first_run.py",
    "tools/first_run_web.py",
    "tools/paramiko_wheels.py",
    "docs/remote-compute.md",
)
LOCK_FILES = ("requirements.txt", "requirements-paramiko.txt")
NVIDIA_LOCK_FILES = ("requirements-cuda.txt",)
APP_FILES = (
    "az.py",
    "coach.py",
    "cloud_training.py",
    "contribution_boards.py",
    "desk.py",
    "engines.py",
    "evaluation.py",
    "game_library.py",
    "mistakes.py",
    "model_labels.py",
    "parallel_search.py",
    "puzzles.py",
    "recycle_bin.py",
    "remote_install.py",
    "rules.py",
    "setup_katago.py",
    "sgf.py",
    "ssh_password.py",
    "remote_compute.py",
    "training.py",
    "training_evaluation.py",
    "training_profile.py",
    "training_rating.py",
    "training_selfplay.py",
    "training_continuous.py",
    "training_resume.py",
    "training_update.py",
    "triton_fcn.py",
    "compute_metrics.py",
    "web_desk.py",
    "web_host.py",
    "go_analysis.cfg",
    "第三方说明.txt",
)
NVIDIA_APP_FILES = ()
LAUNCHER_FILES = (
    "启动棋习.vbs",
    "备用启动.cmd",
    "先读我.txt",
)
NVIDIA_LAUNCHER_FILES = ("启动棋习-GPU.vbs",)
GPU_RUNTIME_DIRS = {"gpu-ssh", "gpu-triton"}
REMOVED_ARCHIVE_FILES = ("启动棋习-续训.vbs",)
UI_FILES = (
    "index.html",
    "layout.css",
    "glass.css",
    "desk.js",
    "training.js",
    "training-room.js",
    "training-eval.js",
    "board.js",
    "glisse-controls.js",
    "sound.js",
    "component-template.html",
    "first-run.html",
    "first-run.css",
    "first-run.js",
    "THIRD-PARTY-NOTICES.txt",
)
PUZZLE_FILES = ("gomoku_9.json", "gomoku_15.json", "go_9.json", "go_19.json",
                "collections/go-game-guru.json", "collections/go-game-guru-LICENSE.txt")
LEGACY_REPORT_FILES = (
    "training-summary.html",
    "metrics.csv",
    "evaluation-1.html",
    "evaluation-1.json",
    "gpu-samples.csv",
    "loss-curves.png",
)
CURRENT_REPORT_FILES = (
    "training-summary.html",
    "head-to-head-50-125-200.json",
    "head-to-head-15x15-50-125-200.json",
)
SHARED_REPORT_FILES = (
    "README.md",
    "games.jsonl",
    "report.html",
    "settings.json",
    "summary.json",
)
GOMOKU_WEIGHTS = (
    "round-00003.pt",
    "round-00020.pt",
    "round-00080.pt",
    "round-00044.pt",
    "round-00098.pt",
    "round-00200.pt",
)
KATAGO_FILES = (
    "katago.exe",
    "g170e-b20c256x2-s5303129600-d1228401921.bin.gz",
    "LICENSE.txt",
    "README.txt",
    "libzip.dll",
    "libz.dll",
    "libssl-3-x64.dll",
    "libcrypto-3-x64.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
)
NVIDIA_KATAGO_FILES = ("katago-cuda.exe",)
RUNTIME_CORE_FILES = (
    "python.exe",
    "pythonw.exe",
    "python312.dll",
    "LICENSE.txt",
    "_ssl.pyd",
    "_socket.pyd",
    "_hashlib.pyd",
    "libssl-3.dll",
    "libcrypto-3.dll",
    "zlib1.dll",
    "_tkinter.pyd",
    "tcl86t.dll",
    "tk86t.dll",
    "tcl/tcl8.6/init.tcl",
    "tcl/tk8.6/tk.tcl",
    "Lib/tkinter/__init__.py",
    "Lib/venv/__init__.py",
    "Lib/venv/__main__.py",
    "Lib/venv/scripts/nt/python.exe",
    "Lib/venv/scripts/nt/pythonw.exe",
    "Lib/ensurepip/__init__.py",
    "Lib/ensurepip/__main__.py",
)
FORBIDDEN_RUNTIME_PREFIXES = (
    "torch",
    "torchgen",
    "functorch",
    "torchaudio",
    "torchvision",
    "nvidia",
    "cuda",
    "cudnn",
    "triton",
)
FORBIDDEN_ARCHIVE_SEGMENTS = (
    "games",
    "training",
    "remote-ssh",
    "katago-contribute",
    ".venv",
)


class BuildError(Exception):
    """An actionable input or archive validation error."""


def _runtime_ensurepip_wheels(runtime: Path | None = None) -> list[Path]:
    runtime = runtime or (ROOT / "runtime")
    bundled = runtime / "Lib" / "ensurepip" / "_bundled"
    try:
        return sorted(
            (path for path in bundled.glob("pip-*.whl") if path.is_file()),
            key=lambda path: path.name.casefold(),
        )
    except OSError:
        return []


def _paramiko_wheels() -> tuple[list[Path], list[str]]:
    return paramiko_wheels.validate_wheelhouse(
        ROOT / "runtime" / "wheelhouse" / "paramiko",
        ROOT / "requirements-paramiko.txt",
    )


def _runtime_stdlib_present(runtime: Path | None = None) -> bool:
    runtime = runtime or (ROOT / "runtime")
    return (runtime / "python312.zip").is_file() or (runtime / "Lib" / "os.py").is_file()


def _runtime_forbidden_packages(site_packages: Path | None = None) -> list[str]:
    site_packages = site_packages or (ROOT / "runtime" / "Lib" / "site-packages")
    if not site_packages.is_dir():
        return []
    found = []
    try:
        children = sorted(site_packages.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return []
    for child in children:
        name = child.name.casefold()
        for prefix in FORBIDDEN_RUNTIME_PREFIXES:
            if name == prefix or name.startswith((prefix + "-", prefix + ".", prefix + "_")):
                found.append(child.name)
                break
    return found


def _runtime_pth_problem(runtime: Path | None = None) -> str:
    runtime = runtime or (ROOT / "runtime")
    pth = runtime / "python312._pth"
    if not pth.is_file():
        return ""
    try:
        lines = {
            line.partition("#")[0].strip().replace("\\", "/").casefold()
            for line in pth.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.partition("#")[0].strip()
        }
    except OSError as exc:
        return f"runtime/python312._pth 无法读取：{exc}"
    if "lib" not in lines or "lib/site-packages" not in lines:
        return "runtime/python312._pth 必须包含 Lib 与 Lib/site-packages，否则 tkinter/venv 无法导入"
    if "import site" not in lines:
        return "runtime/python312._pth 必须包含 import site，否则 .venv 中安装的 PyTorch 不会进入 sys.path"
    return ""


def _required_files(variant: str = "cpu") -> list[Path]:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    paths = [ROOT / name for name in (*LAUNCHER_FILES, *REMOTE_FILES, *LOCK_FILES)]
    paths += [ROOT / "app" / name for name in APP_FILES]
    if variant == "nvidia":
        paths += [ROOT / name for name in (*NVIDIA_LAUNCHER_FILES, *NVIDIA_LOCK_FILES)]
        paths += [ROOT / "app" / name for name in NVIDIA_APP_FILES]
        paths += [ROOT / "app" / "models" / "katago" / name for name in NVIDIA_KATAGO_FILES]
    paths += [ROOT / "app" / "ui" / name for name in UI_FILES]
    paths += [ROOT / "app" / "puzzles" / name for name in PUZZLE_FILES]
    paths += [ROOT / "app" / "models" / "gomoku-checkpoints" / name for name in GOMOKU_WEIGHTS]
    paths += [ROOT / "app" / "models" / "gomoku-checkpoints" / "manifest.json"]
    paths += [ROOT / "app" / "runs" / "local-4060" / name for name in LEGACY_REPORT_FILES]
    paths += [ROOT / "app" / "runs" / "gomoku-v2-50-125-200" / name for name in CURRENT_REPORT_FILES]
    paths += [ROOT / "app" / "runs" / "gomoku-98-500" / name for name in SHARED_REPORT_FILES]
    paths += [ROOT / "app" / "models" / "katago" / name for name in KATAGO_FILES]
    paths += [ROOT / "runtime" / name for name in RUNTIME_CORE_FILES]
    paths += _runtime_ensurepip_wheels()
    paramiko_wheels_found, _ = _paramiko_wheels()
    paths += paramiko_wheels_found
    if not _runtime_stdlib_present():
        paths.append(ROOT / "runtime" / "python312.zip")
    return paths


def _validate_sources(variant: str = "cpu") -> None:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    _, wheel_problems = _paramiko_wheels()
    if wheel_problems:
        raise BuildError(
            "随包 Paramiko 离线依赖无效：\n  " + "\n  ".join(wheel_problems)
        )
    missing = [p.relative_to(ROOT).as_posix() for p in _required_files(variant) if not p.is_file()]
    if not _runtime_ensurepip_wheels():
        missing.append("runtime/Lib/ensurepip/_bundled/pip-*.whl")
    if missing:
        label = EDITION_LABELS[variant]
        raise BuildError(f"缺少{label}必需文件：\n  " + "\n  ".join(missing))
    pth_problem = _runtime_pth_problem()
    if pth_problem:
        raise BuildError(pth_problem)
    forbidden = _runtime_forbidden_packages()
    if forbidden:
        raise BuildError(
            "随包 runtime 不应包含 PyTorch/CUDA 大运行库：\n  " + "\n  ".join(forbidden)
        )

    manifest_path = ROOT / "app/models/gomoku-checkpoints/manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        levels = manifest["levels"]
        expected = {3, 20, 44, 80, 98, 200}
        actual = {int(levels[key]["round"]) for key in levels}
        if actual != expected:
            raise ValueError(f"轮次应为 {sorted(expected)}，实际为 {sorted(actual)}")
        for record in levels.values():
            filename = record["file"]
            if filename not in GOMOKU_WEIGHTS:
                raise ValueError(f"manifest 引用了白名单外权重：{filename}")
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise BuildError(f"五子棋权重 manifest 无效：{exc}") from exc


def _runtime_files(variant: str = "cpu") -> list[Path]:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    runtime = ROOT / "runtime"
    if not runtime.is_dir():
        return []
    files = []
    for path in runtime.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(runtime)
        parts = tuple(part.casefold() for part in rel.parts)
        if any(part in ("__pycache__", ".git", ".venv") for part in parts):
            continue
        if variant == "cpu" and parts and parts[0] in GPU_RUNTIME_DIRS:
            continue
        if rel.name.casefold() == ".qixi-launcher.txt":
            continue
        suffix = path.suffix.casefold()
        if suffix in (".pyc", ".pyo"):
            continue
        if suffix == ".whl":
            bundled = len(parts) == 4 and parts[:3] == (
                "lib", "ensurepip", "_bundled",
            ) and parts[3].startswith("pip-")
            paramiko_bundle = (
                len(parts) == 3
                and parts[0:2] == ("wheelhouse", "paramiko")
            )
            if not bundled and not paramiko_bundle:
                continue
        files.append(path)
    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix().casefold())


def _source_files(variant: str = "cpu") -> list[Path]:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    fixed = [ROOT / name for name in (*LAUNCHER_FILES, *REMOTE_FILES, *LOCK_FILES)]
    fixed += [ROOT / "app" / name for name in APP_FILES]
    if variant == "nvidia":
        fixed += [ROOT / name for name in (*NVIDIA_LAUNCHER_FILES, *NVIDIA_LOCK_FILES)]
        fixed += [ROOT / "app" / name for name in NVIDIA_APP_FILES]
        fixed += [ROOT / "app/models/katago" / name for name in NVIDIA_KATAGO_FILES]
    fixed += [ROOT / "app/ui" / name for name in UI_FILES]
    fixed += [ROOT / "app/puzzles" / name for name in PUZZLE_FILES]
    fixed += [ROOT / "app/models/gomoku-checkpoints" / name for name in (*GOMOKU_WEIGHTS, "manifest.json")]
    fixed += [ROOT / "app/runs/local-4060" / name for name in LEGACY_REPORT_FILES]
    fixed += [ROOT / "app/runs/gomoku-v2-50-125-200" / name for name in CURRENT_REPORT_FILES]
    fixed += [ROOT / "app/runs/gomoku-98-500" / name for name in SHARED_REPORT_FILES]
    fixed += [ROOT / "app/models/katago" / name for name in KATAGO_FILES]
    fixed += _runtime_files(variant)
    return sorted(fixed, key=lambda p: p.relative_to(ROOT).as_posix().casefold())


def _archive_name(source: Path, package: str = PACKAGES["cpu"]) -> str:
    return f"{package}/{source.relative_to(ROOT).as_posix()}"


def _write_deterministic(
    archive: zipfile.ZipFile, source: Path, package: str = PACKAGES["cpu"],
) -> None:
    info = zipfile.ZipInfo(_archive_name(source, package), date_time=(2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 0
    with source.open("rb") as src, archive.open(info, "w", force_zip64=True) as dst:
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)


def _write_bytes(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 0
    archive.writestr(info, data)


def release_profile(variant: str) -> dict[str, object]:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    return {
        "schema": 1,
        "edition": variant,
        "displayName": EDITION_LABELS[variant],
    }


def _profile_bytes(variant: str) -> bytes:
    return (
        json.dumps(release_profile(variant), ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


def _wrong_archive_member(name: str, package: str, variant: str) -> str:
    if not name.startswith(package + "/"):
        return "ZIP 顶层目录结构无效"
    rel = name[len(package) + 1:]
    parts = rel.split("/")
    lower_parts = [part.casefold() for part in parts]
    if rel in REMOVED_ARCHIVE_FILES:
        return f"ZIP 不应包含已移除的启动器：{rel}"
    if variant == "cpu":
        nvidia_only = {"requirements-cuda.txt", "启动棋习-GPU.vbs",
                       "app/models/katago/katago-cuda.exe"}
        nvidia_only.update(f"app/{name}" for name in NVIDIA_APP_FILES)
        gpu_runtime = (
            len(lower_parts) >= 2
            and lower_parts[0] == "runtime"
            and lower_parts[1] in GPU_RUNTIME_DIRS
        )
        if rel in nvidia_only or gpu_runtime:
            return f"CPU版 ZIP 不应包含 NVIDIA 专用文件：{rel}"
    if rel.casefold() == ".qixi-launcher.txt":
        return "ZIP 不应包含本地启动标记"
    if "__pycache__" in lower_parts:
        return "ZIP 意外包含 Python 缓存"
    if any(part in FORBIDDEN_ARCHIVE_SEGMENTS for part in lower_parts):
        return f"ZIP 意外包含运行数据或缓存：{rel}"
    suffix = Path(rel).suffix.casefold()
    if suffix in (".pyc", ".pyo"):
        return f"ZIP 意外包含 Python 缓存：{rel}"
    if suffix == ".whl":
        bundled = (
            len(parts) == 5
            and parts[0] == "runtime"
            and lower_parts[1:4] == ["lib", "ensurepip", "_bundled"]
            and parts[4].casefold().startswith("pip-")
        )
        paramiko_bundle = (
            len(parts) == 4
            and parts[0] == "runtime"
            and lower_parts[1:3] == ["wheelhouse", "paramiko"]
        )
        if not bundled and not paramiko_bundle:
            return f"ZIP 意外包含 wheel 文件：{rel}"
    if (len(parts) >= 4 and parts[0] == "runtime"
            and lower_parts[1:3] == ["lib", "site-packages"]):
        package_name = lower_parts[3]
        for prefix in FORBIDDEN_RUNTIME_PREFIXES:
            if (package_name == prefix
                    or package_name.startswith((prefix + "-", prefix + ".", prefix + "_"))):
                return f"{runtime_label(variant)} ZIP 不应包含 PyTorch/CUDA 运行库：{rel}"
    return ""


def runtime_label(variant: str) -> str:
    return EDITION_LABELS.get(variant, variant)


def _validate_archive(path: Path, variant: str = "cpu") -> None:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    package = PACKAGES[variant]
    with zipfile.ZipFile(path, "r") as archive:
        damaged = archive.testzip()
        if damaged:
            raise BuildError(f"ZIP CRC 校验失败：{damaged}")
        names = set(archive.namelist())
        expected = {_archive_name(p, package) for p in _required_files(variant)}
        profile_name = f"{package}/{PROFILE_NAME}"
        expected.add(profile_name)
        missing = sorted(expected - names)
        if missing:
            raise BuildError("ZIP 内缺少必需文件：\n  " + "\n  ".join(missing))
        for name in sorted(names):
            problem = _wrong_archive_member(name, package, variant)
            if problem:
                raise BuildError(problem)
        try:
            profile = json.loads(archive.read(profile_name).decode("utf-8"))
        except (KeyError, UnicodeError, json.JSONDecodeError) as exc:
            raise BuildError(f"ZIP 内发布标识无效：{exc}") from exc
        if profile != release_profile(variant):
            raise BuildError("ZIP 内发布标识与请求的版本不一致")
        bundle_prefix = f"{package}/runtime/Lib/ensurepip/_bundled/"
        if not any(
            name.startswith(bundle_prefix)
            and name.casefold().endswith(".whl")
            and Path(name).name.casefold().startswith("pip-")
            for name in names
        ):
            raise BuildError("ZIP 缺少 ensurepip 内置 pip wheel")
        expected_wheels, wheel_problems = _paramiko_wheels()
        if wheel_problems:
            raise BuildError(
                "随包 Paramiko 离线依赖无效：\n  " + "\n  ".join(wheel_problems)
            )
        wheel_prefix = f"{package}/runtime/wheelhouse/paramiko/"
        packed_wheels = {
            name for name in names
            if name.startswith(wheel_prefix) and name.casefold().endswith(".whl")
        }
        expected_names = {_archive_name(path, package) for path in expected_wheels}
        if packed_wheels != expected_names:
            raise BuildError("ZIP 内 Paramiko 离线 wheel 与锁文件不一致")


def build(variant: str = "cpu") -> Path:
    if variant not in PACKAGES:
        raise BuildError(f"未知发布包类型：{variant}")
    package = PACKAGES[variant]
    output = ROOT / "dist" / f"{package}.zip"
    _validate_sources(variant)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{package}-", suffix=".tmp", dir=output.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as archive:
            for source in _source_files(variant):
                _write_deterministic(archive, source, package)
            _write_bytes(archive, f"{package}/{PROFILE_NAME}", _profile_bytes(variant))
        _validate_archive(temp_path, variant)
        os.replace(temp_path, output)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="构建棋习 Windows x64 CPU 版与 NVIDIA 版发布 ZIP。")
    parser.add_argument(
        "--variant", choices=("cpu", "nvidia", "all"), default="all",
        help="cpu=无显卡版，nvidia=NVIDIA 显卡版，all=同时构建两个包（默认）",
    )
    args = parser.parse_args(argv)
    variants = ("cpu", "nvidia") if args.variant == "all" else (args.variant,)
    failed = False
    for variant in variants:
        try:
            output = build(variant)
        except (BuildError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
            label = EDITION_LABELS[variant]
            print(f"{label} ZIP 构建失败：{exc}", file=sys.stderr)
            failed = True
            continue
        size_mb = output.stat().st_size / (1024 * 1024)
        print(f"已生成并校验 {EDITION_LABELS[variant]}：{output.relative_to(ROOT)}（{size_mb:.1f} MiB）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
