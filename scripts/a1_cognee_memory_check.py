"""A1 proof: persist and retrieve one memory using local Cognee + Ollama.

Run from the repository root:
    uv run python -u scripts/a1_cognee_memory_check.py

This writes a small, persistent dataset; it does not prune or delete existing data.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

from dotenv import load_dotenv

# Load the project configuration before validating required variables. Existing
# shell variables take precedence, so callers can still override .env explicitly.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env", override=False)


def checkpoint(message: str) -> None:
    """Emit an unbuffered progress marker to locate unexpected early exits."""
    print(f"[A1] {message}", flush=True)


def verify_embedding_dimension() -> int:
    endpoint = os.environ["EMBEDDING_ENDPOINT"]
    model = os.environ["EMBEDDING_MODEL"]
    configured_dimensions = int(os.environ["EMBEDDING_DIMENSIONS"])
    payload = json.dumps(
        {
            "model": model,
            "input": "Alice local embedding dimension check",
        }
    ).encode("utf-8")
    request = Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=60) as response:
        result = json.load(response)

    vectors = result.get("embeddings")
    if not vectors or not vectors[0]:
        raise RuntimeError(f"Ollama returned no embedding vector: {result!r}")

    actual_dimensions = len(vectors[0])
    print(f"Ollama embedding dimensions: {actual_dimensions}", flush=True)
    print(f"Cognee configured dimensions: {configured_dimensions}", flush=True)
    if actual_dimensions != configured_dimensions:
        raise RuntimeError(
            "Embedding dimension mismatch. Update EMBEDDING_DIMENSIONS only after "
            "confirming the actual Ollama output and then rerun this check."
        )
    return actual_dimensions


async def main() -> None:
    checkpoint("starting Cognee memory check")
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
            + ". Add the missing values to the project's .env file."
        )

    if os.environ["LLM_PROVIDER"] != "ollama":
        raise RuntimeError("A1 requires LLM_PROVIDER=ollama.")
    if os.environ["EMBEDDING_PROVIDER"] != "ollama":
        raise RuntimeError("A1 requires EMBEDDING_PROVIDER=ollama.")

    checkpoint("verifying Ollama embedding dimensions")
    verify_embedding_dimension()
    checkpoint("embedding dimension verified")

    data_root = Path(os.environ.get("ALICE_COGNEE_DATA", "./.local/cognee")).expanduser()
    data_root.mkdir(parents=True, exist_ok=True)

    checkpoint("checking CPU-compatible LanceDB import")
    import lancedb
    print(f"LanceDB module: {lancedb.__file__}", flush=True)
    checkpoint("LanceDB import completed")

    checkpoint("importing Cognee")
    import cognee
    from cognee.modules.search.types import SearchType
    checkpoint("Cognee imports completed")

    checkpoint("configuring local graph, vector, and storage providers")
    cognee.config.set_graph_database_provider("ladybug")
    cognee.config.set_vector_db_provider("lancedb")
    cognee.config.data_root_directory(str(data_root / "data"))
    cognee.config.system_root_directory(str(data_root / "system"))
    checkpoint("Cognee configuration completed")

    dataset = os.environ.get("ALICE_COGNEE_DATASET", "alice_a1_smoke")
    fact = (
        "Alice A1 local memory check: the project name is Alice and its "
        "initial agent model is gemma4:e2b-it-q4_K_M."
    )

    checkpoint(f"calling cognee.remember() for dataset {dataset!r}")
    await cognee.remember(
        fact,
        dataset_name=dataset,
        self_improvement=False,
    )
    checkpoint("cognee.remember() completed")

    checkpoint("calling cognee.recall()")
    results = await cognee.recall(
        query_text="What is the name of the assistant project?",
        query_type=SearchType.GRAPH_COMPLETION,
        datasets=[dataset],
    )
    checkpoint("cognee.recall() completed")

    if not results:
        raise RuntimeError("Cognee completed ingestion but returned no recall results.")

    first = results[0]
    print(f"Dataset: {dataset}", flush=True)
    print(f"Cognee storage: {data_root.resolve()}", flush=True)
    print(f"Recall result: {getattr(first, 'text', first)}", flush=True)


if __name__ == "__main__":
    checkpoint("entering asyncio event loop")
    asyncio.run(main())
    checkpoint("script completed normally")
