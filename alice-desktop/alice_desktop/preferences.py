"""Small local allowlist for desktop presentation preferences only."""
import json
from pathlib import Path

DEFAULTS = {
    "avatar_mode": "abstract",
    "core_style": "resonancia",
    "topmost": False,
}
VALID_STYLES = {"resonancia", "canalla", "umbral"}
SETTINGS_DIR = Path.home() / ".alice-desktop"
SETTINGS_PATH = SETTINGS_DIR / "settings.json"


def load_settings():
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS)
    if not isinstance(raw, dict):
        return dict(DEFAULTS)
    settings = dict(DEFAULTS)
    if raw.get("core_style") in VALID_STYLES:
        settings["core_style"] = raw["core_style"]
    if raw.get("topmost") in (True, False):
        settings["topmost"] = raw["topmost"]
    return settings


def save_settings(settings):
    """Persist only visual preferences; never credentials or chat content."""
    safe = {
        "avatar_mode": "abstract",
        "core_style": settings.get("core_style", DEFAULTS["core_style"]),
        "topmost": bool(settings.get("topmost", False)),
    }
    if safe["core_style"] not in VALID_STYLES:
        raise ValueError("Unknown Alice core style")
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_PATH.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(safe, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(SETTINGS_PATH)
    return safe
