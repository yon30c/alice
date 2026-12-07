"""Only non-secret preferences are persisted."""
import json
from pathlib import Path
from .core import AssistantError, normalize_ollama_url

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {"provider": "ollama", "model": "gpt-5-mini", "local_model": "gemma4:e2b",
            "sarcasm": "Moderado", "topmost": False, "avatar": "assets/bender.png", "avatar_mode": "abstract", "voice_enabled": True,
            "microphone": None, "voice_style": "Canalla grave", "voice_speed": 1.15, "core_style": "resonancia",
            "ollama_url": "http://10.0.0.81:11434", "memory_enabled": True, "agenda_notifications": True, "auto_learning": True}


def load_settings():
    try:
        raw = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return dict(DEFAULTS)
        result = dict(DEFAULTS)
        for key in ("model", "local_model", "avatar"):
            if isinstance(raw.get(key), str) and raw[key].strip():
                result[key] = raw[key].strip()
        if raw.get("provider") in ("ollama", "openai"):
            result["provider"] = raw["provider"]
        if raw.get("avatar_mode") in ("abstract", "image"):
            result["avatar_mode"] = raw["avatar_mode"]
        if raw.get("core_style") in ("resonancia", "canalla", "umbral"):
            result["core_style"] = raw["core_style"]
        if raw.get("sarcasm") in ("Suave", "Moderado", "Alto"):
            result["sarcasm"] = raw["sarcasm"]
        if isinstance(raw.get("topmost"), bool):
            result["topmost"] = raw["topmost"]
        if isinstance(raw.get("voice_enabled"), bool):
            result["voice_enabled"] = raw["voice_enabled"]
        if isinstance(raw.get("memory_enabled"), bool):
            result["memory_enabled"] = raw["memory_enabled"]
        if isinstance(raw.get('auto_learning'), bool):
            result['auto_learning'] = raw['auto_learning']
        if isinstance(raw.get("agenda_notifications"), bool):
            result["agenda_notifications"] = raw["agenda_notifications"]
        if isinstance(raw.get("microphone"), str) and raw["microphone"].strip():
            result["microphone"] = raw["microphone"].strip()
        if raw.get("voice_style") in ("Natural", "Robot grave", "Canalla grave"):
            result["voice_style"] = raw["voice_style"]
        if type(raw.get("voice_speed")) in (int, float) and .9 <= raw["voice_speed"] <= 1.35:
            result["voice_speed"] = float(raw["voice_speed"])
        if isinstance(raw.get("ollama_url"), str):
            try:
                result["ollama_url"] = normalize_ollama_url(raw["ollama_url"])
            except AssistantError:
                pass
        return result
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(settings):
    # An explicit allowlist prevents accidental credential persistence.
    safe = {key: settings[key] for key in DEFAULTS}
    target = ROOT / "settings.json"
    temporary = ROOT / "settings.json.tmp"
    temporary.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)


def instructions(sarcasm):
    base = (ROOT / "personality.txt").read_text(encoding="utf-8")
    return base + "\nIntensidad de humor elegida por el usuario: " + sarcasm + "."
