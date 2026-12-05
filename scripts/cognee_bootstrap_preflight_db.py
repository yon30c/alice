"""Read-only PostgreSQL connection and Cognee schema inspection.

No Cognee modules, ORM models, migration helpers, or Docker APIs are imported.
Every inspection statement is a fixed SELECT and the connection is placed in a
server-enforced read-only transaction before any query is executed.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, URL, make_url
from sqlalchemy.pool import NullPool

from scripts.cognee_bootstrap_preflight_contracts import CheckResult


class PreflightDatabaseError(RuntimeError):
    """Sanitized database failure; deliberately excludes driver exception text."""


@dataclass(frozen=True)
class DatabaseInspection:
    checks: tuple[CheckResult, ...]
    present_tables: frozenset[str]
    missing_tables: frozenset[str]
    missing_columns: tuple[tuple[str, str], ...]
    constraint_names: frozenset[str]
    unexpected_triggers: tuple[tuple[str, str], ...]
    acl_unique_index_present: bool


_REQUIRED_COLUMNS: dict[str, frozenset[str]] = {
    "principals": frozenset({"id", "type"}),
    "users": frozenset({"id", "tenant_id", "parent_user_id", "is_active", "is_superuser"}),
    "tenants": frozenset({"id", "owner_id"}),
    "user_tenants": frozenset({"user_id", "tenant_id"}),
    "roles": frozenset({"id", "tenant_id", "name"}),
    "user_roles": frozenset({"user_id", "role_id"}),
    "principal_capabilities": frozenset({"principal_id", "tenant_id", "capability"}),
    "datasets": frozenset({"id", "owner_id", "tenant_id"}),
    "permissions": frozenset({"id", "name"}),
    "acls": frozenset({"id", "principal_id", "permission_id", "dataset_id"}),
    "dataset_database": frozenset({
        "dataset_id", "owner_id", "graph_database_provider", "graph_dataset_database_handler",
        "vector_database_provider", "vector_dataset_database_handler",
    }),
}

# Each entry freezes the structural meaning of a reviewed constraint:
# (kind, source columns, referenced table, referenced columns, delete action).
# PostgreSQL pg_constraint codes: p=primary key, u=unique, f=foreign key;
# delete action n=SET NULL. None means the action is not part of this contract.
_EXPECTED_CONSTRAINTS = {
    ("principals", "principals_pkey"): ("p", ("id",), None, (), None),
    ("users", "users_pkey"): ("p", ("id",), None, (), None),
    ("users", "users_id_fkey"): ("f", ("id",), "principals", ("id",), None),
    ("users", "users_tenant_id_fkey"): ("f", ("tenant_id",), "tenants", ("id",), None),
    ("users", "fk_users_parent_user_id_users"): ("f", ("parent_user_id",), "users", ("id",), "n"),
    ("tenants", "tenants_pkey"): ("p", ("id",), None, (), None),
    ("tenants", "tenants_id_fkey"): ("f", ("id",), "principals", ("id",), None),
    ("user_tenants", "user_tenants_pkey"): ("p", ("user_id", "tenant_id"), None, (), None),
    ("user_tenants", "user_tenants_user_id_fkey"): ("f", ("user_id",), "users", ("id",), None),
    ("user_tenants", "user_tenants_tenant_id_fkey"): ("f", ("tenant_id",), "tenants", ("id",), None),
    ("roles", "roles_pkey"): ("p", ("id",), None, (), None),
    ("roles", "roles_id_fkey"): ("f", ("id",), "principals", ("id",), None),
    ("roles", "uq_roles_tenant_id_name"): ("u", ("tenant_id", "name"), None, (), None),
    ("user_roles", "user_roles_pkey"): ("p", ("user_id", "role_id"), None, (), None),
    ("user_roles", "user_roles_user_id_fkey"): ("f", ("user_id",), "users", ("id",), None),
    ("user_roles", "user_roles_role_id_fkey"): ("f", ("role_id",), "roles", ("id",), None),
    ("principal_capabilities", "principal_capabilities_pkey"): ("p", ("principal_id", "tenant_id", "capability"), None, (), None),
    ("principal_capabilities", "principal_capabilities_principal_id_fkey"): ("f", ("principal_id",), "principals", ("id",), None),
    ("principal_capabilities", "principal_capabilities_tenant_id_fkey"): ("f", ("tenant_id",), "tenants", ("id",), None),
    ("permissions", "permissions_pkey"): ("p", ("id",), None, (), None),
    ("acls", "acls_pkey"): ("p", ("id",), None, (), None),
    ("acls", "acls_permission_id_fkey"): ("f", ("permission_id",), "permissions", ("id",), None),
    ("acls", "acls_dataset_id_fkey"): ("f", ("dataset_id",), "datasets", ("id",), None),
    ("datasets", "datasets_pkey"): ("p", ("id",), None, (), None),
    ("dataset_database", "dataset_database_pkey"): ("p", ("dataset_id",), None, (), None),
    ("dataset_database", "dataset_database_dataset_id_fkey"): ("f", ("dataset_id",), "datasets", ("id",), None),
    ("dataset_database", "dataset_database_owner_id_fkey"): ("f", ("owner_id",), "principals", ("id",), None),
}


def _find_constraint_mismatches(observed: dict[tuple[str, str], dict[str, object]]) -> frozenset[tuple[str, str]]:
    """Return missing, unvalidated or structurally divergent reviewed constraints."""
    mismatches: set[tuple[str, str]] = set()
    for key, expected in _EXPECTED_CONSTRAINTS.items():
        actual = observed.get(key)
        if actual is None:
            mismatches.add(key)
            continue
        actual_shape = (
            actual.get("kind"),
            tuple(actual.get("columns") or ()),
            actual.get("referenced_table"),
            tuple(actual.get("referenced_columns") or ()),
            actual.get("delete_action") if expected[4] is not None else None,
        )
        referenced_schema_ok = (
            expected[2] is None
            or actual.get("referenced_schema") == "public"
        )
        if actual_shape != expected or not referenced_schema_ok or actual.get("validated") is not True:
            mismatches.add(key)
    return frozenset(mismatches)


def _has_valid_unique_full_column_index(
    indexes: list[dict[str, object]],
    column_name: str,
) -> bool:
    """Require a valid, ready, non-partial, non-expression unique index on one key column."""
    return any(
        index.get("is_unique") is True
        and index.get("valid") is True
        and index.get("ready") is True
        and index.get("live") is True
        and index.get("non_partial") is True
        and index.get("no_expressions") is True
        and index.get("key_column_count") == 1
        and tuple(index.get("key_columns") or ()) == (column_name,)
        for index in indexes
    )


@contextmanager
def read_only_postgres_connection(database_url: str) -> Iterator[Connection]:
    """Yield a PostgreSQL connection inside a verified read-only transaction.

    The URL is accepted only from a protected operator environment variable by
    the future CLI. It is never included in errors, reports, or log messages.
    """
    engine = None
    connection = None
    transaction = None
    try:
        parsed: URL = make_url(database_url)
        if not parsed.drivername.startswith("postgresql"):
            raise PreflightDatabaseError("The preflight database URL must use PostgreSQL.")
        engine = create_engine(
            parsed,
            echo=False,
            hide_parameters=True,
            poolclass=NullPool,
            pool_pre_ping=False,
            connect_args={"connect_timeout": 5, "application_name": "alice-cognee-preflight"},
        )
        connection = engine.connect()
        transaction = connection.begin()
        connection.execute(text("SET TRANSACTION READ ONLY"))
        connection.execute(text("SET LOCAL statement_timeout = '5s'"))
        connection.execute(text("SET LOCAL lock_timeout = '2s'"))
        read_only = connection.execute(
            text("SELECT current_setting('transaction_read_only') = 'on'")
        ).scalar_one()
        if read_only is not True:
            raise PreflightDatabaseError("PostgreSQL did not confirm a read-only transaction.")
        yield connection
    except PreflightDatabaseError:
        raise
    except Exception:
        raise PreflightDatabaseError(
            "PostgreSQL preflight connection or read-only inspection failed; details were redacted."
        ) from None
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


def _role_has_privileges(role: dict[str, object]) -> bool:
    """Return true when the preflight login has any reviewed elevation or write path."""
    return any(bool(role.get(key)) for key in (
        "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication",
        "rolbypassrls", "has_role_memberships", "is_original_login_role", "can_create_schema",
        "can_create_temp_objects", "can_create_objects_any_schema",
        "can_write_existing_objects_any_schema", "can_write_column_privileges_any_schema",
        "can_advance_sequences_any_schema", "can_execute_security_definer",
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
    ))


def inspect_read_only_role(connection: Connection, schema: str) -> tuple[CheckResult, ...]:
    """Verify effective PostgreSQL privileges, ownership, parameter and code-loading boundaries."""
    version = connection.execute(text("SELECT pg_catalog.current_setting('server_version_num')::integer")).scalar_one()
    if not isinstance(version, int) or version < 150000:
        return (CheckResult(
            id="db.role.read_only",
            status="FAIL",
            evidence="PostgreSQL 15 or newer is required for the complete parameter-privilege audit.",
            remediation="Use PostgreSQL 15 or newer; do not bypass the privilege audit.",
        ),)
    connection.execute(text("""
        SELECT pg_catalog.set_config(
            'search_path',
            'pg_catalog,' || pg_catalog.quote_ident(:schema) || ',pg_temp',
            true
        )
    """), {"schema": schema})
    role = connection.execute(text("""
        SELECT (current_user = session_user) AS is_original_login_role,
               r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolreplication,
               r.rolbypassrls,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_roles granted_role
                   WHERE granted_role.oid <> r.oid
                     AND pg_catalog.pg_has_role(current_user, granted_role.oid, 'MEMBER')
               ) AS has_role_memberships,
               pg_catalog.has_database_privilege(
                   current_user, current_database(), 'CREATE'
               ) AS can_create_schema,
               pg_catalog.has_database_privilege(
                   current_user, current_database(), 'TEMP'
               ) AS can_create_temp_objects,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_namespace n
                   WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                     AND pg_catalog.left(n.nspname, 8) <> 'pg_toast'
                     AND pg_catalog.has_schema_privilege(current_user, n.oid, 'CREATE')
               ) AS can_create_objects_any_schema,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                     AND pg_catalog.left(n.nspname, 8) <> 'pg_toast'
                     AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                     AND pg_catalog.has_table_privilege(
                         current_user, c.oid,
                         'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
                     )
               ) AS can_write_existing_objects_any_schema,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                   JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                   WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                     AND pg_catalog.left(n.nspname, 8) <> 'pg_toast'
                     AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                     AND a.attnum > 0
                     AND NOT a.attisdropped
                     AND pg_catalog.has_column_privilege(
                         current_user, c.oid, a.attnum, 'INSERT,UPDATE,REFERENCES'
                     )
               ) AS can_write_column_privileges_any_schema,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_class s
                   JOIN pg_catalog.pg_namespace n ON n.oid = s.relnamespace
                   WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                     AND pg_catalog.left(n.nspname, 8) <> 'pg_toast'
                     AND s.relkind = 'S'
                     AND pg_catalog.has_sequence_privilege(
                         current_user, s.oid, 'USAGE,SELECT,UPDATE'
                     )
               ) AS can_advance_sequences_any_schema,
               EXISTS (
                   SELECT 1
                   FROM pg_catalog.pg_proc p
                   JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                   WHERE p.prosecdef
                     AND p.prokind IN ('f', 'p')
                     AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                     AND pg_catalog.left(n.nspname, 8) <> 'pg_toast'
                     AND pg_catalog.has_function_privilege(current_user, p.oid, 'EXECUTE')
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
    """)).mappings().one_or_none()

    if role is None:
        return (CheckResult(
            id="db.role.read_only",
            status="FAIL",
            evidence="The connected PostgreSQL role could not be classified.",
            remediation="Use a dedicated SELECT-only role with no memberships or elevated object privileges.",
        ),)

    privileged = _role_has_privileges(dict(role))
    return (CheckResult(
        id="db.role.read_only",
        status="FAIL" if privileged else "PASS",
        evidence=(
            "The connected role has elevated, inherited, ownership, temporary-object, cross-schema write, parameter, extension, external-object, large-object, or code-execution privileges."
            if privileged
            else "The connected role has no detected elevated privileges, cross-schema writes, ownership, temporary-object creation, parameter grants, extension ownership, external-object access, large-object access, or executable user-defined routines."
        ),
        remediation="Use a dedicated SELECT-only role with no memberships, ownership, database CREATE/TEMP, cross-schema writes, sequence access, parameter grants, extension ownership, external-object access, large-object access, or executable user-defined routines." if privileged else None,
    ),)




def inspect_alice_cleanup_journal(connection: Connection, schema: str) -> CheckResult:
    """Require the separately migrated Alice journal before bootstrap can be approved."""
    expected_column_types = {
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
    expected_not_null = set(expected_column_types) - {"last_error"}
    rows = connection.execute(text("""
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
    """), {"schema": schema}).mappings().all()
    observed_column_types = {
        str(row["attname"]): str(row["data_type"])
        for row in rows
    }
    observed_not_null = {
        str(row["attname"])
        for row in rows
        if row["is_not_null"] is True
    }
    relation = connection.execute(text("""
        SELECT c.relrowsecurity OR c.relforcerowsecurity AS rls_enabled,
               EXISTS (
                   SELECT 1 FROM pg_catalog.pg_constraint con
                   WHERE con.conrelid = c.oid AND con.contype = 'f'
               ) AS has_foreign_keys,
               EXISTS (
                   SELECT 1 FROM pg_catalog.pg_trigger trigger_row
                   WHERE trigger_row.tgrelid = c.oid AND NOT trigger_row.tgisinternal
               ) AS has_user_triggers
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relname = 'alice_memory_cleanup_intents'
          AND c.relkind = 'r'
    """), {"schema": schema}).mappings().one_or_none()
    constraint_rows = connection.execute(text("""
        SELECT con.conname, con.contype, con.convalidated
        FROM pg_catalog.pg_constraint con
        JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema
          AND c.relname = 'alice_memory_cleanup_intents'
    """), {"schema": schema}).mappings().all()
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
    observed_constraints = {
        str(row["conname"]): str(row["contype"])
        for row in constraint_rows
        if row["convalidated"] is True
    }
    constraints_ok = (
        len(constraint_rows) == len(expected_constraints)
        and observed_constraints == expected_constraints
        and all(row["convalidated"] is True for row in constraint_rows)
    )
    index_row = connection.execute(text("""
        SELECT
            EXISTS (
                SELECT 1
                FROM pg_catalog.pg_index i
                JOIN pg_catalog.pg_class table_row ON table_row.oid = i.indrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = table_row.relnamespace
                WHERE n.nspname = :schema
                  AND table_row.relname = 'alice_memory_cleanup_intents'
                  AND i.indisunique AND i.indisvalid AND i.indisready
                  AND pg_catalog.pg_get_expr(i.indpred, i.indrelid) = '(status = ''pending''::text)'
                  AND pg_catalog.pg_get_indexdef(i.indexrelid) LIKE '%owner_id, tenant_id, dataset_id%'
            ) AS pending_scope_index,
            EXISTS (
                SELECT 1
                FROM pg_catalog.pg_index i
                JOIN pg_catalog.pg_class table_row ON table_row.oid = i.indrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = table_row.relnamespace
                WHERE n.nspname = :schema
                  AND table_row.relname = 'alice_memory_cleanup_intents'
                  AND NOT i.indisunique AND i.indisvalid AND i.indisready
                  AND pg_catalog.pg_get_indexdef(i.indexrelid) LIKE '%owner_id, tenant_id, status, created_at%'
            ) AS pending_lookup_index
    """), {"schema": schema}).mappings().one()
    index_ok = (
        index_row["pending_scope_index"] is True
        and index_row["pending_lookup_index"] is True
    )
    valid = (
        observed_column_types == expected_column_types
        and observed_not_null == expected_not_null
        and relation is not None
        and relation["rls_enabled"] is False
        and relation["has_foreign_keys"] is False
        and relation["has_user_triggers"] is False
        and constraints_ok is True
        and index_ok is True
    )
    return CheckResult(
        id="db.schema.alice_cleanup_journal",
        status="PASS" if valid else "FAIL",
        evidence=(
            "The Alice cleanup journal has the reviewed column types/nullability and validated constraints, no foreign keys/triggers/RLS, and its pending-scope unique index."
            if valid else
            "The Alice cleanup journal is missing or differs from the reviewed columns, constraints, indexes or isolation contract."
        ),
        remediation=(
            None if valid else
            "Apply the reviewed Alice-owned cleanup-journal migration as an administrative action, then verify its exact constraints and indexes. Do not auto-migrate."
        ),
    )


def inspect_cognee_schema(connection: Connection, schema: str = "public") -> DatabaseInspection:
    """Inspect required Cognee tables, columns, constraints and triggers via SELECT."""
    columns = connection.execute(text("""
        SELECT c.relname AS table_name, a.attname AS column_name
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE n.nspname = :schema
          AND c.relname = ANY(:tables)
          AND c.relkind IN ('r', 'p')
          AND a.attnum > 0
          AND NOT a.attisdropped
        ORDER BY c.relname, a.attnum
    """), {"schema": schema, "tables": sorted(_REQUIRED_COLUMNS)}).all()

    observed: dict[str, set[str]] = {}
    for table_name, column_name in columns:
        observed.setdefault(str(table_name), set()).add(str(column_name))

    required_tables = frozenset(_REQUIRED_COLUMNS)
    present_tables = frozenset(required_tables.intersection(observed))
    missing_tables = required_tables - present_tables
    missing_columns = tuple(sorted(
        (table, column)
        for table, required in _REQUIRED_COLUMNS.items()
        for column in required - observed.get(table, set())
    ))

    constraint_rows = connection.execute(text("""
        SELECT
            rel.relname AS table_name,
            con.conname AS constraint_name,
            con.contype AS kind,
            ARRAY(
                SELECT att.attname
                FROM unnest(con.conkey) WITH ORDINALITY AS key_column(attnum, ord)
                JOIN pg_attribute att
                  ON att.attrelid = con.conrelid
                 AND att.attnum = key_column.attnum
                ORDER BY key_column.ord
            ) AS columns,
            referenced.relname AS referenced_table,
            referenced_ns.nspname AS referenced_schema,
            ARRAY(
                SELECT att.attname
                FROM unnest(con.confkey) WITH ORDINALITY AS key_column(attnum, ord)
                JOIN pg_attribute att
                  ON att.attrelid = con.confrelid
                 AND att.attnum = key_column.attnum
                ORDER BY key_column.ord
            ) AS referenced_columns,
            con.confdeltype AS delete_action,
            con.convalidated AS validated
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace ns ON ns.oid = rel.relnamespace
        LEFT JOIN pg_class referenced ON referenced.oid = con.confrelid
        LEFT JOIN pg_namespace referenced_ns ON referenced_ns.oid = referenced.relnamespace
        WHERE ns.nspname = :schema
          AND rel.relname = ANY(:tables)
        ORDER BY rel.relname, con.conname
    """), {"schema": schema, "tables": sorted(required_tables)}).mappings().all()
    observed_constraints: dict[tuple[str, str], dict[str, object]] = {}
    for row in constraint_rows:
        key = (str(row["table_name"]), str(row["constraint_name"]))
        observed_constraints[key] = {
            "kind": str(row["kind"]),
            "columns": tuple(row["columns"] or ()),
            "referenced_table": str(row["referenced_table"]) if row["referenced_table"] is not None else None,
            "referenced_schema": str(row["referenced_schema"]) if row["referenced_schema"] is not None else None,
            "referenced_columns": tuple(row["referenced_columns"] or ()),
            "delete_action": str(row["delete_action"]),
            "validated": bool(row["validated"]),
        }
    constraint_pairs = frozenset(observed_constraints)
    constraint_names = frozenset(name for _, name in constraint_pairs)
    missing_constraints = _find_constraint_mismatches(observed_constraints)

    parent_user_nullable = connection.execute(text("""
        SELECT NOT a.attnotnull
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema
          AND c.relname = 'users'
          AND a.attname = 'parent_user_id'
          AND a.attnum > 0
          AND NOT a.attisdropped
    """), {"schema": schema}).scalar_one_or_none()
    parent_user_fk_definition = connection.execute(text("""
        SELECT pg_get_constraintdef(con.oid)
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace ns ON ns.oid = rel.relnamespace
        WHERE ns.nspname = :schema
          AND rel.relname = 'users'
          AND con.conname = 'fk_users_parent_user_id_users'
          AND con.contype = 'f'
    """), {"schema": schema}).scalar_one_or_none()
    normalized_parent_fk = "".join(str(parent_user_fk_definition or "").lower().split())
    parent_user_fk_ok = bool(
        ("referencesusers(id)" in normalized_parent_fk
         or "referencespublic.users(id)" in normalized_parent_fk)
        and "ondeletesetnull" in normalized_parent_fk
    )

    triggers = connection.execute(text("""
        SELECT c.relname, t.tgname
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema
          AND c.relname = ANY(:tables)
          AND NOT t.tgisinternal
        ORDER BY c.relname, t.tgname
    """), {"schema": schema, "tables": sorted(required_tables)}).all()
    unexpected_triggers = tuple((str(table), str(trigger)) for table, trigger in triggers)

    rls_tables = connection.execute(text("""
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema
          AND c.relname = ANY(:tables)
          AND (c.relrowsecurity OR c.relforcerowsecurity)
        ORDER BY c.relname
    """), {"schema": schema, "tables": sorted(required_tables)}).scalars().all()

    permissions_name_indexes = connection.execute(text("""
        SELECT
            i.indisunique AS is_unique,
            i.indisvalid AS valid,
            i.indisready AS ready,
            i.indislive AS live,
            i.indpred IS NULL AS non_partial,
            i.indexprs IS NULL AS no_expressions,
            i.indnkeyatts AS key_column_count,
            ARRAY(
                SELECT att.attname
                FROM unnest(i.indkey) WITH ORDINALITY AS key_column(attnum, ord)
                JOIN pg_attribute att
                  ON att.attrelid = i.indrelid
                 AND att.attnum = key_column.attnum
                WHERE key_column.ord <= i.indnkeyatts
                ORDER BY key_column.ord
            ) AS key_columns
        FROM pg_index i
        JOIN pg_class t ON t.oid = i.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = :schema
          AND t.relname = 'permissions'
    """), {"schema": schema}).mappings().all()
    unique_permissions_name_index = _has_valid_unique_full_column_index(
        [dict(row) for row in permissions_name_indexes],
        "name",
    )

    unique_acl_index = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1
            FROM pg_index i
            JOIN pg_class t ON t.oid = i.indrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = :schema
              AND t.relname = 'acls'
              AND i.indisunique
              AND i.indnkeyatts = 3
              AND (
                  SELECT array_agg(a.attname ORDER BY a.attname)
                  FROM unnest(i.indkey) WITH ORDINALITY k(attnum, ord)
                  JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
                  WHERE k.ord <= i.indnkeyatts
              ) = ARRAY['dataset_id', 'permission_id', 'principal_id']::name[]
        )
    """), {"schema": schema}).scalar_one()

    checks: list[CheckResult] = []
    checks.append(CheckResult(
        id="db.schema.tables",
        status="FAIL" if missing_tables else "PASS",
        evidence=(
            "One or more required Cognee tables are missing."
            if missing_tables else "All required Cognee authorization and dataset tables exist."
        ),
        remediation="Review the installed Cognee schema and migration history; do not auto-migrate."
        if missing_tables else None,
    ))
    checks.append(CheckResult(
        id="db.schema.columns",
        status="FAIL" if missing_columns else "PASS",
        evidence=(
            "One or more required Cognee columns are missing."
            if missing_columns else "All required security-relevant Cognee columns exist."
        ),
        remediation="Review schema drift against the pinned Cognee version; do not auto-migrate."
        if missing_columns else None,
    ))
    checks.append(CheckResult(
        id="db.schema.constraints",
        status="FAIL" if missing_constraints else "PASS",
        evidence=(
            "One or more expected Cognee constraints are missing, unvalidated, or structurally different."
            if missing_constraints else "Expected primary, foreign and unique constraints match their reviewed columns and references."
        ),
        remediation="Review constraint drift manually before proceeding."
        if missing_constraints else None,
    ))
    checks.append(CheckResult(
        id="db.schema.parent_user",
        status="PASS" if parent_user_nullable is True and parent_user_fk_ok else "FAIL",
        evidence=(
            "users.parent_user_id is nullable and its foreign key uses ON DELETE SET NULL."
            if parent_user_nullable is True and parent_user_fk_ok else
            "users.parent_user_id nullability or its reviewed ON DELETE SET NULL foreign key differs."
        ),
        remediation="Review the users.parent_user_id column and foreign key definition against the pinned Cognee schema.",
    ))
    checks.append(CheckResult(
        id="db.schema.triggers",
        status="WARN" if unexpected_triggers else "PASS",
        evidence=(
            "Non-internal triggers exist on protected Cognee tables; their behavior was not executed or trusted."
            if unexpected_triggers else "No non-internal triggers exist on protected Cognee tables."
        ),
        remediation="Review every trigger definition before treating the database as consistent."
        if unexpected_triggers else None,
    ))
    checks.append(CheckResult(
        id="db.schema.rls",
        status="WARN" if rls_tables else "PASS",
        evidence=(
            "Row-level security is enabled on one or more protected tables; visible rows may be policy-filtered."
            if rls_tables else "Row-level security is not enabled on the protected Cognee tables."
        ),
        remediation="Review RLS policies and prove that the preflight role can see every relevant row."
        if rls_tables else None,
    ))
    checks.append(CheckResult(
        id="db.schema.permissions_name_unique",
        status="PASS" if unique_permissions_name_index else "FAIL",
        evidence=(
            "The permissions.name column has a unique index."
            if unique_permissions_name_index else
            "The permissions.name column is missing its expected unique index."
        ),
        remediation="Review the permissions.name uniqueness invariant against the pinned Cognee schema."
        if not unique_permissions_name_index else None,
    ))
    checks.append(CheckResult(
        id="db.schema.acl_unique_index",
        status="WARN" if unique_acl_index else "PASS",
        evidence=(
            "A unique ACL tuple index exists; this differs from the reviewed baseline and needs review."
            if unique_acl_index else "No unique ACL tuple index exists; duplicate detection remains an application responsibility."
        ),
        remediation="Review the index migration and update the approved schema contract if intentional."
        if unique_acl_index else None,
    ))

    return DatabaseInspection(
        checks=tuple(sorted(checks, key=lambda item: item.id)),
        present_tables=present_tables,
        missing_tables=frozenset(missing_tables),
        missing_columns=missing_columns,
        constraint_names=constraint_names,
        unexpected_triggers=unexpected_triggers,
        acl_unique_index_present=bool(unique_acl_index),
    )
