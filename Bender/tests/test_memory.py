import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bender.core import AssistantError, Conversation, OllamaProvider
from bender.memory import MemoryError, SSHMemoryClient, handle_command
from server.memory_store import MemoryStore, StoreError


class Recorder:
    def __init__(self): self.calls = []
    def reply(self, instructions, messages):
        self.calls.append((instructions, messages))
        try:
            return json.loads(messages[0]['content'])['resultado_verificado']
        except (ValueError, KeyError):
            pass
        return "Respuesta del modelo"


class PersistentMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="memory-test-", dir=Path.cwd())
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_persists_across_instances_without_duplicates(self):
        row = self.store.save("Me llamo José")
        duplicate = MemoryStore(self.path).save("me llamo jose")
        self.assertEqual(row["id"], duplicate["id"])
        matches = MemoryStore(self.path).search("¿Cómo me llamo?")
        self.assertEqual(matches[0]["content"], "Me llamo José")

    def test_explicit_commands_provide_facts_to_model_and_forget_clears_context(self):
        model = Recorder()
        chat = Conversation(model, "Personalidad", memory=self.store)
        answer = chat.ask("Recuerda que mi proyecto se llama Faro")
        self.assertIn("Guardado", answer)
        self.assertEqual(len(model.calls), 1)
        chat.ask("¿Cómo se llama mi proyecto?")
        self.assertIn("Faro", model.calls[-1][0])
        self.assertEqual(len(chat.messages), 4)
        row = self.store.search("Faro")[0]
        chat.ask(f"Olvida #{row['id']}")
        self.assertEqual(chat.messages, [])
        self.assertEqual(MemoryStore(self.path).search("Faro"), [])

    def test_ambiguous_forget_does_not_delete(self):
        self.store.save("Mi proyecto Faro usa Python")
        self.store.save("Mi proyecto Faro usa Debian")
        answer, reset = handle_command(self.store, "Olvida Faro")
        self.assertIn("número", answer)
        self.assertFalse(reset)
        self.assertEqual(self.store.health()["count"], 2)

    def test_update_persists_and_old_value_is_not_retrieved(self):
        row = self.store.save("Mi proyecto se llama Faro")
        answer, reset = handle_command(self.store, f"Actualiza recuerdo #{row['id']}: Mi proyecto se llama Duna")
        self.assertTrue(reset)
        self.assertIn("Duna", answer)
        self.assertEqual(MemoryStore(self.path).search("Faro"), [])
        self.assertEqual(len(MemoryStore(self.path).search("Duna")), 1)

    def test_questions_and_quoted_commands_do_not_save(self):
        self.assertIsNone(handle_command(self.store, "¿Qué significa 'Recuerda que mi proyecto se llama Faro'?"))
        self.assertIsNone(handle_command(self.store, "No recuerdes que me gusta el azul"))
        self.assertEqual(self.store.health()["count"], 0)

    def test_secret_like_data_is_rejected(self):
        for value in ("Mi contraseña es prueba", "api_key: ejemplo", "sk-proj-12345678901234567890"):
            with self.assertRaises(StoreError): self.store.save(value)
        self.assertEqual(self.store.health()["count"], 0)

    def test_failed_save_does_not_generate_false_acknowledgment(self):
        memory = unittest.mock.Mock()
        memory.save.side_effect = MemoryError("Servidor desconectado")
        model = Recorder()
        chat = Conversation(model, "", memory=memory)
        answer = chat.ask("Recuerda que mi proyecto se llama Faro")
        self.assertIn("No se confirmó", answer)
        self.assertIn("Servidor desconectado", answer)
        self.assertEqual(len(model.calls), 1)

    def test_memory_read_failure_keeps_chat_available_with_notice(self):
        memory = unittest.mock.Mock()
        memory.relevant.side_effect = MemoryError("Sin conexión")
        model = Recorder()
        chat = Conversation(model, "", memory=memory)
        self.assertEqual(chat.ask("Hola"), "Respuesta del modelo")
        self.assertIsNotNone(chat.memory_notice)

    def test_only_relevant_memories_reach_model(self):
        self.store.save("Mi proyecto Faro se desarrolla con Python")
        self.store.save("Mi mascota se llama Nube")
        model = Recorder()
        Conversation(model, "", memory=self.store).ask("Ayúdame con el proyecto Faro")
        self.assertIn("Python", model.calls[0][0])
        self.assertNotIn("Nube", model.calls[0][0])

    def test_style_preferences_do_not_make_unrelated_deletion_match(self):
        row = self.store.save("Prefiero respuestas breves")
        self.assertEqual(self.store.search("inexistente"), [])
        self.assertEqual(self.store.relevant("Explícame Python")[0]["id"], row["id"])
        answer, reset = handle_command(self.store, "Olvida inexistente")
        self.assertIn("No borré nada", answer)
        self.assertEqual(self.store.health()["count"], 1)

    def test_updated_preference_is_retrieved_on_future_questions(self):
        row = self.store.save("Mi proyecto se llama Faro")
        self.store.update(row["id"], "Prefiero respuestas breves")
        found = MemoryStore(self.path).relevant("Explícame Python")
        self.assertEqual(found[0]["id"], row["id"])
        self.assertEqual(found[0]["kind"], "preferencia")

    @patch("bender.memory.subprocess.run")
    def test_ssh_sends_content_only_via_stdin(self, run):
        run.return_value = SimpleNamespace(returncode=0, stdout=b'{"ok":true,"result":{"id":1}}')
        payload = "Mi proyecto contiene $(no-ejecutar) y comillas ' de prueba"
        SSHMemoryClient().save(payload)
        self.assertNotIn(payload, str(run.call_args.args[0]))
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["content"], payload)
        self.assertIn("StrictHostKeyChecking=yes", run.call_args.args[0])

    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_gemma_preserves_model_and_disables_thinking(self, transport):
        import io
        transport.return_value = io.BytesIO(b'{"done":true,"message":{"content":"Hola"}}')
        OllamaProvider("gemma4:e2b", "http://10.0.0.81:11434").reply("", [])
        request = json.loads(transport.call_args.args[0].data)
        self.assertEqual(request["model"], "gemma4:e2b")
        self.assertFalse(request["think"])


if __name__ == "__main__":
    unittest.main()
