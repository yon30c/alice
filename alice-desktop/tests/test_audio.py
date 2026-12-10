import io
import struct
import sys
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alice_desktop import audio


def pcm_frame(sample: int) -> bytes:
    return struct.pack("<h", sample) * audio.FRAME_SIZE


class FakeInputStream:
    def __init__(
        self,
        frames: list[bytes],
        stop_event: threading.Event | None = None,
        stop_after: int | None = None,
    ):
        self.frames = iter(frames)
        self.stop_event = stop_event
        self.stop_after = stop_after
        self.read_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, _frame_size: int) -> tuple[bytes, bool]:
        frame = next(self.frames)
        self.read_count += 1
        if self.stop_event is not None and self.read_count == self.stop_after:
            self.stop_event.set()
        return frame, False


class FakeSoundDevice:
    def __init__(self, stream: FakeInputStream):
        self.default = SimpleNamespace(device=(0, None))
        self.stream = stream

    def check_input_settings(self, **_kwargs) -> None:
        pass

    def RawInputStream(self, **_kwargs) -> FakeInputStream:
        return self.stream


class AudioCaptureTests(unittest.TestCase):
    def capture(self, frames: list[bytes], **kwargs) -> bytes:
        fake_audio = FakeSoundDevice(FakeInputStream(frames))
        with patch.object(audio, "_sounddevice", return_value=fake_audio):
            return audio.record_wav(threading.Event(), device=0, **kwargs)

    def wav_frame_count(self, wav_bytes: bytes) -> int:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            return wav.getnframes()

    def test_silence_pause_ends_capture_only_after_detected_speech(self):
        frames = (
            [pcm_frame(0)] * 5
            + [pcm_frame(2000)] * 6
            + [pcm_frame(0)] * 10
            + [pcm_frame(2000)] * 2
            + [pcm_frame(0)] * 20
        )

        result = self.capture(
            frames, silence_timeout_seconds=audio.SILENCE_TIMEOUT_SECONDS
        )

        self.assertEqual(self.wav_frame_count(result), 38 * audio.FRAME_SIZE)

    def test_no_speech_times_out_without_returning_silence_as_a_message(self):
        class FakeClock:
            current = 0.0

            def monotonic(self):
                self.current += 0.1
                return self.current

        fake_clock = FakeClock()
        fake_audio = FakeSoundDevice(
            FakeInputStream([pcm_frame(0)] * 200)
        )
        with (
            patch.object(audio, "_sounddevice", return_value=fake_audio),
            patch.object(audio.time, "monotonic", side_effect=fake_clock.monotonic),
        ):
            with self.assertRaisesRegex(audio.DesktopAudioError, "No detecté voz"):
                audio.record_wav(
                    threading.Event(),
                    device=0,
                    silence_timeout_seconds=audio.SILENCE_TIMEOUT_SECONDS,
                )

    def test_capture_without_pause_detection_still_stops_on_stop_event(self):
        stop_event = threading.Event()
        fake_audio = FakeSoundDevice(
            FakeInputStream([pcm_frame(0)] * 5, stop_event, stop_after=5)
        )
        with patch.object(audio, "_sounddevice", return_value=fake_audio):
            result = audio.record_wav(stop_event, device=0)

        self.assertEqual(self.wav_frame_count(result), 5 * audio.FRAME_SIZE)

    def test_continuous_listener_delivers_multiple_utterances(self):
        stop_event = threading.Event()
        frames = (
            [pcm_frame(0)] * 5
            + [pcm_frame(2000)] * 5
            + [pcm_frame(0)] * 19
            + [pcm_frame(2000)] * 5
            + [pcm_frame(0)] * 19
        )
        fake_audio = FakeSoundDevice(
            FakeInputStream(frames, stop_event, stop_after=len(frames))
        )
        started = []
        utterances = []

        with patch.object(audio, "_sounddevice", return_value=fake_audio):
            audio.listen_for_utterances(
                stop_event,
                lambda: started.append(True),
                utterances.append,
                device=0,
            )

        self.assertEqual(len(started), 2)
        self.assertEqual(len(utterances), 2)
        self.assertTrue(all(self.wav_frame_count(wav_bytes) > 0 for wav_bytes in utterances))


if __name__ == "__main__":
    unittest.main()
