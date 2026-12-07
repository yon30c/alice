"""Windows-only microphone capture and PCM playback for Alice Desktop.

No speech recognition, synthesis, model inference, or persistent audio storage
runs in this package. Audio is held in memory and sent to the Gateway.
"""
from __future__ import annotations

import io
import re
import threading
import time
import wave
from typing import Callable

SAMPLE_RATE = 16000
MAX_SECONDS = 60


class DesktopAudioError(Exception):
    """Safe audio-device error suitable for the UI."""


def list_audio_devices() -> list[dict[str, object]]:
    """Return available Windows audio devices without making audio mandatory."""
    sd = _sounddevice()
    try:
        devices = sd.query_devices()
        return [
            {"index": index, "name": str(device["name"]),
             "input_channels": int(device["max_input_channels"]),
             "output_channels": int(device["max_output_channels"])}
            for index, device in enumerate(devices)
            if int(device["max_input_channels"]) > 0 or int(device["max_output_channels"]) > 0
        ]
    except Exception:
        raise DesktopAudioError("No pude consultar los dispositivos de audio de Windows.") from None


def _sounddevice():
    try:
        import sounddevice as sd
        return sd
    except (ImportError, OSError):
        raise DesktopAudioError(
            "Falta sounddevice. Instala los requisitos opcionales de audio de Alice Desktop."
        ) from None


def record_wav(stop_event: threading.Event, on_started: Callable[[], None] | None = None, device: int | None = None) -> bytes:
    """Capture mono PCM16 at 16 kHz until the PTT button is released."""
    sd = _sounddevice()
    try:
        device = sd.default.device[0] if device is None else device
        if device is None or int(device) < 0:
            raise DesktopAudioError("Windows no tiene un micrófono de entrada predeterminado.")
        sd.check_input_settings(device=device, channels=1, dtype="int16", samplerate=SAMPLE_RATE)
        chunks: list[bytes] = []
        started = time.monotonic()
        with sd.RawInputStream(
            device=device, samplerate=SAMPLE_RATE, channels=1,
            dtype="int16", blocksize=1024,
        ) as stream:
            if on_started:
                on_started()
            while not stop_event.is_set():
                if time.monotonic() - started >= MAX_SECONDS:
                    break
                data, overflowed = stream.read(1024)
                if overflowed:
                    raise DesktopAudioError(
                        "El micrófono perdió audio. Intenta otra vez con una frase más corta."
                    )
                chunks.append(bytes(data))
        pcm = b"".join(chunks)
        if len(pcm) < int(SAMPLE_RATE * 0.25 * 2):
            raise DesktopAudioError("La grabación fue demasiado corta.")
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(pcm)
        return output.getvalue()
    except DesktopAudioError:
        raise
    except Exception:
        raise DesktopAudioError(
            "No pude capturar audio a 16 kHz. Comprueba el micrófono y los permisos de Windows."
        ) from None


def play_pcm(chunks, stop_event: threading.Event, device: int | None = None) -> None:
    """Play streamed mono PCM16LE at 24 kHz; stop promptly when requested."""
    sd = _sounddevice()
    try:
        with sd.RawOutputStream(
            device=device, samplerate=24000, channels=1, dtype="int16", blocksize=2048,
        ) as stream:
            pending = b""
            for chunk in chunks:
                if stop_event.is_set():
                    break
                data = pending + chunk
                usable = len(data) & ~1
                for offset in range(0, usable, 4096):
                    if stop_event.is_set():
                        break
                    stream.write(data[offset:min(offset + 4096, usable)])
                pending = data[usable:]
            if pending and not stop_event.is_set():
                raise DesktopAudioError("La transmisión terminó con una muestra PCM incompleta.")
    except DesktopAudioError:
        raise
    except Exception:
        if not stop_event.is_set():
            raise DesktopAudioError(
                "No pude reproducir el audio. Comprueba el dispositivo de salida de Windows."
            ) from None


def split_speech_text(text: str, limit: int = 3500) -> list[str]:
    """Split long assistant replies at sentence/paragraph boundaries without dropping text."""
    remaining = re.sub(r"\s+", " ", text).strip()
    parts: list[str] = []
    while len(remaining) > limit:
        boundary = max(
            remaining.rfind(". ", 0, limit),
            remaining.rfind("? ", 0, limit),
            remaining.rfind("! ", 0, limit),
            remaining.rfind("; ", 0, limit),
            remaining.rfind(", ", 0, limit),
            remaining.rfind(" ", 0, limit),
        )
        if boundary < limit // 2:
            boundary = limit
        else:
            boundary += 1
        part = remaining[:boundary].strip()
        if part:
            parts.append(part)
        remaining = remaining[boundary:].strip()
    if remaining:
        parts.append(remaining)
    return parts
