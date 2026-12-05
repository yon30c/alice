"""Server-side single-owner identity resolution and scope authorization.

Identity selectors come only from protected process configuration. The pure
resolver has no database or Cognee side effects; the explicit authorization
function opens a separate read-only PostgreSQL transaction.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator
from uuid import UUID, uuid4

from sqlalchemy.engine import Connection

from sqlalchemy import text

from .memory import (
    MemoryAuthorization,
    MemoryIdentityContext,
    MemoryStorageTarget,
    validate_memory_owner_scope,
    validate_memory_scope,
)
from .memory_db import read_only_memory_connection
from .memory_paths import UnsafeMemoryPathError, validate_memory_root


class MemoryIdentityConfigurationError(RuntimeError):
    """Raised when trusted memory identity configuration is absent or invalid."""


@dataclass(frozen=True, slots=True)
class ResolvedMemoryIdentity:
    """Complete server-resolved scope for one authenticated owner request."""

    context: MemoryIdentityContext
    storage: MemoryStorageTarget
    database_url: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class MemoryDatabaseIdentity:
    """Non-secret PostgreSQL server and login identity for cross-client verification."""

    database_name: str
    schema_name: str
    server_address: str
    server_port: int
    current_user: str
    session_user: str

    def __post_init__(self) -> None:
        if not isinstance(self.database_name, str) or not self.database_name:
            raise ValueError("database_name must be a non-empty string")
        if not isinstance(self.schema_name, str) or not self.schema_name:
            raise ValueError("schema_name must be a non-empty string")
        if not isinstance(self.server_address, str) or not self.server_address:
            raise ValueError("server_address must be a non-empty string")
        if type(self.server_port) is not int or not 1 <= self.server_port <= 65535:
            raise ValueError("server_port must be a valid TCP port")
        for role_name in (self.current_user, self.session_user):
            if not isinstance(role_name, str) or not role_name:
                raise ValueError("PostgreSQL role identity must be non-empty")
        if self.current_user != self.session_user:
            raise ValueError("Authorization connection must not switch PostgreSQL roles.")


@dataclass(frozen=True, slots=True)
class AuthorizedMemoryContext:
    """Trusted identity and proof bundle for one authorized memory request.

    This object intentionally excludes the database URL and raw connection.
    It is created only after the read-only scope validator succeeds.
    """

    context: MemoryIdentityContext
    storage: MemoryStorageTarget
    authorization: MemoryAuthorization
    database_identity: MemoryDatabaseIdentity

    def __post_init__(self) -> None:
        if not isinstance(self.database_identity, MemoryDatabaseIdentity):
            raise TypeError("database_identity must be a MemoryDatabaseIdentity")
        expected = (
            self.context.human_user_id,
            self.context.tenant_id,
            self.context.service_user_id,
            self.context.dataset_id,
            self.context.request_id,
        )
        actual = (
            self.authorization.human_user_id,
            self.authorization.tenant_id,
            self.authorization.service_user_id,
            self.authorization.dataset_id,
            self.authorization.request_id,
        )
        if actual != expected:
            raise ValueError("Memory authorization does not match its identity context.")


# Pin storage identifiers to the deployment reviewed by the Cognee preflight.
# Changing these values requires a reviewed deployment/configuration change.
_REVIEWED_STORAGE_TARGET = ("ladybug", "ladybug", "lancedb", "lancedb")

_REQUIRED_IDENTITY_ENV = (
    "ALICE_MEMORY_HUMAN_USER_ID",
    "ALICE_MEMORY_TENANT_ID",
    "ALICE_MEMORY_SERVICE_USER_ID",
)


def _read_uuid(name: str) -> UUID:
    raw_value = os.environ.get(name)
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


def _read_storage_root(name: str) -> str:
    raw_value = os.environ.get(name)
    if raw_value is None or not raw_value or raw_value != raw_value.strip():
        raise MemoryIdentityConfigurationError(
            f"Required memory storage setting {name} is missing or invalid."
        )
    path = Path(raw_value)
    if not path.is_absolute():
        raise MemoryIdentityConfigurationError(
            f"Required memory storage setting {name} must be absolute."
        )
    try:
        # Validate the original configured path before canonicalization. Calling
        # Path.resolve() first would erase evidence that one of its components
        # was a symlink, defeating validate_memory_root()'s lstat-based policy.
        return str(validate_memory_root(path))
    except UnsafeMemoryPathError:
        raise MemoryIdentityConfigurationError(
            f"Required memory storage setting {name} is missing, inaccessible, or symlinked."
        ) from None


def resolve_memory_identity() -> ResolvedMemoryIdentity:
    """Resolve the configured owner identity for an already-authenticated request.

    Call only after the Alice Bearer credential has been validated. Selectors
    are read exclusively from the process environment; no caller-provided
    mapping or request data can override them. Missing configuration fails
    closed. No database connection or Cognee operation is performed here.
    """
    human_user_id = _read_uuid(_REQUIRED_IDENTITY_ENV[0])
    tenant_id = _read_uuid(_REQUIRED_IDENTITY_ENV[1])
    service_user_id = _read_uuid(_REQUIRED_IDENTITY_ENV[2])
    if human_user_id == service_user_id:
        raise MemoryIdentityConfigurationError(
            "Configured human and service identities must be distinct."
        )

    database_url = os.environ.get("ALICE_MEMORY_DATABASE_URL", "")
    if not database_url or database_url != database_url.strip():
        raise MemoryIdentityConfigurationError(
            "The protected memory database URL is missing or invalid."
        )

    system_root_directory = _read_storage_root("SYSTEM_ROOT_DIRECTORY")
    data_root_directory = _read_storage_root("DATA_ROOT_DIRECTORY")
    system_root = Path(system_root_directory)
    data_root = Path(data_root_directory)
    if (
        system_root == data_root
        or system_root in data_root.parents
        or data_root in system_root.parents
    ):
        raise MemoryIdentityConfigurationError(
            "Cognee data and system roots must be separate directories."
        )

    context = MemoryIdentityContext(
        human_user_id=human_user_id,
        tenant_id=tenant_id,
        service_user_id=service_user_id,
        dataset_id=None,
        request_id=uuid4(),
    )
    return ResolvedMemoryIdentity(
        context=context,
        storage=MemoryStorageTarget(
            graph_provider=_REVIEWED_STORAGE_TARGET[0],
            graph_handler=_REVIEWED_STORAGE_TARGET[1],
            vector_provider=_REVIEWED_STORAGE_TARGET[2],
            vector_handler=_REVIEWED_STORAGE_TARGET[3],
            system_root_directory=system_root_directory,
            data_root_directory=data_root_directory,
        ),
        database_url=database_url,
    )


def _read_database_identity(connection) -> MemoryDatabaseIdentity:
    row = connection.execute(
        text(
            """
            SELECT current_database() AS database_name,
                   current_schema() AS schema_name,
                   inet_server_addr()::text AS server_address,
                   inet_server_port() AS server_port,
                   current_user AS current_user,
                   session_user AS session_user
            """
        )
    ).mappings().one()
    database_name = row["database_name"]
    schema_name = row["schema_name"]
    server_address = row["server_address"]
    server_port = row["server_port"]
    current_user = row["current_user"]
    session_user = row["session_user"]
    if (
        not isinstance(database_name, str)
        or not database_name
        or not isinstance(schema_name, str)
        or not schema_name
        or not isinstance(server_address, str)
        or not server_address
        or not isinstance(server_port, int)
        or server_port < 1
        or not isinstance(current_user, str)
        or not current_user
        or not isinstance(session_user, str)
        or not session_user
        or current_user != session_user
    ):
        raise MemoryIdentityConfigurationError(
            "The authorization database and login role identity could not be verified."
        )
    return MemoryDatabaseIdentity(
        database_name=database_name,
        schema_name=schema_name,
        server_address=server_address,
        server_port=server_port,
        current_user=current_user,
        session_user=session_user,
    )


@contextmanager
def authorized_owner_connection() -> Iterator[tuple[AuthorizedMemoryContext, Connection]]:
    """Yield a validated owner scope and its restricted read-only DB connection.

    The connection is backed by ALICE_MEMORY_DATABASE_URL, never Cognee's
    runtime role. Its effective privileges are checked before it is yielded.
    Callers may perform only SELECT queries allowed by memory_db's exact
    column-level allowlist; the connection is rolled back and closed on exit.
    """
    resolved = resolve_memory_identity()
    with read_only_memory_connection(resolved.database_url) as connection:
        database_identity = _read_database_identity(connection)
        authorization = validate_memory_owner_scope(connection, resolved.context)
        authorized = AuthorizedMemoryContext(
            context=resolved.context,
            storage=resolved.storage,
            authorization=authorization,
            database_identity=database_identity,
        )
        yield authorized, connection


def authorize_memory_scope(dataset_id: UUID | None = None) -> AuthorizedMemoryContext:
    """Resolve once and validate the owner or one owned dataset in a read-only DB transaction.

    The returned bundle carries the exact immutable context that was checked,
    its reviewed storage target, and the matching authorization proof. It
    excludes the database URL and connection. The caller must authenticate
    the Alice owner before invoking this function.
    """
    resolved = resolve_memory_identity()
    if dataset_id is not None and not isinstance(dataset_id, UUID):
        raise MemoryIdentityConfigurationError("Dataset scope must be a server-resolved UUID.")
    context = resolved.context
    if dataset_id is not None:
        from dataclasses import replace

        context = replace(context, dataset_id=dataset_id)
    with read_only_memory_connection(resolved.database_url) as connection:
        database_identity = _read_database_identity(connection)
        if dataset_id is None:
            authorization = validate_memory_owner_scope(connection, context)
        else:
            authorization = validate_memory_scope(connection, context, resolved.storage)
    return AuthorizedMemoryContext(
        context=context,
        storage=resolved.storage,
        authorization=authorization,
        database_identity=database_identity,
    )
