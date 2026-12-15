"""Readable names for KataGo and Gomoku models."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re


DISPLAY_TZ = timezone(timedelta(hours=8))


def format_trained_at(value):
    """Format an ISO timestamp or Unix timestamp in Beijing time."""
    parsed = None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            parsed = datetime.fromtimestamp(value, timezone.utc)
        except (OSError, OverflowError, ValueError):
            parsed = None
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
    if parsed is None:
        return ""
    return parsed.astimezone(DISPLAY_TZ).strftime("%Y-%m-%d %H:%M")


def rating_text(rating):
    if type(rating) is int and not isinstance(rating, bool):
        return f"{rating} Elo"
    return "待评级"


def trained_model_name(finished_at, rating, round_number=None):
    stamp = format_trained_at(finished_at)
    score = rating_text(rating)
    if stamp:
        return f"自训 {stamp} · {score}"
    if round_number is not None:
        return f"自训 第 {round_number} 轮 · {score}"
    return f"自训 · {score}"


def imported_model_name(name, rating):
    clean = str(name or "").strip() or "权重"
    if not clean.startswith(("导入", "自选")):
        clean = "导入 " + clean
    return f"{clean} · {rating_text(rating)}"


def katago_weight_name(value):
    """Short KataGo weight name such as Transformer 11B or b20c256x2."""
    name = str(value or "").strip()
    if name.startswith("KataGo · "):
        name = name[len("KataGo · "):]
    name = Path(name).name
    lower = name.lower()
    for suffix in (".bin.gz", ".bin"):
        if lower.endswith(suffix):
            name = name[:-len(suffix)]
            break
    lower = name.lower()
    if re.search(r"(?:^|[-_])b11c768(?:[-_hn]|$)", lower):
        return "Transformer 11B"
    if re.search(r"(?:^|[-_])b10c(?:512|384)(?:[-_hn]|$)", lower):
        return "Transformer 10B"
    match = re.search(r"(?:^|[-_])b\d+c\d+(?:x\d+)?(?:nbt3?)?", lower)
    if match:
        return match.group(0).lstrip("-_")
    return name or "KataGo"
