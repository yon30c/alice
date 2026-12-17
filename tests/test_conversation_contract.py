"""Contract tests for Alice's persistent conversation API and prompt."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from alice.api.conversation import _persistent_prompt
from alice.conversations import normalize_search_query, payload_fingerprint
from alice.main import (
    AGENT_PROMPT_BUDGET_TOKENS,
    APP_MODEL_ID,
    ChatCompletionRequest,
    build_prompt,
)


class PersistentChatContractTests(unittest.TestCase):
    def test_legacy_request_without_persistence_fields_remains_valid(self) -> None:
        request = ChatCompletionRequest(
            messages=[{"role": "user", "content": "Hola, Alice."}]
        )
        self.assertFalse(request.is_persistent)

    def test_persistent_request_requires_all_three_identifiers(self) -> None:
        with self.assertRaises(ValidationError):
            ChatCompletionRequest(
                conversation_id=uuid4(),
                messages=[{"role": "user", "content": "Hola, Alice."}],
            )

    def test_explicit_null_persistent_metadata_is_not_legacy_mode(self) -> None:
        with self.assertRaises(ValidationError):
            ChatCompletionRequest.model_validate(
                {
                    "conversation_id": None,
                    "messages": [{"role": "user", "content": "Hola, Alice."}],
                }
            )

    def test_persistent_request_accepts_one_new_user_message(self) -> None:
        request = ChatCompletionRequest(
            conversation_id=uuid4(),
            conversation_action="create",
            request_id=uuid4(),
            messages=[{"role": "user", "content": "Hola, Alice."}],
        )
        self.assertTrue(request.is_persistent)

    def test_persistent_request_rejects_client_supplied_history(self) -> None:
        with self.assertRaises(ValidationError):
            ChatCompletionRequest(
                conversation_id=uuid4(),
                conversation_action="continue",
                request_id=uuid4(),
                messages=[
                    {"role": "assistant", "content": "Hola."},
                    {"role": "user", "content": "¿Qué hablamos?"},
                ],
            )

    def test_fingerprint_is_stable_and_bound_to_model_and_user_text(self) -> None:
        baseline = payload_fingerprint(
            model=APP_MODEL_ID,
            user_content="Hola, Alice.",
        )
        self.assertEqual(
            baseline,
            payload_fingerprint(model=APP_MODEL_ID, user_content="Hola, Alice."),
        )
        self.assertNotEqual(
            baseline,
            payload_fingerprint(model=APP_MODEL_ID, user_content="Hola, Alice!"),
        )
        self.assertNotEqual(
            baseline,
            payload_fingerprint(model="another-model", user_content="Hola, Alice."),
        )


class TranscriptSearchInputTests(unittest.TestCase):
    def test_search_query_whitespace_is_normalized(self) -> None:
        self.assertEqual(
            normalize_search_query("  Alice   PostgreSQL  ", 5),
            "Alice PostgreSQL",
        )

    def test_search_query_rejects_empty_or_oversized_input(self) -> None:
        for query in (" ", "x", "x" * 501):
            with self.subTest(query_length=len(query)):
                with self.assertRaises(ValueError):
                    normalize_search_query(query, 5)

    def test_search_limit_is_bounded(self) -> None:
        for limit in (0, 11):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    normalize_search_query("Alice", limit)


class PersistentPromptTests(unittest.TestCase):
    def test_persistent_prompt_rejects_variable_context_over_budget(self) -> None:
        messages = [
            SimpleNamespace(
                sequence=1,
                role="user",
                request_id=uuid4(),
                content="x" * (AGENT_PROMPT_BUDGET_TOKENS * 4),
            )
        ]
        with self.assertRaises(HTTPException) as raised:
            _persistent_prompt(messages)
        self.assertEqual(raised.exception.status_code, 413)

    def test_prompt_keeps_checkpoint_complete_turns_and_current_user_message(self) -> None:
        first_request_id = uuid4()
        second_request_id = uuid4()
        current_request_id = uuid4()
        messages = [
            SimpleNamespace(sequence=1, role="user", request_id=first_request_id, content="Primera pregunta."),
            SimpleNamespace(sequence=2, role="assistant", request_id=first_request_id, content="Primera respuesta."),
            SimpleNamespace(sequence=3, role="user", request_id=second_request_id, content="Segunda pregunta."),
            SimpleNamespace(sequence=4, role="assistant", request_id=second_request_id, content="Segunda respuesta."),
            SimpleNamespace(sequence=5, role="user", request_id=current_request_id, content="Mensaje actual."),
        ]
        prompt = _persistent_prompt(
            messages,
            checkpoint_content="Checkpoint previo confirmado.",
        )
        self.assertIn("Checkpoint previo confirmado.", prompt)
        self.assertIn("Primera pregunta.", prompt)
        self.assertIn("Primera respuesta.", prompt)
        self.assertIn("Segunda pregunta.", prompt)
        self.assertIn("Segunda respuesta.", prompt)
        self.assertIn("Mensaje actual.", prompt)

    def test_stateless_prompt_rejects_variable_context_over_budget(self) -> None:
        request = ChatCompletionRequest(
            messages=[
                {
                    "role": "user" if index == 19 else "assistant",
                    "content": "x" * 4000,
                }
                for index in range(20)
            ]
        )
        with self.assertRaises(HTTPException) as raised:
            build_prompt(request)
        self.assertEqual(raised.exception.status_code, 413)


if __name__ == "__main__":
    unittest.main()
