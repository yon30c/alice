"""Private Telegram long-polling transport for Alice Core.

The transport owns Telegram delivery only. Conversation identity, inference,
memory, and agent tools remain in Alice Core.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

MAX_INBOUND_TEXT = 4000
MAX_OUTBOUND_TEXT = 4000
MAX_TELEGRAM_AUDIO_BYTES = 10 * 1024 * 1024
LONG_POLL_SECONDS = 25


class TelegramAPIError(RuntimeError):
    """A Telegram Bot API request failed."""


def parse_allowed_user_ids(value: str) -> frozenset[int]:
    """Parse a comma-separated allowlist of positive Telegram user IDs."""
    entries = [part.strip() for part in value.split(",") if part.strip()]
    if not entries:
        return frozenset()
    parsed: set[int] = set()
    for entry in entries:
        if not entry.isdecimal():
            raise ValueError("Telegram allowlist entries must be numeric user IDs.")
        user_id = int(entry)
        if user_id <= 0:
            raise ValueError("Telegram allowlist entries must be positive.")
        parsed.add(user_id)
    return frozenset(parsed)


def is_authorized_private_message(
    sender_id: object,
    chat_id: object,
    chat_type: object,
    allowed_user_ids: frozenset[int],
) -> bool:
    """Accept only an allowlisted sender in their own private chat."""
    return (
        isinstance(sender_id, int)
        and not isinstance(sender_id, bool)
        and isinstance(chat_id, int)
        and not isinstance(chat_id, bool)
        and chat_type == "private"
        and sender_id == chat_id
        and sender_id in allowed_user_ids
    )


def split_telegram_message(text: str, limit: int = MAX_OUTBOUND_TEXT) -> list[str]:
    """Split plain text into bounded Telegram messages without dropping text."""
    if limit < 1:
        raise ValueError("Message limit must be positive.")
    if not text:
        return [""]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at <= 0:
            split_at = limit
        else:
            split_at += 1
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:]
    if remaining:
        chunks.append(remaining)
    return chunks


ProcessMessage = Callable[[int, int, str], Awaitable[str]]
GetOffset = Callable[[], Awaitable[int]]
SetOffset = Callable[[int], Awaitable[None]]
ClaimWorkDelivery = Callable[[], Awaitable[dict[str, Any] | None]]
CompleteWorkDelivery = Callable[[str, str], Awaitable[None]]
RetryWorkDelivery = Callable[[str, str, str], Awaitable[None]]
TranscribeAudio = Callable[[bytes], Awaitable[str]]
SynthesizeVoice = Callable[[str], Awaitable[bytes]]


class TelegramPoller:
    """Long-poll Telegram and forward allowlisted private messages to Alice."""

    def __init__(
        self,
        token: str,
        allowed_user_ids: frozenset[int],
        *,
        process_message: ProcessMessage,
        get_offset: GetOffset,
        set_offset: SetOffset,
        claim_work_delivery: ClaimWorkDelivery | None = None,
        complete_work_delivery: CompleteWorkDelivery | None = None,
        retry_work_delivery: RetryWorkDelivery | None = None,
        transcribe_audio: TranscribeAudio | None = None,
        synthesize_voice: SynthesizeVoice | None = None,
    ) -> None:
        if not token.strip():
            raise ValueError("Telegram bot token is required.")
        if not allowed_user_ids:
            raise ValueError("At least one Telegram user ID must be allowlisted.")
        self._token = token.strip()
        self._allowed_user_ids = allowed_user_ids
        self._process_message = process_message
        self._get_offset = get_offset
        self._set_offset = set_offset
        self._claim_work_delivery = claim_work_delivery
        self._complete_work_delivery = complete_work_delivery
        self._retry_work_delivery = retry_work_delivery
        if any(callback is not None for callback in (
            claim_work_delivery, complete_work_delivery, retry_work_delivery
        )) and not all(callback is not None for callback in (
            claim_work_delivery, complete_work_delivery, retry_work_delivery
        )):
            raise ValueError("All Telegram work delivery callbacks must be configured together.")
        self._transcribe_audio = transcribe_audio
        self._synthesize_voice = synthesize_voice

    async def run(self) -> None:
        """Run until cancelled; transient failures are retried with a short delay."""
        try:
            offset = await self._get_offset()
        except Exception as error:
            logger.error(
                "Telegram polling is disabled: offset storage is unavailable (%s).",
                type(error).__name__,
            )
            return

        logger.info("Alice Telegram private-message polling started.")
        while True:
            try:
                try:
                    await self._deliver_pending_work()
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    # Outbox schema or storage outages must not disable inbound Telegram chat.
                    logger.warning(
                        "Telegram work-result outbox is temporarily unavailable (%s).",
                        type(error).__name__,
                    )
                response = await asyncio.to_thread(
                    self._api_call,
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": LONG_POLL_SECONDS,
                        "allowed_updates": ["message"],
                    },
                    LONG_POLL_SECONDS + 10,
                )
                updates = response.get("result", [])
                if not isinstance(updates, list):
                    raise TelegramAPIError("Telegram returned an invalid update list.")
                for update in updates:
                    if not isinstance(update, dict):
                        continue
                    update_id = update.get("update_id")
                    if not isinstance(update_id, int) or isinstance(update_id, bool):
                        continue
                    try:
                        await self._handle_update(update)
                    except asyncio.CancelledError:
                        raise
                    except Exception as error:
                        logger.exception(
                            "Telegram update processing failed; it will be retried (%s: %s).",
                            type(error).__name__,
                            error,
                        )
                        await asyncio.sleep(5)
                        break
                    next_offset = update_id + 1
                    await self._set_offset(next_offset)
                    offset = next_offset
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Telegram polling request failed; retrying (%s).",
                    type(error).__name__,
                )
                await asyncio.sleep(5)

    async def _deliver_pending_work(self, *, limit: int = 10) -> None:
        """Deliver durable completed-work messages and acknowledge only after Telegram accepts them."""
        if self._claim_work_delivery is None:
            return
        for _ in range(limit):
            delivery = await self._claim_work_delivery()
            if delivery is None:
                return
            delivery_id = delivery.get("id")
            lease_token = delivery.get("lease_token")
            chat_id = delivery.get("chat_id")
            content = delivery.get("content")
            if (
                not isinstance(delivery_id, str)
                or not isinstance(lease_token, str)
                or not isinstance(chat_id, int)
                or isinstance(chat_id, bool)
                or not isinstance(content, str)
                or not content.strip()
            ):
                logger.error("Telegram outbox returned an invalid delivery record.")
                if isinstance(delivery_id, str) and isinstance(lease_token, str):
                    await self._retry_work_delivery(delivery_id, lease_token, "invalid_outbox_record")
                continue
            try:
                for chunk in split_telegram_message(content):
                    await self._send_message(chat_id, chunk)
                await self._complete_work_delivery(delivery_id, lease_token)
                logger.info("Telegram background result delivered: delivery_id=%s", delivery_id)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Telegram background result delivery failed: delivery_id=%s error=%s",
                    delivery_id,
                    type(error).__name__,
                )
                await self._retry_work_delivery(
                    delivery_id, lease_token, type(error).__name__
                )

    async def _complete_work_delivery(self, delivery_id: str, lease_token: str) -> None:
        if self._complete_work_delivery is None:
            raise TelegramAPIError("Telegram outbox acknowledgement is not configured.")
        await self._complete_work_delivery(delivery_id, lease_token)

    async def _retry_work_delivery(
        self, delivery_id: str, lease_token: str, error_code: str
    ) -> None:
        if self._retry_work_delivery is None:
            raise TelegramAPIError("Telegram outbox retry handling is not configured.")
        await self._retry_work_delivery(delivery_id, lease_token, error_code)

    async def _handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not isinstance(message, dict):
            return

        sender = message.get("from")
        chat = message.get("chat")
        if not isinstance(sender, dict) or not isinstance(chat, dict):
            return
        user_id = sender.get("id")
        chat_id = chat.get("id")

        if not is_authorized_private_message(
            user_id,
            chat_id,
            chat.get("type"),
            self._allowed_user_ids,
        ):
            return

        text = message.get("text")
        if isinstance(text, str) and text.strip():
            if len(text) > MAX_INBOUND_TEXT:
                await self._send_message(
                    chat_id,
                    "Ese mensaje supera el límite de 4000 caracteres. Divídelo en varios mensajes.",
                )
                return
            await self._process_and_reply(chat_id, update["update_id"], text)
            return

        audio = message.get("voice") or message.get("audio")
        if isinstance(audio, dict):
            if self._transcribe_audio is None:
                await self._send_message(chat_id, "La recepción de notas de voz no está disponible.")
                return
            file_id = audio.get("file_id")
            file_size = audio.get("file_size")
            duration = audio.get("duration")
            if not isinstance(file_id, str) or not file_id:
                await self._send_message(chat_id, "No pude identificar el archivo de audio.")
                return
            if isinstance(file_size, int) and (
                isinstance(file_size, bool) or file_size > MAX_TELEGRAM_AUDIO_BYTES
            ):
                await self._send_message(chat_id, "El audio supera el límite de 10 MB.")
                return
            if isinstance(duration, (int, float)) and duration > 60:
                await self._send_message(chat_id, "La nota de voz supera el límite de 60 segundos.")
                return
            try:
                payload = await asyncio.to_thread(self._download_file, file_id)
                transcript = await self._transcribe_audio(payload)
            except ValueError:
                await self._send_message(
                    chat_id,
                    "No pude procesar el audio. Intenta enviar una nota de voz clara de hasta 60 segundos y menos de 10 MB.",
                )
                return
            await self._process_and_reply(
                chat_id,
                update["update_id"],
                transcript,
            )
            return

        await self._send_message(
            chat_id,
            "Puedo recibir texto y notas de voz. Envíame un mensaje escrito o una nota de voz.",
        )

    async def _process_and_reply(self, chat_id: int, update_id: int, text: str) -> None:
        response = await self._process_message(chat_id, update_id, text)
        for chunk in split_telegram_message(response):
            await self._send_message(chat_id, chunk)

        if self._synthesize_voice is None:
            return
        try:
            voice_payload = await self._synthesize_voice(response)
            await asyncio.to_thread(self._send_voice, chat_id, voice_payload)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Text has already been delivered; do not replay the agent turn on TTS failure.
            logger.warning("Telegram voice reply unavailable (%s).", type(error).__name__)
            try:
                await self._send_message(
                    chat_id,
                    "He enviado la respuesta en texto, pero no pude generar el audio esta vez.",
                )
            except Exception:
                logger.warning("Telegram voice fallback notice could not be delivered.")

    async def _send_message(self, chat_id: int, text: str) -> None:
        await asyncio.to_thread(
            self._api_call,
            "sendMessage",
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            35,
        )

    def _download_file(self, file_id: str) -> bytes:
        result = self._api_call("getFile", {"file_id": file_id}, 20).get("result")
        if not isinstance(result, dict):
            raise TelegramAPIError("Telegram returned invalid file metadata.")
        file_path = result.get("file_path")
        file_size = result.get("file_size")
        if (
            not isinstance(file_path, str)
            or not file_path
            or file_path.startswith("/")
            or ".." in file_path.split("/")
            or "?" in file_path
            or "#" in file_path
        ):
            raise TelegramAPIError("Telegram returned an invalid file path.")
        if isinstance(file_size, int) and file_size > MAX_TELEGRAM_AUDIO_BYTES:
            raise ValueError("Telegram audio exceeds the configured size limit.")
        url = f"https://api.telegram.org/file/bot{self._token}/{file_path}"
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                content_length = response.headers.get("Content-Length")
                if content_length and int(content_length) > MAX_TELEGRAM_AUDIO_BYTES:
                    raise ValueError("Telegram audio exceeds the configured size limit.")
                payload = response.read(MAX_TELEGRAM_AUDIO_BYTES + 1)
        except ValueError:
            raise
        except Exception as error:
            raise TelegramAPIError(type(error).__name__) from None
        if not payload or len(payload) > MAX_TELEGRAM_AUDIO_BYTES:
            raise ValueError("Telegram audio is empty or exceeds the configured size limit.")
        return payload

    def _send_voice(self, chat_id: int, payload: bytes) -> None:
        if not payload or len(payload) > MAX_TELEGRAM_AUDIO_BYTES:
            raise ValueError("Encoded Telegram voice is empty or too large.")
        boundary = f"----AliceTelegram{uuid.uuid4().hex}"
        fields = [
            ("chat_id", str(chat_id).encode("ascii")),
        ]
        body = bytearray()
        for name, value in fields:
            body.extend(f"--{boundary}\r\n".encode("ascii"))
            body.extend(
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii")
            )
            body.extend(value)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(
            b'Content-Disposition: form-data; name="voice"; filename="alice.ogg"\r\n'
        )
        body.extend(b"Content-Type: audio/ogg\r\n\r\n")
        body.extend(payload)
        body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode("ascii"))

        url = f"https://api.telegram.org/bot{self._token}/sendVoice"
        request = urllib.request.Request(
            url,
            data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            raise TelegramAPIError(type(error).__name__) from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramAPIError("Telegram returned ok=false for sendVoice.")

    def _api_call(
        self,
        method: str,
        payload: dict[str, Any],
        timeout: int,
    ) -> dict[str, Any]:
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            raise TelegramAPIError(type(error).__name__) from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramAPIError("Telegram returned ok=false.")
        return result
