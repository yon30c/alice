"""Minimal OpenAI-compatible API for Alice's local Ollama model."""

from __future__ import annotations

import asyncio
import hmac
import os
import time
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

APP_MODEL_ID = "alice-local"
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
AGENT_MODEL = os.getenv("ALICE_AGENT_MODEL", "gemma4:e2b-it-q4_K_M")
CHAT_TIMEOUT_SECONDS = float(os.getenv("ALICE_CHAT_TIMEOUT_SECONDS", "120"))

_model = OllamaModel(
    AGENT_MODEL,
    provider=OllamaProvider(base_url=f"{OLLAMA_BASE_URL}/v1"),
)
_agent = Agent(
    _model,
    instructions=(
        "You are Alice, a helpful personal assistant. "
        "Answer clearly and naturally. Do not claim to have performed actions "
        "or accessed information that was not provided to you."
    ),
)

app = FastAPI(
    title="Alice Core",
    version="0.1.0",
    description="Local-first personal assistant API.",
)


def require_api_key(authorization: str | None = Header(default=None)) -> None:
    """Require a configured Bearer token for all OpenAI-compatible endpoints."""
    expected = os.getenv("ALICE_API_KEY", "")
    if len(expected) < 32:
        raise HTTPException(
            status_code=503,
            detail="Alice API authentication is not configured.",
        )

    scheme, separator, supplied = (authorization or "").partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not hmac.compare_digest(supplied, expected)
    ):
        raise HTTPException(
            status_code=401,
            detail="A valid Bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatCompletionRequest(BaseModel):
    model: str = APP_MODEL_ID
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    stream: bool = False


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness endpoint; does not claim that Ollama is reachable."""
    return {"status": "ok", "service": "alice-core"}


@app.get("/v1/models", dependencies=[Depends(require_api_key)])
async def list_models() -> dict[str, object]:
    return {
        "object": "list",
        "data": [
            {
                "id": APP_MODEL_ID,
                "object": "model",
                "created": 0,
                "owned_by": "alice",
            }
        ],
    }


@app.post(
    "/v1/chat/completions",
    dependencies=[Depends(require_api_key)],
)
async def create_chat_completion(request: ChatCompletionRequest) -> dict[str, object]:
    if request.model != APP_MODEL_ID:
        raise HTTPException(status_code=404, detail="Unknown Alice model.")
    if request.stream:
        raise HTTPException(
            status_code=501,
            detail="Streaming is not implemented yet; send stream=false.",
        )
    if request.messages[-1].role != "user":
        raise HTTPException(
            status_code=400,
            detail="The final message must be from the user.",
        )

    prompt = "\n".join(
        f"{message.role}: {message.content}" for message in request.messages
    )
    if len(prompt) > 12000:
        raise HTTPException(status_code=413, detail="Conversation context is too large.")

    try:
        result = await asyncio.wait_for(
            _agent.run(prompt),
            timeout=CHAT_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Local model request timed out.") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="The local model is unavailable or returned an error.",
        ) from exc

    return {
        "id": f"chatcmpl-{uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": APP_MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": str(result.output)},
                "finish_reason": "stop",
            }
        ],
    }
