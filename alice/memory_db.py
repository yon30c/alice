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


# Exact columns queried by validate_memory_owner_scope() and
# validate_memory_scope(). Add a column only when a reviewed authorization
# query actually needs it; table-wide SELECT is deliberately forbidden.
_MEMORY_SCOPE_COLUMNS = {
    "users": ("id", "tenant_id", "is_active", "is_superuser", "parent_user_id"),
    "principals": ("id", "type"),
    "tenants": ("id", "owner_id"),
    "user_tenants": ("user_id", "tenant_id"),
    "user_roles": ("user_id", "role_id"),
    "roles": ("id", "tenant_id", "name"),
    "principal_capabilities": ("principal_id", "tenant_id", "capability"),
    "datasets": ("id", "owner_id", "tenant_id"),
    "dataset_database": (
        "dataset_id",
        "owner_id",
        "graph_database_provider",
        "graph_database_name",
        "graph_database_url",
        "graph_dataset_database_handler",
        "vector_database_provider",
        "vector_database_name",
        "vector_database_url",
        "vector_dataset_database_handler",
    ),
    "acls": ("dataset_id", "principal_id", "permission_id"),
    "permissions": ("id", "name"),
}


class MemoryDatabaseError(RuntimeError):
    """Sanitized failure while opening a read-only memory database connection."""


