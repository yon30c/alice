"""Local microphone, Whisper transcription and Piper speech; no cloud fallback."""
from __future__ import annotations

import io
import logging
import math
import os
import queue
import re
import sys
import threading
import time
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .config import ROOT


class AudioError(Exception):
    pass


class SilenceGate:
    """End an explicitly activated turn after speech followed by silence."""
    def __init__(self, silence_seconds=1.35, start_timeout=12):
        self.silence_seconds = silence_seconds
        self.start_timeout = start_timeout
        self.elapsed = 0.0
        self.quiet = 0.0
        self.voiced = 0.0
        self.heard_voice = False

    def feed(self, pcm, rate):
        samples = array('h', pcm)
        if not samples: return False
        duration = len(samples) / rate
        rms = math.sqrt(sum(value*value for value in samples)/len(samples)) / 32768
        self.elapsed += duration
        if rms >= (.008 if self.heard_voice else .012):
            self.voiced += duration
            self.heard_voice = self.voiced >= .18
            self.quiet = 0
        elif self.heard_voice:
            self.quiet += duration
        return (self.heard_voice and self.quiet >= self.silence_seconds) or (not self.heard_voice and self.elapsed >= self.start_timeout)


def enable_vendor():
    vendor = str(ROOT / "vendor")
    if Path(vendor).is_dir() and vendor not in sys.path:
        sys.path.insert(0, vendor)


def sounddevice():
    enable_vendor()
    try:
        import sounddevice as sd
        return sd
    except (ImportError, OSError):
        raise AudioError("Faltan las bibliotecas de audio. Ejecuta Preparar voz.cmd y vuelve a abrir Bender.") from None


@dataclass
class Recording:
    pcm: bytes
    sample_rate: int

    def wav(self):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(self.sample_rate)
            output.writeframes(self.pcm)
        buffer.seek(0)
        return buffer


class SpeechRecognizer(Protocol):
    def transcribe(self, recording: Recording) -> str: ...


def available_microphones():
    sd = sounddevice()
    try:
        return [{"id": index, "label": re.sub(r"\s+", " ", device["name"]).strip() +
                 " [" + sd.query_hostapis(device["hostapi"])["name"] + "]"}
                for index, device in enumerate(sd.query_devices()) if device["max_input_channels"] > 0]
    except Exception:
        raise AudioError("No pude consultar los micrófonos. Comprueba que estén conectados.") from None


class Microphone:
    def __init__(self, preferred=None):
        self.preferred = preferred

    def resolve_device(self, sd):
        if self.preferred:
            candidates = available_microphones()
            selected = next((item["id"] for item in candidates if item["label"] == self.preferred), None)
            if selected is None:
                raise AudioError("El micrófono elegido no está disponible. Abre Audio y selecciona otro.")
            return selected
        index = sd.default.device[0]
        if index < 0:
            raise AudioError("Windows no tiene un micrófono predeterminado. Abre Audio y selecciona el micrófono que quieras usar.")
        return index

    def record(self, stop: threading.Event, started, max_seconds=20, auto_stop=False) -> Recording:
        sd = sounddevice()
        try:
            device = self.resolve_device(sd)
            # Many Windows devices support 16k directly; otherwise use their native rate.
            rate = 16000
            try:
                sd.check_input_settings(device=device, channels=1, dtype="int16", samplerate=rate)
            except Exception:
                rate = int(sd.query_devices(device)["default_samplerate"])
            limit = rate * max_seconds
            chunks = []
            frames_recorded = 0
            full = threading.Event()
            overflow = threading.Event()
            gate = SilenceGate() if auto_stop else None

            def callback(data, frames, time_info, status):
                nonlocal frames_recorded
                if status:
                    overflow.set()
                count = min(frames, limit - frames_recorded)
                if count > 0:
                    pcm = bytes(data)[:count * 2]
                    chunks.append(pcm)
                    frames_recorded += count
                    if gate is not None and gate.feed(pcm, rate):
                        full.set()
                if frames_recorded >= limit:
                    full.set()

            with sd.RawInputStream(device=device, samplerate=rate, channels=1, dtype="int16", callback=callback):
                started()
                deadline = time.monotonic() + max_seconds + 2
                while not stop.wait(.05) and not full.is_set():
                    if time.monotonic() >= deadline:
                        break
            if overflow.is_set():
                raise AudioError("El micrófono perdió parte del audio. Prueba otra vez con una frase corta.")
            return Recording(b'' if gate is not None and not gate.heard_voice else b"".join(chunks), rate)
        except AudioError:
            raise
        except Exception:
            raise AudioError("No pude abrir el micrófono predeterminado. Comprueba que esté conectado y que Windows permita usarlo en aplicaciones de escritorio.") from None


