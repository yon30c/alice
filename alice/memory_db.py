"""Short-lived, server-enforced read-only PostgreSQL connections for MemoryGateway.

The caller supplies a database URL from protected server-side configuration.
This module never reads environment variables, initializes Cognee, or connects
until the context manager is entered.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, URL, make_url
from sqlalchemy.pool import NullPool


# Closed allowlist for scope authorization and owner-scoped memory diagnostics.
# Add a table only when a reviewed read-only operation needs to query it.
_MEMORY_SCOPE_TABLES = (
    "users",
    "principals",
    "tenants",
    "user_tenants",
    "user_roles",
    "roles",
    "principal_capabilities",
    "datasets",
    "dataset_database",
    "data",
    "acls",
    "permissions",
)


class MemoryDatabaseError(RuntimeError):
    """Sanitized failure while opening a read-only memory database connection."""


def _validate_read_only_role(connection: Connection, schema: str) -> None:
    """Reject privileged roles and cross-schema write paths, matching bootstrap preflight."""
    role = connection.execute(
        text(
            """
            SELECT
                r.rolsuper,
                r.rolcreatedb,
                r.rolcreaterole,
                r.rolreplication,
                r.rolbypassrls,
                EXISTS (
                    SELECT 1
                    FROM pg_roles granted_role
                    WHERE granted_role.oid <> r.oid
                      AND pg_has_role(current_user, granted_role.oid, 'MEMBER')
                ) AS has_role_memberships,
                has_database_privilege(
                    current_user, current_database(), 'CREATE'
                ) AS can_create_schema,
                has_database_privilege(
                    current_user, current_database(), 'TEMP'
                ) AS can_create_temp_objects,
                has_schema_privilege(current_user, :schema, 'USAGE')
                    AS can_use_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_namespace n
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND left(n.nspname, 8) <> 'pg_toast'
                      AND has_schema_privilege(current_user, n.oid, 'CREATE')
                ) AS can_create_objects_any_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND left(n.nspname, 8) <> 'pg_toast'
                      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                      AND has_table_privilege(
                          current_user, c.oid,
                          'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
                      )
                ) AS can_write_existing_objects_any_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    JOIN pg_attribute a ON a.attrelid = c.oid
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND left(n.nspname, 8) <> 'pg_toast'
                      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                      AND a.attnum > 0
                      AND NOT a.attisdropped
                      AND has_column_privilege(
                          current_user, c.oid, a.attnum, 'INSERT,UPDATE,REFERENCES'
                      )
                ) AS can_write_column_privileges_any_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_class s
                    JOIN pg_namespace n ON n.oid = s.relnamespace
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND left(n.nspname, 8) <> 'pg_toast'
                      AND s.relkind = 'S'
                      AND has_sequence_privilege(
                          current_user, s.oid, 'USAGE,UPDATE'
                      )
                ) AS can_advance_sequences_any_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE p.prosecdef
                      AND p.prokind IN ('f', 'p')
                      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND left(n.nspname, 8) <> 'pg_toast'
                      AND has_function_privilege(current_user, p.oid, 'EXECUTE')
                ) AS can_execute_security_definer
            FROM pg_roles r
            WHERE r.rolname = current_user
            """
        ),
        {"schema": schema},
    ).mappings().one_or_none()

    if role is None:
        raise MemoryDatabaseError("The PostgreSQL role could not be classified.")

    privileged_flags = (
        "rolsuper",
        "rolcreatedb",
        "rolcreaterole",
        "rolreplication",
        "rolbypassrls",
        "has_role_memberships",
        "can_create_schema",
        "can_create_temp_objects",
        "can_create_objects_any_schema",
        "can_write_existing_objects_any_schema",
        "can_write_column_privileges_any_schema",
        "can_advance_sequences_any_schema",
        "can_execute_security_definer",
    )
    if any(bool(role[name]) for name in privileged_flags):
        raise MemoryDatabaseError(
            "The PostgreSQL role has elevated or effective write privileges."
        )

    if not bool(role["can_use_schema"]):
        raise MemoryDatabaseError(
            "The PostgreSQL role lacks required schema USAGE privileges."
        )

    # Verify effective table-level SELECT on every relation queried by the
    # authorization validator. Missing relations and non-table relations fail closed.
    required_values = ", ".join(
        f"('{table_name}')" for table_name in _MEMORY_SCOPE_TABLES
    )
    required_select = connection.execute(
        text(
            f"""
            WITH required(table_name) AS (
                VALUES {required_values}
            )
            SELECT
                count(*) = :expected_count
                AND bool_and(
                    c.oid IS NOT NULL
                    AND c.relkind IN ('r', 'p')
                    AND has_table_privilege(current_user, c.oid, 'SELECT')
                ) AS has_required_select
            FROM required AS required_table
            LEFT JOIN pg_namespace AS n ON n.nspname = :schema
            LEFT JOIN pg_class AS c
                ON c.relnamespace = n.oid
               AND c.relname = required_table.table_name
            """
        ),
        {"schema": schema, "expected_count": len(_MEMORY_SCOPE_TABLES)},
    ).scalar_one()

    if required_select is not True:
        raise MemoryDatabaseError(
            "The PostgreSQL role lacks required SELECT access to MemoryGateway tables."
        )


@contextmanager
def read_only_memory_connection(
    database_url: str,
    *,
    schema: str = "public",
) -> Iterator[Connection]:
    """Yield a connection in a verified read-only transaction.

    The URL must come from trusted server-side configuration. A fresh connection
    is used for each context and is always rolled back, closed and disposed.
    The fixed schema identifier is validated before being placed in search_path.
    The role must have schema USAGE and effective table-level SELECT on the
    closed MemoryGateway table allowlist; missing relations fail closed.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
        raise MemoryDatabaseError("The PostgreSQL schema identifier is invalid.")

    engine = None
    connection = None
    transaction = None
    try:
        try:
            parsed: URL = make_url(database_url)
            if parsed.drivername not in {
                "postgresql",
                "postgresql+psycopg",
                "postgresql+psycopg2",
            }:
                raise MemoryDatabaseError(
                    "The memory database URL must use a synchronous PostgreSQL driver."
                )

            engine = create_engine(
                parsed,
                echo=False,
                hide_parameters=True,
                poolclass=NullPool,
                pool_pre_ping=False,
                connect_args={
                    "connect_timeout": 5,
                    "application_name": "alice-memory-gateway",
                },
            )
            connection = engine.connect()
            transaction = connection.begin()
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL statement_timeout = '5s'"))
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))

            is_read_only = connection.execute(
                text("SELECT current_setting('transaction_read_only') = 'on'")
            ).scalar_one()
            if is_read_only is not True:
                raise MemoryDatabaseError(
                    "PostgreSQL did not confirm a read-only transaction."
                )

            _validate_read_only_role(connection, schema)
        except MemoryDatabaseError:
            raise
        except Exception:
            raise MemoryDatabaseError(
                "The read-only memory database connection failed; details were redacted."
            ) from None

        # Keep caller exceptions (including MemoryAuthorizationError) intact.
        yield connection
    finally:
        try:
            if transaction is not None and transaction.is_active:
                transaction.rollback()
        finally:
            try:
                if connection is not None:
                    connection.close()
            finally:
                if engine is not None:
                    engine.dispose()
