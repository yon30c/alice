""""GPU-only remote speech services for Alice Gateway.

Phonon stays resident on CUDA for synthesis; Whisper loads lazily from local
assets. Audio inference never falls back to CPU.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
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


def try_acquire_gpu_slot() -> bool:
    """Reserve the shared GPU slot for a short background inference."""
    return _gpu_gate.acquire(blocking=False)


def release_gpu_slot() -> None:
    """Release a GPU slot previously acquired with try_acquire_gpu_slot."""
    _gpu_gate.release()
_whisper: Any | None = None
_phonon: Any | None = None
_phonon_model_lock = threading.Lock()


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


def _load_phonon() -> Any:
    """Load one persistent Phonon instance on CUDA."""
    global _phonon
    if _phonon is not None:
        return _phonon

    with _phonon_model_lock:
        if _phonon is not None:
            return _phonon

        phonon_hf_home = os.getenv("ALICE_PHONON_HF_HOME", "").strip()
        if phonon_hf_home:
            os.environ["HF_HOME"] = str(Path(phonon_hf_home).expanduser())
        # Phonon must use the assets already cached on this machine.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"

        try:
            import ptts
        except ImportError as error:
            raise RuntimeError("The persistent Phonon Python binding is unavailable.") from error

        ptts.set_num_threads(max(1, int(os.getenv("ALICE_PHONON_THREADS", "4"))))
        model = ptts.TTS(
            model=PHONON_MODEL,
            device="cuda",
            lang="es",
            voice_catalog=PHONON_VOICE_CATALOG,
        )
        device = str(model.device)
        if "cuda" not in device.lower():
            raise RuntimeError(f"Phonon did not initialize on CUDA (reported device: {device}).")
        _phonon = model
        logger.info(
            "Alice Phonon initialized on %s (model=%s, sample_rate=%s).",
            device,
            PHONON_MODEL,
            model.sample_rate,
        )
        return model


def _synthesize_phonon_sync(text: str, voice: str) -> bytes:
    """Generate PCM16 with the resident model; the stream closes but the model stays loaded."""
    import numpy as np

    model = _load_phonon()
    chunks: list[Any] = []
    total_samples = 0
    with model.stream(text, voice=voice) as stream:
        for chunk in stream:
            samples = np.asarray(chunk, dtype=np.float32).reshape(-1)
            total_samples += samples.size
            if total_samples * 2 > MAX_TTS_OUTPUT_BYTES:
                raise RuntimeError("Phonon output exceeds the configured size limit.")
            chunks.append(samples)

    if not chunks:
        raise RuntimeError("Phonon returned an empty audio stream.")
    samples = np.concatenate(chunks)
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    if not pcm or len(pcm) > MAX_TTS_OUTPUT_BYTES:
        raise RuntimeError("Phonon PCM output is empty or too large.")
    return pcm


async def _synthesize_phonon(text: str, voice: str, request: Request | None) -> bytes:
    worker = asyncio.create_task(
        asyncio.to_thread(_synthesize_phonon_sync, text, voice)
    )
    try:
        async with asyncio.timeout(PHONON_TIMEOUT_SECONDS):
            while not worker.done():
                if request is not None and await request.is_disconnected():
                    raise asyncio.CancelledError
                try:
                    await asyncio.wait_for(asyncio.shield(worker), timeout=0.1)
                except asyncio.TimeoutError:
                    pass
            return worker.result()
    except BaseException:
        # Python cannot stop a running worker thread. Keep the GPU reserved until
        # generation has actually finished, even if the client disconnects or times out.
        if not worker.done():
            await asyncio.shield(worker)
        raise


async def initialize_audio_runtime() -> None:
    """Load Phonon during Alice startup so its model remains resident on the GPU."""
    await asyncio.to_thread(_load_phonon)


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
    """Release the resident Phonon and lazy STT model references at shutdown."""
    global _whisper, _phonon
    _whisper = None
    _phonon = None


router = _router
