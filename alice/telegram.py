"""Private Telegram long-polling transport for Alice Core.

The transport owns Telegram delivery only. Conversation identity, inference,
memory, and agent tools remain in Alice Core.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

MAX_INBOUND_TEXT = 4000
MAX_OUTBOUND_TEXT = 4000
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
                    if not isinstance(update_id, int):
                        continue
                    try:
                        await self._handle_update(update)
                    except asyncio.CancelledError:
                        raise
                    except Exception as error:
                        logger.warning(
                            "Telegram update processing failed; it will be retried (%s).",
                            type(error).__name__,
                        )
                        await asyncio.sleep(5)
                        break
                    offset = update_id + 1
                    await self._set_offset(offset)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Telegram polling request failed; retrying (%s).",
                    type(error).__name__,
                )
                await asyncio.sleep(5)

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

        # Support private DMs only; matching IDs prevents group traffic.
        if not is_authorized_private_message(
            user_id,
            chat_id,
            chat.get("type"),
            self._allowed_user_ids,
        ):
            return

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            await self._send_message(
                chat_id,
                "Por ahora puedo procesar mensajes de texto. Envíame tu mensaje escrito.",
            )
            return
        if len(text) > MAX_INBOUND_TEXT:
            await self._send_message(
                chat_id,
                "Ese mensaje supera el límite de 4000 caracteres. Divídelo en varios mensajes.",
            )
            return

        update_id = update["update_id"]
        response = await self._process_message(chat_id, update_id, text)
        for chunk in split_telegram_message(response):
            await self._send_message(chat_id, chunk)

    async def _send_message(self, chat_id: int, text: str) -> None:
        await asyncio.to_thread(
            self._api_call,
            "sendMessage",
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            35,
        )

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
            # Never include the request URL or exception text: the URL contains the bot token.
            raise TelegramAPIError(type(error).__name__) from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramAPIError("Telegram returned ok=false.")
        return result
