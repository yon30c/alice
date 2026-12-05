"""Offline tests for PostgreSQL catalog invariant helpers."""

from __future__ import annotations

import unittest

from scripts.cognee_bootstrap_preflight_db import (
    _EXPECTED_CONSTRAINTS,
    _find_constraint_mismatches,
    _has_valid_unique_full_column_index,
    _role_has_privileges,
)


def valid_constraint_observations() -> dict[tuple[str, str], dict[str, object]]:
    observations = {}
    for key, expected in _EXPECTED_CONSTRAINTS.items():
        kind, columns, referenced_table, referenced_columns, delete_action = expected
        observations[key] = {
            "kind": kind,
            "columns": columns,
            "referenced_table": referenced_table,
            "referenced_schema": "public" if referenced_table is not None else None,
            "referenced_columns": referenced_columns,
            "delete_action": delete_action or "a",
            "validated": True,
        }
    return observations


class ConstraintDefinitionInspectionTests(unittest.TestCase):
    def test_exact_reviewed_constraint_definitions_pass(self) -> None:
        self.assertEqual(_find_constraint_mismatches(valid_constraint_observations()), frozenset())

    def test_missing_constraint_is_reported(self) -> None:
        observed = valid_constraint_observations()
        observed.pop(("users", "users_tenant_id_fkey"))
        self.assertEqual(
            _find_constraint_mismatches(observed),
            frozenset({("users", "users_tenant_id_fkey")}),
        )

    def test_constraint_with_wrong_source_column_is_reported(self) -> None:
        observed = valid_constraint_observations()
        observed[("users", "users_tenant_id_fkey")]["columns"] = ("parent_user_id",)
        self.assertIn(("users", "users_tenant_id_fkey"), _find_constraint_mismatches(observed))

    def test_foreign_key_to_wrong_table_is_reported(self) -> None:
        observed = valid_constraint_observations()
        observed[("users", "users_tenant_id_fkey")]["referenced_table"] = "principals"
        self.assertIn(("users", "users_tenant_id_fkey"), _find_constraint_mismatches(observed))

    def test_foreign_key_to_another_schema_is_reported(self) -> None:
        observed = valid_constraint_observations()
        observed[("users", "users_tenant_id_fkey")]["referenced_schema"] = "other_schema"
        self.assertIn(("users", "users_tenant_id_fkey"), _find_constraint_mismatches(observed))

    def test_unvalidated_constraint_is_reported(self) -> None:
        observed = valid_constraint_observations()
        observed[("acls", "acls_dataset_id_fkey")]["validated"] = False
        self.assertIn(("acls", "acls_dataset_id_fkey"), _find_constraint_mismatches(observed))

    def test_parent_user_foreign_key_requires_set_null(self) -> None:
        observed = valid_constraint_observations()
        observed[("users", "fk_users_parent_user_id_users")]["delete_action"] = "c"
        self.assertIn(
            ("users", "fk_users_parent_user_id_users"),
            _find_constraint_mismatches(observed),
        )

    def test_composite_constraint_column_order_is_enforced(self) -> None:
        observed = valid_constraint_observations()
        observed[("user_tenants", "user_tenants_pkey")]["columns"] = ("tenant_id", "user_id")
        self.assertIn(
            ("user_tenants", "user_tenants_pkey"),
            _find_constraint_mismatches(observed),
        )


class PermissionsUniqueIndexInspectionTests(unittest.TestCase):
    def valid_index(self) -> dict[str, object]:
        return {
            "is_unique": True,
            "valid": True,
            "ready": True,
            "live": True,
            "non_partial": True,
            "no_expressions": True,
            "key_column_count": 1,
            "key_columns": ("name",),
        }

    def test_valid_full_column_unique_index_passes(self) -> None:
        self.assertTrue(_has_valid_unique_full_column_index([self.valid_index()], "name"))

    def test_partial_unique_index_is_rejected(self) -> None:
        index = self.valid_index()
        index["non_partial"] = False
        self.assertFalse(_has_valid_unique_full_column_index([index], "name"))

    def test_invalid_not_ready_or_not_live_index_is_rejected(self) -> None:
        for field in ("valid", "ready", "live"):
            with self.subTest(field=field):
                index = self.valid_index()
                index[field] = False
                self.assertFalse(_has_valid_unique_full_column_index([index], "name"))

    def test_expression_index_is_rejected(self) -> None:
        index = self.valid_index()
        index["no_expressions"] = False
        self.assertFalse(_has_valid_unique_full_column_index([index], "name"))

    def test_composite_unique_index_is_rejected(self) -> None:
        index = self.valid_index()
        index["key_column_count"] = 2
        index["key_columns"] = ("name", "id")
        self.assertFalse(_has_valid_unique_full_column_index([index], "name"))

    def test_unique_index_on_another_column_is_rejected(self) -> None:
        index = self.valid_index()
        index["key_columns"] = ("id",)
        self.assertFalse(_has_valid_unique_full_column_index([index], "name"))



class EffectivePostgresRolePrivilegeTests(unittest.TestCase):
    def baseline(self) -> dict[str, object]:
        return {
            "rolsuper": False, "rolcreatedb": False, "rolcreaterole": False,
            "rolreplication": False, "rolbypassrls": False,
            "has_role_memberships": False, "is_original_login_role": True,
            "can_create_schema": False,
            "can_create_temp_objects": False, "can_create_objects_any_schema": False,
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

    def test_select_only_role_passes(self) -> None:
        self.assertFalse(_role_has_privileges(self.baseline()))

    def test_original_login_identity_is_required(self) -> None:
        observed = self.baseline()
        observed["is_original_login_role"] = False
        self.assertTrue(_role_has_privileges(observed))

    def test_every_effective_privilege_category_fails_closed(self) -> None:
        for key in self.baseline():
            if key == "is_original_login_role":
                continue
            with self.subTest(privilege=key):
                observed = self.baseline()
                observed[key] = True
                self.assertTrue(_role_has_privileges(observed))


if __name__ == "__main__":
    unittest.main()
