"""Unit tests for Telegram transport helpers and voice-message flow."""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from alice.telegram import (
    TelegramPoller,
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


class TelegramVoiceFlowTests(unittest.IsolatedAsyncioTestCase):
    def make_poller(
        self,
        *,
        transcribe_audio: AsyncMock | None = None,
        synthesize_voice: AsyncMock | None = None,
    ) -> TelegramPoller:
        return TelegramPoller(
            "test-token",
            frozenset({123456789}),
            process_message=AsyncMock(return_value="Hola, ¿cómo estás?"),
            get_offset=AsyncMock(return_value=0),
            set_offset=AsyncMock(),
            transcribe_audio=transcribe_audio,
            synthesize_voice=synthesize_voice,
        )

    async def test_voice_note_is_transcribed_and_replied_with_text_and_audio(self) -> None:
        transcribe = AsyncMock(return_value="¿Qué tiempo hará mañana?")
        synthesize = AsyncMock(return_value=b"OggS-test")
        poller = self.make_poller(
            transcribe_audio=transcribe,
            synthesize_voice=synthesize,
        )
        update = {
            "update_id": 77,
            "message": {
                "from": {"id": 123456789},
                "chat": {"id": 123456789, "type": "private"},
                "voice": {"file_id": "telegram-file-id", "file_size": 1200, "duration": 4},
            },
        }
        with (
            patch.object(poller, "_download_file", return_value=b"audio-data"),
            patch.object(poller, "_send_message", new_callable=AsyncMock) as send_message,
            patch.object(poller, "_send_voice") as send_voice,
        ):
            await poller._handle_update(update)

        transcribe.assert_awaited_once_with(b"audio-data")
        poller._process_message.assert_awaited_once_with(
            123456789, 77, "¿Qué tiempo hará mañana?"
        )
        synthesize.assert_awaited_once_with("Hola, ¿cómo estás?")
        send_message.assert_awaited_once_with(123456789, "Hola, ¿cómo estás?")
        send_voice.assert_called_once_with(123456789, b"OggS-test")

    async def test_oversized_voice_is_rejected_before_download(self) -> None:
        poller = self.make_poller(transcribe_audio=AsyncMock())
        update = {
            "update_id": 78,
            "message": {
                "from": {"id": 123456789},
                "chat": {"id": 123456789, "type": "private"},
                "voice": {"file_id": "telegram-file-id", "file_size": 11 * 1024 * 1024},
            },
        }
        with (
            patch.object(poller, "_download_file") as download,
            patch.object(poller, "_send_message", new_callable=AsyncMock) as send_message,
        ):
            await poller._handle_update(update)

        download.assert_not_called()
        send_message.assert_awaited_once()
        poller._process_message.assert_not_awaited()

    async def test_unauthorized_voice_is_ignored(self) -> None:
        poller = self.make_poller(transcribe_audio=AsyncMock())
        update = {
            "update_id": 79,
            "message": {
                "from": {"id": 987654321},
                "chat": {"id": 987654321, "type": "private"},
                "voice": {"file_id": "telegram-file-id"},
            },
        }
        with (
            patch.object(poller, "_download_file") as download,
            patch.object(poller, "_send_message", new_callable=AsyncMock) as send_message,
        ):
            await poller._handle_update(update)

        download.assert_not_called()
        send_message.assert_not_awaited()
        poller._process_message.assert_not_awaited()

    async def test_tts_failure_keeps_text_reply_and_does_not_repeat_agent_turn(self) -> None:
        synthesize = AsyncMock(side_effect=RuntimeError("encoder unavailable"))
        poller = self.make_poller(synthesize_voice=synthesize)
        with (
            patch.object(poller, "_send_message", new_callable=AsyncMock) as send_message,
            patch.object(poller, "_send_voice") as send_voice,
        ):
            await poller._process_and_reply(123456789, 81, "Hola")

        poller._process_message.assert_awaited_once_with(123456789, 81, "Hola")
        self.assertEqual(send_message.await_count, 2)
        self.assertIn("Hola", send_message.await_args_list[0].args[1])
        self.assertIn("no pude generar el audio", send_message.await_args_list[1].args[1])
        send_voice.assert_not_called()

    async def test_voice_without_speech_gets_a_friendly_error(self) -> None:
        transcribe = AsyncMock(side_effect=ValueError("no speech"))
        poller = self.make_poller(transcribe_audio=transcribe)
        update = {
            "update_id": 80,
            "message": {
                "from": {"id": 123456789},
                "chat": {"id": 123456789, "type": "private"},
                "voice": {"file_id": "telegram-file-id"},
            },
        }
        with (
            patch.object(poller, "_download_file", return_value=b"audio-data"),
            patch.object(poller, "_send_message", new_callable=AsyncMock) as send_message,
        ):
            await poller._handle_update(update)

        send_message.assert_awaited_once()
        poller._process_message.assert_not_awaited()


class TelegramWorkOutboxTests(unittest.IsolatedAsyncioTestCase):
    def make_poller(self):
        delivery = {
            "id": "delivery-1",
            "lease_token": "lease-1",
            "chat_id": 123456789,
            "content": "resultado persistido",
        }
        claim = AsyncMock(side_effect=[delivery, None])
        complete = AsyncMock()
        retry = AsyncMock()
        poller = TelegramPoller(
            "test-token",
            frozenset({123456789}),
            process_message=AsyncMock(),
            get_offset=AsyncMock(return_value=0),
            set_offset=AsyncMock(),
            claim_work_delivery=claim,
            complete_work_delivery=complete,
            retry_work_delivery=retry,
        )
        return poller, claim, complete, retry

    async def test_outbox_delivery_is_acknowledged_after_all_chunks_are_sent(self):
        poller, claim, complete, retry = self.make_poller()
        content = "x" * 4100
        claim.side_effect = [
            {
                "id": "delivery-1",
                "lease_token": "lease-1",
                "chat_id": 123456789,
                "content": content,
            },
            None,
        ]
        sent = []

        async def send(chat_id, chunk):
            sent.append((chat_id, chunk))

        with patch.object(poller, "_send_message", side_effect=send):
            await poller._deliver_pending_work()

        self.assertEqual([chat for chat, _ in sent], [123456789, 123456789])
        self.assertEqual("".join(chunk for _, chunk in sent), content)
        complete.assert_awaited_once_with("delivery-1", "lease-1")
        retry.assert_not_awaited()

    async def test_outbox_delivery_failure_releases_lease_for_retry(self):
        poller, claim, complete, retry = self.make_poller()
        with patch.object(
            poller, "_send_message", new_callable=AsyncMock,
            side_effect=RuntimeError("Telegram unavailable"),
        ):
            await poller._deliver_pending_work()

        complete.assert_not_awaited()
        retry.assert_awaited_once_with("delivery-1", "lease-1", "RuntimeError")

    async def test_outbox_cancellation_leaves_delivery_for_lease_recovery(self):
        poller, claim, complete, retry = self.make_poller()
        with patch.object(
            poller, "_send_message", new_callable=AsyncMock,
            side_effect=asyncio.CancelledError,
        ):
            with self.assertRaises(__import__("asyncio").CancelledError):
                await poller._deliver_pending_work()

        complete.assert_not_awaited()
        retry.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
