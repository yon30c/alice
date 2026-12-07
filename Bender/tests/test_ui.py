"""Desktop smoke checks using an injected provider, with zero external requests."""
import time
import gc
from datetime import datetime, timedelta
import tkinter as tk
import unittest
from unittest.mock import patch

from app import BenderApp, paste_into_entry
from bender.core import AssistantError
from bender.config import DEFAULTS
from bender.audio import AudioError, Recording


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Tk variables must be collected by the UI thread, not a test worker.
        gc.collect()
        gc.disable()

    @classmethod
    def tearDownClass(cls):
        gc.collect()
        gc.enable()

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}), \
                patch("app.load_settings", return_value=dict(DEFAULTS, provider="openai", voice_enabled=False, memory_enabled=False, agenda_notifications=False)):
            self.app = BenderApp(self.root)
        self.narration = patch.object(self.app.conversation, 'describe_result', return_value='Jefe, tienes una cita pendiente.')
        self.narration_mock = self.narration.start()

    def tearDown(self):
        self.root.update_idletasks()
        self.app.close()
        self.narration.stop()
        del self.app
        gc.collect()

    def wait_until_idle(self):
        deadline = time.monotonic() + 3
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.busy)

    def wait_until_audio_idle(self):
        deadline = time.monotonic() + 3
        while self.app.audio_phase != "idle" and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertEqual(self.app.audio_phase, "idle")

    def test_startup_and_missing_key_do_not_send_a_request(self):
        self.assertIsNotNone(self.app.avatar_item)
        self.app.input.insert("1.0", "Hola")
        with patch.object(self.app, "open_settings") as settings:
            self.app.send()
            settings.assert_called_once()
        self.assertFalse(self.app.busy)
        self.assertEqual(self.app.conversation.messages, [])

    def test_data_panel_can_pause_and_persist_automatic_learning(self):
        memory = unittest.mock.Mock()
        memory.search.return_value = []
        self.app.memory = memory
        self.app.open_memory()
        window = self.app.memory_window
        self.wait_for_agenda(lambda: str(window.search_button['state']) == 'normal')
        checkboxes = [widget for frame in window.winfo_children() for widget in frame.winfo_children()
                      if isinstance(widget, tk.Checkbutton) and 'Aprender automáticamente' in str(widget['text'])]
        self.assertEqual(len(checkboxes), 1)
        with patch('app.save_settings') as save:
            checkboxes[0].invoke()
        self.assertFalse(self.app.conversation.auto_learning)
        self.assertFalse(save.call_args.args[0]['auto_learning'])

    def test_background_reply_and_error_restore_controls(self):
        self.app.api_key = "mock-session-key"
        with patch.object(self.app.conversation, "ask", return_value="Respuesta de prueba") as ask:
            self.app.input.insert("1.0", "Primer mensaje")
            self.app.send()
            self.wait_until_idle()
            ask.assert_called_once_with("Primer mensaje")
        self.assertIn("Respuesta de prueba", self.app.transcript.get("1.0", "end"))
        with patch.object(self.app.conversation, "ask", side_effect=AssistantError("Sin conexión")):
            self.app.input.insert("1.0", "Reintentar")
            self.app.send()
            self.wait_until_idle()
        self.assertEqual(self.app.input.get("1.0", "end-1c"), "Reintentar")
        self.assertEqual(str(self.app.send_button["state"]), "normal")
        self.assertIn("Sin conexión", self.app.transcript.get("1.0", "end"))

    def test_paste_replaces_selection_and_preserves_mask(self):
        entry = tk.Entry(self.root, show="•")
        entry.insert(0, "anterior")
        entry.selection_range(0, "end")
        with patch.object(entry, "clipboard_get", return_value="  clave-ficticia-de-prueba\r\n"):
            self.assertEqual(paste_into_entry(entry), "break")
        self.assertEqual(entry.get(), "clave-ficticia-de-prueba")
        self.assertEqual(entry.cget("show"), "•")

    def test_paste_error_preserves_existing_value(self):
        entry = tk.Entry(self.root, show="•")
        entry.insert(0, "valor-anterior")
        with patch.object(entry, "clipboard_get", side_effect=tk.TclError("unavailable")), \
                patch("app.messagebox.showinfo") as notice:
            paste_into_entry(entry)
            notice.assert_called_once()
        self.assertEqual(entry.get(), "valor-anterior")

    def test_local_mode_sends_without_api_key(self):
        self.app.settings["provider"] = "ollama"
        self.app.settings["ollama_url"] = "http://127.0.0.1:11434"
        self.app.conversation.provider = self.app.make_provider()
        self.assertEqual(self.app.api_key, "")
        with patch.object(self.app.conversation, "ask", return_value="Hola, humano.") as ask:
            self.app.input.insert("1.0", "Hola local")
            self.app.send()
            self.wait_until_idle()
            ask.assert_called_once_with("Hola local")
        self.assertIn("Hola, humano.", self.app.transcript.get("1.0", "end"))
        self.assertIn("Modo local", self.app.privacy_caption())

    def test_dictation_preserves_draft_without_sending(self):
        self.app.input.insert("1.0", "Borrador")
        with patch.object(self.app.microphone, "record", return_value=Recording(b"", 16000)), \
                patch.object(self.app.recognizer, "transcribe", return_value="Texto dictado"), \
                patch.object(self.app.conversation, "ask") as model:
            self.app.toggle_microphone()
            self.wait_until_audio_idle()
            model.assert_not_called()
        self.assertEqual(self.app.input.get("1.0", "end-1c"), "Borrador\nTexto dictado")
        self.assertEqual(str(self.app.send_button["state"]), "normal")

    def test_microphone_failure_keeps_text_chat_available(self):
        with patch.object(self.app.microphone, "record", side_effect=AudioError("Micrófono no disponible")):
            self.app.toggle_microphone()
            self.wait_until_audio_idle()
        self.assertIn("Micrófono no disponible", self.app.transcript.get("1.0", "end"))
        self.assertEqual(str(self.app.send_button["state"]), "normal")

    def test_reply_triggers_speech_only_when_enabled(self):
        self.app.voice_enabled.set(True)
        with patch.object(self.app.speaker, "speak") as speech:
            self.app.start_speaking("Respuesta ficticia")
            self.wait_until_audio_idle()
            self.assertEqual(speech.call_args.args[0], "Respuesta ficticia")
        self.assertEqual(str(self.app.microphone_button["state"]), "normal")

    def test_memory_panel_lists_server_results_without_model(self):
        memory = unittest.mock.Mock()
        memory.search.return_value = [{"id": 7, "content": "Mi proyecto se llama Faro"}]
        self.app.memory = memory
        self.app.open_memory()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.root.update()
            if "Faro" in self.app.memory_window.results.get("1.0", "end"):
                break
            time.sleep(.01)
        self.assertIn("#7", self.app.memory_window.results.get("1.0", "end"))
        memory.search.assert_called_once_with("", 100)

    def test_data_panel_switches_to_tasks_and_shows_failures(self):
        memory = unittest.mock.Mock()
        memory.search.return_value = []
        memory.organizer_list.return_value = {'items': [{'id': 9, 'project': 'Bender', 'content': 'Revisar audio'}], 'total': 1}
        self.app.memory = memory
        self.app.open_memory()
        window = self.app.memory_window
        def wait_for(value):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                self.root.update()
                if value in window.results.get('1.0', 'end'): return
                time.sleep(.01)
            self.fail('El panel no mostró ' + value)
        wait_for('No encontré')
        window.section.set('Pendientes')
        window.section.event_generate('<<ComboboxSelected>>')
        wait_for('Revisar audio')
        self.assertIn('#9 [Bender]', window.results.get('1.0', 'end'))
        memory.organizer_list.assert_called_with('pendiente', '', False)
        from bender.memory import MemoryError
        memory.organizer_list.side_effect = MemoryError('Servidor sin conexión')
        window.search_button.invoke()
        wait_for('Servidor sin conexión')
        self.assertEqual(str(window.search_button['state']), 'normal')

    def wait_for_agenda(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.root.update()
            if predicate(): return
            time.sleep(.01)
        self.fail('La agenda no terminó la operación esperada.')

    def test_calendar_creates_and_lists_selected_day_without_model(self):
        memory = unittest.mock.Mock()
        memory.agenda_list.return_value = {'items': [], 'total': 0}
        self.app.memory = memory
        self.app.agenda.open()
        window = self.app.agenda.window
        self.wait_for_agenda(lambda: '0 cita(s)' in window.notice.get())
        tomorrow = datetime.now().date() + timedelta(days=1)
        window.choose(tomorrow)
        self.wait_for_agenda(lambda: '0 cita(s)' in window.notice.get())
        starts = int(datetime.combine(tomorrow, datetime.strptime('09:00', '%H:%M').time()).astimezone().timestamp())
        row = {'id': 3, 'title': 'Probar agenda', 'starts_at': starts, 'state': 'pendiente', 'remind_minutes': 15}
        def add(*args):
            memory.agenda_list.return_value = {'items': [row], 'total': 1}
            return row
        memory.agenda_add.side_effect = add
        window.subject.insert(0, 'Probar agenda')
        with patch.object(self.app.conversation, 'ask') as model:
            window.create()
            self.wait_for_agenda(lambda: bool(window.items.get_children()))
            model.assert_not_called()
        memory.agenda_add.assert_called_once_with('Probar agenda', starts, 15)
        self.assertEqual(window.subject.get(), '')
        self.assertIn('Probar agenda', window.items.item('3')['values'])

    def test_reminder_popup_is_single_and_voice_waits_for_idle(self):
        self.app.settings['agenda_notifications'] = True
        self.app.memory = unittest.mock.Mock()
        self.app.memory.agenda_due.return_value = []
        rows = [{'id': 3, 'revision': 1, 'starts_at': int(time.time())+60, 'title': 'Cita de prueba'}]
        with patch.object(self.root, 'bell'):
            self.app.agenda.receive(rows, None)
            popup = self.app.agenda.popup
            self.app.agenda.receive(rows, None)
            self.assertIs(self.app.agenda.popup, popup)
        self.app.voice_enabled.set(True)
        self.app.busy = True
        self.wait_for_agenda(lambda: bool(self.app.agenda.pending_voice))
        with patch.object(self.app, 'start_speaking') as speech:
            self.app.agenda.maybe_speak()
            speech.assert_not_called()
            self.app.busy = False
            self.app.agenda.maybe_speak()
            speech.assert_called_once()
        popup.destroy()

    def test_failed_reminder_ack_can_be_retried(self):
        from bender.memory import MemoryError
        self.app.settings['agenda_notifications'] = True
        self.app.memory = unittest.mock.Mock()
        self.app.memory.agenda_due.return_value = []
        self.app.memory.agenda_ack.side_effect = MemoryError('Sin conexión')
        rows = [{'id': 5, 'revision': 2, 'starts_at': int(time.time())+60, 'title': 'Cita de prueba'}]
        with patch.object(self.root, 'bell'):
            self.app.agenda.receive(rows, None)
        popup = self.app.agenda.popup
        control = next(w for w in popup.winfo_children() if isinstance(w, tk.Button) and w.cget('text') == 'Entendido')
        control.invoke()
        self.wait_for_agenda(lambda: str(control['state']) == 'normal')
        self.assertTrue(popup.winfo_exists())
        self.app.memory.agenda_ack.assert_called_with([{'id': 5, 'revision': 2}])
        self.app.memory.agenda_ack.side_effect = None
        self.app.memory.agenda_ack.return_value = [{'id': 5, 'revision': 2}]
        control.invoke()
        self.wait_for_agenda(lambda: not popup.winfo_exists())

    def test_disabled_notifications_do_not_show_popup(self):
        self.app.agenda.receive([{'id': 1}], None)
        self.assertIsNone(self.app.agenda.popup)

    def test_particle_avatar_reuses_canvas_items_in_every_state(self):
        core = self.app.particle_core
        self.assertIsNotNone(core)
        self.root.update_idletasks()
        items = self.app.canvas.find_all()
        self.assertGreater(len(items), 500)
        for state in ('idle', 'thinking', 'listening', 'speaking'):
            core.render(1.5, state)
            self.assertEqual(self.app.canvas.find_all(), items)
        self.app.settings['avatar_mode'] = 'image'
        self.app.load_avatar()
        self.assertIsNone(self.app.particle_core)
        self.assertIsNotNone(self.app.avatar_item)

    def test_three_core_designs_can_be_previewed_and_selected_without_changing_voice(self):
        voice = self.app.settings['voice_style']
        self.app.open_core_picker()
        picker = self.app.core_picker
        self.root.update_idletasks()
        self.assertEqual(set(picker.cards), {'resonancia', 'canalla', 'umbral'})
        for key, core in picker.cards.items():
            count = len(core.canvas.find_all())
            for state in ('idle', 'thinking', 'listening', 'speaking'):
                core.render(2.5, state)
                self.assertEqual(len(core.canvas.find_all()), count)
            with patch('bender.core_picker.save_settings') as saved:
                picker.select(key)
                saved.assert_called_once()
                self.assertEqual(saved.call_args.args[0]['core_style'], key)
            self.assertEqual(self.app.particle_core.style, key)
            self.assertEqual(self.app.settings['voice_style'], voice)
        picker.destroy()
        self.app.open_core_picker()
        self.assertTrue(self.app.core_picker.winfo_exists())

    def test_core_first_shell_hides_chat_without_losing_draft_or_history(self):
        self.root.update_idletasks()
        self.assertFalse(self.app.chat_visible)
        self.assertEqual(self.app.chat_panel.winfo_manager(), '')
        self.app.add_message('BENDER', 'Respuesta de prueba')
        self.app.input.insert('1.0', 'Borrador')
        self.app.toggle_chat()
        self.assertTrue(self.app.chat_visible)
        self.app.toggle_chat()
        self.assertIn('Respuesta de prueba', self.app.transcript.get('1.0', 'end'))
        self.assertEqual(self.app.input.get('1.0', 'end-1c'), 'Borrador')

    def test_automatic_voice_turn_sends_action_without_touching_chat_draft(self):
        self.app.settings['provider'] = 'ollama'
        self.app.input.insert('1.0', 'Borrador privado')
        self.app.voice_session = True
        with patch.object(self.app.microphone, 'record', return_value=Recording(b'\x00\x20'*8000, 16000)) as record, \
             patch.object(self.app.recognizer, 'transcribe', return_value='Completa el pendiente número tres'), \
             patch.object(self.app.conversation, 'ask', return_value='Pendiente completado.') as ask, \
             patch.object(self.app.speaker, 'speak'), patch.object(self.app, 'schedule_voice_turn'):
            self.app.begin_capture(True)
            self.wait_for_agenda(lambda: ask.called and not self.app.busy and self.app.audio_phase == 'idle')
            ask.assert_called_once_with('Completa pendiente #3')
            self.assertTrue(record.call_args.kwargs['auto_stop'])
        self.assertEqual(self.app.input.get('1.0', 'end-1c'), 'Borrador privado')
        self.assertFalse(self.app.chat_visible)

    def test_pausing_voice_drops_late_transcripts_without_actions(self):
        self.app.voice_session = True
        self.app.pause_voice_session()
        with patch.object(self.app.conversation, 'ask') as ask:
            self.app.events.put(('voice_transcript', 'Borra la nota número tres'))
            self.root.update()
            self.app.poll()
            ask.assert_not_called()
        self.assertFalse(self.app.voice_session)
        self.assertIsNone(self.app.voice_after)

    def test_voice_can_change_core_and_close_panels(self):
        self.app.voice_session = True
        with patch('app.save_settings') as save, patch.object(self.app, 'voice_result') as result:
            self.app.process_voice('Cambia el núcleo a Umbral')
            self.assertEqual(self.app.settings['core_style'], 'umbral')
            self.assertEqual(self.app.particle_core.style, 'umbral')
            save.assert_called_once()
            result.assert_called_once()
        self.app.show_chat()
        with patch.object(self.app, 'voice_result'):
            self.app.process_voice('Cierra el chat')
        self.assertFalse(self.app.chat_visible)

    def test_automatic_listening_waits_for_speech_and_can_be_cancelled(self):
        self.app.voice_session = True
        for phase in ('preparing_speech', 'speaking', 'transcribing', 'listening'):
            self.app.audio_phase = phase
            self.app.schedule_voice_turn()
            self.assertIsNone(self.app.voice_after)
        self.app.audio_phase = 'idle'
        self.app.busy = True
        self.app.schedule_voice_turn()
        self.assertIsNone(self.app.voice_after)
        self.app.busy = False
        self.app.schedule_voice_turn()
        self.assertIsNotNone(self.app.voice_after)
        self.app.pause_voice_session()
        self.assertIsNone(self.app.voice_after)
        self.assertFalse(self.app.voice_session)


if __name__ == "__main__":
    unittest.main()
