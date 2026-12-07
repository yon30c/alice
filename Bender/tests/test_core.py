import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from bender.core import AssistantError, Conversation, OllamaProvider, OpenAIProvider, normalize_ollama_url
from bender import config


class Recorder:
    def __init__(self):
        self.calls = []
        self.fail = False

    def reply(self, instructions, messages):
        self.calls.append((instructions, messages))
        if self.fail:
            raise AssistantError("Falló la conexión")
        return "Vamos a trabajar, humano."


class ConversationTests(unittest.TestCase):
    def test_failed_turn_is_not_committed_and_can_retry(self):
        provider = Recorder()
        chat = Conversation(provider, "Personalidad")
        chat.ask("Primero")
        prior = list(chat.messages)
        provider.fail = True
        with self.assertRaises(AssistantError):
            chat.ask("Segundo")
        self.assertEqual(chat.messages, prior)
        provider.fail = False
        chat.ask("Segundo")
        self.assertEqual([m["content"] for m in chat.messages if m["role"] == "user"], ["Primero", "Segundo"])

    def test_history_limits_keep_whole_turns(self):
        provider = Recorder()
        chat = Conversation(provider, "Personalidad")
        for i in range(24):
            chat.ask(str(i) + "x" * 3900)
        self.assertLessEqual(len(chat.messages), 20)
        for _, messages in provider.calls:
            self.assertLessEqual(sum(len(m["content"]) for m in messages), 24000)
            self.assertEqual(messages[0]["role"], "user")
        chat.clear()
        self.assertEqual(chat.messages, [])

    def test_invalid_input_never_calls_provider(self):
        provider = Recorder()
        chat = Conversation(provider, "")
        for text in ("   ", "x" * 4001):
            with self.assertRaises(AssistantError):
                chat.ask(text)
        self.assertFalse(provider.calls)


class ProviderTests(unittest.TestCase):
    @patch("bender.core.urlopen")
    def test_response_parsing_and_privacy_flags(self, transport):
        transport.return_value = io.BytesIO(json.dumps({
            "status": "completed", "output": [
                {"type": "reasoning"}, {"type": "message", "content": [
                    {"type": "output_text", "text": "Hola"},
                    {"type": "output_text", "text": "humano"}]}]}).encode())
        result = OpenAIProvider("test-secret").reply("personalidad", [{"role": "user", "content": "hola"}])
        self.assertEqual(result, "Hola\nhumano")
        request = transport.call_args.args[0]
        payload = json.loads(request.data)
        self.assertFalse(payload["store"])
        self.assertNotIn("test-secret", request.data.decode())
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")

    @patch("bender.core.urlopen")
    def test_errors_do_not_expose_provider_payloads(self, transport):
        for code in (400, 401, 403, 404, 429, 500):
            transport.side_effect = HTTPError("url", code, "secret-body", {}, None)
            with self.assertRaises(AssistantError) as caught:
                OpenAIProvider("test-secret").reply("", [])
            self.assertNotIn("secret", str(caught.exception))
        transport.side_effect = URLError("internal detail")
        with self.assertRaisesRegex(AssistantError, "conectar"):
            OpenAIProvider("test-secret").reply("", [])

    @patch("bender.core.urlopen")
    def test_incomplete_output_is_not_presented_as_complete(self, transport):
        transport.return_value = io.BytesIO(b'{"status":"incomplete","output":[]}')
        with self.assertRaisesRegex(AssistantError, "incompleta"):
            OpenAIProvider("test-secret").reply("", [])

    @patch("bender.core.urlopen")
    def test_no_key_never_calls_network(self, transport):
        with self.assertRaises(AssistantError):
            OpenAIProvider("").reply("", [])
        transport.assert_not_called()

    @patch("bender.core.urlopen")
    def test_429_distinguishes_billing_and_temporary_limits(self, transport):
        cases = {
            "credit_balance_exhausted": "créditos",
            "insufficient_quota": "cuota insuficiente",
            "project_spend_limit_exceeded": "proyecto",
            "organization_spend_limit_exceeded": "organización",
            "organization_usage_limit_exceeded": "límite de uso",
            "rate_limit_exceeded": "poco tiempo",
            "slow_down": "frecuencia",
        }
        for code, expected in cases.items():
            with self.subTest(code=code):
                body = json.dumps({"error": {"code": code, "message": "private-secret"}}).encode()
                transport.side_effect = HTTPError("url", 429, "error", {}, io.BytesIO(body))
                with self.assertRaises(AssistantError) as caught:
                    OpenAIProvider("test-secret").reply("", [])
                self.assertIn(expected, str(caught.exception))
                self.assertNotIn("private-secret", str(caught.exception))

    @patch("bender.core.urlopen")
    def test_429_malformed_error_remains_safe(self, transport):
        for body in (b'not-json', b'{"error":null}', b'{"error":{"code":[]}}'):
            transport.side_effect = HTTPError("url", 429, "error", {}, io.BytesIO(body))
            with self.assertRaisesRegex(AssistantError, "429"):
                OpenAIProvider("test-secret").reply("", [])


