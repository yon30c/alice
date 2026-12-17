"""Telegram-to-conversation adapter for Alice."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from alice.api.models import ChatCompletionRequest, ChatMessage
from alice.config import APP_MODEL_ID
from alice.conversations import ConversationStore, ConversationStoreError


async def process_telegram_message(
    chat_id: int,
    update_id: int,
    text: str,
    *,
    store: ConversationStore,
    create_completion: Callable[[ChatCompletionRequest], Awaitable[Any]],
) -> str:
    """Run one Telegram update through Alice's canonical persistent chat path."""
    conversation_id = uuid5(NAMESPACE_URL, f"alice-telegram-chat:{chat_id}")
    request_id = uuid5(NAMESPACE_URL, f"alice-telegram-update:{chat_id}:{update_id}")
    await store.ensure_conversation(conversation_id, source="telegram")
    try:
        existing_status = await store.get_request_status(conversation_id, request_id)
    except ConversationStoreError:
        existing_status = None
    if existing_status == "failed":
        return (
            "El intento anterior de este mensaje terminó con un error y no lo repetiré "
            "automáticamente. Si quieres reintentarlo, envíame el mensaje de nuevo."
        )

    request = ChatCompletionRequest(
        model=APP_MODEL_ID,
        messages=[ChatMessage(role="user", content=text)],
        stream=False,
        conversation_id=conversation_id,
        conversation_action="continue",
        request_id=request_id,
    )
    response = await create_completion(request)
    if not isinstance(response, dict):
        raise RuntimeError("Alice returned an unexpected Telegram response type.")
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError("Alice returned an invalid Telegram response.") from error
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Alice returned an empty Telegram response.")
    return content
