"""锁定并校验随发布包分发的 Paramiko 离线 wheel。"""

from __future__ import annotations

import re
from pathlib import Path


_TAG_RELEASE = re.compile(r"^cp3(\d+)$")


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "_", str(name)).casefold()


def parse_lock(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        if "==" not in line:
            raise ValueError(f"离线 wheel 锁文件格式不受支持：{line}")
        name, version = (part.strip() for part in line.split("==", 1))
        values[normalize_name(name)] = version
    return values


def parse_wheel_name(filename: str) -> tuple[str, str, str, str, str] | None:
    name = Path(filename).name
    if not name.casefold().endswith(".whl"):
        return None
    parts = name[:-4].split("-")
    if len(parts) < 5:
        return None
    distribution = normalize_name(parts[0])
    version = parts[1]
    python_tag, abi_tag, platform_tag = parts[-3:]
    return distribution, version, python_tag, abi_tag, platform_tag


def is_compatible_wheel(filename: str) -> bool:
    parsed = parse_wheel_name(filename)
    if parsed is None:
        return False
    _, _, python_tag, abi_tag, platform_tag = parsed
    python_tags = set(python_tag.split("."))
    abi_tags = set(abi_tag.split("."))
    platforms = set(platform_tag.split("."))
    if platforms == {"any"}:
        return "none" in abi_tags and bool(python_tags & {"py3", "py312"})
    if "win_amd64" not in platforms:
        return False
    if "abi3" in abi_tags:
        for tag in python_tags:
            match = _TAG_RELEASE.match(tag)
            if match and int(match.group(1)) <= 12:
                return True
        return False
    return "cp312" in python_tags and "cp312" in abi_tags


def validate_wheelhouse(
    directory: Path, lock_path: Path,
) -> tuple[list[Path], list[str]]:
    directory = Path(directory)
    lock_path = Path(lock_path)
    problems: list[str] = []
    try:
        locked = parse_lock(lock_path)
    except (OSError, UnicodeError, ValueError) as exc:
        return [], [f"无法读取 Paramiko 离线依赖锁文件：{exc}"]
    if not locked:
        return [], ["Paramiko 离线依赖锁文件为空"]
    try:
        wheels = sorted(
            (path for path in directory.glob("*.whl") if path.is_file()),
            key=lambda path: path.name.casefold(),
        )
    except OSError as exc:
        return [], [f"无法读取 Paramiko 离线 wheel 目录：{exc}"]
    by_name: dict[str, list[tuple[Path, str, str, str, str]]] = {}
    for wheel in wheels:
        parsed = parse_wheel_name(wheel.name)
        if parsed is None:
            problems.append(f"无法识别离线 wheel 文件名：{wheel.name}")
            continue
        distribution, version, python_tag, abi_tag, platform_tag = parsed
        by_name.setdefault(distribution, []).append(
            (wheel, version, python_tag, abi_tag, platform_tag),
        )
    selected: list[Path] = []
    for name, expected_version in locked.items():
        candidates = by_name.get(name, [])
        if not candidates:
            problems.append(f"缺少 {name}=={expected_version} 的离线 wheel")
            continue
        if len(candidates) != 1:
            names = "、".join(item[0].name for item in candidates)
            problems.append(f"{name} 应只保留一个 wheel，实际包含：{names}")
            continue
        wheel, version, _, _, _ = candidates[0]
        if version != expected_version:
            problems.append(
                f"{wheel.name} 的版本 {version} 与锁定版本 {expected_version} 不一致",
            )
            continue
        if not is_compatible_wheel(wheel.name):
            problems.append(f"{wheel.name} 不兼容 Windows x64 / CPython 3.12")
            continue
        selected.append(wheel)
    for name, candidates in sorted(by_name.items()):
        if name not in locked:
            for wheel, *_ in candidates:
                problems.append(f"离线 wheel 目录包含未锁定的包：{wheel.name}")
    return selected, problems
