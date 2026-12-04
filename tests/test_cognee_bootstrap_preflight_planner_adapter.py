"""Offline tests for adapting read-only preflight reports to the pure planner."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from uuid import UUID

from scripts.cognee_bootstrap_planner import BootstrapState, PlannedOperation
from scripts.cognee_bootstrap_plan_adapter import build_plan_from_preflight
from scripts.cognee_bootstrap_preflight_contracts import (
    CheckResult,
    EntityState,
    EntityStates,
    PreflightConfig,
    PreflightCounts,
    PreflightReport,
    PreflightTarget,
    preflight_config_fingerprint,
)


IDS = (
    UUID("00000000-0000-4000-8000-000000000001"),
    UUID("00000000-0000-4000-8000-000000000002"),
    UUID("00000000-0000-4000-8000-000000000003"),
    UUID("00000000-0000-4000-8000-000000000004"),
)


def config(*, complete: bool = True) -> PreflightConfig:
    return PreflightConfig.model_validate({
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
            "human_user_id": IDS[0],
            "tenant_id": IDS[1] if complete else None,
            "service_user_id": IDS[2] if complete else None,
            "personal_dataset_id": IDS[3] if complete else None,
        },
    })


def report(
    *,
    present: bool = False,
    acl_status: str | None = None,
    overall_state: str | None = None,
    permission_rows: int | None = None,
) -> PreflightReport:
    entity_ids = IDS if present else (None, None, None, None)
    def entity(value: UUID | None) -> EntityState:
        return EntityState(
            exists=value is not None,
            matches_selector=value is not None,
            opaque_id=str(value) if value is not None else None,
        )
    statuses = {
        "config.backend_acl": "PASS",
        "config.graph_provider": "PASS",
        "config.local_storage_roots": "PASS",
        "config.vector_provider": "PASS",
        "config.http_auth": "NOT_APPLICABLE",
        "config.local_models": "PASS",
        "config.postgres_target": "PASS",
        "db.records.inspection": "PASS",
        "db.role.read_only": "PASS",
        "db.schema.acl_unique_index": "PASS",
        "db.schema.columns": "PASS",
        "db.schema.constraints": "PASS",
        "db.schema.parent_user": "PASS",
        "db.schema.permissions_name_unique": "PASS",
        "db.schema.rls": "PASS",
        "db.schema.tables": "PASS",
        "db.schema.triggers": "PASS",
        "db.target.database": "PASS",
        "db.target.endpoint": "PASS",
        "runtime.cognee_version": "PASS",
        "identity.capabilities": "PASS" if present else "NOT_CHECKED",
        "identity.human": "PASS" if present else "WARN",
        "identity.selectors": "PASS",
        "identity.service_user": "PASS" if present else "WARN",
        "identity.tenant": "PASS" if present else "WARN",
        "dataset.database_metadata": "PASS" if present else "NOT_CHECKED",
        "dataset.personal": "PASS" if present else "WARN",
        "acl.allowlist": acl_status or ("PASS" if present else "NOT_CHECKED"),
        "acl.duplicates": "PASS" if present else "NOT_CHECKED",
    }
    checks = tuple(
        CheckResult(
            id=check_id,
            status=status,
            evidence="Synthetic test evidence.",
            remediation=None,
        )
        for check_id, status in sorted(statuses.items())
    )
    return PreflightReport(
        schema_version="1.2",
        config_fingerprint=preflight_config_fingerprint(config()),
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
        overall_state=overall_state or ("CONSISTENT" if present else "EMPTY"),
        checks=checks,
        entities=EntityStates(
            human=entity(entity_ids[0]),
            tenant=entity(entity_ids[1]),
            service_user=entity(entity_ids[2]),
            personal_dataset=entity(entity_ids[3]),
        ),
        counts=PreflightCounts(
            principals=3 if present else 0,
            users=2 if present else 0,
            tenants=1 if present else 0,
            memberships=2 if present else 0,
            roles=0,
            capability_grants=0,
            permissions=(
                permission_rows
                if permission_rows is not None
                else (3 if present else 0)
            ),
            datasets=1 if present else 0,
            dataset_database_rows=1 if present else 0,
            acl_rows=3 if present else 0,
            duplicate_acl_tuples=0,
        ),
        write_operations=(),
        mutations_performed=False,
    )


class PreflightPlannerAdapterTests(unittest.TestCase):
    def test_empty_preflight_maps_to_ordered_plan(self) -> None:
        plan = build_plan_from_preflight(config(), report())
        self.assertEqual(plan.state, BootstrapState.ABSENT)
        self.assertEqual(
            plan.operations,
            (
                PlannedOperation.CREATE_HUMAN_IDENTITY,
                PlannedOperation.CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP,
                PlannedOperation.CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP,
                PlannedOperation.CREATE_PERSONAL_DATASET_ROW,
                PlannedOperation.GRANT_SERVICE_READ_WRITE_DELETE_ACL,
            ),
        )
        self.assertTrue(plan.requires_operator_approval)
        self.assertFalse(plan.execution_authorized)
        self.assertTrue(any("proposal only" in gate for gate in plan.manual_gates))

    def test_permission_catalog_rows_do_not_prevent_empty_plan(self) -> None:
        plan = build_plan_from_preflight(
            config(),
            report(permission_rows=4),
        )
        self.assertEqual(plan.state, BootstrapState.ABSENT)
        self.assertEqual(len(plan.operations), 5)

    def test_permission_catalog_rows_do_not_change_consistent_acl_plan(self) -> None:
        plan = build_plan_from_preflight(
            config(),
            report(present=True, permission_rows=8),
        )
        self.assertEqual(plan.state, BootstrapState.CONSISTENT)
        self.assertEqual(plan.operations, ())

    def test_vector_target_mismatch_blocks_planning(self) -> None:
        original = report(present=True)
        mismatched_target = original.target.model_copy(update={"vector_dataset_database_handler": "pgvector"})
        mismatched = original.model_copy(update={"target": mismatched_target})
        plan = build_plan_from_preflight(config(), mismatched)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_consistent_preflight_maps_to_no_op(self) -> None:
        plan = build_plan_from_preflight(config(), report(present=True))
        self.assertEqual(plan.state, BootstrapState.CONSISTENT)
        self.assertEqual(plan.operations, ())

    def test_safe_incomplete_acl_maps_to_only_acl_operation(self) -> None:
        plan = build_plan_from_preflight(
            config(),
            report(present=True, acl_status="WARN", overall_state="PARTIAL"),
        )
        self.assertEqual(plan.state, BootstrapState.PARTIAL)
        self.assertEqual(plan.operations, (PlannedOperation.GRANT_SERVICE_READ_WRITE_DELETE_ACL,))
        self.assertTrue(plan.requires_operator_approval)
        self.assertFalse(plan.execution_authorized)
        self.assertTrue(any("proposal only" in gate for gate in plan.manual_gates))

    def test_empty_report_with_present_entities_blocks_planning(self) -> None:
        contradictory = report(present=True, overall_state="EMPTY")
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_consistent_report_with_absent_entities_blocks_planning(self) -> None:
        contradictory = report(present=False, overall_state="CONSISTENT")
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_without_selected_phase_evidence_blocks_planning(self) -> None:
        contradictory = report(present=False, overall_state="PARTIAL")
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_failed_preflight_blocks_planning(self) -> None:
        failed = report(present=True, overall_state="BLOCKED")
        plan = build_plan_from_preflight(config(), failed)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_with_all_phases_consistent_blocks(self) -> None:
        contradictory = report(present=True, overall_state="PARTIAL")
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_without_established_selected_phase_blocks(self) -> None:
        partial_empty = report(overall_state="PARTIAL")
        plan = build_plan_from_preflight(config(), partial_empty)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_with_missing_aggregate_count_blocks(self) -> None:
        original = report(present=True, overall_state="PARTIAL")
        incomplete_counts = original.counts.model_copy(update={"users": None})
        incomplete = original.model_copy(update={"counts": incomplete_counts})
        plan = build_plan_from_preflight(config(), incomplete)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_with_counts_below_selected_phase_minimum_blocks(self) -> None:
        original = report(present=True, overall_state="PARTIAL")
        contradictory_counts = original.counts.model_copy(update={
            "principals": 0,
            "users": 0,
            "tenants": 0,
            "memberships": 0,
        })
        contradictory = original.model_copy(update={"counts": contradictory_counts})
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_with_unattributed_user_rows_blocks(self) -> None:
        original = report(present=True, overall_state="PARTIAL")
        extra_rows = original.counts.model_copy(update={
            "principals": 4,
            "users": 3,
        })
        unexpected = original.model_copy(update={"counts": extra_rows})
        plan = build_plan_from_preflight(config(), unexpected)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_report_with_unexpected_role_or_capability_rows_blocks(self) -> None:
        original = report(present=True, overall_state="PARTIAL")
        extra_rows = original.counts.model_copy(update={
            "roles": 1,
            "capability_grants": 1,
        })
        unexpected = original.model_copy(update={"counts": extra_rows})
        plan = build_plan_from_preflight(config(), unexpected)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_consistent_report_with_counts_below_phase_minimum_blocks(self) -> None:
        original = report(present=True)
        contradictory_counts = original.counts.model_copy(update={"acl_rows": 0})
        contradictory = original.model_copy(update={"counts": contradictory_counts})
        plan = build_plan_from_preflight(config(), contradictory)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_review_required_metadata_blocks_planning(self) -> None:
        review = report(present=True, overall_state="REVIEW_REQUIRED")
        plan = build_plan_from_preflight(config(), review)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_report_bound_to_different_selectors_blocks_planning(self) -> None:
        mismatched = report().model_copy(update={
            "config_fingerprint": preflight_config_fingerprint(config(complete=False)),
        })
        plan = build_plan_from_preflight(config(), mismatched)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_missing_selectors_block_planning(self) -> None:
        plan = build_plan_from_preflight(
            config(complete=False),
            report(),
        )
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

        self.assertFalse(plan.requires_operator_approval)
        self.assertFalse(plan.execution_authorized)

    def test_acl_duplicate_failure_blocks_planning(self) -> None:
        duplicate_checks = tuple(
            check.model_copy(update={"status": "FAIL"})
            if check.id == "acl.duplicates" else check
            for check in report(present=True).checks
        )
        failed = report(present=True).model_copy(update={
            "overall_state": "BLOCKED",
            "checks": duplicate_checks,
        })
        plan = build_plan_from_preflight(config(), failed)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_non_read_only_report_blocks_planning(self) -> None:
        non_read_only = report().model_copy(update={"mutations_performed": True})
        plan = build_plan_from_preflight(config(), non_read_only)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())


    def test_stale_config_fingerprint_blocks_planning(self) -> None:
        stale = report().model_copy(update={
            "config_fingerprint": "0" * 64,
        })
        plan = build_plan_from_preflight(config(), stale)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_report_with_different_entity_uuid_blocks_planning(self) -> None:
        original = report(present=True)
        wrong_human = original.entities.human.model_copy(update={
            "opaque_id": str(UUID("00000000-0000-4000-8000-000000000099")),
        })
        mismatched = original.model_copy(update={
            "entities": original.entities.model_copy(update={"human": wrong_human}),
        })
        plan = build_plan_from_preflight(config(), mismatched)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_missing_critical_check_blocks_planning(self) -> None:
        original = report()
        incomplete = original.model_copy(update={
            "checks": tuple(
                check for check in original.checks
                if check.id != "db.records.inspection"
            ),
        })
        plan = build_plan_from_preflight(config(), incomplete)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_missing_selector_check_blocks_planning(self) -> None:
        original = report()
        incomplete = original.model_copy(update={
            "checks": tuple(
                check for check in original.checks
                if check.id != "identity.selectors"
            ),
        })
        plan = build_plan_from_preflight(config(), incomplete)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_unknown_entity_observation_blocks_planning(self) -> None:
        original = report()
        unknown_human = original.entities.human.model_copy(update={
            "exists": None,
        })
        unknown = original.model_copy(update={
            "entities": original.entities.model_copy(update={"human": unknown_human}),
        })
        plan = build_plan_from_preflight(config(), unknown)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_unknown_selector_match_blocks_planning(self) -> None:
        original = report()
        unknown_human = original.entities.human.model_copy(update={
            "matches_selector": None,
        })
        unknown = original.model_copy(update={
            "entities": original.entities.model_copy(update={"human": unknown_human}),
        })
        plan = build_plan_from_preflight(config(), unknown)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_contradictory_entity_observations_block_planning(self) -> None:
        original = report()
        contradictory_entities = (
            original.entities.human.model_copy(update={
                "exists": False,
                "matches_selector": True,
            }),
            original.entities.human.model_copy(update={
                "exists": True,
                "matches_selector": False,
            }),
            original.entities.human.model_copy(update={
                "exists": True,
                "matches_selector": True,
                "opaque_id": None,
            }),
        )
        for entity in contradictory_entities:
            with self.subTest(entity=entity):
                contradictory = original.model_copy(update={
                    "entities": original.entities.model_copy(update={"human": entity}),
                })
                plan = build_plan_from_preflight(config(), contradictory)
                self.assertEqual(plan.state, BootstrapState.CONFLICT)
                self.assertEqual(plan.operations, ())


if __name__ == "__main__":
    unittest.main()
