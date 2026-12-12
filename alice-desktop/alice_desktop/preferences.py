"""Local desktop preferences: visual choices and the active server conversation ID."""
import ctypes
import json
import os
import uuid
from ctypes import wintypes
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
API_KEY_PATH = SETTINGS_DIR / "gateway-api-key.dpapi"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _transform_api_key(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise OSError("El almacenamiento protegido de la API key requiere Windows.")

    crypt32 = ctypes.WinDLL("crypt32.dll", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    input_buffer = ctypes.create_string_buffer(data)
    input_blob = _DataBlob(
        len(data),
        ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_ubyte)),
    )
    output_blob = _DataBlob()
    if protect:
        transform = crypt32.CryptProtectData
        transform.argtypes = [
            ctypes.POINTER(_DataBlob),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DataBlob),
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        transform.restype = wintypes.BOOL
        success = transform(
            ctypes.byref(input_blob),
            "Alice Desktop Gateway API key",
            None,
            None,
            None,
            1,
            ctypes.byref(output_blob),
        )
    else:
        transform = crypt32.CryptUnprotectData
        transform.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DataBlob),
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        transform.restype = wintypes.BOOL
        success = transform(
            ctypes.byref(input_blob),
            None,
            None,
            None,
            None,
            1,
            ctypes.byref(output_blob),
        )
    if not success:
        raise ctypes.WinError(ctypes.get_last_error())

    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        kernel32.LocalFree(output_blob.pbData)


def load_api_key() -> str:
    try:
        protected = API_KEY_PATH.read_bytes()
    except FileNotFoundError:
        return ""
    try:
        return _transform_api_key(protected, protect=False).decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("La API key protegida no contiene texto UTF-8 válido.") from error


def save_api_key(api_key: str) -> None:
    if not isinstance(api_key, str) or not api_key:
        raise ValueError("La API key no puede estar vacía.")
    protected = _transform_api_key(api_key.encode("utf-8"), protect=True)
    API_KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = API_KEY_PATH.with_suffix(".dpapi.tmp")
    temporary.write_bytes(protected)
    temporary.replace(API_KEY_PATH)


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
