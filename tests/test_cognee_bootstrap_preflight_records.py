"""Offline tests for fail-closed DatasetDatabase metadata matching."""

from __future__ import annotations

import unittest

from scripts.cognee_bootstrap_preflight_records import (
    _dataset_database_metadata_matches,
    classify_service_acl,
    has_bootstrap_records,
    has_unattributed_bootstrap_records,
)


def dataset() -> dict[str, str]:
    return {
        "id": "dataset-1",
        "owner_id": "service-user-1",
    }


def metadata() -> dict[str, str]:
    return {
        "dataset_id": "dataset-1",
        "owner_id": "service-user-1",
        "graph_database_provider": "neo4j",
        "graph_dataset_database_handler": "neo4j_community",
        "vector_database_provider": "pgvector",
        "vector_dataset_database_handler": "pgvector_shared",
    }


def matches(dataset_row=None, metadata_row=None) -> bool:
    return _dataset_database_metadata_matches(
        dataset_row if dataset_row is not None else dataset(),
        metadata_row if metadata_row is not None else metadata(),
        expected_graph_provider="neo4j",
        expected_graph_dataset_database_handler="neo4j_community",
        expected_vector_provider="pgvector",
        expected_vector_dataset_database_handler="pgvector_shared",
    )


class DatasetDatabaseMetadataTests(unittest.TestCase):
    def test_exact_graph_and_vector_metadata_passes(self) -> None:
        self.assertTrue(matches())

    def test_wrong_dataset_or_owner_fails(self) -> None:
        wrong_dataset = metadata()
        wrong_dataset["dataset_id"] = "other-dataset"
        self.assertFalse(matches(metadata_row=wrong_dataset))

        wrong_owner = metadata()
        wrong_owner["owner_id"] = "other-owner"
        self.assertFalse(matches(metadata_row=wrong_owner))

    def test_wrong_graph_provider_or_handler_fails(self) -> None:
        for field, value in (
            ("graph_database_provider", "ladybug"),
            ("graph_dataset_database_handler", "neo4j"),
        ):
            with self.subTest(field=field):
                observed = metadata()
                observed[field] = value
                self.assertFalse(matches(metadata_row=observed))

    def test_wrong_vector_provider_or_handler_fails(self) -> None:
        for field, value in (
            ("vector_database_provider", "lancedb"),
            ("vector_dataset_database_handler", "pgvector"),
        ):
            with self.subTest(field=field):
                observed = metadata()
                observed[field] = value
                self.assertFalse(matches(metadata_row=observed))

    def test_missing_graph_or_vector_metadata_fails(self) -> None:
        for field in (
            "graph_database_provider",
            "graph_dataset_database_handler",
            "vector_database_provider",
            "vector_dataset_database_handler",
        ):
            with self.subTest(field=field):
                observed = metadata()
                del observed[field]
                self.assertFalse(matches(metadata_row=observed))

    def test_missing_dataset_or_dataset_database_row_fails(self) -> None:
        self.assertFalse(_dataset_database_metadata_matches(
            None,
            metadata(),
            expected_graph_provider="neo4j",
            expected_graph_dataset_database_handler="neo4j_community",
            expected_vector_provider="pgvector",
            expected_vector_dataset_database_handler="pgvector_shared",
        ))
        self.assertFalse(_dataset_database_metadata_matches(
            dataset(),
            None,
            expected_graph_provider="neo4j",
            expected_graph_dataset_database_handler="neo4j_community",
            expected_vector_provider="pgvector",
            expected_vector_dataset_database_handler="pgvector_shared",
        ))


