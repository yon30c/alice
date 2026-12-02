"""Pure adapter from a read-only Cognee preflight report to the bootstrap planner.

No I/O is performed. The adapter accepts already-validated contracts and
rejects reports that do not prove the exact configured target and selectors.
"""

from __future__ import annotations

from scripts.cognee_bootstrap_planner import (
    BootstrapPlan,
    BootstrapSelectors,
    BootstrapSnapshot,
    PhaseObservation,
    PhaseState,
    build_bootstrap_plan,
)
from scripts.cognee_bootstrap_preflight_contracts import (
    CheckResult,
    PreflightConfig,
    PreflightReport,
)


_ALLOWED_PREFLIGHT_STATES = {"EMPTY", "PARTIAL", "CONSISTENT"}


def _check_map(report: PreflightReport) -> dict[str, CheckResult]:
    return {check.id: check for check in report.checks}


def _phase_from_entity_check(
    checks: dict[str, CheckResult],
    *,
    check_id: str,
    entity_exists: bool | None,
    entity_matches_selector: bool | None,
    opaque_id: str | None,
    selector_id: object | None,
) -> PhaseObservation:
    check = checks.get(check_id)
    if check is None or selector_id is None:
        return PhaseObservation(PhaseState.UNKNOWN)

    if check.status == "PASS":
        if (
            entity_exists is True
            and entity_matches_selector is True
            and opaque_id == str(selector_id)
        ):
            return PhaseObservation(PhaseState.CONSISTENT)
        return PhaseObservation(PhaseState.CONFLICT)

    if check.status == "WARN" and entity_exists is False:
        return PhaseObservation(PhaseState.ABSENT)

    if check.status == "FAIL":
        return PhaseObservation(PhaseState.CONFLICT)

    return PhaseObservation(PhaseState.UNKNOWN)


def _preflight_target_matches(config: PreflightConfig, report: PreflightReport) -> bool:
    return all((
        report.mode == "read_only",
        report.mutations_performed is False,
        report.write_operations == (),
        report.overall_state in _ALLOWED_PREFLIGHT_STATES,
        report.target.cognee_version == config.expected_cognee_version,
        report.target.database_label == config.postgres.database_label,
        report.target.schema == config.postgres.schema,
        report.target.graph_provider == config.graph.provider,
        report.target.dataset_database_handler == config.graph.dataset_database_handler,
        report.target.llm_provider == config.models.llm_provider,
        report.target.embedding_provider == config.models.embedding_provider,
        all(check.status != "FAIL" for check in report.checks),
    ))


def build_plan_from_preflight(
    config: PreflightConfig,
    report: PreflightReport,
) -> BootstrapPlan:
    """Map validated read-only evidence into a deterministic, non-executing plan.

    The preflight report does not carry credentials or mutation capabilities.
    Missing checks, unselected identities, target drift, and uninspected ACLs
    become UNKNOWN/CONFLICT and are rejected by the planner.
    """
    selectors = BootstrapSelectors(
        human_user_id=config.selectors.human_user_id,
        tenant_id=config.selectors.tenant_id,
        service_user_id=config.selectors.service_user_id,
        personal_dataset_id=config.selectors.personal_dataset_id,
    )
    checks = _check_map(report)
    target_ok = _preflight_target_matches(config, report)

    human = _phase_from_entity_check(
        checks,
        check_id="identity.human",
        entity_exists=report.entities.human.exists,
        entity_matches_selector=report.entities.human.matches_selector,
        opaque_id=report.entities.human.opaque_id,
        selector_id=selectors.human_user_id,
    )
    tenant = _phase_from_entity_check(
        checks,
        check_id="identity.tenant",
        entity_exists=report.entities.tenant.exists,
        entity_matches_selector=report.entities.tenant.matches_selector,
        opaque_id=report.entities.tenant.opaque_id,
        selector_id=selectors.tenant_id,
    )
    service_user = _phase_from_entity_check(
        checks,
        check_id="identity.service_user",
        entity_exists=report.entities.service_user.exists,
        entity_matches_selector=report.entities.service_user.matches_selector,
        opaque_id=report.entities.service_user.opaque_id,
        selector_id=selectors.service_user_id,
    )
    personal_dataset = _phase_from_entity_check(
        checks,
        check_id="dataset.personal",
        entity_exists=report.entities.personal_dataset.exists,
        entity_matches_selector=report.entities.personal_dataset.matches_selector,
        opaque_id=report.entities.personal_dataset.opaque_id,
        selector_id=selectors.personal_dataset_id,
    )

    if personal_dataset.state == PhaseState.ABSENT:
        acl = PhaseObservation(PhaseState.ABSENT)
    else:
        acl_check = checks.get("acl.allowlist")
        duplicate_check = checks.get("acl.duplicates")
        if (
            acl_check is not None
            and duplicate_check is not None
            and acl_check.status == "PASS"
            and duplicate_check.status == "PASS"
        ):
            acl = PhaseObservation(PhaseState.CONSISTENT)
        elif (
            acl_check is not None
            and duplicate_check is not None
            and acl_check.status == "WARN"
            and duplicate_check.status == "PASS"
        ):
            # The record inspector emits WARN only when grants are a subset of
            # read/write and no unexpected principal or duplicate is detected.
            acl = PhaseObservation(PhaseState.PARTIAL, safe_to_complete=True)
        else:
            acl = PhaseObservation(PhaseState.UNKNOWN)

    snapshot = BootstrapSnapshot(
        preflight_passed=target_ok,
        human=human,
        tenant=tenant,
        service_user=service_user,
        personal_dataset=personal_dataset,
        acl=acl,
    )
    return build_bootstrap_plan(selectors, snapshot)
