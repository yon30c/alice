#!/usr/bin/env python3
"""Guarded production-only Cognee memory check across two fresh Python processes.

This is an explicitly destructive-to-its-own-data validation: it creates one
uniquely named Alice dataset, verifies persistence in a second process, then
updates and deletes only that dataset. It never runs migrations or touches
existing datasets.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PRODUCTION_ROOT = Path("/srv/alice/cognee")
PRODUCTION_EMAIL = "alice-memory@example.invalid"
PRODUCTION_DB = {
    "DB_HOST": {"127.0.0.1", "localhost"},
    "DB_PORT": {"5432"},
    "DB_NAME": {"alice"},
    "DB_USERNAME": {"alice_app"},
}
ORIGINAL_TEMPLATE = (
    "Alice production persistence validation {marker}: el color de referencia es azul cobalto."
)
UPDATED_TEMPLATE = (
    "Alice production persistence validation {marker}: el color de referencia es verde esmeralda."
)


class SmokeCheckError(RuntimeError):
    """Sanitized, actionable production-smoke failure."""


def _production_gateway():
    env_value = os.environ.get("COGNEE_ENV_FILE", "")
    if not env_value or env_value != env_value.strip():
        raise SmokeCheckError("COGNEE_ENV_FILE must select Alice's private environment file.")
    env_file = Path(env_value).expanduser()
    if not env_file.is_absolute() or not env_file.is_file():
        raise SmokeCheckError("COGNEE_ENV_FILE must be an existing absolute file.")

    try:
        import cognee  # noqa: F401
        from cognee.shared.env_file import resolve_env_file
        resolved = resolve_env_file()
        if resolved is None or Path(resolved).resolve() != env_file.resolve():
            raise SmokeCheckError("Cognee did not load the explicitly selected environment file.")

        required = {
            "DB_PROVIDER": "postgres",
            "ENABLE_BACKEND_ACCESS_CONTROL": "true",
            "ENABLE_AUTO_MIGRATIONS": "false",
            "ALICE_COGNEE_USER_EMAIL": PRODUCTION_EMAIL,
        }
        for name, expected in required.items():
            if os.environ.get(name, "").lower() != expected:
                raise SmokeCheckError(f"{name} does not match the approved production setting.")

        for name, allowed in PRODUCTION_DB.items():
            if os.environ.get(name, "") not in allowed:
                raise SmokeCheckError(f"{name} does not identify the approved production database.")

        user_id = os.environ.get("ALICE_MEMORY_USER_ID", "")
        try:
            UUID(user_id)
        except (TypeError, ValueError):
            raise SmokeCheckError("ALICE_MEMORY_USER_ID is missing or invalid.") from None

        if os.environ.get("LLM_PROVIDER", "").lower() != "ollama" or os.environ.get(
            "EMBEDDING_PROVIDER", ""
        ).lower() != "ollama":
            raise SmokeCheckError("Cognee LLM and embedding providers must both be local Ollama.")

        for name in ("LLM_ENDPOINT", "EMBEDDING_ENDPOINT"):
            endpoint = urlsplit(os.environ.get(name, ""))
            if (
                endpoint.scheme != "http"
                or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}
                or endpoint.port != 11434
            ):
                raise SmokeCheckError(f"{name} must point to the local Ollama service.")

        from alice.cognee_native import configure_native_cognee
        from alice.memory_storage import MemoryStorageTarget
        from alice.memory_paths import validate_memory_root

        roots = {}
        for name in ("SYSTEM_ROOT_DIRECTORY", "DATA_ROOT_DIRECTORY"):
            value = os.environ.get(name, "")
            path = Path(value) if value else Path()
            if not value or not path.is_absolute():
                raise SmokeCheckError(f"{name} must be an existing production directory.")
            root = validate_memory_root(path)
            try:
                root.relative_to(PRODUCTION_ROOT)
            except ValueError:
                raise SmokeCheckError(f"{name} must remain inside /srv/alice/cognee.") from None
            if root == PRODUCTION_ROOT or not os.access(root, os.R_OK | os.W_OK | os.X_OK):
                raise SmokeCheckError(f"{name} is not safely accessible by this process.")
            roots[name] = root

        if roots["SYSTEM_ROOT_DIRECTORY"] == roots["DATA_ROOT_DIRECTORY"]:
            raise SmokeCheckError("Production system and data roots must be separate.")

        configure_native_cognee(
            MemoryStorageTarget(
                graph_provider="ladybug",
                graph_handler="ladybug",
                vector_provider="lancedb",
                vector_handler="lancedb",
                system_root_directory=str(roots["SYSTEM_ROOT_DIRECTORY"]),
                data_root_directory=str(roots["DATA_ROOT_DIRECTORY"]),
            )
        )
        from alice.memory_gateway import MemoryGateway
        return MemoryGateway()
    except SmokeCheckError:
        raise
    except Exception as error:
        raise SmokeCheckError(
            f"Production Cognee configuration failed ({type(error).__name__})."
        ) from None


def _write_state(path: Path, value: dict) -> None:
    payload = json.dumps(value, ensure_ascii=False)
    flags = os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _read_state(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("dataset_name"), str)
            or not value["dataset_name"].startswith("alice_prod_validation_")
            or len(value["dataset_name"]) != len("alice_prod_validation_") + 32
            or any(c not in "0123456789abcdef" for c in value["dataset_name"].removeprefix("alice_prod_validation_"))
            or not isinstance(value.get("claimed"), bool)
        ):
            raise ValueError
        dataset_id = value.get("dataset_id")
        if dataset_id is not None:
            if not isinstance(dataset_id, str):
                raise ValueError
            UUID(dataset_id)
        return value
    except Exception:
        raise SmokeCheckError("The private smoke state file is missing or invalid.") from None


async def _cleanup_dataset(gateway, dataset_name: str, expected_id: str | None = None) -> None:
    suffix = dataset_name.removeprefix("alice_prod_validation_")
    if (
        not dataset_name.startswith("alice_prod_validation_")
        or len(suffix) != 32
        or any(c not in "0123456789abcdef" for c in suffix)
    ):
        raise SmokeCheckError("Refusing cleanup outside the unique production-validation namespace.")
    matches = [
        item for item in await gateway.list_datasets()
        if item.get("name") == dataset_name
    ]
    if len(matches) > 1:
        raise SmokeCheckError("More than one dataset matched this unique validation name.")
    if matches:
        dataset_id = str(matches[0].get("id", ""))
        if expected_id is not None and dataset_id != expected_id:
            raise SmokeCheckError("The validation dataset ID does not match its recorded ID.")
        await gateway.delete_dataset(UUID(dataset_id))
    remaining = [
        item for item in await gateway.list_datasets()
        if item.get("name") == dataset_name
        or (expected_id is not None and item.get("id") == expected_id)
    ]
    if remaining:
        raise SmokeCheckError("The exact validation dataset could not be confirmed absent.")
    print("PASS: exact validation dataset removed and absence verified.")


async def _write_phase(gateway, state_path: Path, dataset_name: str) -> None:
    if any(item.get("name") == dataset_name for item in await gateway.list_datasets()):
        raise SmokeCheckError("The generated validation dataset name already exists.")
    marker = dataset_name.removeprefix("alice_prod_validation_")
    original = ORIGINAL_TEMPLATE.format(marker=marker)
    updated = UPDATED_TEMPLATE.format(marker=marker)
    try:
        _write_state(state_path, {"dataset_name": dataset_name, "claimed": True})
        stored = await gateway.remember(original, dataset_name)
        if stored.get("status") != "stored" or not stored.get("dataset_id"):
            raise SmokeCheckError("Cognee did not confirm the production memory write.")
        dataset_id = str(UUID(stored["dataset_id"]))
        _write_state(
            state_path,
            {
                "dataset_name": dataset_name,
                "dataset_id": dataset_id,
                "claimed": True,
                "original_text": original,
                "updated_text": updated,
            },
        )
        print("PASS: production dataset and memory written in process 1.")
    except Exception:
        try:
            await _cleanup_dataset(gateway, dataset_name)
        except Exception:
            print(
                f"WARNING: automatic cleanup could not be confirmed for {dataset_name}.",
                file=sys.stderr,
            )
        raise


async def _verify_phase(gateway, state_path: Path) -> None:
    state = _read_state(state_path)
    name = state["dataset_name"]
    if not state.get("claimed") or not state.get("dataset_id"):
        raise SmokeCheckError("The validation state does not identify a created dataset.")
    dataset_id = state["dataset_id"]
    try:
        datasets = await gateway.list_datasets()
        matches = [
            item for item in datasets
            if item.get("name") == name and item.get("id") == dataset_id
        ]
        if len(matches) != 1:
            raise SmokeCheckError("The production dataset did not survive the process boundary.")
        print("PASS: dataset metadata persisted into fresh process 2.")

        items = await gateway.list_memory_items(UUID(dataset_id))
        if len(items) != 1:
            raise SmokeCheckError("The validation dataset does not contain exactly one source item.")
        data_id = UUID(items[0]["id"])
        source = await gateway.get_memory_item(UUID(dataset_id), data_id)
        if source.get("content") != state["original_text"]:
            raise SmokeCheckError("The original source text did not persist across processes.")
        print("PASS: PostgreSQL source metadata and local text file persisted.")

        recalled = await gateway.recall(
            "¿Cuál es el color de referencia de Alice en esta validación?",
            dataset_ref=UUID(dataset_id),
            top_k=5,
        )
        if "azul cobalto" not in json.dumps(recalled, ensure_ascii=False).casefold():
            raise SmokeCheckError("Graph recall could not retrieve the persisted original memory.")
        print("PASS: graph recall works after a fresh process start.")

        updated = await gateway.update_memory_item(
            UUID(dataset_id), data_id, state["updated_text"]
        )
        if updated.get("status") not in {"incremental", "unchanged", "full_rebuild"}:
            raise SmokeCheckError("Cognee did not confirm the production memory update.")
        if updated.get("data_id") != str(data_id):
            raise SmokeCheckError("The update did not preserve the source-item ID.")
        source = await gateway.get_memory_item(UUID(dataset_id), data_id)
        if source.get("content") != state["updated_text"]:
            raise SmokeCheckError("The updated production source text was not persisted.")
        recalled = await gateway.recall(
            "¿Cuál es el color de referencia actualizado de Alice en esta validación?",
            dataset_ref=UUID(dataset_id),
            top_k=5,
        )
        if "verde esmeralda" not in json.dumps(recalled, ensure_ascii=False).casefold():
            raise SmokeCheckError("Graph recall did not return the updated production memory.")
        print("PASS: update and graph recall of replacement memory.")

        forgotten = await gateway.forget_item(UUID(dataset_id), data_id)
        if forgotten.get("status") != "success" or await gateway.list_memory_items(UUID(dataset_id)):
            raise SmokeCheckError("Exact-item deletion was not confirmed.")
        print("PASS: exact source-item deletion.")

        await _cleanup_dataset(gateway, name, dataset_id)
    except Exception:
        try:
            await _cleanup_dataset(gateway, name, dataset_id)
        except Exception:
            print(
                f"WARNING: cleanup remains unconfirmed for dataset {name} ({dataset_id}).",
                file=sys.stderr,
            )
        raise


async def _cleanup_phase(gateway, state_path: Path, dataset_name: str) -> None:
    if not state_path.is_file():
        raise SmokeCheckError("The recovery state file is missing; refusing dataset cleanup.")
    state = _read_state(state_path)
    if state["dataset_name"] != dataset_name:
        raise SmokeCheckError("The recovery state does not match the requested dataset name.")
    if not state["claimed"]:
        print("PASS: no dataset was created; any pre-existing name collision was left untouched.")
        return
    await _cleanup_dataset(gateway, dataset_name, state.get("dataset_id"))


def _run_child(phase: str, state_path: Path, dataset_name: str) -> int:
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--confirm-production-write",
        "--_phase", phase,
        "--_state-file", str(state_path),
        "--_dataset-name", dataset_name,
    ]
    return subprocess.run(command, cwd=ROOT, env=os.environ.copy(), check=False).returncode


async def _child_main(phase: str, state_path: Path, dataset_name: str) -> None:
    gateway = _production_gateway()
    if phase == "write":
        await _write_phase(gateway, state_path, dataset_name)
    elif phase == "verify":
        await _verify_phase(gateway, state_path)
    else:
        await _cleanup_phase(gateway, state_path, dataset_name)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-production-write",
        action="store_true",
        help="explicitly authorize one temporary dataset write/update/delete in production",
    )
    parser.add_argument("--_phase", choices=("write", "verify", "cleanup"), help=argparse.SUPPRESS)
    parser.add_argument("--_state-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--_dataset-name", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if not args.confirm_production_write:
        parser.error("production writes require --confirm-production-write")
    if args._phase:
        if args._state_file is None or not args._dataset_name:
            parser.error("internal phase arguments are incomplete")
        try:
            asyncio.run(_child_main(args._phase, args._state_file, args._dataset_name))
        except Exception as error:
            print(
                f"FAIL: production memory validation ({type(error).__name__}).",
                file=sys.stderr,
            )
            return 1
        return 0

    dataset_name = f"alice_prod_validation_{uuid4().hex}"
    print(f"Temporary validation dataset: {dataset_name}")
    fd, state_name = tempfile.mkstemp(prefix="alice-prod-memory-", suffix=".json")
    state_path = Path(state_name)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"dataset_name": dataset_name, "claimed": False}, handle)
        handle.flush()
        os.fsync(handle.fileno())

    try:
        if _run_child("write", state_path, dataset_name) != 0:
            cleanup = _run_child("cleanup", state_path, dataset_name)
            if cleanup != 0:
                print(
                    f"MANUAL CLEANUP REQUIRED: inspect only dataset {dataset_name}; "
                    f"state file: {state_path}",
                    file=sys.stderr,
                )
                return 2
            state_path.unlink(missing_ok=True)
            return 1

        if _run_child("verify", state_path, dataset_name) != 0:
            cleanup = _run_child("cleanup", state_path, dataset_name)
            if cleanup != 0:
                print(
                    f"MANUAL CLEANUP REQUIRED: inspect only dataset {dataset_name}; "
                    f"state file: {state_path}",
                    file=sys.stderr,
                )
                return 2
            state_path.unlink(missing_ok=True)
            return 1

        state_path.unlink(missing_ok=True)
        print("PASS: production memory validation across two fresh Python processes.")
        return 0
    except KeyboardInterrupt:
        cleanup = _run_child("cleanup", state_path, dataset_name)
        if cleanup != 0:
            print(
                f"MANUAL CLEANUP REQUIRED: inspect only dataset {dataset_name}; "
                f"state file: {state_path}",
                file=sys.stderr,
            )
            return 2
        state_path.unlink(missing_ok=True)
        print("Interrupted; exact temporary dataset was removed.", file=sys.stderr)
        return 130
    finally:
        if state_path.exists():
            # Keep the small, mode-0600 recovery record if cleanup was not confirmed.
            pass


if __name__ == "__main__":
    raise SystemExit(main())
