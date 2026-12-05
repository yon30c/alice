"""Unit tests for the PostgreSQL runtime-role privilege boundary."""

from __future__ import annotations

import unittest

from alice.memory_cognee import (
    _RUNTIME_SCHEMA_FOREIGN_KEYS,
    _RUNTIME_TABLE_PRIVILEGES,
    _runtime_role_has_forbidden_privileges,
    _verify_runtime_role_privileges,
    _verify_runtime_schema_contract,
)



class _Mappings:
    def __init__(self, one=None, many=None):
        self._one = one
        self._many = many or []

    def one_or_none(self):
        return self._one

    def all(self):
        return self._many


class _Result:
    def __init__(self, one=None, many=None, scalar=False):
        self._mappings = _Mappings(one, many)
        self._scalar = scalar

    def mappings(self):
        return self._mappings

    def scalar_one(self):
        return self._scalar


class _AsyncConnection:
    def __init__(
        self,
        role,
        server_version_num=170000,
        unexpected_column_select=False,
        missing_required_column_select=False,
        missing_required_column_insert=False,
        missing_required_column_update=False,
        unexpected_column_write=False,
    ):
        self.role = role
        self.server_version_num = server_version_num
        self.unexpected_column_select = unexpected_column_select
        self.missing_required_column_select = missing_required_column_select
        self.missing_required_column_insert = missing_required_column_insert
        self.missing_required_column_update = missing_required_column_update
        self.unexpected_column_write = unexpected_column_write
        self.statements = []

    async def execute(self, statement, parameters=None):
        sql = str(statement)
        normalized_sql = " ".join(sql.split())
        self.statements.append(sql)
        if "server_version_num" in sql:
            return _Result(scalar=self.server_version_num)
        if "pg_catalog.set_config(" in normalized_sql:
            return _Result()
        if "FROM pg_catalog.pg_roles r" in normalized_sql and "WITH expected(" not in normalized_sql:
            return _Result(one=self.role)
        if "WITH expected(" in normalized_sql:
            rows = [
                {
                    "relation_exists": True,
                    "relation_is_table": True,
                    "can_select": table_select,
                    "has_required_column_select": not self.missing_required_column_select,
                    "has_unexpected_column_select": self.unexpected_column_select,
                    "has_required_column_insert": not self.missing_required_column_insert,
                    "has_required_column_update": not self.missing_required_column_update,
                    "can_insert": insert,
                    "can_update": update,
                    "can_delete": delete,
                    "can_truncate": False,
                    "can_reference": False,
                    "can_trigger": False,
                    "has_column_write": self.unexpected_column_write,
                }
                for (
                    _, table_select, select_columns, insert, insert_columns,
                    update, update_columns, delete
                ) in _RUNTIME_TABLE_PRIVILEGES
            ]
            return _Result(many=rows)
        return _Result(scalar=False)


class _SchemaConnection:
    def __init__(self, omit=None, unexpected_data_fk=False):
        self.omit = omit
        self.unexpected_data_fk = unexpected_data_fk
        self.statements = []

    async def execute(self, statement, parameters=None):
        sql = str(statement)
        self.statements.append(sql)
        if "SELECT child.relname AS child_table" in sql:
            rows = [
                {
                    "child_table": child,
                    "child_columns": list(child_columns),
                    "parent_table": parent,
                    "parent_columns": list(parent_columns),
                    "delete_action": action,
                    "validated": True,
                }
                for child, child_columns, parent, parent_columns, action
                in _RUNTIME_SCHEMA_FOREIGN_KEYS
                if (child, child_columns, parent, parent_columns, action) != self.omit
            ]
            return _Result(many=rows)
        return _Result(scalar=self.unexpected_data_fk)


class RuntimeSchemaContractTests(unittest.TestCase):
    def test_exact_lifecycle_foreign_keys_are_accepted(self) -> None:
        import asyncio

        connection = _SchemaConnection()
        asyncio.run(_verify_runtime_schema_contract(connection, "alice"))
        self.assertEqual(len(connection.statements), 2)
        self.assertIn("confdeltype", connection.statements[0])
        self.assertIn("child.relname = 'data'", connection.statements[1])
        self.assertIn("attribute.attname = 'dataset_id'", connection.statements[1])

    def test_missing_or_unexpected_lifecycle_foreign_keys_are_rejected(self) -> None:
        import asyncio
        from alice.memory_cognee import CogneeDatabaseIdentityError

        expected = next(iter(_RUNTIME_SCHEMA_FOREIGN_KEYS))
        for connection in (
            _SchemaConnection(omit=expected),
            _SchemaConnection(unexpected_data_fk=True),
        ):
            with self.subTest(connection=connection):
                with self.assertRaises(CogneeDatabaseIdentityError):
                    asyncio.run(_verify_runtime_schema_contract(connection, "alice"))


