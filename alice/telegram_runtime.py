"""Telegram-to-conversation adapter for Alice."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import NAMESPACE_URL, uuid5
from typing import Any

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
    if text.strip().casefold() in {"/status", "/trabajos", "/estado"}:
        works = await store.list_active_work()
        if not works:
            return "No hay trabajos activos ni esperando una aclaración."
        lines = ["Estos son los trabajos que Alice tiene en curso:"]
        for item in works:
            state = item["work_state"] if isinstance(item["work_state"], dict) else {}
            progress = state.get("progress", [])
            latest = progress[-1] if isinstance(progress, list) and progress else None
            if item["status"] == "waiting":
                status_label = "esperando tu aclaración"
            elif item["lease_active"]:
                status_label = "en curso"
            else:
                status_label = "interrumpido; requiere recuperación"
            source_label = "Telegram" if item["source"] == "telegram" else "otra interfaz"
            lines.append(
                f"• {item['objective']} — {status_label} (origen: {source_label})."
            )
            if isinstance(latest, str) and latest.strip():
                lines.append(f"  Último avance: {latest[:500]}")
        lines.append(
            "Las aclaraciones deben enviarse en la conversación original donde comenzó cada trabajo."
        )
        return "\n".join(lines)

    conversation_id = uuid5(NAMESPACE_URL, f"alice-telegram-chat:{chat_id}")
    request_id = uuid5(NAMESPACE_URL, f"alice-telegram-update:{chat_id}:{update_id}")
    await store.ensure_conversation(conversation_id, source="telegram")
    try:
        existing_status = await store.get_request_status(conversation_id, request_id)
    except ConversationStoreError:
        existing_status = None
    if existing_status == "waiting":
        existing_work = await store.get_work(conversation_id, request_id)
        work_state = (
            existing_work["work_state"]
            if existing_work is not None and isinstance(existing_work["work_state"], dict)
            else {}
        )
        pending_question = work_state.get("pending_question")
        if isinstance(pending_question, str) and pending_question.strip():
            return pending_question
        raise ConversationStoreError(
            "A waiting Telegram work request has no persisted clarification question."
        )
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
    request._telegram_chat_id = chat_id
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
