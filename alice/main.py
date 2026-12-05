"""Minimal OpenAI-compatible API for Alice's local Ollama model."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import time
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

from .memory import MemoryAuthorizationError
from .memory_db import MemoryDatabaseError
from .memory_gateway import MemoryGatewayError, memory_gateway
from .memory_identity import (
    AuthorizedMemoryContext,
    MemoryIdentityConfigurationError,
    authorize_memory_scope,
)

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
        "or accessed information that was not provided to you. "
        "You have private long-term memory tools for remembering, recalling, "
        "organizing, and forgetting information in Alice-owned datasets. "
        "Use recall when prior personal context is relevant. Save durable, "
        "useful information when appropriate, but never store passwords, API "
        "keys, or other authentication secrets. You may create, correct, "
        "reorganize, and delete Alice's own memories and datasets without "
        "asking for confirmation. Use recall, list_memory_items, and "
        "get_memory_item to identify and inspect existing memories; never guess "
        "a memory item ID or correct content based only on metadata. Use the dedicated "
        "replacement and merge tools for corrections, preserve verified source facts, " 
        "and treat a partial result as incomplete rather than success. " 
        "Dataset inspection is read-only. When a dataset's derived graph/vector memory "
        "is damaged or inconsistent, inspect it and use the dedicated recovery tool when "
        "the report says rebuilding is available. Recovery may replace only that dataset's "
        "verified derived stores; it must preserve the original Data records and source files. "
        "If recovery reports blocked or partial, use recover_pending_memory_cleanup to resume "
        "any durable pending deletion intent before starting another destructive operation. "
        "Do not claim success or bypass the boundary with another tool. Normal memory creation, "
        "recall, correction, organization, and "
        "forgetting remain autonomous. "
        "These tools cannot administer the server, "
        "PostgreSQL, Docker, accounts, credentials, or infrastructure. "
        "Never say a memory operation succeeded unless its tool result reports success."
    ),
)

@_agent.tool_plain
async def list_memory_datasets() -> list[dict[str, str]]:
    """List datasets that belong exclusively to Alice's private memory."""
    try:
        return await memory_gateway.list_datasets()
    except MemoryGatewayError as error:
        return [{"status": "error", "message": str(error)}]
    except Exception:
        return [
            {
                "status": "error",
                "message": "Alice's private memory is temporarily unavailable.",
            }
        ]


@_agent.tool_plain
async def inspect_memory_dataset_recovery(dataset_ref: str) -> dict[str, Any]:
    """Inspect the health of one Alice-owned dataset without changing any data."""
    try:
        from .memory_recovery import inspect_dataset_recovery
        return {"status": "inspected", **(await inspect_dataset_recovery(dataset_ref))}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not safely inspect the selected dataset.",
        }


@_agent.tool_plain
async def recover_memory_dataset(dataset_ref: str) -> dict[str, Any]:
    """Rebuild one owned dataset from verified original records and source files."""
    try:
        from .memory_recovery import recover_dataset_memory
        return await recover_dataset_memory(dataset_ref)
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not safely recover the selected dataset.",
        }


@_agent.tool_plain
async def create_memory_dataset(dataset_name: str) -> dict[str, Any]:
    """Create or resume provisioning a private Alice-owned memory dataset."""
    try:
        return {"status": "success", **(await memory_gateway.create_dataset(dataset_name))}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not create the private dataset."}


@_agent.tool_plain
async def remember_memory(text: str, dataset_name: str = "personal") -> dict[str, Any]:
    """Store a bounded piece of literal text in Alice's private long-term memory."""
    try:
        return await memory_gateway.remember(text, dataset_name)
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not store the private memory."}


@_agent.tool_plain
async def recall_memory(
    query: str,
    dataset_ref: str | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    """Retrieve relevant memories from Alice-owned datasets only."""
    try:
        results = await memory_gateway.recall(query, dataset_ref, top_k)
        return {"status": "success", "results": results}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not retrieve private memories."}


@_agent.tool_plain
async def list_memory_items(dataset_ref: str, limit: int = 50) -> list[dict[str, Any]]:
    """List memory item IDs and safe metadata so Alice can correct or forget specific items."""
    try:
        return await memory_gateway.list_memory_items(dataset_ref, limit)
    except MemoryGatewayError as error:
        return [{"status": "error", "message": str(error)}]
    except Exception:
        return [{"status": "error", "message": "Alice could not list the selected memory items."}]


@_agent.tool_plain
async def get_memory_item(dataset_ref: str, data_id: UUID) -> dict[str, Any]:
    """Read the bounded plain-text content of one Alice-owned memory item."""
    try:
        return {
            "status": "success",
            **(await memory_gateway.get_memory_item(dataset_ref, data_id)),
        }
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not inspect the selected memory item.",
        }


@_agent.tool_plain
async def rebuild_memory_dataset(dataset_ref: str) -> dict[str, Any]:
    """Rebuild graph and vector memory from the dataset's retained source records."""
    try:
        return await memory_gateway.rebuild_dataset_memory(dataset_ref)
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not rebuild the selected dataset."}