class ConfigTests(unittest.TestCase):
    def test_only_allowed_preferences_persist(self):
        with tempfile.TemporaryDirectory(prefix="bender-test-", dir=Path.cwd()) as directory, patch.object(config, "ROOT", Path(directory)):
            config.save_settings(dict(config.DEFAULTS, api_key="secret", messages=["private"]))
            stored = (Path(directory) / "settings.json").read_text(encoding="utf-8")
            self.assertNotIn("secret", stored)
            self.assertNotIn("private", stored)
            self.assertEqual(config.load_settings(), config.DEFAULTS)
            (Path(directory) / "settings.json").write_text("[]", encoding="utf-8")
            self.assertEqual(config.load_settings(), config.DEFAULTS)


class LocalProviderTests(unittest.TestCase):
    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_server_route_uses_only_selected_address(self, transport):
        transport.return_value = io.BytesIO(b'{"done":true,"message":{"content":"Servidor listo"}}')
        provider = OllamaProvider(base_url="http://10.0.0.81:11434/")
        self.assertEqual(provider.reply("", []), "Servidor listo")
        request = transport.call_args.args[0]
        self.assertEqual(request.full_url, "http://10.0.0.81:11434/api/chat")
        self.assertIsNone(request.get_header("Authorization"))

    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_invalid_server_addresses_never_receive_messages(self, transport):
        for url in ("http://example.com:11434", "http://10.0.0.81:11434/other", "http://user:password@10.0.0.81:11434",
                    "http://10.0.0.81:11434?target=example.com", "file:///tmp/x", "http://10.0.0.81:80"):
            with self.subTest(url=url), self.assertRaises(AssistantError):
                OllamaProvider(base_url=url)
        transport.assert_not_called()

    @patch("bender.core.urlopen")
    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_local_payload_never_uses_openai(self, local, cloud):
        local.return_value = io.BytesIO(b'{"done":true,"message":{"content":"Hola local"}}')
        answer = OllamaProvider().reply("Personalidad", [{"role": "user", "content": "Hola"}])
        self.assertEqual(answer, "Hola local")
        request = local.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertIsNone(request.get_header("Authorization"))
        payload = json.loads(request.data)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["model"], "qwen2.5:1.5b")
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertEqual(payload["options"]["num_ctx"], 4096)
        cloud.assert_not_called()

    @patch("bender.core.urlopen")
    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_local_failure_has_no_cloud_fallback(self, local, cloud):
        local.side_effect = URLError("unavailable")
        with self.assertRaisesRegex(AssistantError, "Abre Ollama"):
            OllamaProvider().reply("", [])
        cloud.assert_not_called()
        local.side_effect = HTTPError("url", 404, "missing", {}, None)
        with self.assertRaisesRegex(AssistantError, "Descárgalo"):
            OllamaProvider().reply("", [])

    @patch("bender.core.LOCAL_TRANSPORT.open")
    def test_length_limit_is_visible_and_local_history_bounded(self, local):
        def response(*args, **kwargs):
            return io.BytesIO(b'{"done":true,"done_reason":"length","message":{"content":"Texto"}}')
        local.side_effect = response
        chat = Conversation(OllamaProvider(), "Personalidad")
        for i in range(6):
            answer = chat.ask("x" * 3500)
            payload = json.loads(local.call_args.args[0].data)
            self.assertLessEqual(sum(len(m["content"]) for m in payload["messages"][1:]), 6000)
            self.assertIn("recortada", answer)


if __name__ == "__main__":
    unittest.main()
