"""Server-side single-owner identity resolution for Alice memory.

This module is deliberately independent of FastAPI, Cognee and SQLAlchemy
connections. It reads only protected process configuration and never accepts
identity selectors from request data or model output.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping
from uuid import UUID, uuid4

from .memory import MemoryIdentityContext, MemoryStorageTarget


class MemoryIdentityConfigurationError(RuntimeError):
    """Raised when trusted memory identity configuration is absent or invalid."""


@dataclass(frozen=True, slots=True)
class ResolvedMemoryIdentity:
    """Complete server-resolved scope for one authenticated owner request."""

    context: MemoryIdentityContext
    storage: MemoryStorageTarget
    database_url: str = field(repr=False)


# Pin storage identifiers to the deployment reviewed by the Cognee preflight.
# Changing these values requires a reviewed deployment/configuration change.
_REVIEWED_STORAGE_TARGET = MemoryStorageTarget(
    graph_provider="neo4j",
    graph_handler="neo4j_community",
    vector_provider="pgvector",
    vector_handler="pgvector_shared",
)

_REQUIRED_IDENTITY_ENV = (
    "ALICE_MEMORY_HUMAN_USER_ID",
    "ALICE_MEMORY_TENANT_ID",
    "ALICE_MEMORY_SERVICE_USER_ID",
    "ALICE_MEMORY_DATASET_ID",
)


def _read_uuid(environment: Mapping[str, str], name: str) -> UUID:
    raw_value = environment.get(name)
    if raw_value is None or not raw_value or raw_value != raw_value.strip():
        raise MemoryIdentityConfigurationError(
            f"Required memory identity setting {name} is missing or invalid."
        )
    try:
        return UUID(raw_value)
    except (ValueError, AttributeError):
        raise MemoryIdentityConfigurationError(
            f"Required memory identity setting {name} is missing or invalid."
        ) from None


def resolve_memory_identity(
    environment: Mapping[str, str] | None = None,
) -> ResolvedMemoryIdentity:
    """Resolve the one configured owner identity for an already-authenticated request.

    Call only after the Alice Bearer credential has been validated. The
    environment argument exists for deterministic unit tests; production
    callers must omit it so selectors come from the process environment.
    Missing configuration fails closed. No database connection or Cognee
    operation is performed here.
    """
    source = os.environ if environment is None else environment

    human_user_id = _read_uuid(source, _REQUIRED_IDENTITY_ENV[0])
    tenant_id = _read_uuid(source, _REQUIRED_IDENTITY_ENV[1])
    service_user_id = _read_uuid(source, _REQUIRED_IDENTITY_ENV[2])
    dataset_id = _read_uuid(source, _REQUIRED_IDENTITY_ENV[3])

    if human_user_id == service_user_id:
        raise MemoryIdentityConfigurationError(
            "Configured human and service identities must be distinct."
        )

    database_url = source.get("ALICE_MEMORY_DATABASE_URL", "")
    if not database_url or database_url != database_url.strip():
        raise MemoryIdentityConfigurationError(
            "The protected memory database URL is missing or invalid."
        )

    context = MemoryIdentityContext(
        human_user_id=human_user_id,
        tenant_id=tenant_id,
        service_user_id=service_user_id,
        dataset_id=dataset_id,
        request_id=uuid4(),
    )
    return ResolvedMemoryIdentity(
        context=context,
        storage=_REVIEWED_STORAGE_TARGET,
        database_url=database_url,
    )
