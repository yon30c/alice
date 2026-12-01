"""A1 proof: persist and retrieve one memory using local Cognee + Ollama.

Run after exporting the variables from .env:
    uv run python scripts/a1_cognee_memory_check.py

This writes a small, persistent dataset; it does not prune or delete existing data.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path


async def main() -> None:
    required = (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_ENDPOINT",
        "LLM_API_KEY",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_MODEL",
        "EMBEDDING_ENDPOINT",
        "EMBEDDING_DIMENSIONS",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            "Missing Cognee configuration: " + ", ".join(missing)
            + ". Load the project's .env before running this script."
        )

    if os.environ["LLM_PROVIDER"] != "ollama":
        raise RuntimeError("A1 requires LLM_PROVIDER=ollama.")
    if os.environ["EMBEDDING_PROVIDER"] != "ollama":
        raise RuntimeError("A1 requires EMBEDDING_PROVIDER=ollama.")
    if os.environ["EMBEDDING_DIMENSIONS"] != "512":
        raise RuntimeError(
            "Expected 512 dimensions from the host's recorded Ollama model metadata; "
            "confirm the actual /api/embed vector length before changing this value."
        )

    data_root = Path(os.environ.get("ALICE_COGNEE_DATA", "./.local/cognee")).expanduser()
    data_root.mkdir(parents=True, exist_ok=True)

    import cognee
    from cognee.modules.search.types import SearchType

    cognee.config.set_graph_database_provider("ladybug")
    cognee.config.set_vector_db_provider("lancedb")
    cognee.config.data_root_directory(str(data_root / "data"))
    cognee.config.system_root_directory(str(data_root / "system"))

    dataset = os.environ.get("ALICE_COGNEE_DATASET", "alice_a1_smoke")
    fact = (
        "Alice A1 local memory check: the project name is Alice and its "
        "initial agent model is gemma4:e2b-it-q4_K_M."
    )

    await cognee.remember(
        fact,
        dataset_name=dataset,
        self_improvement=False,
    )
    results = await cognee.recall(
        query_text="What is the name of the assistant project?",
        query_type=SearchType.GRAPH_COMPLETION,
        datasets=[dataset],
    )

    if not results:
        raise RuntimeError("Cognee completed ingestion but returned no recall results.")

    first = results[0]
    print(f"Dataset: {dataset}")
    print(f"Cognee storage: {data_root.resolve()}")
    print(f"Recall result: {getattr(first, 'text', first)}")


if __name__ == "__main__":
    asyncio.run(main())
