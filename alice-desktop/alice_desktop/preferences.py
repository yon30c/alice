"""Local desktop preferences: visual choices and the active server conversation ID."""
import json
import uuid
from pathlib import Path

TTS_VOICES = {
    "Danae — español mexicano": "evfxKSxpDIhmsNoq",
    "Regina — español mexicano": "s58clrg2fe0MO7Y-",
    "Rebeca — español mexicano": "Sx8m6WdXBG06zwZT",
    "Alba — español de España": "u2UscyAnHilpiwmf",
    "Alicia — español de España": "4701YgRXjkBcg6sL",
}
VALID_TTS_VOICES = frozenset(TTS_VOICES.values())

DEFAULTS = {
    "avatar_mode": "abstract",
    "core_style": "resonancia",
    "chat_visible": False,
    "topmost": False,
    "voice_enabled": True,
    "tts_voice": "evfxKSxpDIhmsNoq",
    "input_device": None,
    "output_device": None,
    "conversation_id": None,
    "gateway_url": "http://10.0.0.81:8000",
}
VALID_STYLES = {"resonancia", "canalla", "umbral"}
SETTINGS_DIR = Path.home() / ".alice-desktop"
SETTINGS_PATH = SETTINGS_DIR / "settings.json"


def _valid_conversation_id(value):
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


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
    if isinstance(raw.get("chat_visible"), bool):
        settings["chat_visible"] = raw["chat_visible"]
    if raw.get("topmost") in (True, False):
        settings["topmost"] = raw["topmost"]
    settings["conversation_id"] = _valid_conversation_id(raw.get("conversation_id"))
    if isinstance(raw.get("gateway_url"), str) and len(raw["gateway_url"]) <= 300:
        settings["gateway_url"] = raw["gateway_url"]
    if isinstance(raw.get("voice_enabled"), bool):
        settings["voice_enabled"] = raw["voice_enabled"]
    if raw.get("tts_voice") in VALID_TTS_VOICES:
        settings["tts_voice"] = raw["tts_voice"]
    for key in ("input_device", "output_device"):
        value = raw.get(key)
        if value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            settings[key] = value
    return settings


def save_settings(settings):
    """Persist only visual preferences and a conversation UUID, never chat text, audio, or secrets."""
    safe = {
        "avatar_mode": "abstract",
        "core_style": settings.get("core_style", DEFAULTS["core_style"]),
        "chat_visible": bool(settings.get("chat_visible", False)),
        "topmost": bool(settings.get("topmost", False)),
        "voice_enabled": bool(settings.get("voice_enabled", True)),
        "tts_voice": settings.get("tts_voice", DEFAULTS["tts_voice"]),
        "input_device": settings.get("input_device") if isinstance(settings.get("input_device"), int) and not isinstance(settings.get("input_device"), bool) and settings.get("input_device") >= 0 else None,
        "output_device": settings.get("output_device") if isinstance(settings.get("output_device"), int) and not isinstance(settings.get("output_device"), bool) and settings.get("output_device") >= 0 else None,
        "conversation_id": _valid_conversation_id(settings.get("conversation_id")),
        "gateway_url": settings.get("gateway_url", DEFAULTS["gateway_url"]) if isinstance(settings.get("gateway_url", DEFAULTS["gateway_url"]), str) and len(settings.get("gateway_url", DEFAULTS["gateway_url"])) <= 300 else DEFAULTS["gateway_url"],
    }
    if safe["core_style"] not in VALID_STYLES:
        raise ValueError("Unknown Alice core style")
    if safe["tts_voice"] not in VALID_TTS_VOICES:
        raise ValueError("Unknown Alice voice selection")
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_PATH.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(safe, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(SETTINGS_PATH)
    return safe