class WhisperRecognizer:
    def __init__(self):
        self.model = None

    def transcribe(self, recording: Recording) -> str:
        enable_vendor()
        try:
            import numpy as np
            from faster_whisper import WhisperModel
            from faster_whisper.audio import decode_audio
        except (ImportError, OSError):
            raise AudioError("Falta el reconocimiento de voz. Ejecuta Preparar voz.cmd y vuelve a abrir Bender.") from None
        samples = np.frombuffer(recording.pcm, dtype="int16").astype("float32") / 32768
        if samples.size < recording.sample_rate * .35:
            raise AudioError("La grabación fue demasiado corta. Pulsa Hablar y di una frase.")
        if float(np.sqrt(np.mean(samples * samples))) < .002:
            raise AudioError("No detecté voz suficiente. Revisa el micrófono y habla un poco más cerca.")
        path = ROOT / "models" / "whisper-base"
        if not (path / "model.bin").is_file():
            raise AudioError("Falta el modelo de reconocimiento. Ejecuta Preparar voz.cmd primero.")
        started = time.monotonic()
        try:
            if self.model is None:
                self.model = WhisperModel(str(path), device="cpu", compute_type="int8",
                                          cpu_threads=min(4, os.cpu_count() or 2), local_files_only=True)
            audio = decode_audio(recording.wav(), sampling_rate=16000)
            segments, _ = self.model.transcribe(audio, language="es", beam_size=5,
                initial_prompt='Conversación en español con Bender. Crea una nota. Anota que. Añade un pendiente. Agenda una cita. Qué tengo en mi agenda. Cambia el núcleo a Canalla. Pausa la voz.',
                condition_on_previous_text=False, vad_filter=True)
            text = " ".join(segment.text.strip() for segment in segments).strip()
            if not text:
                raise AudioError("No pude entender la frase. Puedes intentarlo de nuevo o escribirla.")
            return text
        except AudioError:
            raise
        except Exception:
            raise AudioError("No pude transcribir el audio. Prueba una frase más corta o usa el chat escrito.") from None
        finally:
            logging.getLogger("bender").info("stage=stt duration=%.2fs", time.monotonic() - started)


