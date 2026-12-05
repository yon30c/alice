"""Operator-only, read-only Cognee bootstrap preflight CLI.

Example:
    ALICE_PREFLIGHT_DATABASE_URL='postgresql+psycopg://...' \
      python -m scripts.cognee_bootstrap_preflight --config /secure/path/preflight.json

The database URL is read only from the process environment and is never printed.
This command does not import Cognee, initialize its configuration, run migrations,
call Docker, or write a report to disk.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection

from scripts.cognee_bootstrap_preflight_contracts import (
    CheckResult,
    EntityState,
    EntityStates,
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
from scripts.cognee_bootstrap_preflight_db import (
    PreflightDatabaseError,
    inspect_alice_cleanup_journal,
    inspect_cognee_schema,
    inspect_read_only_role,
    read_only_postgres_connection,
)
from scripts.cognee_bootstrap_preflight_records import inspect_bootstrap_records


class PreflightConfigurationError(ValueError):
    """Invalid operator JSON configuration; no database work was attempted."""


def _empty_entities() -> EntityStates:
    unknown = EntityState(exists=None, matches_selector=None, opaque_id=None)
    return EntityStates(
        human=unknown,
        tenant=unknown,
        service_user=unknown,
        personal_dataset=unknown,
    )


def _empty_counts() -> PreflightCounts:
    return PreflightCounts(
        principals=None,
        users=None,
        tenants=None,
        memberships=None,
        roles=None,
        capability_grants=None,
        permissions=None,
        datasets=None,
        dataset_database_rows=None,
        acl_rows=None,
        duplicate_acl_tuples=None,
    )


def _endpoint_check(connection: Connection, environment: Mapping[str, str]) -> CheckResult:
    """Compare the preflight connection endpoint with Cognee's configured endpoint."""
    url = connection.engine.url
    configured_host = environment.get("DB_HOST", "").strip().lower()
    configured_port = environment.get("DB_PORT", "").strip()
    if not configured_host or not configured_port:
        return CheckResult(
            id="db.target.endpoint",
            status="WARN",
            evidence="Cognee DB_HOST or DB_PORT is not explicit; endpoint equivalence cannot be proven.",
            remediation="Set DB_HOST and DB_PORT explicitly to the same PostgreSQL endpoint used by the preflight URL.",
        )
    try:
        expected_port = int(configured_port)
    except ValueError:
        return CheckResult(
            id="db.target.endpoint",
            status="FAIL",
            evidence="Cognee DB_PORT is not a valid numeric port.",
            remediation="Set DB_PORT to the PostgreSQL TCP port.",
        )
    actual_host = (url.host or "").strip().lower()
    actual_port = url.port or 5432
    loopback_hosts = {"localhost", "127.0.0.1", "::1"}
    same_host = actual_host == configured_host or (
        actual_host in loopback_hosts and configured_host in loopback_hosts
    )
    matches = same_host and actual_port == expected_port
    return CheckResult(
        id="db.target.endpoint",
        status="PASS" if matches else "FAIL",
        evidence=(
            "Preflight URL host/port match Cognee's configured PostgreSQL endpoint."
            if matches else
            "Preflight URL host/port differ from Cognee's configured PostgreSQL endpoint."
        ),
        remediation=None if matches else "Use a read-only URL for the same host and port configured for Cognee.",
    )


def _report_target(config, cognee_version: str) -> PreflightTarget:
    return PreflightTarget(
        cognee_version=cognee_version,
        database_label=config.postgres.database_label,
        schema_name=config.postgres.schema_name,
        graph_provider=config.graph.provider,
        dataset_database_handler=config.graph.dataset_database_handler,
        vector_provider=config.vector.provider,
        vector_dataset_database_handler=config.vector.dataset_database_handler,
        llm_provider=config.models.llm_provider,
        embedding_provider=config.models.embedding_provider,
    )


