"""Unit tests for the pure Cognee preflight contracts and policy helpers.

These tests require no PostgreSQL connection, Cognee initialization, Docker
access, network access, or host configuration.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from pydantic import ValidationError

from scripts.cognee_bootstrap_preflight_contracts import (
    CheckResult,
    EntityState,
    EntityStates,
    PreflightConfig,
    PreflightCounts,
    PreflightReport,
    PreflightTarget,
    classify_overall_state,
    evaluate_static_configuration,
    exit_code_for_state,
    load_preflight_config,
    preflight_config_fingerprint,
    serialize_report,
)
from scripts.cognee_bootstrap_preflight_records import has_bootstrap_records
from scripts.cognee_bootstrap_preflight_db import _EXPECTED_CONSTRAINTS, _REQUIRED_COLUMNS


def valid_config_dict() -> dict:
    return {
        "schema_version": "1.2",
        "expected_cognee_version": "1.6.11",
        "postgres": {
            "database_label": "alice",
            "schema": "public",
            "read_only_role_required": True,
        },
        "graph": {
            "provider": "ladybug",
            "dataset_database_handler": "ladybug",
        },
        "vector": {
            "provider": "lancedb",
            "dataset_database_handler": "lancedb",
        },
        "models": {
            "llm_provider": "ollama",
            "llm_model": "gemma4:e2b-it-q4_K_M",
            "embedding_provider": "ollama",
            "embedding_model": "embeddinggemma-2:740m-q8_0",
        },
        "security": {
            "backend_access_control_enabled": True,
            "cognee_http_api_exposure": "not_exposed",
            "cognee_http_api_authentication_required": None,
            "api_keys_enabled": False,
        },
        "selectors": {
            "human_user_id": None,
            "tenant_id": None,
            "service_user_id": None,
            "personal_dataset_id": None,
        },
    }


def valid_environment() -> dict[str, str]:
    return {
        "DB_PROVIDER": "postgres",
        "DB_NAME": "alice",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "5432",
        "GRAPH_DATABASE_PROVIDER": "ladybug",
        "GRAPH_DATASET_DATABASE_HANDLER": "ladybug",
        "VECTOR_DB_PROVIDER": "lancedb",
        "VECTOR_DATASET_DATABASE_HANDLER": "lancedb",
        "LLM_PROVIDER": "ollama",
        "LLM_MODEL": "gemma4:e2b-it-q4_K_M",
        "EMBEDDING_PROVIDER": "ollama",
        "EMBEDDING_MODEL": "embeddinggemma-2:740m-q8_0",
        "ENABLE_BACKEND_ACCESS_CONTROL": "true",
        "SYSTEM_ROOT_DIRECTORY": "/srv/alice/system",
        "DATA_ROOT_DIRECTORY": "/srv/alice/data",
    }


class PreflightConfigTests(unittest.TestCase):
    def test_empty_installation_config_is_valid_without_invented_ids(self) -> None:
        config = PreflightConfig.model_validate(valid_config_dict())
        self.assertIsNone(config.selectors.human_user_id)
        self.assertIsNone(config.selectors.tenant_id)
        self.assertEqual(config.postgres.schema_name, "public")
        self.assertEqual(config.model_dump(mode="json", by_alias=True)["postgres"]["schema"], "public")
        self.assertNotIn("schema_name", config.model_dump(mode="json", by_alias=True)["postgres"])

    def test_unknown_fields_are_rejected(self) -> None:
        raw = valid_config_dict()
        raw["unexpected"] = "must fail"
        with self.assertRaises(ValidationError):
            PreflightConfig.model_validate(raw)

    def test_tenant_selector_requires_human_selector(self) -> None:
        raw = valid_config_dict()
        raw["selectors"]["tenant_id"] = "00000000-0000-0000-0000-000000000001"
        with self.assertRaises(ValidationError):
            PreflightConfig.model_validate_json(json.dumps(raw))

    def test_dataset_selector_requires_service_selector(self) -> None:
        raw = valid_config_dict()
        raw["selectors"]["personal_dataset_id"] = "00000000-0000-0000-0000-000000000004"
        with self.assertRaises(ValidationError):
            PreflightConfig.model_validate_json(json.dumps(raw))

    def test_exposed_http_api_requires_authentication(self) -> None:
        raw = valid_config_dict()
        raw["security"]["cognee_http_api_exposure"] = "exposed"
        raw["security"]["cognee_http_api_authentication_required"] = False
        with self.assertRaises(ValidationError):
            PreflightConfig.model_validate(raw)

    def test_json_loader_rejects_invalid_json(self) -> None:
        with self.assertRaises(ValidationError):
            load_preflight_config("{not-json")


class StaticConfigurationTests(unittest.TestCase):
    def test_valid_local_deployment_configuration_passes(self) -> None:
        config = PreflightConfig.model_validate(valid_config_dict())
        checks = evaluate_static_configuration(
            config,
            observed_cognee_version="1.6.11",
            environment=valid_environment(),
        )
        by_id = {check.id: check for check in checks}
        self.assertTrue(all(check.status in {"PASS", "NOT_APPLICABLE"} for check in checks))
        self.assertEqual(by_id["config.local_storage_roots"].status, "PASS")
        self.assertEqual(by_id["config.vector_provider"].status, "PASS")
        self.assertEqual(by_id["config.http_auth"].status, "NOT_APPLICABLE")

    def test_wrong_vector_provider_or_handler_is_a_hard_failure(self) -> None:
        config = PreflightConfig.model_validate(valid_config_dict())
        for key, value in (
            ("VECTOR_DB_PROVIDER", "pgvector"),
            ("VECTOR_DATASET_DATABASE_HANDLER", "pgvector"),
        ):
            with self.subTest(key=key):
                env = valid_environment()
                env[key] = value
                checks = evaluate_static_configuration(
                    config,
                    observed_cognee_version="1.6.11",
                    environment=env,
                )
                vector_check = next(check for check in checks if check.id == "config.vector_provider")
                self.assertEqual(vector_check.status, "FAIL")

    def test_wrong_cognee_version_is_a_hard_failure(self) -> None:
        config = PreflightConfig.model_validate(valid_config_dict())
        checks = evaluate_static_configuration(
            config,
            observed_cognee_version="9.9.9",
            environment=valid_environment(),
        )
        version_check = next(check for check in checks if check.id == "runtime.cognee_version")
        self.assertEqual(version_check.status, "FAIL")

    def test_missing_or_overlapping_local_roots_fail(self) -> None:
        config = PreflightConfig.model_validate(valid_config_dict())
        for system_root, data_root in (("", "/srv/alice/data"), ("relative/system", "/srv/alice/data"), ("/srv/alice", "/srv/alice/data"), ("/srv/alice/data", "/srv/alice/data")):
            with self.subTest(system_root=system_root, data_root=data_root):
                env = valid_environment()
                env["SYSTEM_ROOT_DIRECTORY"] = system_root
                env["DATA_ROOT_DIRECTORY"] = data_root
                checks = evaluate_static_configuration(config, observed_cognee_version="1.6.11", environment=env)
                roots_check = next(check for check in checks if check.id == "config.local_storage_roots")
                self.assertEqual(roots_check.status, "FAIL")



class ClassificationTests(unittest.TestCase):
    def test_classification_precedence(self) -> None:
        failed = CheckResult(
            id="db.schema.tables",
            status="FAIL",
            evidence="A required table is missing.",
            remediation="Review schema.",
        )
        self.assertEqual(
            classify_overall_state(
                (failed,),
                bootstrap_records_present=False,
                all_expected_invariants_pass=False,
                review_required=True,
            ),
            "BLOCKED",
        )
        self.assertEqual(
            classify_overall_state(
                (),
                bootstrap_records_present=True,
                all_expected_invariants_pass=False,
                review_required=True,
            ),
            "REVIEW_REQUIRED",
        )
        self.assertEqual(
            classify_overall_state(
                (),
                bootstrap_records_present=False,
                all_expected_invariants_pass=False,
            ),
            "EMPTY",
        )
        self.assertEqual(
            classify_overall_state(
                (),
                bootstrap_records_present=True,
                all_expected_invariants_pass=False,
            ),
            "PARTIAL",
        )
        self.assertEqual(
            classify_overall_state(
                (),
                bootstrap_records_present=True,
                all_expected_invariants_pass=True,
            ),
            "CONSISTENT",
        )

    def test_exit_codes_are_stable(self) -> None:
        self.assertEqual(exit_code_for_state("CONSISTENT"), 0)
        self.assertEqual(exit_code_for_state("EMPTY"), 2)
        self.assertEqual(exit_code_for_state("PARTIAL"), 2)
        self.assertEqual(exit_code_for_state("BLOCKED"), 3)
        self.assertEqual(exit_code_for_state("REVIEW_REQUIRED"), 4)


class ReportTests(unittest.TestCase):
    def _report(self, checks: tuple[CheckResult, ...]) -> PreflightReport:
        absent = EntityState(exists=False, matches_selector=False, opaque_id=None)
        return PreflightReport(
            schema_version="1.2",
            config_fingerprint=preflight_config_fingerprint(PreflightConfig.model_validate(valid_config_dict())),
            preflight_version="0.1.0",
            observed_at=datetime.now(timezone.utc),
            target=PreflightTarget(
                cognee_version="1.6.11",
                database_label="alice",
                schema_name="public",
                graph_provider="ladybug",
                dataset_database_handler="ladybug",
                vector_provider="lancedb",
                vector_dataset_database_handler="lancedb",
                llm_provider="ollama",
                embedding_provider="ollama",
            ),
            mode="read_only",
            overall_state="EMPTY",
            checks=checks,
            entities=EntityStates(
                human=absent,
                tenant=absent,
                service_user=absent,
                personal_dataset=absent,
            ),
            counts=PreflightCounts(
                principals=0,
                users=0,
                tenants=0,
                memberships=0,
                roles=0,
                capability_grants=0,
                permissions=0,
                datasets=0,
                dataset_database_rows=0,
                acl_rows=0,
                duplicate_acl_tuples=0,
            ),
            write_operations=(),
            mutations_performed=False,
        )

    def test_report_serializes_empty_write_list_and_false_mutation_flag(self) -> None:
        report = self._report(())
        serialized = serialize_report(report)
        self.assertIn('"write_operations": []', serialized)
        self.assertIn('"mutations_performed": false', serialized)
        payload = json.loads(serialized)
        self.assertEqual(payload["target"]["schema"], "public")
        self.assertEqual(payload["target"]["vector_provider"], "lancedb")
        self.assertEqual(payload["target"]["vector_dataset_database_handler"], "lancedb")
        self.assertNotIn("schema_name", payload["target"])
        round_trip = PreflightReport.model_validate_json(serialized)
        self.assertEqual(round_trip.target.schema_name, "public")

    def test_schema_contract_requires_only_non_sensitive_inspected_columns(self) -> None:
        self.assertEqual(
            _REQUIRED_COLUMNS["users"],
            frozenset({"id", "tenant_id", "parent_user_id", "is_active", "is_superuser"}),
        )
        self.assertNotIn("email", _REQUIRED_COLUMNS["users"])
        self.assertNotIn("hashed_password", _REQUIRED_COLUMNS["users"])
        self.assertNotIn("is_verified", _REQUIRED_COLUMNS["users"])
        self.assertNotIn("name", _REQUIRED_COLUMNS["datasets"])
        self.assertNotIn("granted_by", _REQUIRED_COLUMNS["principal_capabilities"])
        self.assertEqual(
            _REQUIRED_COLUMNS["dataset_database"],
            frozenset({"dataset_id", "owner_id", "graph_database_provider", "graph_dataset_database_handler", "vector_database_provider", "vector_dataset_database_handler"}),
        )
        self.assertNotIn("graph_database_handler", _REQUIRED_COLUMNS["dataset_database"])

    def test_schema_constraint_contract_matches_cognee_constraint_names(self) -> None:
        self.assertIn(("users", "fk_users_parent_user_id_users"), _EXPECTED_CONSTRAINTS)
        self.assertIn(("roles", "uq_roles_tenant_id_name"), _EXPECTED_CONSTRAINTS)
        self.assertNotIn(("users", "users_parent_user_id_fkey"), _EXPECTED_CONSTRAINTS)
        self.assertNotIn(("roles", "roles_tenant_id_name_key"), _EXPECTED_CONSTRAINTS)
        self.assertNotIn(("permissions", "permissions_name_key"), _EXPECTED_CONSTRAINTS)

    def test_uninspected_report_values_are_unknown_not_absent_or_zero(self) -> None:
        report = self._report(())
        unknown = EntityState(exists=None, matches_selector=None, opaque_id=None)
        report = report.model_copy(update={
            "entities": EntityStates(
                human=unknown, tenant=unknown, service_user=unknown, personal_dataset=unknown,
            ),
            "counts": PreflightCounts(
                principals=None, users=None, tenants=None, memberships=None, roles=None,
                capability_grants=None, permissions=None, datasets=None, dataset_database_rows=None,
                acl_rows=None, duplicate_acl_tuples=None,
            ),
        })
        payload = json.loads(serialize_report(report))
        self.assertIsNone(payload["entities"]["human"]["exists"])
        self.assertIsNone(payload["counts"]["users"])

    def test_any_bootstrap_table_row_prevents_empty_classification(self) -> None:
        # The permissions table is a global catalog, not bootstrap state.
        keys = (
            "principals", "users", "tenants", "memberships", "roles",
            "capability_grants", "datasets", "dataset_database_rows", "acl_rows",
        )
        for key in keys:
            counts = {name: 0 for name in keys}
            counts[key] = 1
            with self.subTest(table=key):
                self.assertTrue(has_bootstrap_records(counts))
        self.assertFalse(has_bootstrap_records({key: 0 for key in keys}))

    def test_permission_catalog_rows_do_not_prevent_empty_classification(self) -> None:
        counts = {
            "principals": 0,
            "users": 0,
            "tenants": 0,
            "memberships": 0,
            "roles": 0,
            "capability_grants": 0,
            "permissions": 12,
            "datasets": 0,
            "dataset_database_rows": 0,
            "acl_rows": 0,
        }
        self.assertFalse(has_bootstrap_records(counts))

    def test_report_requires_sorted_unique_check_ids(self) -> None:
        checks = (
            CheckResult(id="z.last", status="PASS", evidence="ok", remediation=None),
            CheckResult(id="a.first", status="PASS", evidence="ok", remediation=None),
        )
        with self.assertRaises(ValidationError):
            self._report(checks)


if __name__ == "__main__":
    unittest.main()