def spoken_text(text):
    # Code and link targets are difficult to understand aloud; keep visible text intact.
    text = re.sub(r"```.*?```", " Encontrarás el código en el chat. ", text, flags=re.S)
    text = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " enlace en el chat ", text)
    text = re.sub(r"[*#`_]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 1200:
        text = text[:1200].rsplit(" ", 1)[0] + ". Puedes leer el resto en el chat."
    return text


class RobotEffect:
    """Generic low-pitched metallic timbre, with no actor recordings or cloning."""
    def __init__(self, style="Robot grave"):
        self.frames = 0
        self.style = style

    def process(self, pcm, rate, channels):
        enable_vendor()
        import numpy as np
        audio = np.frombuffer(pcm, dtype="int16").astype("float32").reshape(-1, channels) / 32768
        if not len(audio):
            return pcm
        # Lower pitch while retaining a standard output sample rate.
        canalla = self.style == "Canalla grave"
        positions = np.arange(0, len(audio), .79 if canalla else .86)
        pitched = np.stack([np.interp(positions, np.arange(len(audio)), audio[:, channel])
                            for channel in range(channels)], axis=1)
        times = (np.arange(len(pitched)) + self.frames) / rate
        if canalla:
            # Soft saturation adds grit; slow, shallow modulation adds a growl.
            # Both follow the speech, so pauses remain completely silent.
            growl = (.93 + .07 * np.cos(2 * np.pi * 33 * times))[:, None]
            rough = np.tanh(pitched * 2.1) / np.tanh(2.1)
            signal = (.72 * rough + .28 * pitched) * growl * .88
        else:
            metal = (.84 + .16 * np.cos(2 * np.pi * 90 * times))[:, None]
            signal = np.tanh(pitched * 1.2) / np.tanh(1.2) * metal * .92
        self.frames += len(pitched)
        return (np.clip(signal, -1, 1) * 32767).astype("int16").tobytes()


class PiperSpeaker:
    def __init__(self, style="Natural", speed=1.15):
        self.voice = None
        self.style = style
        self.speed = speed
        self.synthesis_lock = threading.Lock()

    def chunks(self, text):
        enable_vendor()
        try:
            from piper import PiperVoice, SynthesisConfig
        except (ImportError, OSError):
            raise AudioError("Falta el motor de voz. Ejecuta Preparar voz.cmd y vuelve a abrir Bender.") from None
        path = ROOT / "models" / "piper" / "es_MX-ald-medium.onnx"
        if not path.is_file():
            raise AudioError("Falta la voz en español. Ejecuta Preparar voz.cmd primero.")
        try:
            with self.synthesis_lock:
                if self.voice is None:
                    self.voice = PiperVoice.load(str(path))
                speed = min(1.35, max(.9, self.speed))
                length = {"Robot grave": .90, "Canalla grave": .83}.get(self.style, 1.0)
                config = SynthesisConfig(length_scale=length / speed,
                                         noise_scale=.5 if self.style != "Natural" else .667)
                yield from self.voice.synthesize(spoken_text(text), syn_config=config)
        except AudioError:
            raise
        except Exception:
            raise AudioError("No pude generar la voz. La respuesta sigue disponible en el chat.") from None

    def prefetched_chunks(self, text, stop):
        """Prepare at most two sentences ahead while the current one plays."""
        pending = queue.Queue(maxsize=2)
        cancelled = threading.Event()

        def put(item):
            while not stop.is_set() and not cancelled.is_set():
                try:
                    pending.put(item, timeout=.05)
                    return True
                except queue.Full:
                    pass
            return False

        def produce():
            try:
                for chunk in self.chunks(text):
                    if not put(("chunk", chunk)):
                        return
            except Exception as exc:
                put(("error", exc))
            finally:
                put(("done", None))

        if stop.is_set():
            return
        worker = threading.Thread(target=produce, daemon=True)
        worker.start()
        try:
            while not stop.is_set():
                try:
                    kind, value = pending.get(timeout=.05)
                except queue.Empty:
                    continue
                if kind == "done":
                    return
                if kind == "error":
                    raise value
                yield value
        finally:
            cancelled.set()
            worker.join(timeout=.2)

    def speak(self, text, stop: threading.Event, started):
        sd = sounddevice()
        begin = time.monotonic()
        output = None
        effect = RobotEffect(self.style) if self.style in ("Robot grave", "Canalla grave") else None
        try:
            for chunk in self.prefetched_chunks(text, stop):
                if stop.is_set():
                    break
                if output is None:
                    output = sd.RawOutputStream(samplerate=chunk.sample_rate, channels=chunk.sample_channels,
                                                dtype="int16")
                    output.start()
                    started()
                pcm = chunk.audio_int16_bytes
                if effect is not None:
                    pcm = effect.process(pcm, chunk.sample_rate, chunk.sample_channels)
                # Write small blocks so Stop interrupts without playing the whole response.
                block = max(2, math.ceil(chunk.sample_rate * .05) * chunk.sample_channels * 2)
                for offset in range(0, len(pcm), block):
                    if stop.is_set():
                        break
                    output.write(pcm[offset:offset + block])
        except AudioError:
            raise
        except Exception:
            raise AudioError("No pude reproducir la voz. Revisa el dispositivo de salida; la respuesta sigue en el chat.") from None
        finally:
            if output is not None:
                try:
                    if stop.is_set():
                        output.abort()
                    else:
                        output.stop()
                finally:
                    output.close()
            logging.getLogger("bender").info("stage=tts duration=%.2fs", time.monotonic() - begin)
