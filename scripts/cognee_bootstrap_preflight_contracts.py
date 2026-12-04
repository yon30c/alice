"""Pure typed contracts for the operator-only Cognee bootstrap preflight.

This module deliberately performs no I/O. It does not import Cognee, open
PostgreSQL connections, inspect environment variables, or invoke Docker.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import posixpath
from typing import Literal, Mapping
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, populate_by_name=True)


class PostgresTarget(StrictModel):
    database_label: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    schema_name: Literal["public"] = Field(validation_alias="schema", serialization_alias="schema")
    read_only_role_required: Literal[True]


class GraphTarget(StrictModel):
    provider: Literal["ladybug"]
    dataset_database_handler: Literal["ladybug"]


class VectorTarget(StrictModel):
    provider: Literal["lancedb"]
    dataset_database_handler: Literal["lancedb"]


class ModelTarget(StrictModel):
    llm_provider: Literal["ollama"]
    llm_model: Literal["gemma4:e2b-it-q4_K_M"]
    embedding_provider: Literal["ollama"]
    embedding_model: Literal["embeddinggemma-2:740m-q8_0"]


class SecurityTarget(StrictModel):
    backend_access_control_enabled: Literal[True]
    cognee_http_api_exposure: Literal["exposed", "not_exposed"]
    cognee_http_api_authentication_required: bool | None
    api_keys_enabled: Literal[False]

    @model_validator(mode="after")
    def validate_http_authentication(self) -> SecurityTarget:
        if self.cognee_http_api_exposure == "exposed":
            if self.cognee_http_api_authentication_required is not True:
                raise ValueError("an exposed Cognee HTTP API must require authentication")
        elif self.cognee_http_api_authentication_required is not None:
            raise ValueError("HTTP authentication must be null when the API is not exposed")
        return self


class IdentitySelectors(StrictModel):
    human_user_id: UUID | None
    tenant_id: UUID | None
    service_user_id: UUID | None
    personal_dataset_id: UUID | None

    @model_validator(mode="after")
    def validate_selector_relationships(self) -> IdentitySelectors:
        if self.service_user_id is not None and self.service_user_id == self.human_user_id:
            raise ValueError("human and service identities must be different users")
        if self.tenant_id is not None and self.human_user_id is None:
            raise ValueError("a tenant selector requires a human-user selector")
        if self.service_user_id is not None and self.tenant_id is None:
            raise ValueError("a service-user selector requires a tenant selector")
        if self.personal_dataset_id is not None and self.service_user_id is None:
            raise ValueError("a dataset selector requires an explicit service-user selector")
        return self


class PreflightConfig(StrictModel):
    schema_version: Literal["1.2"]
    expected_cognee_version: Literal["1.6.11"]
    postgres: PostgresTarget
    graph: GraphTarget
    vector: VectorTarget
    models: ModelTarget
    security: SecurityTarget
    selectors: IdentitySelectors


class CheckResult(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,95}$")
    status: Literal["PASS", "FAIL", "WARN", "NOT_APPLICABLE", "NOT_CHECKED"]
    evidence: str = Field(max_length=240)
    remediation: str | None = Field(max_length=160)


class EntityState(StrictModel):
    exists: bool | None
    matches_selector: bool | None
    opaque_id: str | None = Field(max_length=36)


class EntityStates(StrictModel):
    human: EntityState
    tenant: EntityState
    service_user: EntityState
    personal_dataset: EntityState


class PreflightCounts(StrictModel):
    principals: int | None = Field(default=None, ge=0, le=1_000_000)
    users: int | None = Field(default=None, ge=0, le=1_000_000)
    tenants: int | None = Field(default=None, ge=0, le=1_000_000)
    memberships: int | None = Field(default=None, ge=0, le=1_000_000)
    roles: int | None = Field(default=None, ge=0, le=1_000_000)
    capability_grants: int | None = Field(default=None, ge=0, le=1_000_000)
    permissions: int | None = Field(default=None, ge=0, le=1_000_000)
    datasets: int | None = Field(default=None, ge=0, le=1_000_000)
    dataset_database_rows: int | None = Field(default=None, ge=0, le=1_000_000)
    acl_rows: int | None = Field(default=None, ge=0, le=1_000_000)
    duplicate_acl_tuples: int | None = Field(default=None, ge=0, le=1_000_000)


class PreflightTarget(StrictModel):
    cognee_version: str = Field(max_length=32)
    database_label: str = Field(max_length=64)
    schema_name: str = Field(max_length=63, validation_alias="schema", serialization_alias="schema")
    graph_provider: str = Field(max_length=64)
    dataset_database_handler: str = Field(max_length=64)
    vector_provider: str = Field(max_length=64)
    vector_dataset_database_handler: str = Field(max_length=64)
    llm_provider: str = Field(max_length=32)
    embedding_provider: str = Field(max_length=32)


class PreflightReport(StrictModel):
    schema_version: Literal["1.2"]
    config_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    preflight_version: str = Field(min_length=1, max_length=32)
    observed_at: datetime
    target: PreflightTarget
    mode: Literal["read_only"]
    overall_state: Literal["EMPTY", "PARTIAL", "CONSISTENT", "BLOCKED", "REVIEW_REQUIRED"]
    checks: tuple[CheckResult, ...]
    entities: EntityStates
    counts: PreflightCounts
    write_operations: tuple[dict[str, object], ...] = Field(default=(), max_length=0)
    mutations_performed: Literal[False]

    @model_validator(mode="after")
    def validate_report_invariants(self) -> PreflightReport:
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() != timezone.utc.utcoffset(self.observed_at):
            raise ValueError("observed_at must be timezone-aware UTC")
        check_ids = [check.id for check in self.checks]
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("check IDs must be unique")
        if check_ids != sorted(check_ids):
            raise ValueError("checks must be sorted by stable check ID")
        return self


def load_preflight_config(raw_json: str) -> PreflightConfig:
    """Parse and strictly validate operator-supplied JSON without side effects."""
    return PreflightConfig.model_validate_json(raw_json)



def preflight_config_fingerprint(config: PreflightConfig) -> str:
    """Return a deterministic, non-secret binding to the exact validated config.

    This is a consistency fingerprint, not a signature or authorization token.
    It prevents accidentally combining a report with a different selector or
    target configuration.
    """
    canonical = json.dumps(
        config.model_dump(mode="json", by_alias=True),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def serialize_report(report: PreflightReport) -> str:
    """Serialize an already-constructed, validated report as deterministic JSON."""
    return report.model_dump_json(indent=2, exclude_none=False, by_alias=True)


def evaluate_static_configuration(
    config: PreflightConfig,
    *,
    observed_cognee_version: str,
    environment: Mapping[str, str],
) -> tuple[CheckResult, ...]:
    """Evaluate safe configuration facts without reading process globals or doing I/O.

    The caller supplies an environment snapshot. Local storage roots are checked
    lexically without filesystem access; environment values are never copied into results.
    """
    system_root = environment.get("SYSTEM_ROOT_DIRECTORY", "").strip()
    data_root = environment.get("DATA_ROOT_DIRECTORY", "").strip()
    roots_valid = False
    if system_root and data_root and posixpath.isabs(system_root) and posixpath.isabs(data_root):
        normalized_system = posixpath.normpath(system_root)
        normalized_data = posixpath.normpath(data_root)
        try:
            common = posixpath.commonpath((normalized_system, normalized_data))
            roots_valid = common not in {normalized_system, normalized_data}
        except ValueError:
            roots_valid = False

    checks = [
        CheckResult(
            id="config.local_storage_roots",
            status="PASS" if roots_valid else "FAIL",
            evidence=("System and data roots are absolute, normalized, and do not overlap." if roots_valid else "System and data roots are missing, non-absolute, or overlap."),
            remediation=None if roots_valid else "Set distinct absolute SYSTEM_ROOT_DIRECTORY and DATA_ROOT_DIRECTORY paths.",
        ),
        CheckResult(
            id="runtime.cognee_version",
            status="PASS" if observed_cognee_version == config.expected_cognee_version else "FAIL",
            evidence=(
                "Installed Cognee version matches the reviewed pin."
                if observed_cognee_version == config.expected_cognee_version
                else "Installed Cognee version does not match the reviewed pin."
            ),
            remediation=None if observed_cognee_version == config.expected_cognee_version else "Install the reviewed Cognee pin.",
        ),
        CheckResult(
            id="config.postgres_target",
            status="PASS" if (
                environment.get("DB_PROVIDER", "").lower() == "postgres"
                and environment.get("DB_NAME") == config.postgres.database_label
            ) else "FAIL",
            evidence=(
                "Cognee relational provider and database name match the configured PostgreSQL target."
                if (
                    environment.get("DB_PROVIDER", "").lower() == "postgres"
                    and environment.get("DB_NAME") == config.postgres.database_label
                )
                else "Cognee relational provider or database name is missing or differs from the configured target."
            ),
            remediation=None if (
                environment.get("DB_PROVIDER", "").lower() == "postgres"
                and environment.get("DB_NAME") == config.postgres.database_label
            ) else "Set DB_PROVIDER=postgres and DB_NAME to the configured database label.",
        ),
        CheckResult(
            id="config.graph_provider",
            status="PASS" if (
                environment.get("GRAPH_DATABASE_PROVIDER") == config.graph.provider
                and environment.get("GRAPH_DATASET_DATABASE_HANDLER") == config.graph.dataset_database_handler
            ) else "FAIL",
            evidence=(
                "Graph provider and dataset handler match the reviewed deployment."
                if (
                    environment.get("GRAPH_DATABASE_PROVIDER") == config.graph.provider
                    and environment.get("GRAPH_DATASET_DATABASE_HANDLER") == config.graph.dataset_database_handler
                )
                else "Graph provider or dataset database handler is missing or differs from the reviewed deployment."
            ),
            remediation=None if (
                environment.get("GRAPH_DATABASE_PROVIDER") == config.graph.provider
                and environment.get("GRAPH_DATASET_DATABASE_HANDLER") == config.graph.dataset_database_handler
            ) else "Set GRAPH_DATABASE_PROVIDER=ladybug and GRAPH_DATASET_DATABASE_HANDLER=ladybug.",
        ),
        CheckResult(
            id="config.vector_provider",
            status="PASS" if (
                environment.get("VECTOR_DB_PROVIDER") == config.vector.provider
                and environment.get("VECTOR_DATASET_DATABASE_HANDLER") == config.vector.dataset_database_handler
            ) else "FAIL",
            evidence=(
                "Vector provider and dataset handler match the reviewed deployment."
                if (
                    environment.get("VECTOR_DB_PROVIDER") == config.vector.provider
                    and environment.get("VECTOR_DATASET_DATABASE_HANDLER") == config.vector.dataset_database_handler
                )
                else "Vector provider or dataset handler is missing or differs from the reviewed deployment."
            ),
            remediation=None if (
                environment.get("VECTOR_DB_PROVIDER") == config.vector.provider
                and environment.get("VECTOR_DATASET_DATABASE_HANDLER") == config.vector.dataset_database_handler
            ) else "Set VECTOR_DB_PROVIDER=lancedb and VECTOR_DATASET_DATABASE_HANDLER=lancedb.",
        ),
        CheckResult(
            id="config.local_models",
            status="PASS" if (
                environment.get("LLM_PROVIDER") == config.models.llm_provider
                and environment.get("LLM_MODEL") == config.models.llm_model
                and environment.get("EMBEDDING_PROVIDER") == config.models.embedding_provider
                and environment.get("EMBEDDING_MODEL") == config.models.embedding_model
            ) else "FAIL",
            evidence=(
                "LLM and embedding providers use the pinned local Ollama models."
                if (
                    environment.get("LLM_PROVIDER") == config.models.llm_provider
                    and environment.get("LLM_MODEL") == config.models.llm_model
                    and environment.get("EMBEDDING_PROVIDER") == config.models.embedding_provider
                    and environment.get("EMBEDDING_MODEL") == config.models.embedding_model
                )
                else "LLM or embedding configuration is missing or differs from the pinned local models."
            ),
            remediation=None if (
                environment.get("LLM_PROVIDER") == config.models.llm_provider
                and environment.get("LLM_MODEL") == config.models.llm_model
                and environment.get("EMBEDDING_PROVIDER") == config.models.embedding_provider
                and environment.get("EMBEDDING_MODEL") == config.models.embedding_model
            ) else "Set the explicit local Ollama provider and pinned model identifiers.",
        ),
        CheckResult(
            id="config.backend_acl",
            status="PASS" if environment.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() == "true" else "FAIL",
            evidence=(
                "Cognee backend access control is explicitly enabled."
                if environment.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() == "true"
                else "Cognee backend access control is missing or disabled."
            ),
            remediation=None if environment.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() == "true" else "Set ENABLE_BACKEND_ACCESS_CONTROL=true.",
        ),
        CheckResult(
            id="config.http_auth",
            status="NOT_APPLICABLE" if config.security.cognee_http_api_exposure == "not_exposed" else "PASS",
            evidence=(
                "Cognee HTTP API is declared not exposed."
                if config.security.cognee_http_api_exposure == "not_exposed"
                else "Exposed Cognee HTTP API is configured to require authentication."
            ),
            remediation=None,
        ),
    ]

    return tuple(sorted(checks, key=lambda item: item.id))


def classify_overall_state(
    checks: tuple[CheckResult, ...],
    *,
    bootstrap_records_present: bool,
    all_expected_invariants_pass: bool,
    review_required: bool = False,
) -> Literal["EMPTY", "PARTIAL", "CONSISTENT", "BLOCKED", "REVIEW_REQUIRED"]:
    """Apply the documented deterministic state precedence to observed facts."""
    if any(check.status == "FAIL" for check in checks):
        return "BLOCKED"
    if review_required:
        return "REVIEW_REQUIRED"
    if not bootstrap_records_present:
        return "EMPTY"
    if not all_expected_invariants_pass:
        return "PARTIAL"
    return "CONSISTENT"


def exit_code_for_state(
    state: Literal["EMPTY", "PARTIAL", "CONSISTENT", "BLOCKED", "REVIEW_REQUIRED"],
) -> int:
    """Map a classified report state to the stable CLI exit code."""
    return {
        "CONSISTENT": 0,
        "EMPTY": 2,
        "PARTIAL": 2,
        "BLOCKED": 3,
        "REVIEW_REQUIRED": 4,
    }[state]
