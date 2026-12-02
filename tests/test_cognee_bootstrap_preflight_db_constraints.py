"""Offline tests for PostgreSQL constraint-definition inspection."""

from __future__ import annotations

import unittest

from scripts.cognee_bootstrap_preflight_db import (
    _EXPECTED_CONSTRAINTS,
    _find_constraint_mismatches,
)


def valid_observations() -> dict[tuple[str, str], dict[str, object]]:
    observations = {}
    for key, expected in _EXPECTED_CONSTRAINTS.items():
        kind, columns, referenced_table, referenced_columns, delete_action = expected
        observations[key] = {
            "kind": kind,
            "columns": columns,
            "referenced_table": referenced_table,
            "referenced_columns": referenced_columns,
            "delete_action": delete_action or "a",
            "validated": True,
        }
    return observations


class ConstraintDefinitionInspectionTests(unittest.TestCase):
    def test_exact_reviewed_constraint_definitions_pass(self) -> None:
        self.assertEqual(_find_constraint_mismatches(valid_observations()), frozenset())

    def test_missing_constraint_is_reported(self) -> None:
        observed = valid_observations()
        observed.pop(("users", "users_tenant_id_fkey"))
        self.assertEqual(
            _find_constraint_mismatches(observed),
            frozenset({("users", "users_tenant_id_fkey")}),
        )

    def test_constraint_with_wrong_source_column_is_reported(self) -> None:
        observed = valid_observations()
        observed[("users", "users_tenant_id_fkey")]["columns"] = ("parent_user_id",)
        self.assertIn(
            ("users", "users_tenant_id_fkey"),
            _find_constraint_mismatches(observed),
        )

    def test_foreign_key_to_wrong_table_is_reported(self) -> None:
        observed = valid_observations()
        observed[("users", "users_tenant_id_fkey")]["referenced_table"] = "principals"
        self.assertIn(
            ("users", "users_tenant_id_fkey"),
            _find_constraint_mismatches(observed),
        )

    def test_unvalidated_constraint_is_reported(self) -> None:
        observed = valid_observations()
        observed[("acls", "acls_dataset_id_fkey")]["validated"] = False
        self.assertIn(
            ("acls", "acls_dataset_id_fkey"),
            _find_constraint_mismatches(observed),
        )

    def test_parent_user_foreign_key_requires_set_null(self) -> None:
        observed = valid_observations()
        observed[("users", "fk_users_parent_user_id_users")]["delete_action"] = "c"
        self.assertIn(
            ("users", "fk_users_parent_user_id_users"),
            _find_constraint_mismatches(observed),
        )

    def test_composite_constraint_column_order_is_enforced(self) -> None:
        observed = valid_observations()
        observed[("user_tenants", "user_tenants_pkey")]["columns"] = (
            "tenant_id",
            "user_id",
        )
        self.assertIn(
            ("user_tenants", "user_tenants_pkey"),
            _find_constraint_mismatches(observed),
        )


if __name__ == "__main__":
    unittest.main()
