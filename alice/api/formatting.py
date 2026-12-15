"""Small request and streaming-format helpers for Alice's API."""

from __future__ import annotations

import json

from fastapi import HTTPException

from alice.api.models import ChatCompletionRequest
from alice.config import (
    AGENT_PROMPT_BUDGET_TOKENS,
    APP_MODEL_ID,
)
from alice.summaries import estimate_tokens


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
