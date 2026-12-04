"""Unit tests for the PostgreSQL runtime-role privilege boundary."""

from __future__ import annotations

import unittest

from alice.memory_cognee import (
    _RUNTIME_TABLE_PRIVILEGES,
    _runtime_role_has_forbidden_privileges,
)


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
            "can_create_schema": False,
            "can_create_temp_objects": False,
            "can_use_schema": True,
            "can_create_objects": False,
            "can_create_other_schema_objects": False,
            "owns_database": False,
            "owns_schema": False,
            "owns_table": False,
            "owns_routine": False,
            "has_unsafe_table_privileges": False,
            "has_sequence_write": False,
            "can_execute_security_definer": False,
        }

    def test_minimum_runtime_role_is_accepted(self) -> None:
        self.assertFalse(_runtime_role_has_forbidden_privileges(self.baseline()))

    def test_every_elevated_or_out_of_scope_flag_is_rejected(self) -> None:
        for key in self.baseline():
            if key in {"rolcanlogin", "can_use_schema"}:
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

    def test_runtime_dml_allowlist_is_explicit_and_unique(self) -> None:
        names = [entry[0] for entry in _RUNTIME_TABLE_PRIVILEGES]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            _RUNTIME_TABLE_PRIVILEGES,
            (
                ("users", False, False, False),
                ("principals", False, False, False),
                ("tenants", False, False, False),
                ("user_tenants", False, False, False),
                ("user_roles", False, False, False),
                ("roles", False, False, False),
                ("principal_capabilities", False, False, False),
                ("datasets", True, False, True),
                ("dataset_database", True, False, False),
                ("acls", True, False, True),
                ("permissions", False, False, False),
                ("data", True, True, True),
                ("pipeline_runs", True, True, False),
                ("provenance_edge_evidence", True, True, True),
                ("queries", False, False, True),
                ("results", False, False, True),
                ("dataset_configurations", False, False, True),
            ),
        )


if __name__ == "__main__":
    unittest.main()
