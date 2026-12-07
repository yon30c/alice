import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from bender.core import AssistantError, Conversation
from bender.memory import MemoryError, handle_command
from bender.organizer import handle_organizer
from server.memory_store import MemoryStore, StoreError
from server.organizer_store import OrganizerStore


class LocalClient:
    def __init__(self, path):
        self.memory = MemoryStore(path)
        self.store = OrganizerStore(self.memory)

    def organizer_add(self, *args): return self.store.add(*args)
    def organizer_list(self, *args): return self.store.listing(*args)
    def organizer_change(self, *args): return self.store.change(*args)
    def relevant(self, *args): return self.memory.relevant(*args)


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='organizer-test-', dir=Path.cwd())
        self.path = Path(self.temp.name) / 'memory.sqlite3'
        self.client = LocalClient(self.path)

    def tearDown(self): self.temp.cleanup()

    def command(self, text): return handle_command(self.client, text)[0]

    def test_notes_survive_new_connection_and_keep_project(self):
        answer = self.command('Crea nota para Bender: Probar el micrófono')
        self.assertIn('Guardado', answer)
        result = LocalClient(self.path).organizer_list('nota', 'bender')
        self.assertEqual(result['items'][0]['project'], 'Bender')
        self.assertIn('micrófono', result['items'][0]['content'])

    def test_duplicate_creation_is_idempotent(self):
        self.command('Crea nota: Revisar el diseño')
        self.command('Crea nota: revisar el diseno')
        self.assertEqual(self.client.organizer_list('nota')['total'], 1)

    def test_task_complete_reopen_and_edit_persist(self):
        row = self.client.organizer_add('pendiente', 'Probar audio')
        number = row['id']
        self.command(f'Completa pendiente #{number}')
        self.assertEqual(LocalClient(self.path).organizer_list('pendiente')['total'], 0)
        self.assertEqual(self.client.organizer_list('pendiente', '', True)['total'], 1)
        self.assertIn('Probar audio', self.command('Ver pendientes completados'))
        self.command(f'Reabre pendiente #{number}')
        self.command(f'Edita pendiente #{number}: Probar la voz grave')
        result = LocalClient(self.path).organizer_list('pendiente')
        self.assertEqual(result['items'][0]['content'], 'Probar la voz grave')
        self.assertEqual(result['items'][0]['done'], 0)

    def test_kind_and_memory_ids_cannot_delete_other_data(self):
        memory = self.client.memory.save('Mi proyecto se llama Faro')
        note = self.client.organizer_add('nota', 'Idea nueva')
        with self.assertRaises(StoreError):
            self.command(f'Elimina pendiente #{note["id"]}')
        self.command(f'Elimina nota #{note["id"]}')
        self.assertEqual(self.client.organizer_list('nota')['total'], 0)
        self.assertEqual(self.client.memory.search('Faro')[0]['id'], memory['id'])

    def test_filter_uses_project_and_content_without_sql_execution(self):
        self.command('Crea nota para Bender: Probar micrófono Realtek')
        self.command('Crea nota para Otro: Probar micrófono')
        self.assertEqual(self.client.organizer_list('nota', 'Bender microfono')['total'], 1)
        self.assertEqual(self.client.organizer_list('nota', "' OR 1=1 --")['total'], 0)
        self.assertEqual(self.client.organizer_list('nota', '!!!')['total'], 0)

    def test_invalid_operations_do_not_mutate(self):
        row = self.client.organizer_add('nota', 'Nota intacta')
        for kind, number, operation in [('nota', row['id'], 'completar'), ('nota', True, 'eliminar'),
                                         ('nota', 999, 'editar'), ('inventado', 1, 'eliminar')]:
            with self.assertRaises(StoreError):
                self.client.organizer_change(kind, number, operation, 'Texto')
        self.assertEqual(self.client.organizer_list('nota')['items'][0]['content'], 'Nota intacta')

    def test_content_limit_and_secrets_are_rejected(self):
        for content in ('', 'x' * 1001, 'Mi contraseña es ejemplo'):
            with self.assertRaises(StoreError): self.client.organizer_add('nota', content)
        self.assertEqual(self.client.organizer_list('nota')['total'], 0)

    def test_explicit_commands_give_verified_results_to_model_and_clear_history(self):
        model = Mock()
        model.reply.return_value = 'Resultado de prueba'
        chat = Conversation(model, 'Personalidad', memory=self.client)
        chat.ask('Añade pendiente: Revisar diseño')
        chat.messages = [{'role': 'user', 'content': 'Una tarea vieja'}]
        number = self.client.organizer_list('pendiente')['items'][0]['id']
        chat.ask(f'Completa pendiente #{number}')
        self.assertEqual(chat.messages, [])
        self.assertEqual(model.reply.call_count, 2)
        self.assertIn('Pendiente completado', json.loads(model.reply.call_args.args[1][0]['content'])['resultado_verificado'])

    def test_failure_never_acknowledges_save(self):
        client = Mock()
        client.organizer_add.side_effect = MemoryError('Sin conexión')
        model = Mock()
        model.reply.return_value = 'No pude guardar la nota.'
        Conversation(model, '', memory=client).ask('Crea nota: Mi idea')
        result = json.loads(model.reply.call_args.args[1][0]['content'])['resultado_verificado']
        self.assertIn('No se confirmó', result)
        self.assertIn('Sin conexión', result)

    def test_incomplete_commands_return_help_without_writes(self):
        client = Mock()
        for command in ('Crea nota:', 'Elimina pendiente todo', 'Añade pendiente', 'Completa pendiente Faro'):
            self.assertIn('No cambié nada', handle_organizer(client, command)[0])
        self.assertFalse(client.mock_calls)

    def test_quotes_and_questions_are_not_actions(self):
        for command in ('¿Puedes crear una nota?', 'No borres nota #1', 'Explica "Crea nota: ejemplo"'):
            self.assertIsNone(handle_organizer(self.client, command))
        self.assertEqual(self.client.organizer_list('nota')['total'], 0)

    def test_completed_task_does_not_prevent_new_open_task(self):
        row = self.client.organizer_add('pendiente', 'Revisar Bender')
        self.client.organizer_change('pendiente', row['id'], 'completar')
        new = self.client.organizer_add('pendiente', 'Revisar Bender')
        self.assertNotEqual(row['id'], new['id'])

    def test_disabled_memory_sends_error_facts_to_model(self):
        model = Mock()
        model.reply.return_value = 'La memoria está desactivada.'
        chat = Conversation(model, '', memory=None)
        chat.ask('Crea nota: Una idea')
        self.assertIn('Activa la memoria', chat.last_result)
        chat.ask('Ayuda notas')
        self.assertIn('Puedes escribir', chat.last_result)
        self.assertEqual(model.reply.call_count, 2)

    def test_natural_listing_question_is_deterministic(self):
        self.command('Añade pendiente: Revisar el audio')
        self.assertIn('Revisar el audio', self.command('¿Qué pendientes tengo?'))


if __name__ == '__main__': unittest.main()
