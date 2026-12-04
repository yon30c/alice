"""Narrow Cognee identity adapter for authorized Alice memory requests.

Cognee imports and its configured relational engine are touched only when the
explicit loader is called. This module does not perform memory reads or writes.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .memory_identity import AuthorizedMemoryContext


class CogneeServiceIdentityError(RuntimeError):
    """Raised when Cognee cannot load the exact authorized service principal."""


class CogneeDatabaseIdentityError(RuntimeError):
    """Raised when Cognee's configured relational database cannot be verified."""


class CogneeStorageConfigurationError(RuntimeError):
    """Raised when Cognee's graph/vector runtime differs from the authorized target."""


async def verify_cognee_runtime_configuration(
    authorized: AuthorizedMemoryContext,
) -> None:
    """Require Cognee runtime storage and relational targets to match Alice's authorization.

    The Cognee-side probe is a single read-only transaction. It does not run
    migrations, initialize schemas, or perform any writes.
    """
    if not isinstance(authorized, AuthorizedMemoryContext):
        raise TypeError("A validated Alice memory context is required.")

    if (
        authorized.storage.graph_provider != "ladybug"
        or authorized.storage.graph_handler != "ladybug"
        or authorized.storage.vector_provider != "lancedb"
        or authorized.storage.vector_handler != "lancedb"
    ):
        raise CogneeStorageConfigurationError(
            "Only the reviewed embedded Ladybug/LanceDB storage target is allowed."
        )
    if os.getenv("ENABLE_AUTO_MIGRATIONS", "true").lower() not in {"false", "0", "no"}:
        raise CogneeStorageConfigurationError(
            "Cognee automatic migrations must be explicitly disabled."
        )
    if os.getenv("TELEMETRY_DISABLED", "").strip().lower() not in {
        "1", "true", "yes", "on"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee telemetry must be explicitly disabled."
        )
    if os.getenv("COGNEE_LOG_SEARCH_HISTORY", "true").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee search history must be explicitly disabled."
        )
    if os.getenv("PROVENANCE_TRACKING", "false").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee's optional provenance audit ledger must remain disabled."
        )
    if os.getenv("ENABLE_LAST_ACCESSED", "false").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee last-accessed tracking must remain disabled."
        )
    if os.getenv("CACHING", "true").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee session caching must be disabled for Alice memory operations."
        )
    if os.getenv("USAGE_LOGGING", "true").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee usage logging must be disabled for Alice memory operations."
        )
    if os.getenv("AUTO_FEEDBACK", "true").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee automatic session feedback must be disabled for Alice memory operations."
        )

    try:
        from urllib.parse import urlsplit

        from sqlalchemy import text

        from cognee.context_global_variables import backend_access_control_enabled

        from cognee.base_config import get_base_config
        from cognee.infrastructure.databases.graph.config import get_graph_config
        from cognee.infrastructure.databases.relational import get_relational_engine
        from cognee.infrastructure.databases.relational.config import get_relational_config
        from cognee.infrastructure.databases.vector.config import get_vectordb_config
        from cognee.infrastructure.databases.vector.embeddings.config import (
            get_embedding_config,
        )
        from cognee.infrastructure.llm.config import get_llm_config

        llm_config = get_llm_config()
        embedding_config = get_embedding_config()
        if (llm_config.llm_provider or "").strip().lower() != "ollama":
            raise CogneeStorageConfigurationError(
                "Cognee's base LLM provider must be local Ollama."
            )
        stage_providers = (
            llm_config.llm_extraction_provider,
            llm_config.llm_summarization_provider,
            llm_config.llm_query_provider,
        )
        if any(provider and provider.strip().lower() != "ollama" for provider in stage_providers):
            raise CogneeStorageConfigurationError(
                "Every configured Cognee LLM stage must use local Ollama."
            )
        if (embedding_config.embedding_provider or "").strip().lower() != "ollama":
            raise CogneeStorageConfigurationError(
                "Cognee's embedding provider must be local Ollama."
            )

        endpoints = [
            llm_config.llm_endpoint,
            llm_config.llm_extraction_endpoint,
            llm_config.llm_summarization_endpoint,
            llm_config.llm_query_endpoint,
            embedding_config.embedding_endpoint,
        ]
        if (llm_config.structured_output_framework or "").strip().lower() == "baml":
            if (llm_config.baml_llm_provider or "").strip().lower() != "ollama":
                raise CogneeStorageConfigurationError(
                    "Cognee's BAML provider must use local Ollama."
                )
            endpoints.append(llm_config.baml_llm_endpoint)
        if llm_config.fallback_model or llm_config.fallback_endpoint:
            raise CogneeStorageConfigurationError(
                "Cognee remote or alternate LLM fallback must not be configured."
            )
        for endpoint in endpoints:
            if not endpoint:
                continue
            normalized_endpoint = endpoint if "://" in endpoint else f"http://{endpoint}"
            if (urlsplit(normalized_endpoint).hostname or "").lower() not in {
                "localhost", "127.0.0.1", "::1"
            }:
                raise CogneeStorageConfigurationError(
                    "Cognee model endpoints must resolve to loopback."
                )

        if not backend_access_control_enabled():
            raise CogneeStorageConfigurationError(
                "Cognee per-dataset backend access control must be enabled."
            )

        base_config = get_base_config()
        if (
            str(Path(base_config.system_root_directory).resolve())
            != authorized.storage.system_root_directory
            or str(Path(base_config.data_root_directory).resolve())
            != authorized.storage.data_root_directory
        ):
            raise CogneeStorageConfigurationError(
                "Cognee data/system roots do not match Alice's authorized memory roots."
            )

        graph_config = get_graph_config()
        vector_config = get_vectordb_config()
        try:
            expected_routing_store = str(
                (
                    Path(authorized.storage.system_root_directory)
                    / "databases"
                    / "cognee.lancedb"
                ).resolve()
            )
            actual_routing_store = str(Path(vector_config.vector_db_url).resolve())
        except (OSError, RuntimeError, ValueError):
            raise CogneeStorageConfigurationError(
                "Cognee shared routing store path could not be canonicalized safely."
            ) from None
        if (
            vector_config.vector_db_provider != "lancedb"
            or actual_routing_store != expected_routing_store
        ):
            raise CogneeStorageConfigurationError(
                "Cognee shared routing store does not match Alice's dedicated system root."
            )

        actual_storage = (
            graph_config.graph_database_provider,
            graph_config.graph_dataset_database_handler,
            vector_config.vector_db_provider,
            vector_config.vector_dataset_database_handler,
        )
        expected_storage = (
            authorized.storage.graph_provider,
            authorized.storage.graph_handler,
            authorized.storage.vector_provider,
            authorized.storage.vector_handler,
        )
        if actual_storage != expected_storage:
            raise CogneeStorageConfigurationError(
                "Cognee graph/vector configuration does not match the authorized storage target."
            )

        expected_runtime_role = os.getenv("ALICE_MEMORY_RUNTIME_DB_ROLE", "")
        if (
            not expected_runtime_role
            or expected_runtime_role != expected_runtime_role.strip()
            or len(expected_runtime_role.encode("utf-8")) > 63
        ):
            raise CogneeDatabaseIdentityError(
                "Alice's dedicated Cognee runtime database role is not configured."
            )
        if expected_runtime_role in {
            authorized.database_identity.current_user,
            authorized.database_identity.session_user,
        }:
            raise CogneeDatabaseIdentityError(
                "Cognee runtime and read-only authorization roles must be distinct."
            )

        relational_config = get_relational_config()
        if (
            relational_config.db_provider != "postgres"
            or relational_config.db_username != expected_runtime_role
        ):
            raise CogneeDatabaseIdentityError(
                "Cognee's configured PostgreSQL login does not match Alice's dedicated runtime role."
            )

        adapter = get_relational_engine()
        engine = adapter.engine
        if engine.dialect.name != "postgresql":
            raise CogneeDatabaseIdentityError(
                "Cognee is not configured for the reviewed PostgreSQL database."
            )

        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        """
                        SELECT current_database() AS database_name,
                               inet_server_addr()::text AS server_address,
                               inet_server_port() AS server_port,
                               current_user AS current_user,
                               session_user AS session_user
                        """
                    )
                )
            ).mappings().one()

        actual_database = (
            row["database_name"],
            row["server_address"],
            row["server_port"],
        )
        expected_database = (
            authorized.database_identity.database_name,
            authorized.database_identity.server_address,
            authorized.database_identity.server_port,
        )
        actual_roles = (row["current_user"], row["session_user"])
        if actual_database != expected_database:
            raise CogneeDatabaseIdentityError(
                "Cognee and Alice authorization databases do not match."
            )
        if actual_roles != (expected_runtime_role, expected_runtime_role):
            raise CogneeDatabaseIdentityError(
                "Cognee is not using Alice's dedicated runtime login role."
            )
        if set(actual_roles) & {
            authorized.database_identity.current_user,
            authorized.database_identity.session_user,
        }:
            raise CogneeDatabaseIdentityError(
                "Cognee runtime and read-only authorization roles must be distinct."
            )
    except (CogneeDatabaseIdentityError, CogneeStorageConfigurationError):
        raise
    except Exception:
        # Do not expose Cognee configuration, connection or driver details.
        raise CogneeDatabaseIdentityError(
            "Cognee's relational database identity could not be verified."
        ) from None


