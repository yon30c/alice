"""Pure adapter from a read-only Cognee preflight report to the bootstrap planner.

No I/O is performed. Reports are bound to the exact validated configuration,
and every critical observation must be present and internally coherent.
"""

from __future__ import annotations

from uuid import UUID

from scripts.cognee_bootstrap_planner import (
    BootstrapPlan,
    BootstrapSelectors,
    BootstrapSnapshot,
    PhaseObservation,
    PhaseState,
    build_bootstrap_plan,
)
from scripts.cognee_bootstrap_preflight_contracts import (
    EntityState,
    PreflightConfig,
    PreflightReport,
    preflight_config_fingerprint,
)


def _report_check_status(report: PreflightReport, check_id: str) -> str | None:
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
    if entity.exists is False:
        if entity.matches_selector is not False or entity.opaque_id is not None:
            return PhaseObservation(PhaseState.CONFLICT)
        if status != "WARN":
            return PhaseObservation(PhaseState.CONFLICT)
        return PhaseObservation(PhaseState.ABSENT)

    if selector is None or entity.matches_selector is not True:
        return PhaseObservation(PhaseState.CONFLICT)
    if entity.opaque_id != str(selector) or status != "PASS":
        return PhaseObservation(PhaseState.CONFLICT)
    if any(_report_check_status(report, item) != "PASS" for item in additional_checks):
        return PhaseObservation(PhaseState.CONFLICT)
    return PhaseObservation(PhaseState.CONSISTENT)


def _report_counts_support_phases(
    report: PreflightReport,
    phase_states: tuple[PhaseState, ...],
) -> bool:
    """Require complete aggregate counts and minimum rows for selected phases."""
    counts = report.counts.model_dump()
    if any(value is None for value in counts.values()):
        return False

    human, tenant, service_user, dataset, acl = phase_states
    principal_minimum = sum(
        state == PhaseState.CONSISTENT
        for state in (human, tenant, service_user)
    )
    user_minimum = sum(
        state == PhaseState.CONSISTENT
        for state in (human, service_user)
    )
    membership_minimum = (
        int(tenant == PhaseState.CONSISTENT)
        + int(service_user == PhaseState.CONSISTENT)
    )
    expected = {
        "principals": principal_minimum,
        "users": user_minimum,
        "tenants": int(tenant == PhaseState.CONSISTENT),
        "memberships": membership_minimum,
        "datasets": int(dataset == PhaseState.CONSISTENT),
        "dataset_database_rows": int(dataset == PhaseState.CONSISTENT),
        "roles": 0,
        "capability_grants": 0,
        "duplicate_acl_tuples": 0,
    }
    if any(counts[key] != value for key, value in expected.items()):
        return False

    # Permission rows define reusable permission names; only ACL rows grant
    # access. Enforce the exact grant count on the dataset-scoped ACL rows.
    if counts["acl_rows"] > 3:
        return False
    if dataset != PhaseState.CONSISTENT and counts["acl_rows"] != 0:
        return False
    if acl == PhaseState.CONSISTENT and counts["acl_rows"] != 3:
        return False
    return True


def _report_state_matches_phases(
    report: PreflightReport,
    phase_states: tuple[PhaseState, ...],
) -> bool:
    """Reject top-level state/counts that contradict selected phase evidence."""
    entity_states = phase_states[:4]
    counts = report.counts.model_dump()
    if report.overall_state == "EMPTY":
        # Permission catalog rows are definitions, not grants or bootstrap identities.
        counts_are_zero = all(
            value == 0 for key, value in counts.items() if key != "permissions"
        )
        return counts_are_zero and all(
            state == PhaseState.ABSENT for state in phase_states
        )
    if report.overall_state == "CONSISTENT":
        return (
            all(state == PhaseState.CONSISTENT for state in phase_states)
            and _report_counts_support_phases(report, phase_states)
        )
    if report.overall_state == "PARTIAL":
        # A partial report must identify an established selected phase and
        # aggregate counts must support every selected observation. Unknown or
        # unattributed rows must never be interpreted as missing bootstrap work.
        return (
            any(state == PhaseState.CONSISTENT for state in entity_states)
            and any(state != PhaseState.CONSISTENT for state in phase_states)
            and _report_counts_support_phases(report, phase_states)
        )
    return False


def build_plan_from_preflight(
    config: PreflightConfig,
    report: PreflightReport,
) -> BootstrapPlan:
    """Adapt a typed read-only preflight report into the pure phase planner.

    This mapping layer performs no I/O. Missing, stale, contradictory,
    incomplete, or non-read-only evidence fails closed.
    """
    target = report.target
    target_matches = all((
        target.cognee_version == config.expected_cognee_version,
        target.database_label == config.postgres.database_label,
        target.schema_name == config.postgres.schema_name,
        target.graph_provider == config.graph.provider,
        target.dataset_database_handler == config.graph.dataset_database_handler,
        target.vector_provider == config.vector.provider,
        target.vector_dataset_database_handler == config.vector.dataset_database_handler,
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
        "config.vector_provider",
        "config.local_models",
        "config.backend_acl",
        "config.local_storage_roots",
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

    if personal_dataset.state == PhaseState.ABSENT:
        acl = PhaseObservation(PhaseState.ABSENT)
    elif personal_dataset.state != PhaseState.CONSISTENT:
        acl = PhaseObservation(PhaseState.UNKNOWN)
    else:
        acl_status = _report_check_status(report, "acl.allowlist")
        duplicate_status = _report_check_status(report, "acl.duplicates")
        if duplicate_status != "PASS":
            acl = PhaseObservation(PhaseState.CONFLICT)
        elif acl_status == "PASS":
            acl = PhaseObservation(PhaseState.CONSISTENT)
        elif acl_status == "WARN":
            # WARN is safe only when duplicates and unexpected/elevated grants
            # have been ruled out by the read-only record inspection.
            acl = PhaseObservation(PhaseState.PARTIAL, safe_to_complete=True)
        else:
            acl = PhaseObservation(PhaseState.CONFLICT)

    phase_states = (
        human.state,
        tenant.state,
        service_user.state,
        personal_dataset.state,
        acl.state,
    )
    report_state_matches_phases = _report_state_matches_phases(report, phase_states)

    snapshot = BootstrapSnapshot(
        preflight_passed=preflight_passed and report_state_matches_phases,
        human=human,
        tenant=tenant,
        service_user=service_user,
        personal_dataset=personal_dataset,
        acl=acl,
    )
    return build_bootstrap_plan(selectors, snapshot)