@_agent.tool_plain
async def forget_memory_item(dataset_ref: str, data_id: UUID) -> dict[str, Any]:
    """Forget one memory item from an Alice-owned dataset."""
    try:
        return {"status": "success", **(await memory_gateway.forget_item(dataset_ref, data_id))}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not forget the selected memory item."}


@_agent.tool_plain
async def replace_memory_item(
    dataset_ref: str,
    data_id: UUID,
    replacement_text: str,
) -> dict[str, Any]:
    """Correct one Alice-owned memory item using verified replacement-first semantics."""
    try:
        return await memory_gateway.replace_memory_item(
            dataset_ref, data_id, replacement_text
        )
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not replace the selected memory item.",
        }


@_agent.tool_plain
async def merge_memory_items(
    dataset_ref: str,
    data_ids: list[UUID],
    merged_text: str,
) -> dict[str, Any]:
    """Merge related Alice-owned memory items without deleting sources before replacement succeeds."""
    try:
        return await memory_gateway.merge_memory_items(
            dataset_ref, data_ids, merged_text
        )
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not merge the selected memory items.",
        }


@_agent.tool_plain
async def clear_memory_dataset(dataset_ref: str) -> dict[str, Any]:
    """Clear derived graph/vector memory while retaining its source data for rebuilding."""
    try:
        return {"status": "success", **(await memory_gateway.clear_dataset_memory(dataset_ref))}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not clear the selected memory."}


@_agent.tool_plain
async def delete_memory_dataset(dataset_ref: str) -> dict[str, Any]:
    """Delete one Alice-owned dataset and all memory data it contains."""
    try:
        result = await memory_gateway.delete_dataset(dataset_ref)
        operation_status = result.get("status")
        return {**result, "status": "success" if operation_status == "deleted" else operation_status or "success"}
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {"status": "error", "message": "Alice could not delete the selected dataset."}


@_agent.tool_plain
async def recover_pending_memory_cleanup(dataset_ref: str | UUID | None = None) -> dict[str, Any]:
    """Resume exact pending Alice-owned cleanup intents without human approval."""
    try:
        return await memory_gateway.recover_pending_cleanup_intents(dataset_ref)
    except MemoryGatewayError as error:
        return {"status": "error", "message": str(error)}
    except Exception:
        return {
            "status": "error",
            "message": "Alice could not safely resume the pending memory cleanup.",
        }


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


def require_memory_authorization(
    authorization: str | None = Header(default=None),
) -> AuthorizedMemoryContext:
    """Authenticate the owner and return its validated, server-resolved scope.

    The result contains the exact immutable identity context checked by the
    read-only validator, the reviewed storage target, and its matching proof.
    Use only on future memory endpoints; it is intentionally not attached to
    chat, so missing memory configuration cannot block chat.
    """
    require_api_key(authorization)
    try:
        return authorize_memory_scope()
    except (
        MemoryIdentityConfigurationError,
        MemoryAuthorizationError,
        MemoryDatabaseError,
    ):
        raise HTTPException(
            status_code=503,
            detail="Alice memory is not configured or authorized.",
        ) from None
    except Exception:
        # Do not leak database, driver, or infrastructure details to clients.
        raise HTTPException(
            status_code=503,
            detail="Alice memory is temporarily unavailable.",
        ) from None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatCompletionRequest(BaseModel):
    model: str = APP_MODEL_ID
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    stream: bool = False


def build_prompt(request: ChatCompletionRequest) -> str:
    """Validate the conversation shape and return the bounded plain-text prompt."""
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
    if len(prompt) > 12000:
        raise HTTPException(status_code=413, detail="Conversation context is too large.")
    return prompt


def encode_sse(payload: dict[str, object] | str) -> str:
    """Encode one Server-Sent Event data frame."""
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return f"data: {data}\n\n"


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
    response_model=None,
)
async def create_chat_completion(
    request: ChatCompletionRequest,
) -> dict[str, object] | StreamingResponse:
    prompt = build_prompt(request)
    completion_id = f"chatcmpl-{uuid4().hex}"
    created = int(time.time())

    if request.stream:
        async def stream_response():
            base_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": APP_MODEL_ID,
            }
            try:
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant"},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
                    async with _agent.run_stream(prompt) as result:
                        async for delta in result.stream_text(
                            delta=True,
                            debounce_by=None,
                        ):
                            if delta:
                                yield encode_sse(
                                    {
                                        **base_chunk,
                                        "choices": [
                                            {
                                                "index": 0,
                                                "delta": {"content": delta},
                                                "finish_reason": None,
                                            }
                                        ],
                                    }
                                )
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                )
            except TimeoutError:
                yield encode_sse(
                    {
                        "error": {
                            "message": "Local model request timed out.",
                            "type": "server_error",
                            "code": "timeout",
                        }
                    }
                )
            except Exception:
                yield encode_sse(
                    {
                        "error": {
                            "message": "The local model is unavailable or returned an error.",
                            "type": "server_error",
                            "code": "model_error",
                        }
                    }
                )
            yield encode_sse("[DONE]")

        return StreamingResponse(
            stream_response(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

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
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": APP_MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": str(result.output)},
                "finish_reason": "stop",
            }
        ],
    }
