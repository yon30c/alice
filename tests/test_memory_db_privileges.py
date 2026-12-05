"""Least-privilege checks for the read-only MemoryGateway PostgreSQL role."""

from __future__ import annotations

import unittest

from alice.memory_db import (
    MemoryDatabaseError,
    _MEMORY_SCOPE_COLUMNS,
    _validate_read_only_role,
)


class _Result:
    def __init__(self, *, mapping=None, scalar=None):
        self._mapping = mapping
        self._scalar = scalar

    def mappings(self):
        return self

    def one_or_none(self):
        return self._mapping

    def scalar_one(self):
        return self._scalar


class _Connection:
    def __init__(self, role):
        self._role = role
        self._calls = 0

    def execute(self, *_args, **_kwargs):
        sql = str(_args[0])
        if "server_version_num" in sql:
            return _Result(scalar=getattr(self, "server_version", 150000))
        if "pg_catalog.set_config" in sql:
            return _Result(scalar="pg_catalog,cognee,pg_temp")
        if "FROM pg_catalog.pg_roles r" in sql:
            return _Result(mapping=self._role)
        if "WITH required(table_name, column_name) AS" in sql:
            self.column_select_sql = sql
            return _Result(scalar=getattr(self, "exact_column_select", True))
        return _Result(scalar=True)


def _safe_role():
    return {
        "rolsuper": False,
        "rolcreatedb": False,
        "rolcreaterole": False,
        "rolreplication": False,
        "rolbypassrls": False,
        "has_role_memberships": False,
        "is_original_login_role": True,
        "can_create_schema": False,
        "can_create_temp_objects": False,
        "can_use_schema": True,
        "can_create_objects_any_schema": False,
        "can_write_existing_objects_any_schema": False,
        "can_write_column_privileges_any_schema": False,
        "can_advance_sequences_any_schema": False,
        "can_execute_security_definer": False,
        "owns_database": False,
        "is_implicit_database_owner": False,
        "owns_schema": False,
        "owns_table": False,
        "owns_routine": False,
        "owns_extension": False,
        "owns_language": False,
        "owns_type": False,
        "can_alter_system_parameters": False,
        "can_set_parameter_privileges": False,
        "can_set_sensitive_parameters": False,
        "has_foreign_data_wrapper_usage": False,
        "has_tablespace_create": False,
        "has_foreign_server_usage": False,
        "has_large_object_access": False,
        "can_execute_large_object_functions": False,
        "can_execute_user_defined_routines": False,
        "can_execute_sensitive_system_functions": False,
    }


class ReadOnlyMemoryRolePrivilegeTests(unittest.TestCase):
    def test_accepts_exact_column_level_select_allowlist(self):
        connection = _Connection(_safe_role())
        _validate_read_only_role(connection, "cognee")
        sql = connection.column_select_sql
        self.assertIn("has_column_privilege", sql)
        self.assertIn("has_table_privilege", sql)
        self.assertIn("has_exact_column_select", sql)
        self.assertIn("('dataset_database', 'vector_database_url')", sql)
        self.assertNotIn("('data',", sql)
        self.assertEqual(
            sum(len(columns) for columns in _MEMORY_SCOPE_COLUMNS.values()),
            37,
        )

    def test_rejects_set_role_identity(self):
        role = _safe_role()
        role["is_original_login_role"] = False
        with self.assertRaises(MemoryDatabaseError):
            _validate_read_only_role(_Connection(role), "cognee")

    def test_rejects_table_wide_or_extra_column_select(self):
        connection = _Connection(_safe_role())
        connection.exact_column_select = False
        with self.assertRaises(MemoryDatabaseError):
            _validate_read_only_role(connection, "cognee")

    def test_rejects_cross_schema_privileges(self):
        forbidden = (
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
        for privilege in forbidden:
            with self.subTest(privilege=privilege):
                role = _safe_role()
                role[privilege] = True
                with self.assertRaises(MemoryDatabaseError):
                    _validate_read_only_role(_Connection(role), "cognee")

    def test_rejects_role_membership_and_database_create(self):
        for privilege in ("has_role_memberships", "can_create_schema"):
            with self.subTest(privilege=privilege):
                role = _safe_role()
                role[privilege] = True
                with self.assertRaises(MemoryDatabaseError):
                    _validate_read_only_role(_Connection(role), "cognee")

    def test_rejects_pre_postgresql_15_server(self):
        connection = _Connection(_safe_role())
        connection.server_version = 140000
        with self.assertRaises(MemoryDatabaseError):
            _validate_read_only_role(connection, "cognee")

    def test_rejects_missing_schema_usage(self):
        role = _safe_role()
        role["can_use_schema"] = False
        with self.assertRaises(MemoryDatabaseError):
            _validate_read_only_role(_Connection(role), "cognee")


if __name__ == "__main__":
    unittest.main()
