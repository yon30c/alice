"""Offline contract tests for the pure Cognee bootstrap planner."""

from __future__ import annotations

import unittest
from uuid import UUID

from scripts.cognee_bootstrap_planner import (
    BootstrapSelectors,
    BootstrapSnapshot,
    BootstrapState,
    PhaseObservation,
    PhaseState,
    PlannedOperation,
    build_bootstrap_plan,
)


SELECTORS = BootstrapSelectors(
    human_user_id=UUID("00000000-0000-4000-8000-000000000001"),
    tenant_id=UUID("00000000-0000-4000-8000-000000000002"),
    service_user_id=UUID("00000000-0000-4000-8000-000000000003"),
    personal_dataset_id=UUID("00000000-0000-4000-8000-000000000004"),
)


def snapshot(state: PhaseState, *, preflight_passed: bool = True) -> BootstrapSnapshot:
    observation = PhaseObservation(state)
    return BootstrapSnapshot(
        preflight_passed=preflight_passed,
        human=observation,
        tenant=observation,
        service_user=observation,
        personal_dataset=observation,
        acl=observation,
    )


class BootstrapPlannerTests(unittest.TestCase):
    def test_empty_snapshot_produces_ordered_non_executable_plan(self) -> None:
        plan = build_bootstrap_plan(SELECTORS, snapshot(PhaseState.ABSENT))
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
        self.assertTrue(plan.manual_gates)
        self.assertFalse(hasattr(plan, "apply"))

    def test_consistent_snapshot_has_no_operations(self) -> None:
        plan = build_bootstrap_plan(SELECTORS, snapshot(PhaseState.CONSISTENT))
        self.assertEqual(plan.state, BootstrapState.CONSISTENT)
        self.assertEqual(plan.operations, ())
        self.assertEqual(plan.manual_gates, ())

    def test_partial_snapshot_only_plans_missing_and_partial_phases(self) -> None:
        absent = PhaseObservation(PhaseState.ABSENT)
        consistent = PhaseObservation(PhaseState.CONSISTENT)
        partial = PhaseObservation(PhaseState.PARTIAL, safe_to_complete=True)
        observed = BootstrapSnapshot(
            preflight_passed=True,
            human=consistent,
            tenant=consistent,
            service_user=consistent,
            personal_dataset=consistent,
            acl=partial,
        )
        plan = build_bootstrap_plan(SELECTORS, observed)
        self.assertEqual(plan.state, BootstrapState.PARTIAL)
        self.assertEqual(plan.operations, (PlannedOperation.GRANT_SERVICE_READ_WRITE_DELETE_ACL,))

        observed = BootstrapSnapshot(
            preflight_passed=True,
            human=consistent,
            tenant=absent,
            service_user=absent,
            personal_dataset=absent,
            acl=absent,
        )
        plan = build_bootstrap_plan(SELECTORS, observed)
        self.assertEqual(plan.state, BootstrapState.PARTIAL)
        self.assertEqual(
            plan.operations,
            (
                PlannedOperation.CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP,
                PlannedOperation.CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP,
                PlannedOperation.CREATE_PERSONAL_DATASET_ROW,
                PlannedOperation.GRANT_SERVICE_READ_WRITE_DELETE_ACL,
            ),
        )

    def test_partial_identity_phase_fails_closed(self) -> None:
        partial = PhaseObservation(PhaseState.PARTIAL)
        consistent = PhaseObservation(PhaseState.CONSISTENT)
        absent = PhaseObservation(PhaseState.ABSENT)
        observed = BootstrapSnapshot(
            preflight_passed=True,
            human=consistent,
            tenant=partial,
            service_user=absent,
            personal_dataset=absent,
            acl=absent,
        )
        plan = build_bootstrap_plan(SELECTORS, observed)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_partial_acl_without_safe_completion_proof_fails_closed(self) -> None:
        consistent = PhaseObservation(PhaseState.CONSISTENT)
        partial_acl = PhaseObservation(PhaseState.PARTIAL)
        observed = BootstrapSnapshot(
            preflight_passed=True,
            human=consistent,
            tenant=consistent,
            service_user=consistent,
            personal_dataset=consistent,
            acl=partial_acl,
        )
        plan = build_bootstrap_plan(SELECTORS, observed)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_missing_selector_fails_closed(self) -> None:
        selectors = BootstrapSelectors(
            human_user_id=SELECTORS.human_user_id,
            tenant_id=None,
            service_user_id=SELECTORS.service_user_id,
            personal_dataset_id=SELECTORS.personal_dataset_id,
        )
        plan = build_bootstrap_plan(selectors, snapshot(PhaseState.ABSENT))
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_failed_preflight_fails_closed(self) -> None:
        plan = build_bootstrap_plan(
            SELECTORS,
            snapshot(PhaseState.ABSENT, preflight_passed=False),
        )
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_unknown_or_conflicting_observation_fails_closed(self) -> None:
        for state in (PhaseState.UNKNOWN, PhaseState.CONFLICT):
            with self.subTest(state=state):
                plan = build_bootstrap_plan(SELECTORS, snapshot(state))
                self.assertEqual(plan.state, BootstrapState.CONFLICT)
                self.assertEqual(plan.operations, ())

    def test_present_child_with_absent_prerequisite_is_conflict(self) -> None:
        absent = PhaseObservation(PhaseState.ABSENT)
        consistent = PhaseObservation(PhaseState.CONSISTENT)
        observed = BootstrapSnapshot(
            preflight_passed=True,
            human=absent,
            tenant=consistent,
            service_user=absent,
            personal_dataset=absent,
            acl=absent,
        )
        plan = build_bootstrap_plan(SELECTORS, observed)
        self.assertEqual(plan.state, BootstrapState.CONFLICT)
        self.assertEqual(plan.operations, ())

    def test_planner_does_not_mutate_its_inputs(self) -> None:
        observed = snapshot(PhaseState.ABSENT)
        original = observed
        build_bootstrap_plan(SELECTORS, observed)
        self.assertIs(observed, original)
        self.assertEqual(observed.human.state, PhaseState.ABSENT)


if __name__ == "__main__":
    unittest.main()
