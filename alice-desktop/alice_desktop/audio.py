"""Windows-only microphone capture and PCM playback for Alice Desktop.

No speech recognition, synthesis, model inference, or persistent audio storage
runs in this package. Audio is held in memory and sent to the Gateway.
"""
from __future__ import annotations

import io
import math
import re
import threading
import time
import wave
from collections import deque
from typing import Callable

SAMPLE_RATE = 16000
MAX_SECONDS = 60
SILENCE_TIMEOUT_SECONDS = 1.2
VOICE_RMS_THRESHOLD = 600
VOICE_START_FRAMES = 3
VOICE_START_TIMEOUT_SECONDS = 10
FRAME_SIZE = 1024
PRE_ROLL_FRAMES = 4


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


def _rms_pcm16(frame: bytes) -> float:
    samples = memoryview(frame).cast("h")
    if not samples:
        return 0.0
    return math.sqrt(sum(sample * sample for sample in samples) / len(samples))


def _encode_wav(pcm: bytes) -> bytes:
    if len(pcm) < int(SAMPLE_RATE * 0.25 * 2):
        raise DesktopAudioError("La grabación fue demasiado corta.")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return output.getvalue()


class _VoiceActivityDetector:
    def __init__(self, silence_timeout_seconds: float):
        self.silence_timeout_seconds = silence_timeout_seconds
        self.reset()

    def reset(self) -> None:
        self.pre_roll: deque[bytes] = deque(maxlen=PRE_ROLL_FRAMES)
        self.chunks: list[bytes] = []
        self.speech_started = False
        self.speech_started_at: float | None = None
        self.voice_start_frames = 0
        self.silence_frames = 0

    def process(self, frame: bytes) -> tuple[bool, bytes | None]:
        rms = _rms_pcm16(frame)
        if not self.speech_started:
            self.pre_roll.append(frame)
            if rms >= VOICE_RMS_THRESHOLD:
                self.voice_start_frames += 1
                if self.voice_start_frames >= VOICE_START_FRAMES:
                    self.speech_started = True
                    self.speech_started_at = time.monotonic()
                    self.chunks.extend(self.pre_roll)
                    self.pre_roll.clear()
                    return True, None
            else:
                self.voice_start_frames = 0
            return False, None

        self.chunks.append(frame)
        if rms >= VOICE_RMS_THRESHOLD:
            self.silence_frames = 0
            return False, None

        self.silence_frames += 1
        silence_duration = self.silence_frames * FRAME_SIZE / SAMPLE_RATE
        if silence_duration >= self.silence_timeout_seconds:
            return False, self.finish()
        return False, None

    def finish(self) -> bytes | None:
        if not self.speech_started:
            return None
        result = _encode_wav(b"".join(self.chunks))
        self.reset()
        return result


def record_wav(
    stop_event: threading.Event,
    on_started: Callable[[], None] | None = None,
    device: int | None = None,
    *,
    silence_timeout_seconds: float | None = None,
) -> bytes:
    """Capture mono PCM16, optionally ending after detected speech and a silence pause."""
    sd = _sounddevice()
    try:
        device = sd.default.device[0] if device is None else device
        if device is None or int(device) < 0:
            raise DesktopAudioError("Windows no tiene un micrófono de entrada predeterminado.")
        sd.check_input_settings(device=device, channels=1, dtype="int16", samplerate=SAMPLE_RATE)
        chunks: list[bytes] = []
        detector = (
            _VoiceActivityDetector(silence_timeout_seconds)
            if silence_timeout_seconds is not None
            else None
        )
        recorded_wav: bytes | None = None
        started = time.monotonic()
        with sd.RawInputStream(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SIZE,
        ) as stream:
            if on_started:
                on_started()
            while not stop_event.is_set():
                elapsed = time.monotonic() - started
                if elapsed >= MAX_SECONDS:
                    break
                data, overflowed = stream.read(FRAME_SIZE)
                if overflowed:
                    raise DesktopAudioError(
                        "El micrófono perdió audio. Intenta otra vez con una frase más corta."
                    )
                frame = bytes(data)
                if detector is None:
                    chunks.append(frame)
                    continue
                _, recorded_wav = detector.process(frame)
                if recorded_wav is not None:
                    break
                if (
                    not detector.speech_started
                    and elapsed >= VOICE_START_TIMEOUT_SECONDS
                ):
                    raise DesktopAudioError(
                        "No detecté voz. Pulsa el botón y habla más cerca del micrófono."
                    )
        if detector is not None and recorded_wav is None:
            if not detector.speech_started:
                raise DesktopAudioError(
                    "No detecté voz. Pulsa el botón y habla más cerca del micrófono."
                )
            recorded_wav = detector.finish()
            if recorded_wav is None:
                raise DesktopAudioError("No detecté voz en la grabación.")
        if detector is not None:
            return recorded_wav
        return _encode_wav(b"".join(chunks))
    except DesktopAudioError:
        raise
    except Exception:
        raise DesktopAudioError(
            "No pude capturar audio a 16 kHz. Comprueba el micrófono y los permisos de Windows."
        ) from None


def listen_for_utterances(
    stop_event: threading.Event,
    on_voice_started: Callable[[], None],
    on_utterance: Callable[[bytes], None],
    device: int | None = None,
) -> None:
    """Keep the microphone open and deliver each speech segment after a pause."""
    sd = _sounddevice()
    try:
        device = sd.default.device[0] if device is None else device
        if device is None or int(device) < 0:
            raise DesktopAudioError("Windows no tiene un micrófono de entrada predeterminado.")
        sd.check_input_settings(device=device, channels=1, dtype="int16", samplerate=SAMPLE_RATE)
        detector = _VoiceActivityDetector(SILENCE_TIMEOUT_SECONDS)
        with sd.RawInputStream(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SIZE,
        ) as stream:
            while not stop_event.is_set():
                data, overflowed = stream.read(FRAME_SIZE)
                if overflowed:
                    raise DesktopAudioError(
                        "El micrófono perdió audio. Comprueba el dispositivo de entrada."
                    )
                speech_started, utterance = detector.process(bytes(data))
                if speech_started:
                    on_voice_started()
                if utterance is not None:
                    on_utterance(utterance)
                    continue
                if (
                    detector.speech_started
                    and detector.speech_started_at is not None
                    and time.monotonic() - detector.speech_started_at >= MAX_SECONDS
                ):
                    utterance = detector.finish()
                    if utterance is not None:
                        on_utterance(utterance)
    except DesktopAudioError:
        raise
    except Exception:
        if not stop_event.is_set():
            raise DesktopAudioError(
                "No pude mantener la captura del micrófono. Comprueba el dispositivo y los permisos de Windows."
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
