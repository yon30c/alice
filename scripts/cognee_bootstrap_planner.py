"""Pure, non-executing planner for the operator-only Cognee bootstrap.

This module accepts an already-observed snapshot and returns a deterministic
plan. It performs no I/O, imports no Cognee/SQLAlchemy code, and cannot apply
operations or mutate PostgreSQL, Docker, or host state.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID



class BootstrapState(StrEnum):
    ABSENT = "ABSENT"
    CONSISTENT = "CONSISTENT"
    PARTIAL = "PARTIAL"
    CONFLICT = "CONFLICT"


class PhaseState(StrEnum):
    ABSENT = "ABSENT"
    CONSISTENT = "CONSISTENT"
    PARTIAL = "PARTIAL"
    CONFLICT = "CONFLICT"
    UNKNOWN = "UNKNOWN"


class PlannedOperation(StrEnum):
    CREATE_HUMAN_IDENTITY = "CREATE_HUMAN_IDENTITY"
    CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP = "CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP"
    CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP = "CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP"
    CREATE_PERSONAL_DATASET_ROW = "CREATE_PERSONAL_DATASET_ROW"
    GRANT_SERVICE_READ_WRITE_DELETE_ACL = "GRANT_SERVICE_READ_WRITE_DELETE_ACL"


@dataclass(frozen=True, slots=True)
class BootstrapSelectors:
    """Stable operator-owned identifiers; no names or credentials are accepted."""

    human_user_id: UUID | None
    tenant_id: UUID | None
    service_user_id: UUID | None
    personal_dataset_id: UUID | None


@dataclass(frozen=True, slots=True)
class PhaseObservation:
    """Result of a separate read-only verifier for one bootstrap phase.

    safe_to_complete is meaningful only for a PARTIAL ACL observation and may
    be true only when the verifier proves existing grants are a subset of the
    exact read/write/delete allowlist with no duplicates or unexpected principals.
    """

    state: PhaseState
    safe_to_complete: bool = False


@dataclass(frozen=True, slots=True)
class BootstrapSnapshot:
    """Read-only facts supplied by a trusted preflight/inspection layer."""

    preflight_passed: bool
    human: PhaseObservation
    tenant: PhaseObservation
    service_user: PhaseObservation
    personal_dataset: PhaseObservation
    acl: PhaseObservation


@dataclass(frozen=True, slots=True)
class BootstrapPlan:
    """Deterministic, redacted plan; deliberately contains no executable payload."""

    state: BootstrapState
    operations: tuple[PlannedOperation, ...]
    manual_gates: tuple[str, ...]
    reasons: tuple[str, ...]
    selectors: BootstrapSelectors

    @property
    def execution_authorized(self) -> bool:
        """Plans are descriptive only; authorization is never encoded here."""
        return False

    @property
    def requires_operator_approval(self) -> bool:
        """Any proposed operation requires a separate explicit operator action."""
        return bool(self.operations)


def _selectors_are_complete(selectors: BootstrapSelectors) -> bool:
    return all((
        selectors.human_user_id is not None,
        selectors.tenant_id is not None,
        selectors.service_user_id is not None,
        selectors.personal_dataset_id is not None,
    ))


def _dependency_conflicts(snapshot: BootstrapSnapshot) -> tuple[str, ...]:
    conflicts: list[str] = []
    dependencies = (
        ("tenant", snapshot.tenant.state, "human", snapshot.human.state),
        ("service identity", snapshot.service_user.state, "tenant", snapshot.tenant.state),
        ("personal dataset", snapshot.personal_dataset.state, "service identity", snapshot.service_user.state),
        ("dataset ACL", snapshot.acl.state, "personal dataset", snapshot.personal_dataset.state),
    )
    for child_name, child_state, parent_name, parent_state in dependencies:
        if child_state != PhaseState.ABSENT and parent_state == PhaseState.ABSENT:
            conflicts.append(
                f"{child_name} is present or non-absent while its prerequisite {parent_name} is absent."
            )
    return tuple(conflicts)


def build_bootstrap_plan(
    selectors: BootstrapSelectors,
    snapshot: BootstrapSnapshot,
) -> BootstrapPlan:
    """Build a plan from trusted observations; never performs or authorizes writes.

    Unknown observations, incomplete selectors, failed preflight, and invariant
    conflicts fail closed. Existing records are never repaired or replaced.
    """
    if not _selectors_are_complete(selectors):
        return BootstrapPlan(
            state=BootstrapState.CONFLICT,
            operations=(),
            manual_gates=(),
            reasons=("All four stable UUID selectors must be explicitly configured.",),
            selectors=selectors,
        )

    if not snapshot.preflight_passed:
        return BootstrapPlan(
            state=BootstrapState.CONFLICT,
            operations=(),
            manual_gates=(),
            reasons=("Read-only preflight did not pass; planning is blocked.",),
            selectors=selectors,
        )

    observations = (
        ("human identity", snapshot.human.state),
        ("personal tenant", snapshot.tenant.state),
        ("service identity", snapshot.service_user.state),
        ("personal dataset", snapshot.personal_dataset.state),
        ("dataset ACL", snapshot.acl.state),
    )
    invalid_items = [
        f"{name} observation is {state.value}; an explicit, complete inspection is required."
        for name, state in observations
        if state in {PhaseState.CONFLICT, PhaseState.UNKNOWN}
    ]
    for name, state in observations[:-1]:
        if state == PhaseState.PARTIAL:
            invalid_items.append(
                f"{name} is partial; identity and ownership phases require operator review, not automatic repair."
            )
    if snapshot.acl.state == PhaseState.PARTIAL and not snapshot.acl.safe_to_complete:
        invalid_items.append(
            "ACL is partial but the verifier did not prove that only missing read/write/delete grants need completion."
        )
    invalid = tuple(invalid_items)
    dependency_conflicts = _dependency_conflicts(snapshot)
    if invalid or dependency_conflicts:
        return BootstrapPlan(
            state=BootstrapState.CONFLICT,
            operations=(),
            manual_gates=(),
            reasons=invalid + dependency_conflicts,
            selectors=selectors,
        )

    phases = tuple(state for _, state in observations)
    operations: list[PlannedOperation] = []
    if snapshot.human.state == PhaseState.ABSENT:
        operations.append(PlannedOperation.CREATE_HUMAN_IDENTITY)
    if snapshot.tenant.state == PhaseState.ABSENT:
        operations.append(PlannedOperation.CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP)
    if snapshot.service_user.state == PhaseState.ABSENT:
        operations.append(PlannedOperation.CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP)
    if snapshot.personal_dataset.state == PhaseState.ABSENT:
        operations.append(PlannedOperation.CREATE_PERSONAL_DATASET_ROW)
    if snapshot.acl.state in {PhaseState.ABSENT, PhaseState.PARTIAL}:
        operations.append(PlannedOperation.GRANT_SERVICE_READ_WRITE_DELETE_ACL)

    if not operations:
        state = BootstrapState.CONSISTENT
    elif all(phase == PhaseState.ABSENT for phase in phases):
        state = BootstrapState.ABSENT
    else:
        state = BootstrapState.PARTIAL

    manual_gates: list[str] = []
    if snapshot.human.state == PhaseState.ABSENT or snapshot.service_user.state == PhaseState.ABSENT:
        manual_gates.append("Approve a non-login Cognee credential policy before identity creation.")
    if operations:
        manual_gates.append("This is a proposal only: explicit operator approval and a separate reviewed apply workflow are required; this plan cannot authorize or execute writes.")
        manual_gates.append("Review the explicit transaction implementation and recovery procedure before any apply capability exists.")
    if snapshot.personal_dataset.state == PhaseState.ABSENT:
        manual_gates.append("Dataset planning covers only the relational row; physical graph/vector provisioning is excluded.")
    return BootstrapPlan(
        state=state,
        operations=tuple(operations),
        manual_gates=tuple(manual_gates),
        reasons=(),
        selectors=selectors,
    )