def _validate_read_only_role(connection: Connection, schema: str) -> None:
    """Reject privileged roles and cross-schema write paths, matching bootstrap preflight."""
    version = connection.execute(text("SELECT pg_catalog.current_setting('server_version_num')::integer")).scalar_one()
    if not isinstance(version, int) or version < 150000:
        raise MemoryDatabaseError("PostgreSQL 15 or newer is required for the read-only role privilege audit.")
    connection.execute(
        text("SELECT pg_catalog.set_config('search_path', 'pg_catalog,' || pg_catalog.quote_ident(:schema) || ',pg_temp', true)"),
        {"schema": schema},
    )
    role = connection.execute(
        text(
            """
            SELECT
                (current_user = session_user) AS is_original_login_role,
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
                          current_user, s.oid, 'USAGE,SELECT,UPDATE'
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
                ) AS can_execute_security_definer,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_database d
                    WHERE d.datname = pg_catalog.current_database()
                      AND d.datdba = r.oid
                ) AS owns_database,
                pg_catalog.pg_has_role(
                    current_user, 'pg_database_owner', 'MEMBER'
                ) AS is_implicit_database_owner,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_namespace n
                    WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                      AND n.nspname <> 'information_schema'
                      AND n.nspowner = r.oid
                ) AS owns_schema,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                      AND n.nspname <> 'information_schema'
                      AND c.relowner = r.oid
                ) AS owns_table,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_proc p
                    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                    WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                      AND n.nspname <> 'information_schema'
                      AND p.proowner = r.oid
                ) AS owns_routine,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_extension e
                    WHERE e.extowner = r.oid
                ) AS owns_extension,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_language l
                    WHERE l.lanowner = r.oid
                ) AS owns_language,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_type t
                    JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace
                    WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                      AND n.nspname <> 'information_schema'
                      AND t.typowner = r.oid
                ) AS owns_type,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_parameter_acl pa
                    WHERE pg_catalog.has_parameter_privilege(
                        current_user, pa.parname, 'ALTER SYSTEM'
                    )
                ) AS can_alter_system_parameters,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_parameter_acl pa
                    WHERE pg_catalog.has_parameter_privilege(
                        current_user, pa.parname, 'SET'
                    )
                ) AS can_set_parameter_privileges,
                EXISTS (
                    SELECT 1
                    FROM (VALUES
                        ('session_preload_libraries'),
                        ('shared_preload_libraries'),
                        ('dynamic_library_path')
                    ) AS sensitive_parameter(name)
                    WHERE pg_catalog.has_parameter_privilege(
                        current_user, sensitive_parameter.name, 'SET'
                    )
                ) AS can_set_sensitive_parameters,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_foreign_data_wrapper fdw
                    WHERE pg_catalog.has_foreign_data_wrapper_privilege(
                        current_user, fdw.oid, 'USAGE'
                    )
                ) AS has_foreign_data_wrapper_usage,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_tablespace ts
                    WHERE pg_catalog.has_tablespace_privilege(
                        current_user, ts.oid, 'CREATE'
                    )
                ) AS has_tablespace_create,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_foreign_server fs
                    WHERE pg_catalog.has_server_privilege(
                        current_user, fs.oid, 'USAGE'
                    )
                ) AS has_foreign_server_usage,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_largeobject_metadata lom
                    WHERE lom.lomowner = r.oid
                       OR EXISTS (
                           SELECT 1
                           FROM pg_catalog.aclexplode(lom.lomacl) acl
                           WHERE acl.grantee IN (0::pg_catalog.oid, r.oid)
                             AND acl.privilege_type IN ('SELECT', 'UPDATE')
                       )
                ) AS has_large_object_access,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_proc p
                    WHERE p.pronamespace = 'pg_catalog'::pg_catalog.regnamespace
                      AND pg_catalog.left(p.proname, 3) = 'lo_'
                      AND pg_catalog.has_function_privilege(
                          current_user, p.oid, 'EXECUTE'
                      )
                ) AS can_execute_large_object_functions,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_proc p
                    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                    WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                      AND n.nspname <> 'information_schema'
                      AND pg_catalog.has_function_privilege(
                          current_user, p.oid, 'EXECUTE'
                      )
                ) AS can_execute_user_defined_routines,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_proc p
                    WHERE p.pronamespace = 'pg_catalog'::pg_catalog.regnamespace
                      AND p.proname IN (
                          'pg_read_file', 'pg_read_binary_file', 'pg_ls_dir',
                          'pg_stat_file', 'pg_logdir_ls', 'pg_ls_logdir',
                          'pg_ls_waldir', 'pg_ls_archive_statusdir', 'pg_ls_tmpdir',
                          'pg_ls_logicalmapdir', 'pg_ls_logicalsnapdir',
                          'pg_ls_replslotdir', 'pg_ls_summariesdir',
                          'pg_write_file', 'pg_file_write', 'pg_file_rename',
                          'pg_file_unlink', 'pg_rotate_logfile', 'pg_reload_conf',
                          'pg_promote', 'pg_wal_replay_pause', 'pg_wal_replay_resume',
                          'pg_terminate_backend', 'pg_cancel_backend',
                          'pg_log_backend_memory_contexts', 'pg_create_restore_point',
                          'pg_switch_wal', 'pg_backup_start', 'pg_backup_stop',
                          'pg_start_backup', 'pg_stop_backup',
                          'pg_create_physical_replication_slot',
                          'pg_drop_replication_slot', 'pg_replication_slot_advance',
                          'pg_sync_replication_slots', 'pg_log_standby_snapshot'
                      )
                      AND pg_catalog.has_function_privilege(
                          current_user, p.oid, 'EXECUTE'
                      )
                ) AS can_execute_sensitive_system_functions
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = session_user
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
        "owns_database",
        "is_implicit_database_owner",
        "owns_schema",
        "owns_table",
        "owns_routine",
        "owns_extension",
        "owns_language",
        "owns_type",
        "can_alter_system_parameters",
        "can_set_parameter_privileges",
        "can_set_sensitive_parameters",
        "has_foreign_data_wrapper_usage",
        "has_tablespace_create",
        "has_foreign_server_usage",
        "has_large_object_access",
        "can_execute_large_object_functions",
        "can_execute_user_defined_routines",
        "can_execute_sensitive_system_functions",
    )
    if any(bool(role[name]) for name in privileged_flags):
        raise MemoryDatabaseError(
            "The PostgreSQL role has elevated or effective write privileges."
        )

    if role.get("is_original_login_role") is not True:
        raise MemoryDatabaseError(
            "The PostgreSQL connection is not operating as its original login role."
        )

    if not bool(role["can_use_schema"]):
        raise MemoryDatabaseError(
            "The PostgreSQL role lacks required schema USAGE privileges."
        )

    # Verify the exact column-level SELECT allowlist. Table-wide SELECT,
    # SELECT on any unreviewed column, and SELECT outside this schema/table
    # allowlist all fail closed. Missing relations/columns and views fail closed.
    required_values = ", ".join(
        f"('{table_name}', '{column_name}')"
        for table_name, column_names in _MEMORY_SCOPE_COLUMNS.items()
        for column_name in column_names
    )
    expected_columns = sum(
        len(column_names) for column_names in _MEMORY_SCOPE_COLUMNS.values()
    )
    exact_column_select = connection.execute(
        text(
            f"""
            WITH required(table_name, column_name) AS (
                VALUES {required_values}
            )
            SELECT
                count(*) = :expected_count
                AND bool_and(
                    c.oid IS NOT NULL
                    AND c.relkind IN ('r', 'p')
                    AND a.attnum IS NOT NULL
                    AND pg_catalog.has_column_privilege(
                        current_user, c.oid, a.attnum, 'SELECT'
                    )
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_class AS granted_class
                    JOIN pg_catalog.pg_namespace AS granted_schema
                      ON granted_schema.oid = granted_class.relnamespace
                    WHERE pg_catalog.left(granted_schema.nspname, 3) <> 'pg_'
                      AND granted_schema.nspname <> 'information_schema'
                      AND granted_class.relkind IN ('r', 'p', 'v', 'm', 'f')
                      AND pg_catalog.has_table_privilege(
                          current_user, granted_class.oid, 'SELECT'
                      )
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_class AS granted_class
                    JOIN pg_catalog.pg_namespace AS granted_schema
                      ON granted_schema.oid = granted_class.relnamespace
                    JOIN pg_catalog.pg_attribute AS granted_attribute
                      ON granted_attribute.attrelid = granted_class.oid
                    WHERE pg_catalog.left(granted_schema.nspname, 3) <> 'pg_'
                      AND granted_schema.nspname <> 'information_schema'
                      AND granted_class.relkind IN ('r', 'p', 'v', 'm', 'f')
                      AND granted_attribute.attnum > 0
                      AND NOT granted_attribute.attisdropped
                      AND pg_catalog.has_column_privilege(
                          current_user,
                          granted_class.oid,
                          granted_attribute.attnum,
                          'SELECT'
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM required AS allowed
                          WHERE granted_schema.nspname = :schema
                            AND granted_class.relname = allowed.table_name
                            AND granted_attribute.attname = allowed.column_name
                      )
                ) AS has_exact_column_select
            FROM required AS required_column
            LEFT JOIN pg_catalog.pg_namespace AS n ON n.nspname = :schema
            LEFT JOIN pg_catalog.pg_class AS c
              ON c.relnamespace = n.oid
             AND c.relname = required_column.table_name
            LEFT JOIN pg_catalog.pg_attribute AS a
              ON a.attrelid = c.oid
             AND a.attname = required_column.column_name
             AND a.attnum > 0
             AND NOT a.attisdropped
            """
        ),
        {"schema": schema, "expected_count": expected_columns},
    ).scalar_one()

    if exact_column_select is not True:
        raise MemoryDatabaseError(
            "The PostgreSQL role does not have the exact MemoryGateway column SELECT allowlist."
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
    The role must have schema USAGE and effective column-level SELECT on the
    exact MemoryGateway column allowlist; table-wide or additional SELECT fails closed.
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
            connection.execute(text("SELECT pg_catalog.set_config('search_path', 'pg_catalog,' || pg_catalog.quote_ident(:schema) || ',pg_temp', true)"), {"schema": schema})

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