async def load_cognee_service_user(
    authorized: AuthorizedMemoryContext,
) -> Any:
    """Load and verify Cognee's service User after Alice authorization succeeds.

    The explicit UUID lookup avoids Cognee's implicit default-user fallback.
    Alice's read-only authorization proof remains mandatory and is expected to
    have been produced immediately before this call. This adapter additionally
    checks the loaded object's identity, active/privilege state, selected
    tenant, tenant relationship and eagerly loaded roles. It does not perform
    remember/recall, provisioning, tenant mutation or ACL changes.

    Runtime equivalence between Cognee's configured relational database and
    Alice's authorization database must be verified before this loader is used
    by an enabled MemoryGateway.
    """
    if not isinstance(authorized, AuthorizedMemoryContext):
        raise TypeError("A validated Alice memory context is required.")

    await verify_cognee_runtime_configuration(authorized)

    identity = authorized.context
    try:
        from cognee.modules.users.methods.get_user import get_user

        user = await get_user(identity.service_user_id)
    except Exception:
        # Do not expose Cognee database, driver or lookup details.
        raise CogneeServiceIdentityError(
            "The authorized Alice service identity could not be loaded."
        ) from None

    roles = getattr(user, "roles", None)
    tenants = getattr(user, "tenants", None)
    user_type = getattr(user, "type", None)
    if (
        getattr(user, "id", None) != identity.service_user_id
        or not isinstance(user_type, str)
        or user_type.lower() != "user"
        or getattr(user, "is_active", None) is not True
        or getattr(user, "is_superuser", None) is not False
        or getattr(user, "parent_user_id", None) is not None
        or getattr(user, "tenant_id", None) != identity.tenant_id
        or not isinstance(roles, list)
        or not isinstance(tenants, list)
    ):
        raise CogneeServiceIdentityError(
            "The loaded Alice service identity violates its authorized scope."
        )

    if any(
        not isinstance(getattr(role, "name", None), str)
        or role.name.strip().lower() == "admin"
        for role in roles
    ):
        raise CogneeServiceIdentityError(
            "The loaded Alice service identity has an unexpected role."
        )

    tenant_ids = {getattr(tenant, "id", None) for tenant in tenants}
    if identity.tenant_id not in tenant_ids:
        raise CogneeServiceIdentityError(
            "The loaded Alice service identity is not a member of its authorized tenant."
        )

    return user
