"""Build the curated Windows x64 offline distribution ZIP."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "棋习-Windows-x64-离线版"
OUTPUT = ROOT / "dist" / f"{PACKAGE}.zip"

REMOTE_FILES = ("tools/remote_worker.py", "docs/remote-compute.md")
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
    "training_update.py",
    "compute_metrics.py",
    "web_desk.py",
    "web_host.py",
    "go_analysis.cfg",
    "第三方说明.txt",
)
LAUNCHER_FILES = ("启动棋习.vbs", "备用启动.cmd", "先读我.txt")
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
GOMOKU_WEIGHTS = (
    "round-00003.pt",
    "round-00020.pt",
    "round-00080.pt",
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


class BuildError(Exception):
    """An actionable input or archive validation error."""


def _required_files() -> list[Path]:
    paths = [ROOT / name for name in (*LAUNCHER_FILES, *REMOTE_FILES)]
    paths += [ROOT / "app" / name for name in APP_FILES]
    paths += [ROOT / "app" / "ui" / name for name in UI_FILES]
    paths += [ROOT / "app" / "puzzles" / name for name in PUZZLE_FILES]
    paths += [ROOT / "app" / "models" / "gomoku-checkpoints" / name for name in GOMOKU_WEIGHTS]
    paths += [ROOT / "app" / "models" / "gomoku-checkpoints" / "manifest.json"]
    paths += [ROOT / "app" / "models" / "katago" / name for name in KATAGO_FILES]
    paths += [ROOT / "app" / "runs" / "local-4060" / name for name in LEGACY_REPORT_FILES]
    paths += [ROOT / "app" / "runs" / "gomoku-v2-50-125-200" / name for name in CURRENT_REPORT_FILES]
    paths += [ROOT / "runtime" / name for name in ("python.exe", "pythonw.exe", "python312.dll", "python312.zip", "python312._pth", "LICENSE.txt")]
    paths += [ROOT / "runtime" / "tcl" / "tcl8.6" / "init.tcl", ROOT / "runtime" / "tcl" / "tk8.6" / "tk.tcl"]
    paths += [ROOT / "runtime" / "Lib" / "site-packages" / name / "__init__.py"
              for name in ("paramiko", "cryptography", "bcrypt", "nacl", "invoke", "cffi", "pycparser")]
    paths += [ROOT / "runtime" / "Lib" / "site-packages" / name for name in (
        "cryptography/hazmat/bindings/_rust.pyd", "bcrypt/_bcrypt.pyd", "nacl/_sodium.pyd",
        "_cffi_backend.cp312-win_amd64.pyd")]
    return paths


def _validate_sources() -> None:
    missing = [p.relative_to(ROOT).as_posix() for p in _required_files() if not p.is_file()]
    if missing:
        raise BuildError("缺少离线包必需文件：\n  " + "\n  ".join(missing))

    manifest_path = ROOT / "app/models/gomoku-checkpoints/manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        levels = manifest["levels"]
        expected = {3, 20, 80, 200}
        actual = {int(levels[key]["round"]) for key in levels}
        if actual != expected:
            raise ValueError(f"轮次应为 {sorted(expected)}，实际为 {sorted(actual)}")
        for record in levels.values():
            filename = record["file"]
            if filename not in GOMOKU_WEIGHTS:
                raise ValueError(f"manifest 引用了白名单外权重：{filename}")
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise BuildError(f"五子棋权重 manifest 无效：{exc}") from exc


def _runtime_files() -> list[Path]:
    runtime = ROOT / "runtime"
    files = []
    for path in runtime.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(runtime)
        # Keep vendor packages intact. PyTorch imports torch.testing on startup.
        if any(part.casefold() == "__pycache__" for part in rel.parts):
            continue
        if path.suffix.casefold() in {".pyc", ".pyo", ".whl"}:
            continue
        files.append(path)
    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix().casefold())


def _source_files() -> list[Path]:
    fixed = [ROOT / name for name in (*LAUNCHER_FILES, *REMOTE_FILES)]
    fixed += [ROOT / "app" / name for name in APP_FILES]
    fixed += [ROOT / "app/ui" / name for name in UI_FILES]
    fixed += [ROOT / "app/puzzles" / name for name in PUZZLE_FILES]
    fixed += [ROOT / "app/models/gomoku-checkpoints" / name for name in (*GOMOKU_WEIGHTS, "manifest.json")]
    fixed += [ROOT / "app/models/katago" / name for name in KATAGO_FILES]
    fixed += [ROOT / "app/runs/local-4060" / name for name in LEGACY_REPORT_FILES]
    fixed += [ROOT / "app/runs/gomoku-v2-50-125-200" / name for name in CURRENT_REPORT_FILES]
    return sorted([*fixed, *_runtime_files()], key=lambda p: p.relative_to(ROOT).as_posix().casefold())


def _archive_name(source: Path) -> str:
    return f"{PACKAGE}/{source.relative_to(ROOT).as_posix()}"


def _write_deterministic(archive: zipfile.ZipFile, source: Path) -> None:
    info = zipfile.ZipInfo(_archive_name(source), date_time=(2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 0
    with source.open("rb") as src, archive.open(info, "w", force_zip64=True) as dst:
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)


def _validate_archive(path: Path) -> None:
    with zipfile.ZipFile(path, "r") as archive:
        damaged = archive.testzip()
        if damaged:
            raise BuildError(f"ZIP CRC 校验失败：{damaged}")
        names = set(archive.namelist())
        expected = {_archive_name(p) for p in _required_files()}
        missing = sorted(expected - names)
        if missing:
            raise BuildError("ZIP 内缺少必需文件：\n  " + "\n  ".join(missing))
        if any(not name.startswith(PACKAGE + "/") for name in names):
            raise BuildError("ZIP 顶层目录结构无效")
        if any("/games/" in name or "__pycache__" in name or name.endswith(".pyc") for name in names):
            raise BuildError("ZIP 意外包含运行数据或 Python 缓存")


def build() -> Path:
    _validate_sources()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{PACKAGE}-", suffix=".tmp", dir=OUTPUT.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, strict_timestamps=False) as archive:
            for source in _source_files():
                _write_deterministic(archive, source)
        _validate_archive(temp_path)
        os.replace(temp_path, OUTPUT)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
    return OUTPUT


def main() -> int:
    try:
        output = build()
    except (BuildError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
        print(f"离线 ZIP 构建失败：{exc}", file=sys.stderr)
        return 1
    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"已生成并校验：{output.relative_to(ROOT)}（{size_mb:.1f} MiB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
