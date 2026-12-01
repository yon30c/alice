"""A1 proof: execute one real PydanticAI tool through the existing Ollama API.

Run with: uv run python scripts/a1_pydantic_ai_tool_check.py
"""
from __future__ import annotations

import asyncio
import os

from pydantic_ai import Agent
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

calls: list[tuple[int, int]] = []


def add_numbers(a: int, b: int) -> int:
    """Add two integers and record that Python executed the tool."""
    calls.append((a, b))
    return a + b


async def main() -> None:
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    model_name = os.environ.get("ALICE_AGENT_MODEL", "gemma4:e2b-it-q4_K_M")
    model = OllamaModel(
        model_name,
        provider=OllamaProvider(base_url=f"{base_url.rstrip('/')}/v1"),
    )
    agent = Agent(
        model,
        instructions=(
            "You are validating a local tool call. You must call add_numbers "
            "with a=19 and b=23, then report the returned result."
        ),
    )
    agent.tool_plain(add_numbers)

    result = await agent.run("Call add_numbers with 19 and 23. Do not calculate it yourself.")
    if not calls:
        raise RuntimeError("The model did not cause the Python tool to execute.")
    if calls != [(19, 23)]:
        raise RuntimeError(f"Unexpected tool arguments: {calls!r}")

    print(f"Executed Python tool arguments: {calls[0]}")
    print(f"Tool result: 42")
    print(f"Agent response: {result.output}")


if __name__ == "__main__":
    asyncio.run(main())
