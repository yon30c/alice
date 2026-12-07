import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from bender.core import Conversation, AssistantError
from bender.learning import candidates
from bender.dialogue import Dialogue
from server.memory_store import MemoryStore
from server.agenda_store import AgendaStore


class Model:
    def __init__(self): self.calls = []
    def reply(self, instructions, messages):
        self.calls.append((instructions, messages))
        try: return json.loads(messages[0]['content'])['resultado_verificado']
        except (ValueError, KeyError): return 'Respuesta de prueba'


class ContextLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.store = MemoryStore(Path(self.temp.name) / 'memory.db')
        self.agenda = AgendaStore(self.store)
        self.store.agenda_add = self.agenda.add
        self.store.agenda_list = self.agenda.listing
        self.store.agenda_change = self.agenda.change
        self.model = Model()
        self.chat = Conversation(self.model, 'Personalidad', self.store)

    def tearDown(self): self.temp.cleanup()

    def test_learns_and_retrieves_after_new_session(self):
        self.chat.ask('Me llamo Aurelio')
        rows = self.store.search('nombre')
        self.assertEqual(rows[0]['source'], 'automatic')
        self.assertIn('Aprendido', self.chat.learning_notice)
        other = Conversation(self.model, '', MemoryStore(self.store.path))
        other.ask('¿Cómo me llamo?')
        self.assertIn('Aurelio', self.model.calls[-1][0])

    def test_new_preference_replaces_old_without_duplicates_or_stale_history(self):
        self.chat.ask('Prefiero respuestas breves')
        self.chat.ask('Prefiero respuestas detalladas')
        self.assertEqual(self.store.health()['count'], 1)
        self.assertEqual(self.store.search()[0]['content'], 'Prefiero respuestas detalladas')
        self.assertNotIn('breves', str(self.model.calls[-1]))
        self.chat.ask('Prefiero respuestas detalladas')
        self.assertEqual(self.store.health()['count'], 1)

    def test_correction_and_deletion_remain_user_controlled(self):
        self.chat.ask('Me llamo Aurelio')
        row = self.store.search()[0]
        self.chat.ask(f"Corrige recuerdo #{row['id']}: Me llamo Aurora")
        self.chat.ask('Me llamo Aurelio')
        self.assertEqual(self.store.search()[0]['content'], 'Me llamo Aurora')
        self.chat.ask(f"Olvida #{row['id']}")
        self.assertEqual(self.store.health()['count'], 0)
        self.assertEqual(self.chat.messages, [])

    def test_pause_prevents_learning_but_not_explicit_memory(self):
        self.chat.ask('Pausa el aprendizaje')
        self.chat.ask('Me llamo Aurelio')
        self.assertEqual(self.store.health()['count'], 0)
        self.chat.ask('Recuerda que prefiero respuestas breves')
        self.assertEqual(self.store.health()['count'], 1)
        self.chat.ask('Activa el aprendizaje')
        self.chat.ask('Me llamo Aurelio')
        self.assertEqual(self.store.health()['count'], 2)

    def test_return_to_explicit_preference_removes_conflicting_automatic_one(self):
        self.store.save('Prefiero respuestas breves')
        self.store.learn('Prefiero respuestas detalladas', 'preferencia:respuestas')
        row = self.store.learn('Prefiero respuestas breves', 'preferencia:respuestas')
        self.assertTrue(row['replaced'])
        self.assertEqual(self.store.health()['count'], 1)
        self.assertEqual(row['source'], 'explicit')

    def test_questions_quotes_hypotheticals_and_secrets_are_not_learned(self):
        for text in ['¿Me llamo Aurelio?', 'Por ejemplo, me llamo Aurelio', 'Me llamo "Aurelio"',
                     'Mi servidor usa la contraseña secreta', 'No guardes esto: prefiero respuestas largas',
                     'Prefiero respuestas breves si fuera posible', 'Él dice que me gusta el café']:
            self.assertEqual(candidates(text), [], text)
        self.assertEqual(candidates('No me gusta el café')[0]['slot'], candidates('Me gusta el café')[0]['slot'])

    def test_model_text_does_not_create_memories(self):
        model = Mock()
        model.reply.return_value = 'Me llamo Inventado. Prefiero respuestas largas'
        Conversation(model, '', self.store).ask('Hola')
        self.assertEqual(self.store.health()['count'], 0)

    def test_memory_outage_never_claims_learning(self):
        memory = Mock()
        from bender.memory import MemoryError
        memory.learn.side_effect = MemoryError('Sin conexión')
        memory.relevant.return_value = []
        chat = Conversation(self.model, '', memory)
        chat.ask('Me llamo Aurelio')
        self.assertIn('No pude guardar', chat.learning_notice)
        self.assertNotIn('confirmados en este mensaje', self.model.calls[-1][0])

    def test_actions_are_part_of_followup_history(self):
        self.chat.ask('Recuerda que mi proyecto se llama Faro')
        self.chat.ask('¿Qué opinas de ese nombre?')
        history = self.model.calls[-1][1]
        self.assertIn('Faro', str(history))
        self.assertIn('Datos verificados', str(history))

    def draft_appointment(self):
        self.chat.ask('Tengo una cita el viernes')
        self.chat.ask('Dentista')
        answer = self.chat.ask('A las cinco')
        self.assertIn('ambigua', answer)
        answer = self.chat.ask('De la tarde')
        self.assertIn('17:00', answer)
        self.assertEqual(self.agenda.listing()['total'], 0)

    def test_draft_needs_confirmation_and_remembers_references(self):
        self.draft_appointment()
        self.chat.ask('Sí')
        self.assertEqual(self.agenda.listing()['total'], 1)
        answer = self.chat.ask('Cámbiala para las seis de la tarde')
        self.assertIn('18:00', answer)
        self.chat.ask('Sí')
        self.assertEqual(self.agenda.listing()['total'], 1)
        self.assertEqual(self.chat.dialogue.selected['hour'], '18:00')

    def test_retry_after_wording_failure_does_not_repeat_creation(self):
        self.draft_appointment()
        with patch.object(self.model, 'reply', side_effect=AssistantError('IA sin conexión')):
            with self.assertRaises(AssistantError): self.chat.ask('Sí')
        self.chat.ask('Sí')
        self.assertEqual(self.agenda.listing()['total'], 1)

    def test_cancel_and_new_chat_discard_draft(self):
        self.chat.ask('Tengo una cita el viernes')
        self.chat.ask('Cancela')
        self.assertIsNone(self.chat.dialogue.draft)
        self.chat.ask('Tengo una cita el viernes')
        self.chat.clear()
        self.assertIsNone(self.chat.dialogue.draft)
        self.chat.ask('Sí')
        self.assertEqual(self.agenda.listing()['total'], 0)

    def test_questions_do_not_fill_title_and_stale_drafts_expire(self):
        self.chat.ask('Tengo una cita el viernes')
        self.chat.ask('¿Qué hora es?')
        self.assertNotIn('title', self.chat.dialogue.draft)
        self.chat.dialogue.touched -= 601
        self.chat.ask('Dentista')
        self.assertIsNone(self.chat.dialogue.draft)

    def test_remind_me_uses_recent_user_subject(self):
        self.chat.ask('Tengo que revisar el diseño')
        self.chat.ask('Recuérdamelo mañana')
        self.assertEqual(self.chat.dialogue.draft['title'], 'revisar el diseño')
        self.chat.ask('A las 18:00')
        self.chat.ask('Confirmo')
        self.assertEqual(self.agenda.listing()['items'][0]['title'], 'revisar el diseño')

    def test_ambiguous_reference_does_not_modify_anything(self):
        self.assertIn('número', self.chat.ask('Cámbiala para las cinco'))
        self.assertEqual(self.agenda.listing()['total'], 0)

    def test_natural_complete_numeric_time_is_not_split_at_colon(self):
        result = self.chat.ask('Tengo una cita mañana a las 18:30 con el dentista')
        self.assertIn('18:30', result)
        self.assertEqual(self.chat.dialogue.draft['title'], 'con el dentista')
        self.chat.ask('Sí')
        self.assertEqual(self.agenda.listing()['total'], 1)

    def test_multiple_or_empty_agenda_does_not_select_stale_appointment(self):
        self.chat.ask('Agenda cita mañana a las 18:30: Primera')
        self.chat.ask('Agenda cita mañana a las 19:30: Segunda')
        self.chat.ask('Mi agenda')
        self.assertIsNone(self.chat.dialogue.selected)
        self.assertIn('número', self.chat.ask('Cámbiala para las cinco'))

    def test_migration_preserves_existing_explicit_memories(self):
        other = Path(self.temp.name) / 'old.db'
        with sqlite3.connect(other) as db:
            db.execute('CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
            db.execute("INSERT INTO memories VALUES(3,'Dato antiguo','dato antiguo','dato','2026','2026')")
        db.close()
        migrated = MemoryStore(other)
        row = migrated.search()[0]
        self.assertEqual(row['id'], 3)
        self.assertEqual(row['content'], 'Dato antiguo')
        self.assertEqual(row['source'], 'explicit')


if __name__ == '__main__': unittest.main()
