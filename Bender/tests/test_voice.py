import unittest
from datetime import datetime
from unittest.mock import patch
from bender.audio import SilenceGate
from bender.voice import hour, interpret, number


class VoiceTests(unittest.TestCase):
    def test_spoken_actions_keep_content_and_normalize_numbers(self):
        cases = {
            'Bender, anota que mi proyecto se llama Faro': 'Crea nota: mi proyecto se llama Faro',
            'Crea una nota para Bender que diga Revisar el micrófono': 'Crea nota para Bender: Revisar el micrófono',
            'Agrega un pendiente que diga Revisar el diseño': 'Crea pendiente: Revisar el diseño',
            'Completa el pendiente número tres': 'Completa pendiente #3',
            'Borra la nota número veintidós': 'Borra nota #22',
            'Olvida el recuerdo número treinta y cinco': 'Olvida #35',
            'Actualiza la nota número tres con el texto Nueva idea': 'Actualiza nota #3: Nueva idea',
        }
        for spoken, command in cases.items():
            with self.subTest(spoken=spoken): self.assertEqual(interpret(spoken), ('command', command))

    def test_spoken_appointments_need_no_keyboard_punctuation(self):
        cases = {
            'Agenda una cita para mañana a las seis y media de la tarde para revisar Bender':
                'Agenda cita mañana a las 18:30: revisar Bender',
            'Agenda una cita para mañana a las 18:30 para el dentista y avísame treinta minutos antes':
                'Agenda cita mañana a las 18:30 avisar 30 min antes: el dentista',
            'Reprograma la cita número tres para mañana a las siete de la tarde':
                'Reprograma cita #3 mañana a las 19:00',
        }
        for spoken, command in cases.items():
            with self.subTest(spoken=spoken): self.assertEqual(interpret(spoken), ('command', command))

    def test_spoken_calendar_dates_and_weekdays(self):
        with patch('bender.voice.now', return_value=datetime(2026, 10, 18).astimezone()):
            self.assertEqual(interpret('Agenda una cita para el veinte de octubre a las nueve de la mañana para el dentista')[1],
                             'Agenda cita 2026-10-20 a las 09:00: el dentista')
            self.assertEqual(interpret('Agenda una cita para el lunes a las diez de la mañana para revisar el diseño')[1],
                             'Agenda cita 2026-10-19 a las 10:00: revisar el diseño')

    def test_ui_voice_controls_are_explicit(self):
        for text, control in [('Abre el chat', 'chat_on'), ('Cierra el chat', 'chat_off'),
                              ('Deja de escuchar', 'pause'), ('Cambia el núcleo a Canalla', 'core:canalla'),
                              ('Habla más rápido', 'faster'), ('Entendido', 'ack_reminders')]:
            self.assertEqual(interpret(text), ('control', control))
        for text in ('No borres la nota tres', '¿Qué significa borra la nota tres?', 'No abras el chat'):
            kind, payload = interpret(text)
            self.assertEqual(kind, 'command')
            self.assertNotIn('#', payload)

    def test_invalid_times_and_identifiers_do_not_become_commands(self):
        for text in ('Completa el pendiente número patata', 'Agenda una cita mañana a las veinticinco para una prueba'):
            with self.assertRaises(ValueError): interpret(text)
        self.assertEqual(hour('doce de la noche'), '00:00')
        self.assertEqual(hour('doce de la tarde'), '12:00')
        self.assertEqual(number('cuarenta y dos'), 42)

    def test_silence_does_not_finish_turn_before_speech(self):
        gate = SilenceGate()
        silence = b'\0\0'*1600
        for _ in range(10): self.assertFalse(gate.feed(silence, 16000))
        self.assertFalse(gate.heard_voice)
        voiced = b'\x00\x20'*1600
        for _ in range(4): self.assertFalse(gate.feed(voiced, 16000))
        self.assertTrue(gate.heard_voice)
        for _ in range(12): self.assertFalse(gate.feed(silence, 16000))
        self.assertTrue(gate.feed(b'\0\0'*3200, 16000))

    def test_no_speech_timeout_and_short_pause_inside_phrase(self):
        gate = SilenceGate(start_timeout=1)
        self.assertTrue(gate.feed(b'\0\0'*16000, 16000))
        self.assertFalse(gate.heard_voice)
        gate = SilenceGate()
        self.assertFalse(gate.feed(b'\x00\x20'*8000, 16000))
        self.assertFalse(gate.feed(b'\0\0'*8000, 16000))
        self.assertFalse(gate.feed(b'\x00\x20'*8000, 16000))
        self.assertAlmostEqual(gate.quiet, 0)


if __name__ == '__main__': unittest.main()
