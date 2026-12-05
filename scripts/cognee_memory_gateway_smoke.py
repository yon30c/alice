#!/usr/bin/env python3
"""Final disposable end-to-end check for Alice's native MemoryGateway.

This script is deliberately pinned to the existing local smoke PostgreSQL
instance and its non-production Cognee identity. It refuses other databases,
identities, or storage roots. It creates one uniquely named dataset and removes
that dataset in a finally block.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXPECTED_USER_ID = "b1fb4f85-c962-4e12-ad6b-b11d046a712c"
EXPECTED_EMAIL_PREFIX = "alice-gateway-smoke-"
EXPECTED_DB = {
    "DB_HOST": {"127.0.0.1", "localhost"},
    "DB_PORT": {"55432"},
    "DB_NAME": {"alice_cognee_smoke"},
    "DB_USERNAME": {"alice_smoke"},
}


def _require_smoke_environment() -> Path:
    smoke_value = os.environ.get("ALICE_COGNEE_SMOKE_ROOT", "")
    env_value = os.environ.get("COGNEE_ENV_FILE", "")
    if not smoke_value or not env_value:
        raise RuntimeError("Set ALICE_COGNEE_SMOKE_ROOT and COGNEE_ENV_FILE.")

    smoke_root = Path(smoke_value)
    env_file = Path(env_value)
    if not smoke_root.is_absolute() or not smoke_root.is_dir():
        raise RuntimeError("The smoke root must be an existing absolute directory.")
    smoke_root = smoke_root.resolve(strict=True)
    if not env_file.is_absolute() or not env_file.is_file():
        raise RuntimeError("The selected Cognee environment file must exist.")
    env_file = env_file.resolve(strict=True)
    if smoke_root not in env_file.parents:
        raise RuntimeError("The Cognee environment file must be inside the smoke root.")

    # Importing Cognee loads the explicitly selected file. Validate its effective
    # values before importing or invoking Alice's Gateway.
    import cognee  # noqa: F401
    from cognee.shared.env_file import resolve_env_file

    resolved_env_file = resolve_env_file()
    if resolved_env_file is None or Path(resolved_env_file) != env_file:
        raise RuntimeError(
            "Cognee did not load the explicitly selected smoke environment file."
        )

    if os.environ.get("DB_PROVIDER", "").lower() != "postgres":
        raise RuntimeError("The disposable check requires PostgreSQL relational metadata.")
    if os.environ.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() not in {
        "true", "1", "yes"
    }:
        raise RuntimeError("Cognee backend access control must be enabled.")
    if os.environ.get("ENABLE_AUTO_MIGRATIONS", "").lower() not in {"false", "0", "no"}:
        raise RuntimeError("Cognee automatic migrations must be disabled.")

    for setting, allowed in EXPECTED_DB.items():
        if os.environ.get(setting, "") not in allowed:
            raise RuntimeError(f"{setting} does not identify the approved disposable database.")

    if os.environ.get("ALICE_MEMORY_USER_ID", "") != EXPECTED_USER_ID:
        raise RuntimeError("The configured Cognee identity is not the disposable smoke user.")
    email = os.environ.get("ALICE_COGNEE_USER_EMAIL", "").lower()
    if not email.startswith(EXPECTED_EMAIL_PREFIX) or not email.endswith(".invalid"):
        raise RuntimeError("The configured Cognee email is not the disposable smoke identity.")

    for setting in ("SYSTEM_ROOT_DIRECTORY", "DATA_ROOT_DIRECTORY"):
        value = os.environ.get(setting, "")
        path = Path(value) if value else Path()
        if not value or not path.is_absolute() or not path.is_dir():
            raise RuntimeError(f"{setting} must be an existing absolute smoke directory.")
        resolved = path.resolve(strict=True)
        if smoke_root not in resolved.parents:
            raise RuntimeError(f"{setting} must be contained by the smoke root.")

    return smoke_root


async def _run() -> None:
    _require_smoke_environment()

    from alice.memory_gateway import MemoryGateway

    gateway = MemoryGateway()
    dataset_name = f"alice_final_smoke_{uuid4().hex}"
    original_text = (
        "Para la validación final de Alice, el color de referencia es azul cobalto."
    )
    replacement_text = (
        "Para la validación final de Alice, el color de referencia es verde esmeralda."
    )
    dataset_created = False

    try:
        existing = await gateway.list_datasets()
        if any(item.get("name") == dataset_name for item in existing):
            raise RuntimeError("The generated disposable dataset name already exists.")

        # Mark it eligible for exact-name cleanup before the first write: Cognee
        # may create the dataset even if a later step in remember() reports failure.
        dataset_created = True
        stored = await gateway.remember(original_text, dataset_name)
        if stored.get("status") != "stored" or not stored.get("dataset_id"):
            raise RuntimeError("MemoryGateway did not confirm the initial memory write.")
        dataset_id = UUID(stored["dataset_id"])
        print("PASS: remember")

        items = await gateway.list_memory_items(dataset_id)
        if len(items) != 1:
            raise RuntimeError(
                "The new disposable dataset does not contain exactly one item."
            )
        data_id = UUID(items[0]["id"])
        source = await gateway.get_memory_item(dataset_id, data_id)
        if source.get("content") != original_text:
            raise RuntimeError("The stored source text did not match the original input.")
        print("PASS: list and read")

        updated = await gateway.update_memory_item(
            dataset_id, data_id, replacement_text
        )
        if updated.get("status") not in {"incremental", "unchanged", "full_rebuild"}:
            raise RuntimeError(
                "Cognee did not confirm a successful source-item update."
            )
        if updated.get("data_id") != str(data_id):
            raise RuntimeError("The update did not preserve the original source-item ID.")

        replacement = await gateway.get_memory_item(dataset_id, data_id)
        if replacement.get("content") != replacement_text:
            raise RuntimeError("The updated source text was not persisted.")
        print(f"PASS: update ({updated['status']}; source ID preserved)")

        recalled = await gateway.recall(
            "¿Cuál es el color de referencia de Alice para la validación final?",
            dataset_ref=dataset_id,
            top_k=5,
        )
        recalled_text = json.dumps(recalled, ensure_ascii=False).casefold()
        if "verde esmeralda" not in recalled_text:
            raise RuntimeError("Graph recall did not return the updated memory.")
        print("PASS: recall updated memory")

        forgotten = await gateway.forget_item(dataset_id, data_id)
        if forgotten.get("status") != "success":
            raise RuntimeError("Cognee did not confirm exact-item deletion.")
        if await gateway.list_memory_items(dataset_id):
            raise RuntimeError("The source item remains after exact-item deletion.")
        print("PASS: forget item")

        deleted = await gateway.delete_dataset(dataset_id)
        if deleted.get("status") != "deleted":
            raise RuntimeError("Cognee did not confirm disposable dataset deletion.")
        if any(item.get("id") == str(dataset_id) for item in await gateway.list_datasets()):
            raise RuntimeError("The disposable dataset remains after deletion.")
        dataset_created = False
        print("PASS: delete dataset and verify absence")
    finally:
        # If any assertion or Cognee call fails after dataset creation, remove
        # only this run's unique dataset; never enumerate-delete other datasets.
        if dataset_created:
            remaining = await gateway.list_datasets()
            for item in remaining:
                if item.get("name") == dataset_name:
                    await gateway.delete_dataset(item["id"])
            if any(
                item.get("name") == dataset_name
                for item in await gateway.list_datasets()
            ):
                raise RuntimeError("Cleanup could not remove the disposable dataset.")


def main() -> int:
    try:
        asyncio.run(_run())
    except Exception as error:
        print(
            f"FAIL: disposable MemoryGateway check ({type(error).__name__}).",
            file=sys.stderr,
        )
        print("No production identity or dataset is eligible for this script.", file=sys.stderr)
        return 1

    print("PASS: final disposable MemoryGateway integration check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
