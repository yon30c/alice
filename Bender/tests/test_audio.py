import threading
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import patch

from bender.audio import AudioError, Microphone, PiperSpeaker, Recording, RobotEffect, enable_vendor, spoken_text


class AudioTests(unittest.TestCase):
    def test_next_sentence_is_prepared_while_current_sentence_is_consumed(self):
        speaker = PiperSpeaker()
        prepared = threading.Event()
        def chunks(text):
            yield "primera"
            prepared.set()
            yield "segunda"
        with patch.object(speaker, "chunks", side_effect=chunks):
            stream = speaker.prefetched_chunks("prueba", threading.Event())
            self.assertEqual(next(stream), "primera")
            self.assertTrue(prepared.wait(1))
            self.assertEqual(list(stream), ["segunda"])

    def test_prefetch_preserves_synthesis_errors(self):
        speaker = PiperSpeaker()
        def chunks(text):
            yield "primera"
            raise AudioError("Fallo de síntesis")
        with patch.object(speaker, "chunks", side_effect=chunks):
            stream = speaker.prefetched_chunks("prueba", threading.Event())
            self.assertEqual(next(stream), "primera")
            with self.assertRaisesRegex(AudioError, "Fallo de síntesis"):
                next(stream)

    def test_robot_effect_lowers_pitch_without_clipping(self):
        enable_vendor()
        import numpy as np
        rate = 16000
        samples = (np.sin(2 * np.pi * 440 * np.arange(8000) / rate) * 16000).astype("int16")
        output = np.frombuffer(RobotEffect().process(samples.tobytes(), rate, 1), dtype="int16")
        self.assertGreater(len(output), len(samples))
        peak = np.fft.rfftfreq(len(output), 1 / rate)[np.argmax(abs(np.fft.rfft(output)))]
        self.assertLess(abs(peak - 440 * .86), 5)
        self.assertLessEqual(int(np.max(abs(output.astype("int32")))), 32767)

    def test_robot_effect_does_not_add_sound_to_silence(self):
        effect = RobotEffect()
        result = effect.process(b"\0\0" * 800, 16000, 1)
        self.assertTrue(all(value == 0 for value in result))

    def test_canalla_is_deeper_and_preserves_silent_pauses(self):
        enable_vendor()
        import numpy as np
        rate = 16000
        samples = (np.sin(2 * np.pi * 440 * np.arange(8000) / rate) * 16000).astype("int16")
        effect = RobotEffect("Canalla grave")
        output = np.frombuffer(effect.process(samples.tobytes(), rate, 1), dtype="int16")
        peak = np.fft.rfftfreq(len(output), 1 / rate)[np.argmax(abs(np.fft.rfft(output)))]
        self.assertLess(abs(peak - 440 * .79), 5)
        self.assertLess(int(np.max(abs(output.astype("int32")))), 32000)
        self.assertTrue(all(value == 0 for value in effect.process(b"\0\0" * 800, rate, 1)))

    def test_recording_wav_is_in_memory_and_preserves_format(self):
        recording = Recording(b"\x01\x00" * 16000, 16000)
        with wave.open(recording.wav(), "rb") as audio:
            self.assertEqual(audio.getframerate(), 16000)
            self.assertEqual(audio.getnchannels(), 1)
            self.assertEqual(audio.getnframes(), 16000)
            self.assertEqual(audio.readframes(16000), recording.pcm)

    @patch("bender.audio.sounddevice")
    def test_recording_stops_at_hard_limit(self, device):
        device.return_value.default.device = (0, 1)
        def stream(**kwargs):
            class Stream:
                def __enter__(self):
                    kwargs["callback"](b"\x01\x00" * 32000, 32000, None, False)
                    return self
                def __exit__(self, *args):
                    pass
            return Stream()
        device.return_value.RawInputStream.side_effect = stream
        started = []
        result = Microphone().record(threading.Event(), lambda: started.append(True), max_seconds=1)
        self.assertEqual(len(result.pcm), 16000 * 2)
        self.assertEqual(started, [True])

    @patch("bender.audio.sounddevice")
    def test_missing_default_does_not_open_microphone(self, device):
        device.return_value.default.device = (-1, 1)
        with self.assertRaisesRegex(AudioError, "selecciona"):
            Microphone().record(threading.Event(), lambda: None)
        device.return_value.RawInputStream.assert_not_called()

    @patch("bender.audio.available_microphones", return_value=[{"id": 3, "label": "Realtek"}])
    @patch("bender.audio.sounddevice")
    def test_selected_device_uses_native_rate_when_16k_is_unsupported(self, device, available):
        device.return_value.check_input_settings.side_effect = ValueError("unsupported rate")
        device.return_value.query_devices.return_value = {"default_samplerate": 44100}
        def stream(**kwargs):
            class Stream:
                def __enter__(self):
                    kwargs["callback"](b"\x01\x00" * 50000, 50000, None, False)
                    return self
                def __exit__(self, *args):
                    pass
            return Stream()
        device.return_value.RawInputStream.side_effect = stream
        recording = Microphone("Realtek").record(threading.Event(), lambda: None, max_seconds=1)
        self.assertEqual(recording.sample_rate, 44100)
        self.assertEqual(len(recording.pcm), 44100 * 2)
        self.assertEqual(device.return_value.RawInputStream.call_args.kwargs["device"], 3)

    def test_spoken_text_skips_code_and_preserves_readable_link_label(self):
        text = spoken_text("**Hola** [documentación](https://example.com) ```python\nsecret=123\n``` fin")
        self.assertNotIn("secret=123", text)
        self.assertNotIn("https://", text)
        self.assertIn("documentación", text)
        self.assertLess(len(spoken_text("palabra " * 1000)), 1300)

    @patch("bender.audio.sounddevice")
    def test_stop_before_playback_never_opens_output(self, device):
        speaker = PiperSpeaker()
        stop = threading.Event()
        stop.set()
        chunk = SimpleNamespace(sample_rate=22050, sample_channels=1, audio_int16_bytes=b"\x01\x00" * 100)
        with patch.object(speaker, "chunks", return_value=iter([chunk])):
            speaker.speak("Hola", stop, lambda: self.fail("No debe iniciarse reproducción"))
        device.return_value.RawOutputStream.assert_not_called()

    @patch("bender.audio.sounddevice")
    def test_playback_stop_aborts_output(self, device):
        speaker = PiperSpeaker()
        stop = threading.Event()
        output = device.return_value.RawOutputStream.return_value
        output.write.side_effect = lambda data: stop.set()
        chunk = SimpleNamespace(sample_rate=16000, sample_channels=1, audio_int16_bytes=b"\x01\x00" * 16000)
        with patch.object(speaker, "chunks", return_value=iter([chunk])):
            speaker.speak("Hola", stop, lambda: None)
        self.assertEqual(output.write.call_count, 1)
        output.abort.assert_called_once()
        output.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
