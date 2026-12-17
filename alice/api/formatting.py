"""Small request and streaming-format helpers for Alice's API."""

from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from alice.api.models import ChatCompletionRequest
from alice.config import (
    AGENT_PROMPT_BUDGET_TOKENS,
    APP_MODEL_ID,
)
from alice.api.conversation import estimate_tokens


def build_prompt(request: ChatCompletionRequest) -> str:
    """Validate the conversation shape and enforce the reserved prompt budget."""
    if request.model != APP_MODEL_ID:
        raise HTTPException(status_code=404, detail="Unknown Alice model.")
    if request.messages[-1].role != "user":
        raise HTTPException(
            status_code=400,
            detail="The final message must be from the user.",
        )

    prompt = "\n".join(
        f"{message.role}: {message.content}" for message in request.messages
    )
    if estimate_tokens(prompt) > AGENT_PROMPT_BUDGET_TOKENS:
        raise HTTPException(
            status_code=413,
            detail="Conversation context exceeds Alice's reserved prompt budget.",
        )
    return prompt


def encode_sse(payload: dict[str, object] | str) -> str:
    """Encode one Server-Sent Event data frame."""
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return f"data: {data}\n\n"


def _persistent_replay_stream(
    *,
    completion_id: str,
    created: int,
    content: str,
) -> StreamingResponse:
    async def stream_response():
        base = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": APP_MODEL_ID,
        }
        yield encode_sse({
            **base,
            "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
        })
        if content:
            yield encode_sse({
                **base,
                "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
            })
        yield encode_sse({
            **base,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        })
        yield encode_sse("[DONE]")

    return StreamingResponse(
        stream_response(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
