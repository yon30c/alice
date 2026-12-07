"""Contract tests for Alice's explicit persistent chat request mode."""

from __future__ import annotations

import unittest
from uuid import uuid4

from pydantic import ValidationError

from alice.conversations import payload_fingerprint
from alice.main import APP_MODEL_ID, ChatCompletionRequest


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


if __name__ == "__main__":
    unittest.main()
