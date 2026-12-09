"""GPU-only remote speech services for Alice Gateway.

Models are loaded lazily from local assets. This module never downloads weights
and never falls back to CPU.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import threading
import wave
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from alice.tts_text import prepare_tts_text, split_sentences

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = int(os.getenv("ALICE_STT_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
MAX_AUDIO_SECONDS = float(os.getenv("ALICE_STT_MAX_SECONDS", "60"))
MAX_TTS_CHARACTERS = int(os.getenv("ALICE_TTS_MAX_CHARACTERS", "4000"))
STT_MODEL_PATH = os.getenv("ALICE_WHISPER_MODEL_PATH", "").strip()
PHONON_BINARY = os.getenv(
    "ALICE_PHONON_BIN",
    "/srv/alice/tmp/src/phonon-cuda-compat/target/release/ptts",
).strip()
PHONON_MODEL = os.getenv("ALICE_PHONON_MODEL", "hf://gradium/phonon-40m-es").strip()
PHONON_VOICE_CATALOG = os.getenv(
    "ALICE_PHONON_VOICE_CATALOG",
    "hf://gradium/phonon-voices@da6c9ec0d47be8df5c87c730a3aa97187f3229c3",
).strip()
PHONON_DEFAULT_VOICE = os.getenv("ALICE_PHONON_DEFAULT_VOICE", "evfxKSxpDIhmsNoq").strip()
PHONON_TIMEOUT_SECONDS = float(os.getenv("ALICE_PHONON_TIMEOUT_SECONDS", "120"))
MAX_TTS_OUTPUT_BYTES = int(os.getenv("ALICE_TTS_MAX_OUTPUT_BYTES", str(64 * 1024 * 1024)))
PHONON_VOICES = {
    "evfxKSxpDIhmsNoq": "Danae",
    "s58clrg2fe0MO7Y-": "Regina",
    "Sx8m6WdXBG06zwZT": "Rebeca",
    "u2UscyAnHilpiwmf": "Alba",
    "4701YgRXjkBcg6sL": "Alicia",
}
STT_LANGUAGE_DEFAULT = os.getenv("ALICE_STT_LANGUAGE", "es")

_router = APIRouter()
_model_lock = threading.Lock()
_gpu_gate = threading.BoundedSemaphore(1)
_whisper: Any | None = None


class SpeechRequest(BaseModel):
    input: str = Field(min_length=1, max_length=MAX_TTS_CHARACTERS)
    voice: str | None = Field(default=None, min_length=1, max_length=80)


def _service_unavailable(message: str = "Alice voice service is unavailable.") -> HTTPException:
    return HTTPException(status_code=503, detail=message)


def _ensure_cuda() -> Any:
    try:
        import torch
    except ImportError as error:
        raise RuntimeError("The optional GPU STT dependencies are not installed.") from error
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable; voice inference requires the GPU.")
    return torch


def _load_whisper() -> Any:
    global _whisper
    if _whisper is not None:
        return _whisper
    with _model_lock:
        if _whisper is not None:
            return _whisper
        _ensure_cuda()
        if not STT_MODEL_PATH:
            raise RuntimeError("ALICE_WHISPER_MODEL_PATH is not configured.")
        model_path = Path(STT_MODEL_PATH).expanduser()
        if not model_path.is_dir():
            raise RuntimeError("The configured local Whisper model directory is missing.")
        from faster_whisper import WhisperModel

        _whisper = WhisperModel(
            str(model_path),
            device="cuda",
            compute_type="float16",
            local_files_only=True,
        )
        logger.info("Alice faster-whisper initialized on CUDA from configured local assets.")
        return _whisper


def _decode_audio(payload: bytes) -> tuple[Any, float]:
    """Decode WAV or compressed Telegram audio into mono float32 at 16 kHz."""
    if not payload or len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("Audio upload is empty or exceeds the configured size limit.")
    try:
        import av
        import numpy as np

        container = av.open(BytesIO(payload), mode="r")
        stream = next((item for item in container.streams if item.type == "audio"), None)
        if stream is None:
            raise ValueError("The uploaded file contains no audio stream.")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        samples: list[Any] = []
        total_samples = 0
        for frame in container.decode(stream):
            for converted in resampler.resample(frame):
                chunk = converted.to_ndarray().reshape(-1)
                total_samples += len(chunk)
                if total_samples > int(MAX_AUDIO_SECONDS * 16000):
                    raise ValueError("Audio duration exceeds the configured limit.")
                samples.append(chunk.astype(np.float32) / 32768.0)
        for converted in resampler.resample(None):
            chunk = converted.to_ndarray().reshape(-1)
            total_samples += len(chunk)
            if total_samples > int(MAX_AUDIO_SECONDS * 16000):
                raise ValueError("Audio duration exceeds the configured limit.")
            samples.append(chunk.astype(np.float32) / 32768.0)
        container.close()
        if not samples:
            raise ValueError("The audio recording contains no decodable samples.")
        audio = np.concatenate(samples)
        return audio, len(audio) / 16000.0
    except ImportError as error:
        raise RuntimeError("The voice audio decoder dependency is unavailable.") from error
    except av.error.FFmpegError as error:
        raise ValueError("The uploaded audio could not be decoded.") from error

def _transcribe(payload: bytes, language: str) -> dict[str, Any]:
    audio, duration = _decode_audio(payload)
    model = _load_whisper()
    segments, info = model.transcribe(
        audio,
        language=language,
        beam_size=5,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    text = " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()
    return {
        "text": text,
        "language": getattr(info, "language", language),
        "duration_seconds": round(duration, 3),
    }


@_router.post("/v1/audio/transcriptions")
async def transcribe_audio(request: Request) -> dict[str, Any]:
    try:
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > MAX_UPLOAD_BYTES + 65536:
            raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
        async with request.form(max_files=1, max_fields=1, max_part_size=MAX_UPLOAD_BYTES) as form:
            uploaded = form.get("file")
            if uploaded is None or not hasattr(uploaded, "read"):
                raise HTTPException(status_code=422, detail="An audio file field is required.")
            payload = await uploaded.read(MAX_UPLOAD_BYTES + 1)
            language = str(form.get("language") or STT_LANGUAGE_DEFAULT).strip().lower()
        if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", language):
            raise HTTPException(status_code=422, detail="Invalid language hint.")
        if len(payload) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
        if not _gpu_gate.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="Alice GPU voice capacity is busy; retry shortly.")
        worker = asyncio.create_task(asyncio.to_thread(_transcribe, payload, language))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            # Keep the GPU slot reserved until the non-cancellable worker exits.
            await asyncio.shield(worker)
            raise
        finally:
            _gpu_gate.release()
    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        logger.warning("Alice STT request failed (%s).", type(error).__name__)
        raise _service_unavailable("Speech recognition is not ready on the GPU.") from error


async def _stop_phonon_process(
    process: asyncio.subprocess.Process,
    communication: asyncio.Task,
) -> None:
    if process.returncode is None:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
    if not communication.done():
        try:
            await asyncio.wait_for(communication, timeout=2.0)
        except asyncio.TimeoutError:
            communication.cancel()


async def _synthesize_phonon(text: str, voice: str, request: Request | None) -> bytes:
    binary = Path(PHONON_BINARY).expanduser()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError("The configured Phonon executable is missing or not executable.")

    with tempfile.TemporaryDirectory(prefix="alice-phonon-") as temporary_dir:
        output = Path(temporary_dir) / "speech.wav"
        environment = os.environ.copy()
        phonon_hf_home = os.getenv("ALICE_PHONON_HF_HOME", "").strip()
        if phonon_hf_home:
            environment["HF_HOME"] = str(Path(phonon_hf_home).expanduser())
        environment["HF_HUB_OFFLINE"] = "1"
        environment["TRANSFORMERS_OFFLINE"] = "1"
        process = await asyncio.create_subprocess_exec(
            str(binary),
            "--model", PHONON_MODEL,
            "--voice", voice,
            "--voice-catalog", PHONON_VOICE_CATALOG,
            "--lang", "es",
            "--device", "cuda",
            "--output", str(output),
            text,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
        )
        communication = asyncio.create_task(process.communicate())
        try:
            async with asyncio.timeout(PHONON_TIMEOUT_SECONDS):
                while not communication.done():
                    if request is not None and await request.is_disconnected():
                        raise asyncio.CancelledError
                    try:
                        await asyncio.wait_for(asyncio.shield(communication), timeout=0.1)
                    except asyncio.TimeoutError:
                        pass
                _stdout, stderr = communication.result()
        except (asyncio.CancelledError, asyncio.TimeoutError):
            await _stop_phonon_process(process, communication)
            raise

        if process.returncode != 0:
            diagnostic = stderr.decode("utf-8", errors="replace").strip()
            if diagnostic:
                # Keep diagnostics bounded; never log the child environment or credentials.
                diagnostic = re.sub(r"\s+", " ", diagnostic)[-2000:]
                logger.warning(
                    "Phonon exited with status %s; stderr: %s",
                    process.returncode,
                    diagnostic,
                )
            else:
                logger.warning("Phonon exited with status %s without stderr output.", process.returncode)
            raise RuntimeError("Phonon synthesis failed.")
        if not output.is_file() or output.stat().st_size > MAX_TTS_OUTPUT_BYTES:
            raise RuntimeError("Phonon output is missing or exceeds the configured size limit.")

        try:
            with wave.open(str(output), "rb") as wav:
                if (wav.getcomptype() != "NONE" or wav.getnchannels() != 1
                        or wav.getsampwidth() != 2 or wav.getframerate() != 24000):
                    raise ValueError("Phonon returned an unexpected WAV format.")
                frames = wav.getnframes()
                if frames <= 0:
                    raise ValueError("Phonon returned an empty WAV.")
                pcm = wav.readframes(frames)
        except (wave.Error, EOFError) as error:
            raise ValueError("Phonon returned an invalid WAV file.") from error
        if not pcm or len(pcm) > MAX_TTS_OUTPUT_BYTES:
            raise ValueError("Phonon PCM output is empty or too large.")
        return pcm


def _pcm_chunks(payload: bytes) -> Iterator[bytes]:
    for offset in range(0, len(payload), 8192):
        yield payload[offset:offset + 8192]


@_router.post("/v1/audio/speech")
async def synthesize_speech(body: SpeechRequest, request: Request) -> StreamingResponse:
    voice = body.voice or PHONON_DEFAULT_VOICE
    if voice not in PHONON_VOICES:
        raise HTTPException(status_code=422, detail="Unknown Alice voice selection.")
    spoken_text = prepare_tts_text(body.input)
    if not spoken_text:
        raise HTTPException(status_code=422, detail="The input contains no speakable text.")
    if not _gpu_gate.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Alice GPU voice capacity is busy; retry shortly.")

    try:
        # Complete synthesis before returning a response so Phonon failures can
        # become an HTTP error instead of a truncated stream that already says 200.
        pcm = await _synthesize_phonon(spoken_text, voice, request)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        logger.warning("Phonon synthesis timed out.")
        raise HTTPException(status_code=504, detail="Speech synthesis timed out.") from None
    except Exception as error:
        logger.warning("Phonon synthesis failed (%s).", type(error).__name__)
        raise _service_unavailable("Speech synthesis is not ready on the GPU.") from None
    finally:
        _gpu_gate.release()

    return StreamingResponse(
        _pcm_chunks(pcm),
        media_type="application/octet-stream",
        headers={
            "X-Audio-Encoding": "pcm_s16le",
            "X-Audio-Sample-Rate": "24000",
            "X-Audio-Channels": "1",
            "X-Audio-Length": str(len(pcm)),
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


async def transcribe_telegram_audio(payload: bytes) -> str:
    """Transcribe a bounded Telegram audio payload using the same local GPU STT."""
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("Telegram audio exceeds the configured size limit.")
    if not _gpu_gate.acquire(blocking=False):
        raise RuntimeError("Alice GPU voice capacity is busy; retry shortly.")
    worker = asyncio.create_task(
        asyncio.to_thread(_transcribe, payload, STT_LANGUAGE_DEFAULT)
    )
    try:
        result = await asyncio.shield(worker)
        text = result.get("text", "")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("No speech could be recognized in the Telegram audio.")
        return text.strip()
    except asyncio.CancelledError:
        await asyncio.shield(worker)
        raise
    finally:
        _gpu_gate.release()


def _encode_ogg_opus(pcm: bytes) -> bytes:
    """Encode Phonon PCM16 mono 24 kHz output as Telegram-compatible OGG/Opus."""
    import av
    import numpy as np

    target = BytesIO()
    container = av.open(target, mode="w", format="ogg")
    stream = container.add_stream("libopus", rate=24000)
    stream.layout = "mono"
    samples = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)
    frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
    frame.sample_rate = 24000
    for packet in stream.encode(frame):
        container.mux(packet)
    for packet in stream.encode(None):
        container.mux(packet)
    container.close()
    encoded = target.getvalue()
    if not encoded or len(encoded) > MAX_TTS_OUTPUT_BYTES:
        raise ValueError("Encoded Telegram voice note is empty or too large.")
    return encoded


async def synthesize_telegram_voice(text: str, voice: str | None = None) -> bytes:
    """Generate a Telegram-ready voice note using the existing Phonon CUDA runtime."""
    selected_voice = voice or PHONON_DEFAULT_VOICE
    if selected_voice not in PHONON_VOICES:
        raise ValueError("Unknown Alice voice selection.")
    spoken_text = prepare_tts_text(text)
    if not spoken_text:
        raise ValueError("The response contains no speakable text.")
    if len(spoken_text) > MAX_TTS_CHARACTERS:
        raise ValueError("The response exceeds the configured Telegram speech length limit.")
    if not _gpu_gate.acquire(blocking=False):
        raise RuntimeError("Alice GPU voice capacity is busy; retry shortly.")
    try:
        pcm = await _synthesize_phonon(spoken_text, selected_voice, None)
        return await asyncio.to_thread(_encode_ogg_opus, pcm)
    finally:
        _gpu_gate.release()

def shutdown_audio_runtime() -> None:
    """Release the lazy STT model reference during application shutdown."""
    global _whisper
    _whisper = None


router = _router
