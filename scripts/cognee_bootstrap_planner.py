"""Pure, non-executing planner for the operator-only Cognee bootstrap.

This module accepts an already-observed snapshot and returns a deterministic
plan. It performs no I/O, imports no Cognee/SQLAlchemy code, and cannot apply
operations or mutate PostgreSQL, Docker, or host state.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from scripts.cognee_bootstrap_preflight_contracts import (
    EntityState,
    PreflightConfig,
    PreflightReport,
    preflight_config_fingerprint,
)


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
    GRANT_SERVICE_READ_WRITE_ACL = "GRANT_SERVICE_READ_WRITE_ACL"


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
    exact read/write allowlist with no duplicates or unexpected principals.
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
            "ACL is partial but the verifier did not prove that only missing read/write grants need completion."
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
        operations.append(PlannedOperation.GRANT_SERVICE_READ_WRITE_ACL)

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



def _report_check_status(report, check_id: str) -> str | None:
    for check in report.checks:
        if check.id == check_id:
            return check.status
    return None


def _report_phase(
    entity: EntityState,
    selector: UUID | None,
    report: PreflightReport,
    check_id: str,
    *,
    additional_checks: tuple[str, ...] = (),
) -> PhaseObservation:
    """Translate one selector-bound entity and its invariant checks fail-closed."""
    if entity.exists is None or entity.matches_selector is None:
        return PhaseObservation(PhaseState.UNKNOWN)

    status = _report_check_status(report, check_id)
    if not entity.exists:
        if entity.opaque_id is not None or status != "WARN":
            return PhaseObservation(PhaseState.CONFLICT)
        return PhaseObservation(PhaseState.ABSENT)

    if selector is None or entity.matches_selector is not True:
        return PhaseObservation(PhaseState.CONFLICT)
    if entity.opaque_id != str(selector) or status != "PASS":
        return PhaseObservation(PhaseState.CONFLICT)
    if any(_report_check_status(report, item) != "PASS" for item in additional_checks):
        return PhaseObservation(PhaseState.CONFLICT)
    return PhaseObservation(PhaseState.CONSISTENT)


def build_bootstrap_plan_from_preflight(
    config: PreflightConfig,
    report: PreflightReport,
) -> BootstrapPlan:
    """Adapt a typed read-only preflight report into the pure phase planner.

    This is a pure mapping layer. It does not connect to PostgreSQL or perform
    additional inspection; every decision is limited to evidence already in
    the report. Missing, failed, stale-by-target, or non-read-only evidence
    fails closed.
    """
    target = report.target
    target_matches = all((
        target.cognee_version == config.expected_cognee_version,
        target.database_label == config.postgres.database_label,
        target.schema == config.postgres.schema,
        target.graph_provider == config.graph.provider,
        target.dataset_database_handler == config.graph.dataset_database_handler,
        target.llm_provider == config.models.llm_provider,
        target.embedding_provider == config.models.embedding_provider,
    ))
    report_is_read_only = (
        report.mode == "read_only"
        and report.mutations_performed is False
        and not report.write_operations
    )
    report_state_usable = report.overall_state in {"EMPTY", "PARTIAL", "CONSISTENT"}
    no_failed_checks = all(check.status != "FAIL" for check in report.checks)
    selector_check_passed = _report_check_status(report, "identity.selectors") == "PASS"
    required_checks = (
        "runtime.cognee_version",
        "config.postgres_target",
        "config.graph_provider",
        "config.local_models",
        "config.backend_acl",
        "config.neo4j_key",
        "config.http_auth",
        "db.target.database",
        "db.target.endpoint",
        "db.role.read_only",
        "db.schema.tables",
        "db.schema.columns",
        "db.schema.constraints",
        "db.schema.acl_unique_index",
        "db.schema.permissions_name_unique",
        "db.schema.rls",
        "db.schema.triggers",
        "db.schema.parent_user",
        "db.records.inspection",
    )
    required_checks_pass = all(
        _report_check_status(report, check_id) == "PASS"
        or (
            check_id == "config.http_auth"
            and _report_check_status(report, check_id) == "NOT_APPLICABLE"
        )
        for check_id in required_checks
    )
    config_is_bound = report.config_fingerprint == preflight_config_fingerprint(config)
    preflight_passed = all((
        target_matches,
        config_is_bound,
        report_is_read_only,
        report_state_usable,
        no_failed_checks,
        selector_check_passed,
        required_checks_pass,
    ))

    selectors = BootstrapSelectors(
        human_user_id=config.selectors.human_user_id,
        tenant_id=config.selectors.tenant_id,
        service_user_id=config.selectors.service_user_id,
        personal_dataset_id=config.selectors.personal_dataset_id,
    )

    human = _report_phase(
        report.entities.human, selectors.human_user_id, report, "identity.human",
    )
    tenant = _report_phase(
        report.entities.tenant, selectors.tenant_id, report, "identity.tenant",
    )
    service_user = _report_phase(
        report.entities.service_user,
        selectors.service_user_id,
        report,
        "identity.service_user",
        additional_checks=("identity.capabilities",),
    )
    personal_dataset = _report_phase(
        report.entities.personal_dataset,
        selectors.personal_dataset_id,
        report,
        "dataset.personal",
        additional_checks=("dataset.database_metadata",),
    )

    if not report.entities.personal_dataset.exists:
        acl = PhaseObservation(PhaseState.ABSENT)
    else:
        acl_status = _report_check_status(report, "acl.allowlist")
        duplicate_status = _report_check_status(report, "acl.duplicates")
        if duplicate_status != "PASS":
            acl = PhaseObservation(PhaseState.CONFLICT)
        elif acl_status == "PASS":
            acl = PhaseObservation(PhaseState.CONSISTENT)
        elif acl_status == "WARN":
            # The preflight emits WARN only for an incomplete read/write
            # allowlist with no duplicate/elevated/unexpected grants.
            acl = PhaseObservation(PhaseState.PARTIAL, safe_to_complete=True)
        else:
            acl = PhaseObservation(PhaseState.CONFLICT)

    snapshot = BootstrapSnapshot(
        preflight_passed=preflight_passed,
        human=human,
        tenant=tenant,
        service_user=service_user,
        personal_dataset=personal_dataset,
        acl=acl,
    )
    return build_bootstrap_plan(selectors, snapshot)
