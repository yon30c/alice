"""Minimal native Cognee configuration for Alice's embedded memory stores.

This module uses Cognee's public configuration API and native adapters. It does
not create databases, datasets, users, workers, subprocesses, or memory records.
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from .memory_storage import MemoryStorageTarget
from .memory_paths import validate_memory_root


class CogneeNativeConfigurationError(RuntimeError):
    """Cognee's effective configuration differs from Alice's selected runtime."""


_BOOTSTRAPPED_ENV_FILE: Path | None = None
_BOOTSTRAPPED_SETTINGS: dict[str, str] | None = None
_ENVIRONMENT_SETTINGS = (
    "ALICE_MEMORY_USER_ID",
    "ALICE_COGNEE_USER_EMAIL",
    "SYSTEM_ROOT_DIRECTORY",
    "DATA_ROOT_DIRECTORY",
)


@dataclass(frozen=True, slots=True)
class CogneeNativeRuntime:
    """Cognee module and the verified local storage configuration."""

    cognee: ModuleType
    system_root_directory: Path
    data_root_directory: Path


def bootstrap_cognee_environment() -> ModuleType:
    """Load Cognee's explicitly selected environment before Alice reads its settings.

    Cognee loads the selected dotenv file during its first import. Keep this gate
    independent from storage configuration so identity resolution can safely run
    immediately afterwards. Importing Cognee is cached by Python, so repeated
    calls verify the same selection without reloading the package.
    """
    env_file_value = os.environ.get("COGNEE_ENV_FILE", "")
    if not env_file_value or env_file_value != env_file_value.strip():
        raise CogneeNativeConfigurationError(
            "COGNEE_ENV_FILE must select Alice's private Cognee environment file."
        )
    env_file = Path(env_file_value).expanduser()
    if not env_file.is_absolute() or not env_file.is_file():
        raise CogneeNativeConfigurationError(
            "COGNEE_ENV_FILE must name an existing absolute file."
        )

    global _BOOTSTRAPPED_ENV_FILE, _BOOTSTRAPPED_SETTINGS

    try:
        selected_file = env_file.resolve()
        if _BOOTSTRAPPED_ENV_FILE is not None and selected_file != _BOOTSTRAPPED_ENV_FILE:
            raise CogneeNativeConfigurationError(
                "Alice's selected Cognee environment file changed after bootstrap."
            )

        cognee = importlib.import_module("cognee")
        env_file_module = importlib.import_module("cognee.shared.env_file")
        resolved_env_file = env_file_module.resolve_env_file()
        if (
            resolved_env_file is None
            or Path(resolved_env_file).resolve() != selected_file
        ):
            raise CogneeNativeConfigurationError(
                "Cognee did not load Alice's explicitly selected environment file."
            )

        settings = {name: os.environ.get(name, "") for name in _ENVIRONMENT_SETTINGS}
        if any(not value or value != value.strip() for value in settings.values()):
            raise CogneeNativeConfigurationError(
                "Alice's identity and storage settings were not loaded completely."
            )
        if _BOOTSTRAPPED_SETTINGS is not None and settings != _BOOTSTRAPPED_SETTINGS:
            raise CogneeNativeConfigurationError(
                "Alice's Cognee environment settings changed after bootstrap."
            )
        _BOOTSTRAPPED_ENV_FILE = selected_file
        _BOOTSTRAPPED_SETTINGS = settings
    except CogneeNativeConfigurationError:
        raise
    except Exception:
        raise CogneeNativeConfigurationError(
            "Cognee could not load Alice's selected environment file."
        ) from None
    return cognee


def configure_native_cognee(storage: MemoryStorageTarget) -> CogneeNativeRuntime:
    """Configure Cognee's native LadybugDB/LanceDB adapters for this process.

    Bootstrap the selected environment before configuring any Cognee engine.
    The public setters are deliberately used instead of private config mutation
    or adapter wrappers.
    """
    expected = ("ladybug", "ladybug", "lancedb", "lancedb")
    actual = (
        storage.graph_provider,
        storage.graph_handler,
        storage.vector_provider,
        storage.vector_handler,
    )
    if actual != expected:
        raise CogneeNativeConfigurationError(
            "Alice memory requires the configured LadybugDB and LanceDB backends."
        )

    cognee = bootstrap_cognee_environment()

    if os.environ.get("TELEMETRY_DISABLED", "").lower() not in {
        "1", "true", "yes"
    }:
        raise CogneeNativeConfigurationError(
            "Cognee telemetry must be explicitly disabled for Alice's local-only runtime."
        )
    if os.environ.get("COGNEE_LOG_SEARCH_HISTORY", "").lower() not in {
        "false", "0", "no"
    }:
        raise CogneeNativeConfigurationError(
            "Cognee search-history logging must be explicitly disabled for Alice's private memory."
        )

    if os.environ.get("DB_PROVIDER", "").lower() != "postgres":
        raise CogneeNativeConfigurationError(
            "Alice memory requires PostgreSQL for Cognee relational metadata."
        )
    if os.environ.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() not in {
        "true", "1", "yes"
    }:
        raise CogneeNativeConfigurationError(
            "Cognee backend access control must be explicitly enabled."
        )
    if os.environ.get("ENABLE_AUTO_MIGRATIONS", "").lower() not in {
        "false", "0", "no"
    }:
        raise CogneeNativeConfigurationError(
            "Cognee automatic migrations must be disabled for Alice runtime operations."
        )

    try:
        system_root = validate_memory_root(storage.system_root_directory)
        data_root = validate_memory_root(storage.data_root_directory)
    except (OSError, RuntimeError, ValueError):
        raise CogneeNativeConfigurationError(
            "Cognee system and data roots must already exist as safe directories."
        ) from None

    if (
        system_root == data_root
        or system_root in data_root.parents
        or data_root in system_root.parents
    ):
        raise CogneeNativeConfigurationError(
            "Cognee system and data roots must be separate directories."
        )

    try:
        # Cognee's public configuration API; call before engine creation.
        cognee.config.system_root_directory(str(system_root))
        cognee.config.data_root_directory(str(data_root))
        cognee.config.set_graph_database_subprocess_enabled(False)
        cognee.config.set_vector_db_subprocess_enabled(False)

        from cognee.base_config import get_base_config
        from cognee.infrastructure.databases.cache.config import get_cache_config
        from cognee.infrastructure.databases.graph.config import get_graph_config
        from cognee.infrastructure.databases.vector.config import get_vectordb_config

        base = get_base_config()
        graph = get_graph_config()
        vector = get_vectordb_config()
        cache = get_cache_config()

        effective_roots = (
            validate_memory_root(base.system_root_directory),
            validate_memory_root(base.data_root_directory),
        )
        effective_backends = (
            graph.graph_database_provider,
            graph.graph_dataset_database_handler,
            vector.vector_db_provider,
            vector.vector_dataset_database_handler,
        )
        if effective_roots != (system_root, data_root):
            raise CogneeNativeConfigurationError(
                "Cognee did not apply Alice's isolated storage roots."
            )
        if effective_backends != expected:
            raise CogneeNativeConfigurationError(
                "Cognee's effective graph/vector backends do not match Alice's selection."
            )
        if graph.graph_database_url not in (None, ""):
            raise CogneeNativeConfigurationError(
                "The embedded LadybugDB backend must not use a remote URL."
            )
        if (
            graph.graph_database_subprocess_enabled
            or vector.vector_db_subprocess_enabled
            or cache.shared_ladybug_lock
        ):
            raise CogneeNativeConfigurationError(
                "Cognee graph/vector subprocesses and shared Ladybug locks must be disabled."
            )
    except CogneeNativeConfigurationError:
        raise
    except Exception:
        raise CogneeNativeConfigurationError(
            "Cognee native configuration could not be applied or verified."
        ) from None

    return CogneeNativeRuntime(
        cognee=cognee,
        system_root_directory=system_root,
        data_root_directory=data_root,
    )
