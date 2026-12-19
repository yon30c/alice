"""LangChain-compatible tools for Alice's private long-term memory."""

from __future__ import annotations

import logging
from typing import Any, Callable

from langchain_core.tools import StructuredTool


def build_memory_tools(
    *,
    get_memory: Callable[[], Any],
    track_tool: Callable[[Any], Any],
    deny_background_write: Callable[..., Any],
    allow_write_tools: bool,
) -> list[StructuredTool]:
    """Build memory tools for the shared LangGraph ToolNode registry."""

    def memory_error(operation: str, error: Exception) -> dict[str, str]:
        logging.getLogger("alice").warning(
            "Alice memory operation %s failed (%s).",
            operation,
            type(error).__name__,
        )
        return {
            "status": "error",
            "message": "Alice's memory is currently unavailable or the operation failed.",
        }

    async def remember_memory(text: str) -> dict[str, Any]:
        """Store useful long-term information in Alice's private memory."""
        blocked = deny_background_write(
            "remember_memory", {"text": text}, allow_write_tools=allow_write_tools
        )
        if blocked is not None:
            return blocked
        if not text.strip() or len(text) > 10000:
            return {"status": "error", "message": "Memory text must contain 1–10000 characters."}
        try:
            result = await get_memory().add(text.strip(), user_id="alice", infer=True)
            if not result:
                return {"status": "no_memory_extracted", "results": []}
            return {"status": "stored", "results": result}
        except Exception as error:
            return memory_error("remember", error)

    async def recall_memory(query: str, top_k: int = 5) -> dict[str, Any]:
        """Search Alice's private memories for information relevant to a query."""
        if not query.strip() or not 1 <= top_k <= 20:
            return {"status": "error", "message": "Provide a query and top_k between 1 and 20."}
        try:
            result = await get_memory().search(
                query.strip(), filters={"user_id": "alice"}, top_k=top_k
            )
            return {"status": "success", **result}
        except Exception as error:
            return memory_error("recall", error)

    async def list_memories(limit: int = 100) -> dict[str, Any]:
        """List Alice's stored memories and their IDs."""
        if not 1 <= limit <= 500:
            return {"status": "error", "message": "Limit must be between 1 and 500."}
        try:
            result = await get_memory().get_all(
                filters={"user_id": "alice"}, top_k=limit
            )
            return {"status": "success", **result}
        except Exception as error:
            return memory_error("list", error)

    async def update_memory(memory_id: str, text: str) -> dict[str, Any]:
        """Replace the content of one existing Alice memory by its exact ID."""
        blocked = deny_background_write(
            "update_memory",
            {"memory_id": memory_id, "text": text},
            allow_write_tools=allow_write_tools,
        )
        if blocked is not None:
            return blocked
        if not memory_id.strip() or not text.strip() or len(text) > 10000:
            return {"status": "error", "message": "A memory ID and text of 1–10000 characters are required."}
        try:
            result = await get_memory().update(memory_id.strip(), text=text.strip())
            return {"status": "success", **result}
        except Exception as error:
            return memory_error("update", error)

    async def forget_memory(memory_id: str) -> dict[str, Any]:
        """Delete one Alice memory by its exact ID."""
        blocked = deny_background_write(
            "forget_memory", {"memory_id": memory_id}, allow_write_tools=allow_write_tools
        )
        if blocked is not None:
            return blocked
        if not memory_id.strip():
            return {"status": "error", "message": "A memory ID is required."}
        try:
            result = await get_memory().delete(memory_id.strip())
            return {"status": "success", **result}
        except Exception as error:
            return memory_error("forget", error)

    async def clear_memory() -> dict[str, Any]:
        """Delete all long-term memories belonging to Alice."""
        blocked = deny_background_write(
            "clear_memory", {}, allow_write_tools=allow_write_tools
        )
        if blocked is not None:
            return blocked
        try:
            result = await get_memory().delete_all(user_id="alice")
            return {"status": "success", **result}
        except Exception as error:
            return memory_error("clear", error)

    functions = (
        remember_memory,
        recall_memory,
        list_memories,
        update_memory,
        forget_memory,
        clear_memory,
    )
    return [
        StructuredTool.from_function(
            coroutine=track_tool(function),
            name=function.__name__,
            description=function.__doc__ or function.__name__,
        )
        for function in functions
    ]
