"""Narrow Cognee identity adapter for authorized Alice memory requests.

Cognee imports and its configured relational engine are touched only when the
explicit loader is called. This module does not perform memory reads or writes.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .memory_identity import AuthorizedMemoryContext
from .memory_paths import validate_memory_path, validate_memory_root


class CogneeServiceIdentityError(RuntimeError):
    """Raised when Cognee cannot load the exact authorized service principal."""


class CogneeDatabaseIdentityError(RuntimeError):
    """Raised when Cognee's configured relational database cannot be verified."""


class CogneeStorageConfigurationError(RuntimeError):
    """Raised when Cognee's graph/vector runtime differs from the authorized target."""


# Minimum effective PostgreSQL DML required by the reviewed Alice memory
# lifecycle. Column-level write grants are used for the Alice journal so its
# owner/tenant/dataset identity and source snapshots cannot be rewritten.
# (table, table_select, select_columns, table_insert, insert_columns,
#  table_update, update_columns, table_delete)
_RUNTIME_TABLE_PRIVILEGES = (
    ("users", True, (), False, (), False, (), False),
    ("principals", True, (), False, (), False, (), False),
    ("tenants", True, (), False, (), False, (), False),
    ("user_tenants", True, (), False, (), False, (), False),
    ("user_roles", True, (), False, (), False, (), False),
    ("roles", True, (), False, (), False, (), False),
    ("principal_capabilities", True, (), False, (), False, (), False),
    ("datasets", True, (), True, (), False, (), True),
    ("dataset_database", True, (), True, (), False, (), False),
    ("acls", True, (), True, (), False, (), True),
    ("permissions", True, (), False, (), False, (), False),
    ("data", True, (), True, (), True, (), True),
    ("pipeline_runs", True, (), True, (), True, (), False),
    ("provenance_edge_evidence", True, (), True, (), True, (), True),
    ("queries", False, ("dataset_id", "user_id"), False, (), False, (), True),
    ("results", False, ("dataset_id", "user_id"), False, (), False, (), True),
    ("dataset_configurations", True, (), False, (), False, (), True),
    (
        "alice_memory_cleanup_intents",
        True,
        (),
        False,
        (
            "operation_id", "owner_id", "tenant_id", "dataset_id",
            "operation_kind", "phase", "status", "source_snapshot",
            "storage_snapshot", "revision", "created_at", "updated_at",
        ),
        False,
        ("phase", "status", "revision", "updated_at", "last_error"),
        False,
    ),
)


def _runtime_role_has_forbidden_privileges(role: dict[str, object]) -> bool:
    """Fail closed on any role elevation, ownership, temporary or definer path."""
    denied_flags = (
        "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication",
        "rolbypassrls", "has_role_memberships", "has_predefined_role_memberships",
        "is_implicit_database_owner", "can_create_schema",
        "can_create_temp_objects", "can_create_objects",
        "can_create_other_schema_objects", "owns_database", "owns_schema",
        "owns_table", "owns_routine", "owns_extension",
        "has_unsafe_table_privileges", "has_sequence_access",
        "has_large_object_access", "can_execute_large_object_functions",
        "can_execute_user_defined_routines", "has_foreign_server_usage",
        "can_execute_security_definer", "can_alter_system_parameters",
        "can_set_parameter_privileges", "can_set_sensitive_parameters",
        "owns_language", "owns_type", "has_foreign_data_wrapper_usage",
        "has_tablespace_create", "can_execute_sensitive_system_functions",
    )
    return (
        role.get("rolcanlogin") is not True
        or role.get("can_use_schema") is not True
        or role.get("is_original_login_role") is not True
        or any(bool(role.get(name)) for name in denied_flags)
    )


_RUNTIME_SCHEMA_FOREIGN_KEYS = frozenset(
    {
        ("dataset_database", ("dataset_id",), "datasets", ("id",), "c"),
        ("dataset_database", ("owner_id",), "principals", ("id",), "c"),
        ("acls", ("dataset_id",), "datasets", ("id",), "c"),
        ("acls", ("principal_id",), "principals", ("id",), "a"),
        ("acls", ("permission_id",), "permissions", ("id",), "a"),
        ("dataset_configurations", ("dataset_id",), "datasets", ("id",), "c"),
    }
)
_RUNTIME_SCHEMA_LIFECYCLE_TABLES = (
    "datasets",
    "data",
    "dataset_database",
    "acls",
    "dataset_configurations",
    "provenance_edge_evidence",
    "queries",
    "results",
    "alice_memory_cleanup_intents",
)


