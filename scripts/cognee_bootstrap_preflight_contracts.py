"""Pure typed contracts for the operator-only Cognee bootstrap preflight.

This module deliberately performs no I/O. It does not import Cognee, open
PostgreSQL connections, inspect environment variables, or invoke Docker.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class PostgresTarget(StrictModel):
    database_label: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    schema: Literal["public"]
    read_only_role_required: Literal[True]


class GraphTarget(StrictModel):
    provider: Literal["neo4j"]
    dataset_database_handler: Literal["neo4j_community"]
    encryption_key_env_name: Literal["NEO4J_ENCRYPTION_KEY"]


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
    human_user_id: UUID
    tenant_id: UUID
    service_user_id: UUID | None
    personal_dataset_id: UUID | None


class PreflightConfig(StrictModel):
    schema_version: Literal["1.0"]
    expected_cognee_version: Literal["1.6.11"]
    postgres: PostgresTarget
    graph: GraphTarget
    models: ModelTarget
    security: SecurityTarget
    selectors: IdentitySelectors


class CheckResult(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,95}$")
    status: Literal["PASS", "FAIL", "WARN", "NOT_APPLICABLE", "NOT_CHECKED"]
    evidence: str = Field(max_length=240)
    remediation: str | None = Field(max_length=160)


class EntityState(StrictModel):
    exists: bool
    matches_selector: bool
    opaque_id: str | None = Field(max_length=36)


class EntityStates(StrictModel):
    human: EntityState
    tenant: EntityState
    service_user: EntityState
    personal_dataset: EntityState


class PreflightCounts(StrictModel):
    principals: int = Field(ge=0, le=1_000_000)
    users: int = Field(ge=0, le=1_000_000)
    tenants: int = Field(ge=0, le=1_000_000)
    memberships: int = Field(ge=0, le=1_000_000)
    roles: int = Field(ge=0, le=1_000_000)
    capability_grants: int = Field(ge=0, le=1_000_000)
    datasets: int = Field(ge=0, le=1_000_000)
    dataset_database_rows: int = Field(ge=0, le=1_000_000)
    acl_rows: int = Field(ge=0, le=1_000_000)
    duplicate_acl_tuples: int = Field(ge=0, le=1_000_000)


class PreflightTarget(StrictModel):
    cognee_version: str = Field(max_length=32)
    database_label: str = Field(max_length=64)
    schema: str = Field(max_length=63)
    graph_provider: str = Field(max_length=64)
    dataset_database_handler: str = Field(max_length=64)
    llm_provider: str = Field(max_length=32)
    embedding_provider: str = Field(max_length=32)


class PreflightReport(StrictModel):
    schema_version: Literal["1.0"]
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


def serialize_report(report: PreflightReport) -> str:
    """Serialize an already-constructed, validated report as deterministic JSON."""
    return report.model_dump_json(indent=2, exclude_none=False)
