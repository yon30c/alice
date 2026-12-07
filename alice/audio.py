"""GPU-only remote speech services for Alice Gateway.

Models are loaded lazily from local assets. This module never downloads weights
and never falls back to CPU.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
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
KOKORO_REPO_ID = os.getenv("ALICE_KOKORO_REPO_ID", "hexgrad/Kokoro-82M")
KOKORO_DEFAULT_VOICE = os.getenv("ALICE_KOKORO_VOICE", "ef_dora")
STT_LANGUAGE_DEFAULT = os.getenv("ALICE_STT_LANGUAGE", "es")

_router = APIRouter()
_model_lock = threading.Lock()
_gpu_gate = threading.BoundedSemaphore(1)
_whisper: Any | None = None
_kokoro: Any | None = None
_numpy: Any | None = None


class SpeechRequest(BaseModel):
    input: str = Field(min_length=1, max_length=MAX_TTS_CHARACTERS)
    voice: str | None = Field(default=None, min_length=1, max_length=80)


def _service_unavailable(message: str = "Alice voice service is unavailable.") -> HTTPException:
    return HTTPException(status_code=503, detail=message)


def _ensure_cuda() -> Any:
    global _numpy
    try:
        import torch
        import numpy
    except ImportError as error:
        raise RuntimeError("The optional GPU voice dependencies are not installed.") from error
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable; voice inference requires the GPU.")
    _numpy = numpy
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


def _load_kokoro() -> Any:
    global _kokoro
    if _kokoro is not None:
        return _kokoro
    with _model_lock:
        if _kokoro is not None:
            return _kokoro
        _ensure_cuda()
        # Offline flags are set before importing libraries that may consult HF Hub.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        from kokoro import KPipeline

        _kokoro = KPipeline(lang_code="e", repo_id=KOKORO_REPO_ID, device="cuda")
        logger.info("Alice Kokoro Spanish pipeline initialized on CUDA (voice=%s).", KOKORO_DEFAULT_VOICE)
        return _kokoro


def _decode_wav(payload: bytes) -> tuple[Any, float]:
    if not payload or len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("Audio upload is empty or exceeds the configured size limit.")
    try:
        with wave.open(BytesIO(payload), "rb") as wav:
            if wav.getcomptype() != "NONE" or wav.getsampwidth() != 2:
                raise ValueError("Only uncompressed PCM16 WAV audio is supported.")
            channels = wav.getnchannels()
            rate = wav.getframerate()
            frames = wav.getnframes()
            if channels not in (1, 2) or rate < 8000 or rate > 96000:
                raise ValueError("Unsupported WAV channel count or sample rate.")
            duration = frames / float(rate)
            if frames <= 0 or duration > MAX_AUDIO_SECONDS:
                raise ValueError("Audio duration is empty or exceeds the configured limit.")
    except (wave.Error, EOFError) as error:
        raise ValueError("The uploaded file is not a valid PCM16 WAV recording.") from error

    try:
        import av
        import numpy as np

        container = av.open(BytesIO(payload), mode="r", format="wav")
        stream = next((item for item in container.streams if item.type == "audio"), None)
        if stream is None or stream.codec_context.name != "pcm_s16le":
            raise ValueError("Only PCM16 WAV audio is supported.")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        samples: list[Any] = []
        for frame in container.decode(stream):
            for converted in resampler.resample(frame):
                samples.append(converted.to_ndarray().reshape(-1).astype(np.float32) / 32768.0)
        for converted in resampler.resample(None):
            samples.append(converted.to_ndarray().reshape(-1).astype(np.float32) / 32768.0)
        container.close()
        if not samples:
            raise ValueError("The WAV recording contains no decodable audio.")
        audio = np.concatenate(samples)
        normalized_duration = len(audio) / 16000.0
        if normalized_duration > MAX_AUDIO_SECONDS:
            raise ValueError("Audio duration exceeds the configured limit.")
        return audio, normalized_duration
    except ImportError as error:
        raise RuntimeError("The voice audio decoder dependency is unavailable.") from error


def _transcribe(payload: bytes, language: str) -> dict[str, Any]:
    audio, duration = _decode_wav(payload)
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


def _pcm_chunks(chunks: list[str], voice: str) -> Iterator[bytes]:
    import numpy as np

    pipeline = _load_kokoro()
    for chunk in chunks:
        for _, _, audio in pipeline(chunk, voice=voice, speed=1.0):
            if audio is None:
                continue
            if hasattr(audio, "detach"):
                audio = audio.detach().to("cpu").numpy()
            samples = np.asarray(audio, dtype=np.float32)
            pcm = np.clip(samples, -1.0, 1.0)
            yield (pcm * 32767.0).astype("<i2", copy=False).tobytes()


@_router.post("/v1/audio/transcriptions")
async def transcribe_audio(request: Request) -> dict[str, Any]:
    try:
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > MAX_UPLOAD_BYTES + 65536:
            raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
        async with request.form(max_files=1, max_fields=1, max_part_size=MAX_UPLOAD_BYTES) as form:
            uploaded = form.get("file")
            if uploaded is None or not hasattr(uploaded, "read"):
                raise HTTPException(status_code=422, detail="A WAV file field is required.")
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


@_router.post("/v1/audio/speech")
async def synthesize_speech(body: SpeechRequest) -> StreamingResponse:
    voice = body.voice or KOKORO_DEFAULT_VOICE
    if not re.fullmatch(r"[a-z]{2,3}_[a-z0-9_]+", voice):
        raise HTTPException(status_code=422, detail="Invalid Kokoro voice identifier.")

    # Normalize only the TTS copy; the original assistant response stays intact
    # in the conversation transcript and in the desktop UI.
    spoken_text = prepare_tts_text(body.input)
    if not spoken_text:
        raise HTTPException(status_code=422, detail="The input contains no speakable text.")
    chunks = split_sentences(spoken_text)
    if not chunks:
        raise HTTPException(status_code=422, detail="The input contains no speakable text.")

    if not _gpu_gate.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Alice GPU voice capacity is busy; retry shortly.")

    def stream() -> Iterator[bytes]:
        try:
            yield from _pcm_chunks(chunks, voice)
        except Exception as error:
            logger.warning("Alice TTS stream failed (%s).", type(error).__name__)
            # Propagate so the client sees a broken stream, not a false success.
            raise
        finally:
            _gpu_gate.release()

    try:
        pipeline = await asyncio.to_thread(_load_kokoro)
        # Resolve the voice pack before response headers are sent; offline mode
        # makes a missing local pack a clear 503 instead of a broken 200 stream.
        await asyncio.to_thread(pipeline.load_voice, voice)
    except Exception as error:
        _gpu_gate.release()
        logger.warning("Alice Kokoro or voice-pack initialization failed (%s).", type(error).__name__)
        raise _service_unavailable("Speech synthesis or its configured voice is not ready locally.") from error

    return StreamingResponse(
        stream(),
        media_type="application/octet-stream",
        headers={
            "X-Audio-Encoding": "pcm_s16le",
            "X-Audio-Sample-Rate": "24000",
            "X-Audio-Channels": "1",
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


def shutdown_audio_runtime() -> None:
    """Release Python references during application shutdown."""
    global _whisper, _kokoro, _numpy
    _whisper = None
    _kokoro = None
    _numpy = None


router = _router
