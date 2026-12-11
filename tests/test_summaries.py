"""Focused tests for durable conversation-summary turn assembly."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from uuid import uuid4


def message(sequence: int, role: str, request_id, content: str, message_type: str):
    return SimpleNamespace(
        sequence=sequence,
        role=role,
        request_id=request_id,
        request_status="completed",
        content=content,
        message_type=message_type,
    )


class CompleteTurnAssemblyTests(unittest.TestCase):
    def test_pairs_final_answer_across_progress_sequence_gaps(self) -> None:
        request_id = uuid4()
        messages = [
            message(10, "user", request_id, "Pregunta", "user"),
            message(11, "assistant", request_id, "Checkpoint 1", "assistant_progress"),
            message(12, "assistant", request_id, "Checkpoint 2", "assistant_progress"),
            message(13, "assistant", request_id, "Respuesta final", "assistant_final"),
        ]

        from alice.summaries import _complete_turns

        turns = _complete_turns(messages)

        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0][0].content, "Pregunta")
        self.assertEqual(turns[0][1].content, "Respuesta final")

    def test_does_not_pair_messages_from_different_requests(self) -> None:
        first_request = uuid4()
        second_request = uuid4()
        messages = [
            message(1, "user", first_request, "Pregunta", "user"),
            message(2, "assistant", second_request, "Respuesta", "assistant_final"),
        ]

        from alice.summaries import _complete_turns

        self.assertEqual(_complete_turns(messages), [])

    def test_skips_incomplete_and_non_completed_requests(self) -> None:
        incomplete_request = uuid4()
        processing_request = uuid4()
        messages = [
            message(1, "user", incomplete_request, "Sin respuesta final", "user"),
            message(2, "user", processing_request, "Aún procesando", "user"),
            message(3, "assistant", processing_request, "Checkpoint", "assistant_progress"),
        ]
        messages[1].request_status = "processing"
        messages[2].request_status = "processing"

        from alice.summaries import _complete_turns

        self.assertEqual(_complete_turns(messages), [])

    def test_skips_ambiguous_duplicate_final_messages(self) -> None:
        request_id = uuid4()
        messages = [
            message(1, "user", request_id, "Pregunta", "user"),
            message(2, "assistant", request_id, "Final 1", "assistant_final"),
            message(3, "assistant", request_id, "Final 2", "assistant_final"),
        ]

        from alice.summaries import _complete_turns

        self.assertEqual(_complete_turns(messages), [])

    def test_returns_complete_turns_in_user_sequence_order(self) -> None:
        later_request = uuid4()
        earlier_request = uuid4()
        messages = [
            message(8, "user", later_request, "Segunda", "user"),
            message(9, "assistant", later_request, "Respuesta segunda", "assistant_final"),
            message(2, "user", earlier_request, "Primera", "user"),
            message(5, "assistant", earlier_request, "Respuesta primera", "assistant_final"),
        ]

        from alice.summaries import _complete_turns

        turns = _complete_turns(messages)

        self.assertEqual([turn[0].content for turn in turns], ["Primera", "Segunda"])

    def test_ignores_messages_without_request_id(self) -> None:
        messages = [
            message(1, "user", None, "Pregunta", "user"),
            message(2, "assistant", None, "Respuesta", "assistant_final"),
        ]

        from alice.summaries import _complete_turns

        self.assertEqual(_complete_turns(messages), [])


if __name__ == "__main__":
    unittest.main()