async def _verify_runtime_schema_contract(connection: Any, schema: str) -> None:
    """Require the exact lifecycle FK contract from the pinned Cognee schema."""
    from sqlalchemy import text

    table_names = ", ".join(f"'{name}'" for name in _RUNTIME_SCHEMA_LIFECYCLE_TABLES)
    result = await connection.execute(
        text(
            f"""
            SELECT child.relname AS child_table,
                   pg_catalog.array_agg(child_column.attname ORDER BY child_key.ordinality)
                       AS child_columns,
                   parent.relname AS parent_table,
                   pg_catalog.array_agg(parent_column.attname ORDER BY child_key.ordinality)
                       AS parent_columns,
                   constraint_row.confdeltype::text AS delete_action,
                   constraint_row.convalidated AS validated
            FROM pg_catalog.pg_constraint AS constraint_row
            JOIN pg_catalog.pg_class AS child
              ON child.oid = constraint_row.conrelid
            JOIN pg_catalog.pg_namespace AS child_namespace
              ON child_namespace.oid = child.relnamespace
            JOIN pg_catalog.pg_class AS parent
              ON parent.oid = constraint_row.confrelid
            JOIN LATERAL pg_catalog.unnest(constraint_row.conkey)
                 WITH ORDINALITY AS child_key(attnum, ordinality) ON TRUE
            JOIN LATERAL pg_catalog.unnest(constraint_row.confkey)
                 WITH ORDINALITY AS parent_key(attnum, ordinality)
              ON parent_key.ordinality = child_key.ordinality
            JOIN pg_catalog.pg_attribute AS child_column
              ON child_column.attrelid = child.oid
             AND child_column.attnum = child_key.attnum
            JOIN pg_catalog.pg_attribute AS parent_column
              ON parent_column.attrelid = parent.oid
             AND parent_column.attnum = parent_key.attnum
            WHERE constraint_row.contype = 'f'
              AND child_namespace.nspname = :schema
              AND child.relname IN ({table_names})
            GROUP BY constraint_row.oid, child.relname, parent.relname,
                     constraint_row.confdeltype, constraint_row.convalidated
            """
        ),
        {"schema": schema},
    )
    rows = result.mappings().all()
    actual = {
        (
            row["child_table"],
            tuple(row["child_columns"]),
            row["parent_table"],
            tuple(row["parent_columns"]),
            row["delete_action"],
        )
        for row in rows
        if row["validated"] is True
    }
    if len(rows) != len(_RUNTIME_SCHEMA_FOREIGN_KEYS) or actual != _RUNTIME_SCHEMA_FOREIGN_KEYS:
        raise CogneeDatabaseIdentityError(
            "Cognee lifecycle foreign keys or delete actions do not match the reviewed schema."
        )

    data_dataset_fk = await connection.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_catalog.pg_constraint AS constraint_row
                JOIN pg_catalog.pg_class AS child
                  ON child.oid = constraint_row.conrelid
                JOIN pg_catalog.pg_namespace AS namespace
                  ON namespace.oid = child.relnamespace
                JOIN LATERAL pg_catalog.unnest(constraint_row.conkey) AS key(attnum)
                  ON TRUE
                JOIN pg_catalog.pg_attribute AS attribute
                  ON attribute.attrelid = child.oid AND attribute.attnum = key.attnum
                WHERE constraint_row.contype = 'f'
                  AND namespace.nspname = :schema
                  AND child.relname = 'data'
                  AND attribute.attname = 'dataset_id'
            )
            """
        ),
        {"schema": schema},
    )
    if data_dataset_fk.scalar_one() is True:
        raise CogneeDatabaseIdentityError(
            "Cognee data.dataset_id unexpectedly has a foreign key; lifecycle semantics changed."
        )


async def _verify_runtime_cleanup_journal_contract(
    connection: Any,
    schema: str,
) -> None:
    """Require the exact Alice-owned journal structure before runtime DML is enabled."""
    from sqlalchemy import text

    expected_types = {
        "operation_id": "uuid",
        "owner_id": "uuid",
        "tenant_id": "uuid",
        "dataset_id": "uuid",
        "operation_kind": "text",
        "phase": "text",
        "status": "text",
        "source_snapshot": "jsonb",
        "storage_snapshot": "jsonb",
        "revision": "bigint",
        "created_at": "timestamp with time zone",
        "updated_at": "timestamp with time zone",
        "last_error": "text",
    }
    expected_not_null = set(expected_types) - {"last_error"}
    columns_result = await connection.execute(
        text(
            """
            SELECT a.attname,
                   pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                   a.attnotnull AS is_not_null
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = :schema
              AND c.relname = 'alice_memory_cleanup_intents'
              AND c.relkind = 'r'
              AND a.attnum > 0
              AND NOT a.attisdropped
            """
        ),
        {"schema": schema},
    )
    column_rows = columns_result.mappings().all()
    actual_types = {
        str(row["attname"]): str(row["data_type"])
        for row in column_rows
    }
    actual_not_null = {
        str(row["attname"])
        for row in column_rows
        if row["is_not_null"] is True
    }

    relation_result = await connection.execute(
        text(
            """
            SELECT c.relrowsecurity OR c.relforcerowsecurity AS rls_enabled,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_trigger trigger_row
                       WHERE trigger_row.tgrelid = c.oid AND NOT trigger_row.tgisinternal
                   ) AS has_user_triggers
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema
              AND c.relname = 'alice_memory_cleanup_intents'
              AND c.relkind = 'r'
            """
        ),
        {"schema": schema},
    )
    relation = relation_result.mappings().one_or_none()

    constraint_result = await connection.execute(
        text(
            """
            SELECT con.conname, con.contype, con.convalidated
            FROM pg_catalog.pg_constraint con
            JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema
              AND c.relname = 'alice_memory_cleanup_intents'
            """
        ),
        {"schema": schema},
    )
    constraint_rows = constraint_result.mappings().all()
    expected_constraints = {
        "alice_memory_cleanup_intents_pkey": "p",
        "alice_memory_cleanup_intents_operation_kind_check": "c",
        "alice_memory_cleanup_intents_phase_check": "c",
        "alice_memory_cleanup_intents_status_check": "c",
        "alice_memory_cleanup_intents_source_snapshot_check": "c",
        "alice_memory_cleanup_intents_storage_snapshot_check": "c",
        "alice_memory_cleanup_intents_revision_check": "c",
        "alice_memory_cleanup_intents_completed_consistent": "c",
    }
    actual_constraints = {
        str(row["conname"]): str(row["contype"])
        for row in constraint_rows
        if row["convalidated"] is True
    }
    constraints_valid = (
        len(constraint_rows) == len(expected_constraints)
        and actual_constraints == expected_constraints
        and all(row["convalidated"] is True for row in constraint_rows)
    )

    index_result = await connection.execute(
        text(
            """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_index i
                    JOIN pg_catalog.pg_class table_row ON table_row.oid = i.indrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = table_row.relnamespace
                    WHERE n.nspname = :schema
                      AND table_row.relname = 'alice_memory_cleanup_intents'
                      AND i.indisunique AND i.indisvalid AND i.indisready
                      AND pg_catalog.pg_get_expr(i.indpred, i.indrelid)
                          = '(status = ''pending''::text)'
                      AND pg_catalog.pg_get_indexdef(i.indexrelid)
                          LIKE '%owner_id, tenant_id, dataset_id%'
                ) AS pending_scope_index,
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_index i
                    JOIN pg_catalog.pg_class table_row ON table_row.oid = i.indrelid
                    JOIN pg_catalog.pg_namespace n ON n.oid = table_row.relnamespace
                    WHERE n.nspname = :schema
                      AND table_row.relname = 'alice_memory_cleanup_intents'
                      AND NOT i.indisunique AND i.indisvalid AND i.indisready
                      AND pg_catalog.pg_get_indexdef(i.indexrelid)
                          LIKE '%owner_id, tenant_id, status, created_at%'
                ) AS pending_lookup_index
            """
        ),
        {"schema": schema},
    )
    index_row = index_result.mappings().one()
    index_valid = (
        index_row["pending_scope_index"] is True
        and index_row["pending_lookup_index"] is True
    )
    if (
        actual_types != expected_types
        or actual_not_null != expected_not_null
        or relation is None
        or relation["rls_enabled"] is not False
        or relation["has_user_triggers"] is not False
        or not constraints_valid
        or index_valid is not True
    ):
        raise CogneeDatabaseIdentityError(
            "Alice's durable cleanup journal does not match the reviewed schema contract."
        )


async def _verify_runtime_role_privileges(connection: Any, schema: str) -> None:
    """Enforce a non-admin runtime role with only reviewed table DML."""
    from sqlalchemy import text

    version_result = await connection.execute(
        text("SELECT pg_catalog.current_setting('server_version_num')::integer")
    )
    server_version_num = version_result.scalar_one()
    if not isinstance(server_version_num, int) or server_version_num < 150000:
        raise CogneeDatabaseIdentityError(
            "PostgreSQL 15 or newer is required for the runtime privilege audit."
        )

    await connection.execute(
        text("""
            SELECT pg_catalog.set_config(
                'search_path',
                'pg_catalog,' || pg_catalog.quote_ident(:schema) || ',pg_temp',
                true
            )
        """),
        {"schema": schema},
    )
    role_result = await connection.execute(
        text(
            """
            SELECT r.rolcanlogin, (current_user = session_user) AS is_original_login_role,
                   r.rolsuper, r.rolcreatedb, r.rolcreaterole,
                   r.rolreplication, r.rolbypassrls,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_roles granted
                       WHERE granted.oid <> r.oid
                         AND pg_catalog.pg_has_role(current_user, granted.oid, 'MEMBER')
                   ) AS has_role_memberships,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_roles granted
                       WHERE pg_catalog.left(granted.rolname, 3) = 'pg_'
                         AND pg_catalog.pg_has_role(current_user, granted.oid, 'MEMBER')
                   ) AS has_predefined_role_memberships,
                   pg_catalog.pg_has_role(
                       current_user, 'pg_database_owner', 'MEMBER'
                   ) AS is_implicit_database_owner,
                   pg_catalog.has_database_privilege(current_user, current_database(), 'CREATE')
                       AS can_create_schema,
                   pg_catalog.has_database_privilege(current_user, current_database(), 'TEMP')
                       AS can_create_temp_objects,
                   pg_catalog.has_schema_privilege(current_user, :schema, 'USAGE')
                       AS can_use_schema,
                   pg_catalog.has_schema_privilege(current_user, :schema, 'CREATE')
                       AS can_create_objects,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_namespace n
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND n.nspname <> :schema
                         AND pg_catalog.has_schema_privilege(current_user, n.oid, 'CREATE')
                   ) AS can_create_other_schema_objects,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_database d
                       WHERE d.datname = current_database() AND d.datdba = r.oid
                   ) AS owns_database,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_namespace n
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND n.nspowner = r.oid
                   ) AS owns_schema,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_class c
                       JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND c.relowner = r.oid
                   ) AS owns_table,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_proc p
                       JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND p.proowner = r.oid
                   ) AS owns_routine,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_extension e
                       WHERE e.extowner = r.oid
                   ) AS owns_extension,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_parameter_acl pa
                       WHERE pg_catalog.has_parameter_privilege(
                           current_user, pa.parname, 'ALTER SYSTEM'
                       )
                   ) AS can_alter_system_parameters,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_parameter_acl pa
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
                       SELECT 1 FROM pg_catalog.pg_language l
                       WHERE l.lanowner = r.oid
                   ) AS owns_language,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_type t
                       JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND t.typowner = r.oid
                   ) AS owns_type,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_foreign_data_wrapper fdw
                       WHERE pg_catalog.has_foreign_data_wrapper_privilege(
                           current_user, fdw.oid, 'USAGE'
                       )
                   ) AS has_foreign_data_wrapper_usage,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_tablespace ts
                       WHERE pg_catalog.has_tablespace_privilege(
                           current_user, ts.oid, 'CREATE'
                       )
                   ) AS has_tablespace_create,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_proc p
                       JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE p.prosecdef
                         AND p.prokind IN ('f', 'p')
                         AND pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND pg_catalog.has_function_privilege(
                             current_user, p.oid, 'EXECUTE'
                         )
                   ) AS can_execute_security_definer,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_class c
                       JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                         AND (
                           pg_catalog.has_table_privilege(current_user, c.oid, 'TRUNCATE')
                           OR pg_catalog.has_table_privilege(current_user, c.oid, 'REFERENCES')
                           OR pg_catalog.has_table_privilege(current_user, c.oid, 'TRIGGER')
                         )
                   ) AS has_unsafe_table_privileges,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_class s
                       JOIN pg_catalog.pg_namespace n ON n.oid = s.relnamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND s.relkind = 'S'
                         AND (
                           pg_catalog.has_sequence_privilege(current_user, s.oid, 'USAGE,SELECT,UPDATE')
                       )
                   ) AS has_sequence_access,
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
                       JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                         AND n.nspname <> 'information_schema'
                         AND pg_catalog.has_function_privilege(
                             current_user, p.oid, 'EXECUTE'
                         )
                   ) AS can_execute_user_defined_routines,
                   EXISTS (
                       SELECT 1
                       FROM pg_catalog.pg_foreign_server fs
                       WHERE pg_catalog.has_server_privilege(
                           current_user, fs.oid, 'USAGE'
                       )
                   ) AS has_foreign_server_usage,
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
    )
    role = role_result.mappings().one_or_none()
    if role is None:
        raise CogneeDatabaseIdentityError("Cognee runtime role could not be classified.")

    if _runtime_role_has_forbidden_privileges(dict(role)):
        raise CogneeDatabaseIdentityError(
            "Cognee runtime role has administrative, ownership or out-of-scope privileges."
        )

    values = ", ".join(
        f"('{name}', {'TRUE' if table_select else 'FALSE'}, "
        f"ARRAY[{', '.join(repr(column) for column in select_columns)}]::text[], "
        f"{'TRUE' if insert else 'FALSE'}, "
        f"ARRAY[{', '.join(repr(column) for column in insert_columns)}]::text[], "
        f"{'TRUE' if update else 'FALSE'}, "
        f"ARRAY[{', '.join(repr(column) for column in update_columns)}]::text[], "
        f"{'TRUE' if delete else 'FALSE'})"
        for (
            name, table_select, select_columns, insert, insert_columns,
            update, update_columns, delete
        ) in _RUNTIME_TABLE_PRIVILEGES
    )
    privilege_result = await connection.execute(
        text(
            f"""
            WITH expected(
                table_name, want_table_select, want_select_columns,
                want_insert, want_insert_columns, want_update,
                want_update_columns, want_delete
            ) AS (
                VALUES {values}
            )
            SELECT e.table_name, c.oid IS NOT NULL AS relation_exists,
                   COALESCE(c.relkind IN ('r', 'p'), FALSE) AS relation_is_table,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'SELECT'), FALSE)
                       AS can_select,
                   NOT EXISTS (
                       SELECT 1
                       FROM pg_catalog.unnest(e.want_select_columns) AS required(column_name)
                       WHERE NOT pg_catalog.has_column_privilege(
                           current_user, c.oid, required.column_name, 'SELECT'
                       )
                   ) AS has_required_column_select,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_attribute a
                       WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                         AND NOT e.want_table_select
                         AND NOT (a.attname = ANY(e.want_select_columns))
                         AND pg_catalog.has_column_privilege(
                             current_user, c.oid, a.attnum, 'SELECT'
                         )
                   ) AS has_unexpected_column_select,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'INSERT'), FALSE)
                       AS can_insert,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'UPDATE'), FALSE)
                       AS can_update,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'DELETE'), FALSE)
                       AS can_delete,
                   NOT EXISTS (
                       SELECT 1
                       FROM pg_catalog.unnest(e.want_insert_columns) AS required(column_name)
                       WHERE NOT pg_catalog.has_column_privilege(
                           current_user, c.oid, required.column_name, 'INSERT'
                       )
                   ) AS has_required_column_insert,
                   NOT EXISTS (
                       SELECT 1
                       FROM pg_catalog.unnest(e.want_update_columns) AS required(column_name)
                       WHERE NOT pg_catalog.has_column_privilege(
                           current_user, c.oid, required.column_name, 'UPDATE'
                       )
                   ) AS has_required_column_update,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'TRUNCATE'), FALSE)
                       AS can_truncate,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'REFERENCES'), FALSE)
                       AS can_reference,
                   COALESCE(pg_catalog.has_table_privilege(current_user, c.oid, 'TRIGGER'), FALSE)
                       AS can_trigger,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_attribute a
                       WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                         AND (
                           (
                             pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'INSERT')
                             AND NOT pg_catalog.has_table_privilege(current_user, c.oid, 'INSERT')
                             AND NOT (a.attname = ANY(e.want_insert_columns))
                           )
                           OR
                           (
                             pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'UPDATE')
                             AND NOT pg_catalog.has_table_privilege(current_user, c.oid, 'UPDATE')
                             AND NOT (a.attname = ANY(e.want_update_columns))
                           )
                           OR
                           (
                             pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'REFERENCES')
                             AND NOT pg_catalog.has_table_privilege(current_user, c.oid, 'REFERENCES')
                           )
                         )
                   ) AS has_column_write
            FROM expected e
            LEFT JOIN pg_catalog.pg_namespace n ON n.nspname = :schema
            LEFT JOIN pg_catalog.pg_class c
              ON c.relnamespace = n.oid AND c.relname = e.table_name
            """
        ),
        {"schema": schema},
    )
    privilege_rows = privilege_result.mappings().all()

    if len(privilege_rows) != len(_RUNTIME_TABLE_PRIVILEGES):
        raise CogneeDatabaseIdentityError("Cognee runtime table privilege inventory is incomplete.")
    for row, (
        _, want_table_select, _, want_insert, insert_columns,
        want_update, update_columns, want_delete
    ) in zip(privilege_rows, _RUNTIME_TABLE_PRIVILEGES, strict=True):
        actual = (
            bool(row["can_select"]),
            bool(row["can_insert"]),
            bool(row["can_update"]),
            bool(row["can_delete"]),
        )
        expected = (want_table_select, want_insert, want_update, want_delete)
        if (
            row["relation_exists"] is not True
            or row["relation_is_table"] is not True
            or actual != expected
            or bool(row["can_truncate"])
            or bool(row["can_reference"])
            or bool(row["can_trigger"])
            or bool(row["has_column_write"])
            or row["has_required_column_select"] is not True
            or bool(row["has_unexpected_column_select"])
            or row["has_required_column_insert"] is not True
            or row["has_required_column_update"] is not True
        ):
            raise CogneeDatabaseIdentityError(
                "Cognee runtime role does not match the reviewed table DML allowlist."
            )

    allowed_names = tuple(name for name, *_ in _RUNTIME_TABLE_PRIVILEGES)
    quoted_names = ", ".join(f"'{name}'" for name in allowed_names)
    extra_writes_result = await connection.execute(
        text(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                  AND n.nspname <> 'information_schema'
                  AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                  AND NOT (n.nspname = :schema AND c.relname IN ({quoted_names}))
                  AND (
                    pg_catalog.has_table_privilege(current_user, c.oid, 'INSERT')
                    OR pg_catalog.has_table_privilege(current_user, c.oid, 'UPDATE')
                    OR pg_catalog.has_table_privilege(current_user, c.oid, 'DELETE')
                    OR pg_catalog.has_table_privilege(current_user, c.oid, 'TRUNCATE')
                    OR pg_catalog.has_table_privilege(current_user, c.oid, 'REFERENCES')
                    OR pg_catalog.has_table_privilege(current_user, c.oid, 'TRIGGER')
                    OR EXISTS (
                        SELECT 1 FROM pg_catalog.pg_attribute a
                        WHERE a.attrelid = c.oid AND a.attnum > 0
                          AND NOT a.attisdropped
                          AND (
                            pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'INSERT')
                            OR pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'UPDATE')
                            OR pg_catalog.has_column_privilege(current_user, c.oid, a.attnum, 'REFERENCES')
                          )
                    )
                  )
            )
            """
        ),
        {"schema": schema},
    )
    extra_writes = extra_writes_result.scalar_one()
    if extra_writes is True:
        raise CogneeDatabaseIdentityError(
            "Cognee runtime role has write access outside the reviewed memory tables."
        )

    extra_reads_result = await connection.execute(
        text(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE pg_catalog.left(n.nspname, 3) <> 'pg_'
                  AND n.nspname <> 'information_schema'
                  AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                  AND NOT (n.nspname = :schema AND c.relname IN ({quoted_names}))
                  AND (
                    pg_catalog.has_table_privilege(current_user, c.oid, 'SELECT')
                    OR EXISTS (
                        SELECT 1 FROM pg_catalog.pg_attribute a
                        WHERE a.attrelid = c.oid AND a.attnum > 0
                          AND NOT a.attisdropped
                          AND pg_catalog.has_column_privilege(
                              current_user, c.oid, a.attnum, 'SELECT'
                          )
                    )
                  )
            )
            """
        ),
        {"schema": schema},
    )
    extra_reads = extra_reads_result.scalar_one()
    if extra_reads is True:
        raise CogneeDatabaseIdentityError(
            "Cognee runtime role has read access outside the reviewed memory tables."
        )