class RuntimeRolePrivilegePolicyTests(unittest.TestCase):
    def baseline(self) -> dict[str, object]:
        return {
            "rolcanlogin": True,
            "rolsuper": False,
            "rolcreatedb": False,
            "rolcreaterole": False,
            "rolreplication": False,
            "rolbypassrls": False,
            "has_role_memberships": False,
            "has_predefined_role_memberships": False,
            "is_original_login_role": True,
            "is_implicit_database_owner": False,
            "can_create_schema": False,
            "can_create_temp_objects": False,
            "can_use_schema": True,
            "can_create_objects": False,
            "can_create_other_schema_objects": False,
            "owns_database": False,
            "owns_schema": False,
            "owns_table": False,
            "owns_routine": False,
            "owns_extension": False,
            "can_alter_system_parameters": False,
            "can_set_parameter_privileges": False,
            "can_set_sensitive_parameters": False,
            "owns_language": False,
            "owns_type": False,
            "has_foreign_data_wrapper_usage": False,
            "has_tablespace_create": False,
            "can_execute_sensitive_system_functions": False,
            "has_unsafe_table_privileges": False,
            "has_sequence_access": False,
            "has_large_object_access": False,
            "can_execute_large_object_functions": False,
            "can_execute_user_defined_routines": False,
            "has_foreign_server_usage": False,
            "can_execute_security_definer": False,
        }

    def test_minimum_runtime_role_is_accepted(self) -> None:
        self.assertFalse(_runtime_role_has_forbidden_privileges(self.baseline()))

    def test_original_login_identity_is_required(self) -> None:
        observed = self.baseline()
        observed["is_original_login_role"] = False
        self.assertTrue(_runtime_role_has_forbidden_privileges(observed))

    def test_every_elevated_or_out_of_scope_flag_is_rejected(self) -> None:
        for key in self.baseline():
            if key in {"rolcanlogin", "can_use_schema", "is_original_login_role"}:
                continue
            with self.subTest(privilege=key):
                observed = self.baseline()
                observed[key] = True
                self.assertTrue(_runtime_role_has_forbidden_privileges(observed))

    def test_non_login_role_is_rejected(self) -> None:
        observed = self.baseline()
        observed["rolcanlogin"] = False
        self.assertTrue(_runtime_role_has_forbidden_privileges(observed))

    def test_role_without_target_schema_usage_is_rejected(self) -> None:
        observed = self.baseline()
        observed["can_use_schema"] = False
        self.assertTrue(_runtime_role_has_forbidden_privileges(observed))

    def test_async_database_probe_completes_all_read_only_checks(self) -> None:
        role = self.baseline()
        connection = _AsyncConnection(role)
        import asyncio

        asyncio.run(_verify_runtime_role_privileges(connection, "public"))
        self.assertEqual(len(connection.statements), 6)
        self.assertIn("server_version_num", connection.statements[0])
        self.assertIn("set_config", connection.statements[1])
        role_query = connection.statements[2]
        self.assertIn("'TEMP'", role_query)
        self.assertIn("can_execute_security_definer", role_query)
        self.assertIn("owns_routine", role_query)
        self.assertIn("has_large_object_access", role_query)
        self.assertIn("can_execute_large_object_functions", role_query)
        self.assertIn("can_execute_user_defined_routines", role_query)
        self.assertIn("has_foreign_server_usage", role_query)
        self.assertIn("owns_extension", role_query)
        self.assertIn("pg_catalog.pg_extension", role_query)
        self.assertIn("can_alter_system_parameters", role_query)
        self.assertIn("pg_catalog.pg_parameter_acl", role_query)
        self.assertIn("has_parameter_privilege", role_query)
        self.assertIn("can_set_parameter_privileges", role_query)
        self.assertIn("can_set_sensitive_parameters", role_query)
        self.assertNotIn("'local_preload_libraries'", role_query)
        self.assertIn("'session_preload_libraries'", role_query)
        self.assertIn("'shared_preload_libraries'", role_query)
        self.assertIn("'dynamic_library_path'", role_query)
        self.assertIn("can_execute_sensitive_system_functions", role_query)
        self.assertIn("'pg_read_file'", role_query)
        self.assertIn("'pg_write_file'", role_query)
        self.assertIn("'pg_reload_conf'", role_query)
        self.assertIn("pg_catalog.pg_language", role_query)
        self.assertIn("owns_language", role_query)
        self.assertIn("pg_catalog.pg_type", role_query)
        self.assertIn("owns_type", role_query)
        self.assertIn("pg_catalog.pg_foreign_data_wrapper", role_query)
        self.assertIn("has_foreign_data_wrapper_privilege", role_query)
        self.assertIn("pg_catalog.pg_tablespace", role_query)
        self.assertIn("has_tablespace_privilege", role_query)
        self.assertIn("pg_catalog.pg_foreign_server", role_query)
        self.assertIn("has_server_privilege", role_query)
        self.assertIn("has_predefined_role_memberships", role_query)
        self.assertIn("pg_catalog.left(granted.rolname, 3) = 'pg_'", role_query)
        self.assertIn("'pg_database_owner'", role_query)
        self.assertIn("is_implicit_database_owner", role_query)
        self.assertIn("pg_catalog.pg_namespace", role_query)
        self.assertIn("pg_catalog.has_schema_privilege", role_query)
        self.assertNotIn("FROM pg_namespace", role_query)
        self.assertNotIn("FROM pg_proc", role_query)
        privilege_query = connection.statements[3]
        self.assertIn("want_select_columns", privilege_query)
        self.assertIn("has_required_column_select", privilege_query)
        self.assertIn("has_unexpected_column_select", privilege_query)
        self.assertIn("want_insert_columns", privilege_query)
        self.assertIn("want_update_columns", privilege_query)
        self.assertIn("has_required_column_insert", privilege_query)
        self.assertIn("has_required_column_update", privilege_query)
        self.assertIn("has_column_write", privilege_query)
        self.assertIn("required.column_name, 'SELECT'", privilege_query)
        self.assertIn("ARRAY['dataset_id', 'user_id']::text[]", privilege_query)
        self.assertIn("pg_catalog.regnamespace", role_query)
        self.assertIn("'USAGE,SELECT,UPDATE'", role_query)
        self.assertTrue(all(
            "server_version_num" in sql
            or "set_config" in sql
            or "pg_catalog.left" in sql
            or "WITH expected" in sql
            for sql in connection.statements
        ))

    def test_history_tables_reject_broad_or_missing_column_select(self) -> None:
        import asyncio
        from alice.memory_cognee import CogneeDatabaseIdentityError

        for unexpected, missing in ((True, False), (False, True)):
            with self.subTest(unexpected_column_select=unexpected, missing_required=missing):
                connection = _AsyncConnection(
                    self.baseline(),
                    unexpected_column_select=unexpected,
                    missing_required_column_select=missing,
                )
                with self.assertRaises(CogneeDatabaseIdentityError):
                    asyncio.run(_verify_runtime_role_privileges(connection, "public"))

    def test_cleanup_journal_requires_exact_column_write_grants(self) -> None:
        import asyncio
        from alice.memory_cognee import CogneeDatabaseIdentityError

        for flags in (
            {"missing_required_column_insert": True},
            {"missing_required_column_update": True},
            {"unexpected_column_write": True},
        ):
            with self.subTest(flags=flags):
                connection = _AsyncConnection(self.baseline(), **flags)
                with self.assertRaises(CogneeDatabaseIdentityError):
                    asyncio.run(_verify_runtime_role_privileges(connection, "public"))

    def test_async_database_probe_rejects_security_definer_execution(self) -> None:
        import asyncio
        from alice.memory_cognee import CogneeDatabaseIdentityError

        role = self.baseline()
        role["can_execute_security_definer"] = True
        with self.assertRaises(CogneeDatabaseIdentityError):
            asyncio.run(_verify_runtime_role_privileges(_AsyncConnection(role), "public"))

    def test_async_database_probe_rejects_postgresql_before_parameter_acl_support(self) -> None:
        import asyncio
        from alice.memory_cognee import CogneeDatabaseIdentityError

        with self.assertRaises(CogneeDatabaseIdentityError):
            asyncio.run(
                _verify_runtime_role_privileges(
                    _AsyncConnection(self.baseline(), server_version_num=140000),
                    "public",
                )
            )

    def test_extension_ownership_and_parameter_privileges_are_rejected(self) -> None:
        for flag in (
            "owns_extension",
            "can_alter_system_parameters",
            "can_set_parameter_privileges",
            "can_set_sensitive_parameters",
            "owns_language",
            "owns_type",
            "has_foreign_data_wrapper_usage",
            "has_tablespace_create",
            "can_execute_sensitive_system_functions",
        ):
            with self.subTest(privilege=flag):
                observed = self.baseline()
                observed[flag] = True
                self.assertTrue(_runtime_role_has_forbidden_privileges(observed))

    def test_external_server_and_user_routine_privileges_are_rejected(self) -> None:
        for flag in ("has_foreign_server_usage", "can_execute_user_defined_routines"):
            with self.subTest(privilege=flag):
                role = self.baseline()
                role[flag] = True
                self.assertTrue(_runtime_role_has_forbidden_privileges(role))

    def test_runtime_dml_allowlist_is_explicit_and_unique(self) -> None:
        names = [entry[0] for entry in _RUNTIME_TABLE_PRIVILEGES]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            _RUNTIME_TABLE_PRIVILEGES,
            (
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
            ),
        )


if __name__ == "__main__":
    unittest.main()
