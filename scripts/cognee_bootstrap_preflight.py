"""Operator-only, read-only Cognee bootstrap preflight CLI.

Example:
    ALICE_PREFLIGHT_DATABASE_URL='postgresql+psycopg://...' \
      python scripts/cognee_bootstrap_preflight.py --config /secure/path/preflight.json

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

from pydantic import ValidationError
from sqlalchemy import text

from cognee_bootstrap_preflight_contracts import (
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
    serialize_report,
)
from cognee_bootstrap_preflight_db import (
    PreflightDatabaseError,
    inspect_cognee_schema,
    inspect_read_only_role,
    read_only_postgres_connection,
)
from cognee_bootstrap_preflight_records import inspect_bootstrap_records


def _empty_entities() -> EntityStates:
    absent = EntityState(exists=False, matches_selector=False, opaque_id=None)
    return EntityStates(
        human=absent,
        tenant=absent,
        service_user=absent,
        personal_dataset=absent,
    )


def _empty_counts() -> PreflightCounts:
    return PreflightCounts(
        principals=0,
        users=0,
        tenants=0,
        memberships=0,
        roles=0,
        capability_grants=0,
        datasets=0,
        dataset_database_rows=0,
        acl_rows=0,
        duplicate_acl_tuples=0,
    )


def _report_target(config, cognee_version: str) -> PreflightTarget:
    return PreflightTarget(
        cognee_version=cognee_version,
        database_label=config.postgres.database_label,
        schema=config.postgres.schema,
        graph_provider=config.graph.provider,
        dataset_database_handler=config.graph.dataset_database_handler,
        llm_provider=config.models.llm_provider,
        embedding_provider=config.models.embedding_provider,
    )


def run_preflight(config_path: Path) -> tuple[PreflightReport, int]:
    raw_config = config_path.read_text(encoding="utf-8")
    config = load_preflight_config(raw_config)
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

        role_checks = inspect_read_only_role(connection, config.postgres.schema)
        checks.extend(role_checks)
        role_is_read_only = all(item.status == "PASS" for item in role_checks)

        if role_is_read_only and database_matches:
            schema_inspection = inspect_cognee_schema(connection, config.postgres.schema)
            checks.extend(schema_inspection.checks)
            schema_blocked = any(item.status == "FAIL" for item in schema_inspection.checks)
            review_required = any(
                item.status == "WARN"
                for item in schema_inspection.checks
            )
            if not schema_blocked:
                record_inspection = inspect_bootstrap_records(
                    connection,
                    config.selectors,
                    expected_graph_provider=config.graph.provider,
                    expected_dataset_database_handler=config.graph.dataset_database_handler,
                )
                checks.extend(record_inspection.checks)
                entities = record_inspection.entities
                counts = record_inspection.counts
                bootstrap_records_present = record_inspection.bootstrap_records_present
                all_expected_invariants_pass = record_inspection.all_expected_invariants_pass
                review_required = review_required or record_inspection.review_required

    checks = sorted(checks, key=lambda item: item.id)
    state = classify_overall_state(
        tuple(checks),
        bootstrap_records_present=bootstrap_records_present,
        all_expected_invariants_pass=all_expected_invariants_pass,
        review_required=review_required,
    )
    report = PreflightReport(
        schema_version="1.0",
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
    except ValidationError:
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
