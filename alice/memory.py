"""Trusted identity context and read-only authorization checks for Alice memory.

This module deliberately does not import Cognee or create database connections.
The caller supplies an existing SQLAlchemy Connection opened with read-only access
to the Cognee relational database.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from .memory_paths import UnsafeMemoryPathError, validate_memory_path


class MemoryAuthorizationError(RuntimeError):
    """Raised when trusted memory scope cannot be proven."""


@dataclass(frozen=True, slots=True)
class MemoryIdentityContext:
    """Server-created selectors for one personal-memory request.

    Instances must be constructed by trusted Alice authentication/session code.
    Never deserialize this object directly from an HTTP body, model arguments,
    retrieved memory, or user-editable metadata.
    """

    human_user_id: UUID
    tenant_id: UUID
    service_user_id: UUID
    dataset_id: UUID | None
    request_id: UUID

    def __post_init__(self) -> None:
        for field_name in (
            "human_user_id",
            "tenant_id",
            "service_user_id",
            "request_id",
        ):
            if not isinstance(getattr(self, field_name), UUID):
                raise TypeError(f"{field_name} must be a UUID")
        if self.dataset_id is not None and not isinstance(self.dataset_id, UUID):
            raise TypeError("dataset_id must be a UUID or None")

        if self.human_user_id == self.service_user_id:
            raise ValueError("human and service identities must be distinct")


@dataclass(frozen=True, slots=True)
class MemoryStorageTarget:
    """Reviewed storage identifiers; values must come from trusted config."""

    graph_provider: str
    graph_handler: str
    vector_provider: str
    vector_handler: str
    system_root_directory: str
    data_root_directory: str


@dataclass(frozen=True, slots=True)
class MemoryAuthorization:
    """Redacted result of successful read-only scope validation."""

    human_user_id: UUID
    tenant_id: UUID
    service_user_id: UUID
    dataset_id: UUID | None
    request_id: UUID


def validate_memory_owner_scope(
    connection: Connection,
    identity: MemoryIdentityContext,
) -> MemoryAuthorization:
    """Validate Alice's owner/service/tenant boundary without requiring a dataset."""
    params = {
        "human_id": str(identity.human_user_id),
        "tenant_id": str(identity.tenant_id),
        "service_id": str(identity.service_user_id),
    }

    human = connection.execute(
        text(
            """
            SELECT u.id::text AS id, lower(p.type) = 'user' AS is_user,
                   u.tenant_id::text AS tenant_id, u.is_active,
                   u.is_superuser, u.parent_user_id::text AS parent_user_id
            FROM users AS u
            JOIN principals AS p ON p.id = u.id
            WHERE u.id = :human_id
            """
        ), params
    ).mappings().one_or_none()
    tenant = connection.execute(
        text(
            """
            SELECT t.id::text AS id, t.owner_id::text AS owner_id,
                   lower(p.type) = 'tenant' AS is_tenant
            FROM tenants AS t
            JOIN principals AS p ON p.id = t.id
            WHERE t.id = :tenant_id
            """
        ), params
    ).mappings().one_or_none()
    service = connection.execute(
        text(
            """
            SELECT u.id::text AS id, lower(p.type) = 'user' AS is_user,
                   u.tenant_id::text AS tenant_id, u.is_active,
                   u.is_superuser, u.parent_user_id::text AS parent_user_id
            FROM users AS u
            JOIN principals AS p ON p.id = u.id
            WHERE u.id = :service_id
            """
        ), params
    ).mappings().one_or_none()

    if not human or not tenant or not service:
        raise MemoryAuthorizationError("Memory identity or tenant could not be resolved.")
    if (
        not human["is_user"]
        or not human["is_active"]
        or human["is_superuser"]
        or human["parent_user_id"] is not None
        or human["tenant_id"] != str(identity.tenant_id)
        or tenant["owner_id"] != str(identity.human_user_id)
        or not tenant["is_tenant"]
    ):
        raise MemoryAuthorizationError("Human owner or tenant invariants failed.")
    if (
        not service["is_user"]
        or not service["is_active"]
        or service["is_superuser"]
        or service["parent_user_id"] is not None
        or service["tenant_id"] != str(identity.tenant_id)
    ):
        raise MemoryAuthorizationError("Alice service identity violates least privilege.")

    membership_rows = connection.execute(
        text(
            """
            SELECT user_id::text AS user_id
            FROM user_tenants
            WHERE tenant_id = :tenant_id
              AND user_id IN (:human_id, :service_id)
            """
        ), params
    ).mappings().all()
    memberships = {str(row["user_id"]) for row in membership_rows}
    if memberships != {str(identity.human_user_id), str(identity.service_user_id)}:
        raise MemoryAuthorizationError("Required tenant memberships are missing.")

    service_admin_role = connection.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1 FROM user_roles AS ur
                JOIN roles AS r ON r.id = ur.role_id
                WHERE ur.user_id = :service_id
                  AND r.tenant_id = :tenant_id
                  AND lower(r.name) = 'admin'
            )
            """
        ), params
    ).scalar_one()
    service_admin_capabilities = connection.execute(
        text(
            """
            SELECT
              (SELECT count(*) FROM principal_capabilities
               WHERE principal_id = :service_id AND tenant_id = :tenant_id
                 AND capability IN ('manage_users', 'grant_capabilities', 'revoke_capabilities'))
              +
              (SELECT count(*) FROM user_roles AS ur
               JOIN principal_capabilities AS pc ON pc.principal_id = ur.role_id
               WHERE ur.user_id = :service_id AND pc.tenant_id = :tenant_id
                 AND pc.capability IN ('manage_users', 'grant_capabilities', 'revoke_capabilities'))
            """
        ), params
    ).scalar_one()
    if service_admin_role or int(service_admin_capabilities) != 0:
        raise MemoryAuthorizationError("Alice service identity has administrative privileges.")

    return MemoryAuthorization(
        human_user_id=identity.human_user_id,
        tenant_id=identity.tenant_id,
        service_user_id=identity.service_user_id,
        dataset_id=None,
        request_id=identity.request_id,
    )


def validate_memory_scope(
    connection: Connection,
    identity: MemoryIdentityContext,
    storage: MemoryStorageTarget,
) -> MemoryAuthorization:
    """Prove identity, tenant, dataset, ACL and storage invariants without writes.

    This function only issues SELECT statements on a caller-supplied SQLAlchemy
    Connection. The connection must originate from a read-only database role
    and transaction, following the same protection as the Cognee preflight.
    It does not resolve Cognee handlers, create stores, change tenant selection,
    or call memory APIs. Any missing or mismatched evidence fails closed.
    """
    if identity.dataset_id is None:
        raise MemoryAuthorizationError("A dataset identity is required for dataset authorization.")

    validate_memory_owner_scope(connection, identity)
    system_root = Path(storage.system_root_directory)
    data_root = Path(storage.data_root_directory)
    if not system_root.is_absolute() or not data_root.is_absolute():
        raise MemoryAuthorizationError("Memory storage roots must be absolute paths.")
    try:
        system_root = system_root.resolve()
        data_root = data_root.resolve()
        if (
            system_root == data_root
            or system_root in data_root.parents
            or data_root in system_root.parents
        ):
            raise MemoryAuthorizationError("Memory data and system roots must be separate.")

        owner_directory = system_root / "databases" / str(identity.service_user_id)
        expected_graph_name = f"{identity.dataset_id}.lbug"
        expected_vector_name = f"{identity.dataset_id}.lance.db"
        expected_graph_path = owner_directory / expected_graph_name
        expected_vector_path = owner_directory / expected_vector_name
        validate_memory_path(
            owner_directory, system_root, expected_kind="directory"
        )
        validate_memory_path(
            expected_graph_path, system_root, expected_kind="file"
        )
        validate_memory_path(
            expected_vector_path, system_root, expected_kind="directory"
        )
        # Cognee 1.6.11 stores content-addressed raw files directly below the
        # shared DATA_ROOT_DIRECTORY; it does not create a tenant/<uuid> tree.
        # Ownership is enforced by Data rows and global reference-counted cleanup.
        if not data_root.is_dir():
            raise MemoryAuthorizationError("The configured memory data root is unavailable.")
    except (OSError, RuntimeError, ValueError):
        raise MemoryAuthorizationError(
            "Memory storage paths could not be canonicalized safely."
        ) from None

    params = {
        "tenant_id": str(identity.tenant_id),
        "service_id": str(identity.service_user_id),
        "dataset_id": str(identity.dataset_id),
    }

    dataset = (
        connection.execute(
            text(
                """
                SELECT id::text AS id, owner_id::text AS owner_id,
                       tenant_id::text AS tenant_id
                FROM datasets
                WHERE id = :dataset_id
                """
            ),
            params,
        )
    ).mappings().one_or_none()
    if (
        not dataset
        or dataset["owner_id"] != str(identity.service_user_id)
        or dataset["tenant_id"] != str(identity.tenant_id)
    ):
        raise MemoryAuthorizationError("Personal dataset ownership or tenant scope failed.")

    database_metadata = (
        connection.execute(
            text(
                """
                SELECT dataset_id::text AS dataset_id, owner_id::text AS owner_id,
                       graph_database_provider, graph_database_name, graph_database_url,
                       graph_dataset_database_handler, vector_database_provider,
                       vector_database_name, vector_database_url,
                       vector_dataset_database_handler
                FROM dataset_database
                WHERE dataset_id = :dataset_id
                """
            ),
            params,
        )
    ).mappings().one_or_none()
    if (
        not database_metadata
        or database_metadata["dataset_id"] != str(identity.dataset_id)
        or database_metadata["owner_id"] != str(identity.service_user_id)
        or database_metadata["graph_database_provider"] != storage.graph_provider
        or database_metadata["graph_database_name"] != expected_graph_name
        or database_metadata["graph_database_url"] not in ("", None)
        or database_metadata["graph_dataset_database_handler"] != storage.graph_handler
        or database_metadata["vector_database_provider"] != storage.vector_provider
        or database_metadata["vector_database_name"] != expected_vector_name
        or not isinstance(database_metadata["vector_database_url"], str)
        or database_metadata["vector_dataset_database_handler"] != storage.vector_handler
    ):
        raise MemoryAuthorizationError(
            "Dataset storage metadata does not match the reviewed target."
        )

    try:
        actual_vector_path = str(
            validate_memory_path(
                database_metadata["vector_database_url"],
                system_root,
                expected_kind="directory",
            )
        )
    except UnsafeMemoryPathError:
        raise MemoryAuthorizationError(
            "Dataset vector storage path is symlinked or cannot be proven safe."
        ) from None
    if actual_vector_path != str(expected_vector_path):
        raise MemoryAuthorizationError(
            "Dataset vector storage path does not match the authorized local path."
        )

    acl_rows = (
        connection.execute(
            text(
                """
                SELECT a.principal_id, p.name AS permission_name, count(*) AS row_count
                FROM acls AS a
                JOIN permissions AS p ON p.id = a.permission_id
                WHERE a.dataset_id = :dataset_id
                GROUP BY a.principal_id, p.name
                """
            ),
            params,
        )
    ).mappings().all()
    acl = {
        (str(row["principal_id"]), row["permission_name"]): int(row["row_count"])
        for row in acl_rows
    }
    expected_acl = {
        (str(identity.service_user_id), "read"): 1,
        (str(identity.service_user_id), "write"): 1,
        (str(identity.service_user_id), "delete"): 1,
    }
    if acl != expected_acl:
        raise MemoryAuthorizationError(
            "Dataset ACL is not the exact service read/write/delete allowlist."
        )

    duplicate_acl_count = (
        connection.execute(
            text(
                """
                SELECT count(*)
                FROM (
                    SELECT principal_id, permission_id
                    FROM acls
                    WHERE dataset_id = :dataset_id
                    GROUP BY principal_id, permission_id
                    HAVING count(*) > 1
                ) AS duplicates
                """
            ),
            params,
        )
    ).scalar_one()
    if int(duplicate_acl_count) != 0:
        raise MemoryAuthorizationError("Dataset ACL contains duplicate grants.")

    return MemoryAuthorization(
        human_user_id=identity.human_user_id,
        tenant_id=identity.tenant_id,
        service_user_id=identity.service_user_id,
        dataset_id=identity.dataset_id,
        request_id=identity.request_id,
    )