class BootstrapRecordPresenceTests(unittest.TestCase):
    def test_extra_global_records_are_unattributed(self) -> None:
        baseline = {
            "principals": 3, "users": 2, "tenants": 1,
            "memberships": 2, "roles": 0, "capability_grants": 0,
            "datasets": 1, "dataset_database_rows": 1, "acl_rows": 3,
            "permissions": 12,
        }
        selected = {
            "selected_principals": 3, "selected_users": 2,
            "selected_tenants": 1, "selected_memberships": 2,
            "selected_datasets": 1, "selected_dataset_database_rows": 1,
            "selected_acl_rows": 3,
        }
        self.assertFalse(has_unattributed_bootstrap_records(baseline, **selected))
        catalog_only_growth = dict(baseline, permissions=1000)
        self.assertFalse(has_unattributed_bootstrap_records(catalog_only_growth, **selected))
        for key in ("principals", "users", "tenants", "memberships", "datasets", "dataset_database_rows", "acl_rows", "roles", "capability_grants"):
            with self.subTest(key=key):
                observed = dict(baseline)
                observed[key] += 1
                self.assertTrue(has_unattributed_bootstrap_records(observed, **selected))

    def test_partial_selected_inventory_may_be_below_global_counts(self) -> None:
        self.assertFalse(has_unattributed_bootstrap_records(
            {"principals": 1, "users": 1, "tenants": 0, "memberships": 0,
             "roles": 0, "capability_grants": 0, "datasets": 0,
             "dataset_database_rows": 0, "acl_rows": 0, "permissions": 12},
            selected_principals=1, selected_users=1, selected_tenants=0,
            selected_memberships=0, selected_datasets=0,
            selected_dataset_database_rows=0, selected_acl_rows=0,
        ))

    def test_permission_catalog_rows_alone_are_not_bootstrap_records(self) -> None:
        self.assertFalse(has_bootstrap_records({"permissions": 4}))

    def test_acl_rows_are_bootstrap_records_even_with_permission_catalog(self) -> None:
        self.assertTrue(has_bootstrap_records({"permissions": 4, "acl_rows": 1}))


class ServiceAclClassificationTests(unittest.TestCase):
    def test_exact_read_write_delete_acl_passes(self) -> None:
        status, _ = classify_service_acl({"read": 1, "write": 1, "delete": 1})
        self.assertEqual(status, "PASS")

    def test_each_missing_expected_permission_is_a_safe_partial(self) -> None:
        for grants in (
            {"write": 1, "delete": 1},
            {"read": 1, "delete": 1},
            {"read": 1, "write": 1},
            {"read": 1},
            {},
        ):
            with self.subTest(grants=grants):
                status, _ = classify_service_acl(grants)
                self.assertEqual(status, "WARN")

    def test_share_unknown_duplicate_and_unexpected_principal_fail(self) -> None:
        cases = (
            ({"read": 1, "write": 1, "delete": 1, "share": 1}, 0, 0),
            ({"read": 2}, 0, 0),
            ({"read": 1}, 1, 0),
            ({"read": 1}, 0, 1),
        )
        for grants, unexpected, duplicates in cases:
            with self.subTest(grants=grants, unexpected=unexpected, duplicates=duplicates):
                status, _ = classify_service_acl(
                    grants,
                    unexpected_acl_principals=unexpected,
                    duplicate_acl_tuples=duplicates,
                )
                self.assertEqual(status, "FAIL")


if __name__ == "__main__":
    unittest.main()


class EffectiveCapabilityPolicyTests(unittest.TestCase):
    def test_any_direct_capability_grant_is_outside_service_identity_policy(self) -> None:
        self.assertTrue(has_unattributed_bootstrap_records(
            {"principals": 0, "users": 0, "tenants": 0, "memberships": 0,
             "roles": 0, "capability_grants": 1, "datasets": 0,
             "dataset_database_rows": 0, "acl_rows": 0},
            selected_principals=0, selected_users=0, selected_tenants=0,
            selected_memberships=0, selected_datasets=0,
            selected_dataset_database_rows=0, selected_acl_rows=0,
        ))

    def test_any_role_capability_grant_is_outside_service_identity_policy(self) -> None:
        self.assertTrue(has_unattributed_bootstrap_records(
            {"principals": 0, "users": 0, "tenants": 0, "memberships": 0,
             "roles": 1, "capability_grants": 1, "datasets": 0,
             "dataset_database_rows": 0, "acl_rows": 0},
            selected_principals=0, selected_users=0, selected_tenants=0,
            selected_memberships=0, selected_datasets=0,
            selected_dataset_database_rows=0, selected_acl_rows=0,
        ))
