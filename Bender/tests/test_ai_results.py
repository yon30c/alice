import json
import unittest
from unittest.mock import Mock
from bender.core import AssistantError, Conversation


class AIResultTests(unittest.TestCase):
    def test_deleted_record_is_not_deleted_again_when_wording_fails(self):
        memory = Mock()
        memory.delete.return_value = {'deleted': True, 'id': 7}
        model = Mock()
        model.reply.side_effect = [AssistantError('IA desconectada'), 'Listo, olvidé el recuerdo #7.']
        chat = Conversation(model, 'Personalidad', memory)
        with self.assertRaisesRegex(AssistantError, 'Olvidé el recuerdo #7'):
            chat.ask('Olvida #7')
        self.assertEqual(chat.ask('Olvida #7'), 'Listo, olvidé el recuerdo #7.')
        memory.delete.assert_called_once_with(7)
        self.assertEqual(model.reply.call_count, 2)

    def test_clearing_discards_pending_wording_and_private_context(self):
        memory, model = Mock(), Mock()
        memory.save.return_value = {'id': 2, 'content': 'Proyecto Faro'}
        model.reply.side_effect = AssistantError('Desconectada')
        chat = Conversation(model, '', memory)
        with self.assertRaises(AssistantError): chat.ask('Recuerda que Proyecto Faro')
        self.assertIsNotNone(chat.pending_result)
        chat.clear()
        self.assertIsNone(chat.pending_result)
        self.assertIsNone(chat.last_result)

    def test_result_prompt_uses_no_old_conversation_or_unrelated_memory(self):
        memory, model = Mock(), Mock()
        memory.search.return_value = [{'id': 3, 'content': 'Preferencia de prueba'}]
        model.reply.return_value = 'Respuesta de la IA'
        chat = Conversation(model, '', memory)
        chat.messages = [{'role': 'user', 'content': 'Dato anterior privado'}]
        self.assertEqual(chat.ask('Ver recuerdos'), 'Respuesta de la IA')
        instructions, messages = model.reply.call_args.args
        self.assertNotIn('Dato anterior privado', str(messages))
        self.assertIn('#3', json.loads(messages[0]['content'])['resultado_verificado'])
        self.assertIn('No afirmes cambios', instructions)

    def test_greeting_also_comes_from_model(self):
        provider = Mock()
        provider.reply.return_value = 'Hola, jefe. El talento ya llegó.'
        chat = Conversation(provider, 'Personalidad')
        self.assertEqual(chat.greet(), 'Hola, jefe. El talento ya llegó.')
        self.assertEqual(chat.messages, [])
        provider.reply.assert_called_once()


if __name__ == '__main__': unittest.main()