async def verify_cognee_runtime_configuration(
    authorized: AuthorizedMemoryContext,
) -> None:
    """Require Cognee storage, database identity and runtime DML to match Alice's authorization.

    The probe issues only catalog/identity SELECT statements. It does not run
    migrations, initialize schemas, change transaction roles, or perform writes.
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
    if os.getenv("SKILL_GATE_ENABLED", "true").strip().lower() not in {
        "false", "0", "no"
    }:
        raise CogneeStorageConfigurationError(
            "Cognee's additive recall skill-search gate must be explicitly disabled."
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
        from importlib.metadata import PackageNotFoundError, version
        from urllib.parse import urlsplit

        from sqlalchemy import text

        try:
            cognee_version = version("cognee")
        except PackageNotFoundError:
            raise CogneeStorageConfigurationError(
                "The pinned Cognee runtime package is not installed."
            ) from None
        if cognee_version != "1.6.11":
            raise CogneeStorageConfigurationError(
                "Alice memory operations require the reviewed Cognee 1.6.11 runtime."
            )

        from cognee.context_global_variables import backend_access_control_enabled
        from cognee.infrastructure.databases.cache.config import get_cache_config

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
        try:
            configured_system_root = validate_memory_root(
                base_config.system_root_directory
            )
            configured_data_root = validate_memory_root(
                base_config.data_root_directory
            )
        except (OSError, RuntimeError, ValueError):
            raise CogneeStorageConfigurationError(
                "Cognee data/system roots contain a symlink or cannot be verified safely."
            ) from None
        if (
            str(configured_system_root) != authorized.storage.system_root_directory
            or str(configured_data_root) != authorized.storage.data_root_directory
        ):
            raise CogneeStorageConfigurationError(
                "Cognee data/system roots do not match Alice's authorized memory roots."
            )

        graph_config = get_graph_config()
        vector_config = get_vectordb_config()
        try:
            canonical_system_root = validate_memory_root(
                authorized.storage.system_root_directory
            )
            expected_routing_path = (
                canonical_system_root / "databases" / "cognee.lancedb"
            )
            validate_memory_path(
                expected_routing_path,
                canonical_system_root,
                expected_kind="directory",
            )
            actual_routing_store = Path(vector_config.vector_db_url)
            validate_memory_path(
                actual_routing_store,
                canonical_system_root,
                expected_kind="directory",
            )
            expected_routing_store = str(expected_routing_path)
            actual_routing_store = str(actual_routing_store)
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
        if graph_config.graph_database_url not in (None, ""):
            raise CogneeStorageConfigurationError(
                "The embedded Ladybug graph must not use a remote database URL."
            )
        if (
            graph_config.graph_database_subprocess_enabled
            or vector_config.vector_db_subprocess_enabled
            or get_cache_config().shared_ladybug_lock
        ):
            raise CogneeStorageConfigurationError(
                (
                    "Graph/vector subprocess and shared-lock modes are disabled "
                    "for Alice's local memory."
                )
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
                (
                    "Cognee's configured PostgreSQL login does not match "
                    "Alice's dedicated runtime role."
                )
            )

        adapter = get_relational_engine()
        engine = adapter.engine
        if engine.dialect.name != "postgresql":
            raise CogneeDatabaseIdentityError(
                "Cognee is not configured for the reviewed PostgreSQL database."
            )

        async with engine.connect() as connection:
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            row = (
                await connection.execute(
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
                )
            ).mappings().one()

        actual_database = (
            row["database_name"],
            row["schema_name"],
            row["server_address"],
            row["server_port"],
        )
        expected_database = (
            authorized.database_identity.database_name,
            authorized.database_identity.schema_name,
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

        async with engine.connect() as privilege_connection:
            await privilege_connection.execute(text("SET TRANSACTION READ ONLY"))
            await _verify_runtime_schema_contract(
                privilege_connection,
                authorized.database_identity.schema_name,
            )
            await _verify_runtime_cleanup_journal_contract(
                privilege_connection,
                authorized.database_identity.schema_name,
            )
            await _verify_runtime_role_privileges(
                privilege_connection,
                authorized.database_identity.schema_name,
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