def run_preflight(config_path: Path) -> tuple[PreflightReport, int]:
    raw_config = config_path.read_text(encoding="utf-8")
    try:
        config = load_preflight_config(raw_config)
    except ValidationError:
        raise PreflightConfigurationError("Operator configuration is invalid.") from None
    cognee_version = importlib.metadata.version("cognee")
    static_checks = list(evaluate_static_configuration(
        config,
        observed_cognee_version=cognee_version,
        environment=os.environ,
    ))

    database_url = os.environ.get("ALICE_PREFLIGHT_DATABASE_URL", "")
    if not database_url.strip():
        raise PreflightDatabaseError("ALICE_PREFLIGHT_DATABASE_URL is not configured.")

    checks: list[CheckResult] = list(static_checks)
    entities = _empty_entities()
    counts = _empty_counts()
    bootstrap_records_present = False
    all_expected_invariants_pass = False
    review_required = False
    records_inspected = False

    with read_only_postgres_connection(database_url) as connection:
        actual_database = str(connection.execute(text("SELECT current_database()")).scalar_one())
        database_matches = actual_database == config.postgres.database_label
        checks.append(CheckResult(
            id="db.target.database",
            status="PASS" if database_matches else "FAIL",
            evidence=(
                "Connected PostgreSQL database matches the configured target label."
                if database_matches else
                "Connected PostgreSQL database differs from the configured target label."
            ),
            remediation=None if database_matches else "Correct the protected preflight target or database URL.",
        ))

        endpoint_check = _endpoint_check(connection, os.environ)
        checks.append(endpoint_check)
        if endpoint_check.status == "WARN":
            review_required = True

        role_checks = inspect_read_only_role(connection, config.postgres.schema_name)
        checks.extend(role_checks)
        role_is_read_only = all(item.status == "PASS" for item in role_checks)

        journal_check = None
        if role_is_read_only and database_matches and endpoint_check.status != "FAIL":
            journal_check = inspect_alice_cleanup_journal(
                connection, config.postgres.schema_name
            )
            checks.append(journal_check)
            schema_inspection = inspect_cognee_schema(connection, config.postgres.schema_name)
            checks.extend(schema_inspection.checks)
            schema_blocked = any(item.status == "FAIL" for item in schema_inspection.checks)
            review_required = review_required or any(
                item.status == "WARN"
                for item in schema_inspection.checks
            )
            if not schema_blocked and journal_check is not None and journal_check.status == "PASS":
                record_inspection = inspect_bootstrap_records(
                    connection,
                    config.selectors,
                    expected_graph_provider=config.graph.provider,
                    expected_dataset_database_handler=config.graph.dataset_database_handler,
                    expected_vector_provider=config.vector.provider,
                    expected_vector_dataset_database_handler=config.vector.dataset_database_handler,
                )
                checks.extend(record_inspection.checks)
                entities = record_inspection.entities
                counts = record_inspection.counts
                bootstrap_records_present = record_inspection.bootstrap_records_present
                all_expected_invariants_pass = record_inspection.all_expected_invariants_pass
                review_required = review_required or record_inspection.review_required
                records_inspected = True

        if not records_inspected:
            checks.append(CheckResult(
                id="db.records.inspection",
                status="NOT_CHECKED",
                evidence="Bootstrap records were not inspected because a prerequisite database, role, or schema check did not pass.",
                remediation="Resolve prerequisite checks and rerun the read-only preflight.",
            ))
            review_required = True

    checks = sorted(checks, key=lambda item: item.id)
    state = classify_overall_state(
        tuple(checks),
        bootstrap_records_present=bootstrap_records_present,
        all_expected_invariants_pass=all_expected_invariants_pass,
        review_required=review_required,
    )
    report = PreflightReport(
        schema_version="1.2",
        config_fingerprint=preflight_config_fingerprint(config),
        preflight_version="0.1.0",
        observed_at=datetime.now(timezone.utc),
        target=_report_target(config, cognee_version),
        mode="read_only",
        overall_state=state,
        checks=tuple(checks),
        entities=entities,
        counts=counts,
        write_operations=(),
        mutations_performed=False,
    )
    return report, exit_code_for_state(state)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Cognee bootstrap preflight; never provisions or repairs."
    )
    parser.add_argument("--config", required=True, type=Path, help="Protected operator JSON configuration file.")
    args = parser.parse_args()

    try:
        report, exit_code = run_preflight(args.config)
        sys.stdout.write(serialize_report(report) + "\n")
        sys.stderr.write(f"Cognee bootstrap preflight: {report.overall_state} (exit {exit_code})\n")
        return exit_code
    except PreflightConfigurationError:
        sys.stderr.write("Cognee bootstrap preflight: BLOCKED: operator configuration is invalid.\n")
        return 3
    except Exception as exc:
        # Do not serialize arbitrary exceptions: they may contain connection URLs,
        # SQL fragments, file paths, environment values or driver diagnostics.
        if isinstance(exc, (ValueError, OSError, PreflightDatabaseError)):
            message = "Configuration file access or read-only database inspection failed."
        else:
            message = "Preflight failed unexpectedly; diagnostic details were redacted."
        sys.stderr.write(f"Cognee bootstrap preflight: ERROR: {message}\n")
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
