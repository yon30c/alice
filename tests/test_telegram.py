"""Unit tests for the Telegram transport's pure input/output helpers."""

from __future__ import annotations

import unittest

from alice.telegram import (
    is_authorized_private_message,
    parse_allowed_user_ids,
    split_telegram_message,
)


class TelegramConfigurationTests(unittest.TestCase):
    def test_parse_allowlist(self) -> None:
        self.assertEqual(
            parse_allowed_user_ids("123456789, 987654321"),
            frozenset({123456789, 987654321}),
        )

    def test_empty_allowlist_is_disabled(self) -> None:
        self.assertEqual(parse_allowed_user_ids(" , "), frozenset())

    def test_non_numeric_allowlist_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_allowed_user_ids("Yon30c")

    def test_private_chat_requires_allowlisted_sender_and_matching_chat(self) -> None:
        allowed = frozenset({123456789})
        self.assertTrue(
            is_authorized_private_message(123456789, 123456789, "private", allowed)
        )
        self.assertFalse(
            is_authorized_private_message(123456790, 123456790, "private", allowed)
        )
        self.assertFalse(
            is_authorized_private_message(123456789, -100123, "group", allowed)
        )
        self.assertFalse(
            is_authorized_private_message(123456789, 123456790, "private", allowed)
        )
        self.assertFalse(
            is_authorized_private_message(True, True, "private", frozenset({1}))
        )

    def test_non_positive_allowlist_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_allowed_user_ids("0")


class TelegramMessageSplittingTests(unittest.TestCase):
    def test_short_message_is_unchanged(self) -> None:
        self.assertEqual(split_telegram_message("Hola, Alice."), ["Hola, Alice."])

    def test_long_message_is_split_and_reconstructed(self) -> None:
        original = ("palabra " * 40).strip()
        chunks = split_telegram_message(original, limit=32)

        self.assertTrue(all(len(chunk) <= 32 for chunk in chunks))
        self.assertEqual("".join(chunks), original)

    def test_whitespace_at_limit_does_not_overflow_chunk(self) -> None:
        original = ("x" * 4000) + "\n" + "siguiente"
        chunks = split_telegram_message(original, limit=4000)

        self.assertTrue(all(len(chunk) <= 4000 for chunk in chunks))
        self.assertEqual("".join(chunks), original)

    def test_long_unbroken_text_is_split(self) -> None:
        original = "x" * 75
        chunks = split_telegram_message(original, limit=20)

        self.assertEqual(chunks, ["x" * 20, "x" * 20, "x" * 20, "x" * 15])


if __name__ == "__main__":
    unittest.main()
