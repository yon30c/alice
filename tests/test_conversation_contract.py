"""Contract tests for Alice's explicit persistent chat request mode."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from alice.conversations import normalize_search_query, payload_fingerprint
from alice.main import (
    AGENT_PROMPT_BUDGET_TOKENS,
    APP_MODEL_ID,
    ChatCompletionRequest,
    _persistent_prompt,
    build_prompt,
)
from alice.summaries import (
    DEFAULT_SUMMARY_POLICY,
    SUMMARY_MAX_ESTIMATED_TOKENS,
    SUMMARY_MAX_TOKENS,
    SummaryPolicy,
    build_summary_compaction_prompt,
    estimate_tokens,
    validated_summary_content,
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
        self.assertEqual(normalize_search_query("  Alice   PostgreSQL  ", 5), "Alice PostgreSQL")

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


class ProgressiveSummaryTests(unittest.TestCase):
    def test_default_context_budget_uses_compact_recent_window(self) -> None:
        self.assertEqual(DEFAULT_SUMMARY_POLICY.trigger_tokens, 2500)
        self.assertEqual(DEFAULT_SUMMARY_POLICY.recent_tokens, 1000)

    def test_summary_policy_requires_recent_window_below_trigger(self) -> None:
        with self.assertRaises(ValueError):
            SummaryPolicy(trigger_tokens=5000, recent_tokens=5000)

    def test_byte_token_estimate_is_nonzero_and_deterministic(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("Alice"), 2)
        self.assertEqual(estimate_tokens("Alice"), estimate_tokens("Alice"))

    def test_summary_generation_rejects_output_limit(self) -> None:
        response = {
            "response": "1. Objetivos y contexto",
            "done": True,
            "done_reason": "length",
        }
        with self.assertRaises(RuntimeError):
            validated_summary_content(response)

    def test_summary_generation_rejects_incomplete_sections(self) -> None:
        response = {
            "response": "1. Objetivos y contexto",
            "done": True,
            "done_reason": "stop",
        }
        with self.assertRaises(RuntimeError):
            validated_summary_content(response)

    def test_summary_generation_accepts_markdown_headings_without_numbering(self) -> None:
        content = "\n".join(
            (
                "### Objetivos y contexto",
                "**Decisiones confirmadas y restricciones**",
                "## Estado actual",
                "### Problemas y soluciones verificadas",
                "**Pendientes y próximos pasos**",
                "## Datos técnicos relevantes",
            )
        )
        self.assertEqual(
            validated_summary_content(
                {"response": content, "done": True, "done_reason": "stop"}
            ),
            content,
        )

    def test_summary_generation_rejects_section_names_only_in_body_text(self) -> None:
        content = (
            "Este resumen menciona Objetivos y contexto y Estado actual, "
            "pero no presenta las seis secciones como encabezados."
        )
        with self.assertRaises(RuntimeError):
            validated_summary_content(
                {"response": content, "done": True, "done_reason": "stop"}
            )

    def test_summary_generation_accepts_complete_response(self) -> None:
        content = "\n".join(
            (
                "1. Objetivos y contexto",
                "2. Decisiones confirmadas y restricciones",
                "3. Estado actual",
                "4. Problemas y soluciones verificadas",
                "5. Pendientes y próximos pasos",
                "6. Datos técnicos relevantes",
            )
        )
        self.assertEqual(
            validated_summary_content(
                {"response": content, "done": True, "done_reason": "stop"}
            ),
            content,
        )

    def test_summary_generation_has_a_bounded_output_budget(self) -> None:
        self.assertGreaterEqual(SUMMARY_MAX_TOKENS, 256)
        self.assertLess(SUMMARY_MAX_TOKENS, 8192)

    def test_summary_uses_a_separate_byte_estimate_compaction_threshold(self) -> None:
        self.assertGreaterEqual(SUMMARY_MAX_ESTIMATED_TOKENS, SUMMARY_MAX_TOKENS)

    def test_summary_compaction_prompt_preserves_structured_sections(self) -> None:
        prompt = build_summary_compaction_prompt("Decisión confirmada: usar PostgreSQL.")
        self.assertIn("1. Objetivos y contexto", prompt)
        self.assertIn("6. Datos técnicos relevantes", prompt)
        self.assertIn(f"{SUMMARY_MAX_TOKENS} tokens", prompt)
        smaller_prompt = build_summary_compaction_prompt(
            "Decisión confirmada: usar PostgreSQL.",
            max_tokens=400,
        )
        self.assertIn("400 tokens", smaller_prompt)

    def test_persistent_prompt_rejects_variable_context_over_budget(self) -> None:
        messages = [
            SimpleNamespace(
                sequence=1,
                role="user",
                request_id=uuid4(),
                request_status="completed",
                content="x" * (AGENT_PROMPT_BUDGET_TOKENS * 4),
            )
        ]
        with self.assertRaises(HTTPException) as raised:
            _persistent_prompt(messages)
        self.assertEqual(raised.exception.status_code, 413)

    def test_stateless_prompt_rejects_variable_context_over_budget(self) -> None:
        request = ChatCompletionRequest(
            messages=[{"role": "user", "content": "x" * 400}]
        )
        with patch(
            "alice.api.formatting.AGENT_PROMPT_BUDGET_TOKENS",
            100,
        ):
            with self.assertRaises(HTTPException) as raised:
                build_prompt(request)
        self.assertEqual(raised.exception.status_code, 413)

    def test_prompt_keeps_summary_complete_turns_and_current_user_message(self) -> None:
        first_request_id = uuid4()
        second_request_id = uuid4()
        current_request_id = uuid4()
        messages = [
            SimpleNamespace(sequence=1, role="user", request_id=first_request_id, request_status="completed", content="Primera pregunta."),
            SimpleNamespace(sequence=2, role="assistant", request_id=first_request_id, request_status="completed", content="Primera respuesta."),
            SimpleNamespace(sequence=3, role="user", request_id=second_request_id, request_status="completed", content="Segunda pregunta."),
            SimpleNamespace(sequence=4, role="assistant", request_id=second_request_id, request_status="completed", content="Segunda respuesta."),
            SimpleNamespace(sequence=5, role="user", request_id=current_request_id, request_status="completed", content="Mensaje actual."),
        ]
        prompt = _persistent_prompt(
            messages,
            summary_content="Resumen previo confirmado.",
        )

        self.assertIn("Resumen previo confirmado.", prompt)
        self.assertIn("Primera pregunta.", prompt)
        self.assertIn("Primera respuesta.", prompt)
        self.assertIn("Segunda pregunta.", prompt)
        self.assertIn("Segunda respuesta.", prompt)
        self.assertIn("Mensaje actual.", prompt)


if __name__ == "__main__":
    unittest.main()
