"""Model-backed request routing for Alice Work."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from ollama import AsyncClient as OllamaAsyncClient

from alice.config import (
    OLLAMA_BASE_URL,
    AGENT_MODEL,
    CHAT_TIMEOUT_SECONDS,
    AGENT_CONTEXT_TOKENS,
    AGENT_MAX_TOKENS,
)
from alice.work.models import WorkRoutingDecision, WORK_ROUTING_INSTRUCTIONS

logger = logging.getLogger(__name__)

async def _route_persistent_turn(
    prompt: str,
    *,
    request_id: UUID | None,
    force_work: bool = False,
    persona: str,
) -> WorkRoutingDecision:
    """Make a bounded routing decision and model-authored acknowledgement."""
    client = OllamaAsyncClient(host=OLLAMA_BASE_URL)
    routing_instructions = WORK_ROUTING_INSTRUCTIONS
    if force_work:
        routing_instructions += (
            "\n\nFORCED WORK MODE: The configuration requires mode='work'. "
            "Return mode='work' and a concise, contextual response acknowledging "
            "the exact user request. Do not choose normal or tools."
        )
    try:
        response = await asyncio.wait_for(
            client.chat(
                model=AGENT_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": persona + "\n\n" + routing_instructions,
                    },
                    {"role": "user", "content": prompt},
                ],
                format=WorkRoutingDecision.model_json_schema(),
                think=False,
                options={
                    "temperature": 0,
                    "num_ctx": AGENT_CONTEXT_TOKENS,
                    "num_predict": AGENT_MAX_TOKENS,
                },
            ),
            timeout=CHAT_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.exception(
            "Alice request routing call failed: request_id=%s",
            str(request_id) if request_id is not None else "-",
        )
        raise

    content = response.message.content
    prompt_tokens = getattr(response, "prompt_eval_count", 0)
    output_tokens = getattr(response, "eval_count", 0)
    finish_reason = getattr(response, "done_reason", None)
    logger.info(
        "Alice request routing response: request_id=%s prompt_tokens=%s "
        "output_tokens=%s finish_reason=%s content_type=%s content_chars=%s",
        str(request_id) if request_id is not None else "-",
        prompt_tokens,
        output_tokens,
        finish_reason or "unknown",
        type(content).__name__,
        len(content) if isinstance(content, str) else 0,
    )

    if not isinstance(content, str) or not content.strip():
        logger.warning(
            "Alice request routing returned empty content; falling back to normal agent: request_id=%s",
            str(request_id) if request_id is not None else "-",
        )
        return WorkRoutingDecision(
            reason="El router devolvió una salida vacía; usar agente normal.",
            mode="normal",
            response="",
        )
    try:
        decision = WorkRoutingDecision.model_validate_json(content)
    except Exception as error:
        logger.warning(
            "Alice request routing schema validation failed; falling back to normal agent: "
            "request_id=%s error_type=%s",
            str(request_id) if request_id is not None else "-",
            type(error).__name__,
        )
        return WorkRoutingDecision(
            reason="El esquema del router no fue válido; usar agente normal.",
            mode="normal",
            response="",
        )

    if decision.mode == "tools" and decision.response:
        decision.response = ""
    return decision
