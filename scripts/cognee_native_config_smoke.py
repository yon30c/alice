#!/usr/bin/env python3
"""Read-only configuration smoke check for native Cognee integration.

Requires a dedicated COGNEE_ENV_FILE and pre-created disposable storage roots.
It imports Cognee and verifies effective configuration, but does not connect to
PostgreSQL, create engines/datasets, or read/write memory.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def required_directory(name: str) -> Path:
    value = os.environ.get(name, "")
    if not value or value != value.strip():
        raise RuntimeError(f"{name} must point to an existing isolated directory.")
    path = Path(value)
    if not path.is_absolute() or not path.is_dir():
        raise RuntimeError(f"{name} must be an existing absolute directory.")
    return path.resolve(strict=True)


def main() -> int:
    smoke_root_value = os.environ.get("ALICE_COGNEE_SMOKE_ROOT", "")
    env_file_value = os.environ.get("COGNEE_ENV_FILE", "")
    if not smoke_root_value or not env_file_value:
        print(
            "FAIL: set ALICE_COGNEE_SMOKE_ROOT and COGNEE_ENV_FILE before starting Python.",
            file=sys.stderr,
        )
        return 2

    smoke_root = Path(smoke_root_value)
    env_file = Path(env_file_value)
    if not smoke_root.is_absolute() or not smoke_root.is_dir():
        print("FAIL: ALICE_COGNEE_SMOKE_ROOT must be an existing absolute directory.", file=sys.stderr)
        return 2
    smoke_root = smoke_root.resolve(strict=True)
    if not env_file.is_absolute() or not env_file.is_file():
        print("FAIL: COGNEE_ENV_FILE must be an existing absolute file.", file=sys.stderr)
        return 2
    env_file = env_file.resolve(strict=True)
    if smoke_root not in env_file.parents:
        print("FAIL: COGNEE_ENV_FILE must be inside ALICE_COGNEE_SMOKE_ROOT.", file=sys.stderr)
        return 2

    try:
        system_root = required_directory("SYSTEM_ROOT_DIRECTORY")
        data_root = required_directory("DATA_ROOT_DIRECTORY")
        if smoke_root not in system_root.parents or smoke_root not in data_root.parents:
            raise RuntimeError("Cognee storage roots must be descendants of the smoke root.")

        from alice.memory_storage import MemoryStorageTarget
        from alice.cognee_native import configure_native_cognee

        runtime = configure_native_cognee(
            MemoryStorageTarget(
                graph_provider="ladybug",
                graph_handler="ladybug",
                vector_provider="lancedb",
                vector_handler="lancedb",
                system_root_directory=str(system_root),
                data_root_directory=str(data_root),
            )
        )
    except Exception as error:
        print(f"FAIL: {type(error).__name__}: {error}", file=sys.stderr)
        return 1

    print("PASS: Cognee native configuration is effective.")
    print(f"Cognee: {runtime.cognee.__version__ if hasattr(runtime.cognee, '__version__') else 'installed'}")
    print("Graph: LadybugDB / native adapter / subprocess disabled")
    print("Vector: LanceDB / native adapter / subprocess disabled")
    print(f"System root: {runtime.system_root_directory}")
    print(f"Data root: {runtime.data_root_directory}")
    print("No database connection, dataset operation, or memory read/write was performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
