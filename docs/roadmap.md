# Roadmap

## A0 — Foundation

- [x] Initialize repository on `main`.
- [x] Record v0.1 architecture and fixed technology choices.
- [x] Establish security principles and configuration baselines.
- [x] Document the A1 dependency and integration approach.
- [x] Add the initial Alice application package and minimal FastAPI API scaffold; runtime validation remains pending.
- [ ] Regenerate and commit `uv.lock` after adding FastAPI/Uvicorn.
- [ ] Add deployment configuration only after inspecting the Debian host's existing Docker networks and service configuration.

**Exit criteria:** the design, scope, decisions and safety boundaries are documented without changing the user's server.

## A1 — Local integration proof

- [x] Select direct dependencies: exact pins `pydantic-ai-slim[openai]==2.77.0`, `cognee==1.6.11`; compatible ranges `pydantic>=2.10,<3`, `psycopg[binary]>=3.2,<4`, `sqlalchemy>=2.0.36,<3` for preflight.
- [x] Add a manual PydanticAI tool-cycle script using the selected Ollama model.
- [x] Add a manual Cognee remember/recall script using local Ollama providers.
- [x] Document user-level uv installation, environment preparation and manual validation steps.
- [x] Configure both Cognee LLM and embedding providers explicitly as local in the example environment.
- [ ] Install/use pinned `uv` on Debian and generate/commit `uv.lock`.
- [ ] Resolve and install dependencies successfully on Python 3.13.5.
- [x] Confirm the actual embedding vector length from Ollama's `/api/embed` endpoint (768 dimensions).
- [ ] Verify a real PydanticAI tool execution cycle on the Debian host.
- [ ] Verify Cognee ingestion, graph/vector persistence and recall using the current PostgreSQL/PGVector + Neo4j configuration.
- [ ] Verify no cloud inference provider is contacted.
- [ ] Record the user's host output and close remaining compatibility issues.

**Current host checkpoint (2026-12-02):** PostgreSQL relational migrations reached `3cb1c5e71f26`; PGVector extension 0.8.0 is present; Cognee tables include `users`, `datasets`, `dataset_database` and `acls`; no datasets or `ds_*` schemas have been created. The local Neo4j image is available, but end-to-end graph persistence and memory ingestion/retrieval are not yet validated. The original embedded LanceDB path is blocked by the i7-3770's lack of AVX2 and is no longer the configured host storage path; do not rerun the old embedded-store smoke check unchanged.

**Constraints:** do not download or compare other models; do not alter the existing Ollama service or models; do not change other Docker services. The scripts are not tests that have already passed.

## A2 — Alice Core

- [x] Add FastAPI application and `/health` liveness endpoint; manually validated on Debian.
- [x] Add OpenAI-compatible `GET /v1/models` for the fixed `alice-local` model ID.
- [x] Add non-streaming `POST /v1/chat/completions` through PydanticAI and the configured Ollama model; manually validated on Debian.
- [x] Add Bearer authentication to OpenAI-compatible endpoints; user manually verified unauthenticated rejection (401) and authenticated model listing.
- [x] Implement OpenAI-compatible SSE streaming using PydanticAI `Agent.run_stream()`; local validation pending.
- [x] Bound request messages and prompt context; request/session persistence and correlation remain pending.
- [x] Return bounded errors for non-streaming model failures and timeouts; streaming errors are delivered as bounded SSE error frames.
- [ ] Validate streaming chat locally on Debian with `curl -N`.
- [ ] Connect existing Open WebUI to Alice Core after reviewing and restricting the Docker bridge connectivity path.

## A3 — Memory and persistence

- [x] Define the MemoryGateway least-privilege contract and explicit identity/tenant/dataset invariants.
- [x] Add the initial immutable, typed `MemoryIdentityContext` contract; it is not yet connected to request authentication or Cognee.
- [x] Disable the legacy A1 Cognee smoke script that selected Ladybug/LanceDB and omitted explicit identity.
- [x] Inspect Cognee 1.6.11 DatasetDatabase model, lookup/provisioning path and remember/recall call paths from upstream source.
- [x] Map ordinary permanent remember/recall to minimum dataset ACLs (`write` / `read`) and exclude session/tool scopes from the initial gateway.
- [x] Document Cognee authentication fallback, API-key storage posture and explicit service identity requirements.
- [x] Define operator-controlled, idempotent bootstrap and recovery invariants for human identity, tenant, service identity, dataset and ACLs.
- [x] Specify a strictly read-only Cognee bootstrap preflight, including report states, exit codes, redaction and no-write acceptance criteria.
- [x] Define typed preflight configuration and report contracts plus JSON Schemas.
- [x] Add pure immutable Python models for preflight configuration and redacted reports (no I/O).
- [x] Add pure static configuration checks, deterministic state classification and exit-code mapping (no I/O).
- [x] Add a PostgreSQL SQLAlchemy connection guarded by a verified server-side read-only transaction.
- [x] Add effective read-only role privilege and Cognee catalog/constraint/trigger inspection.
- [x] Compare reviewed constraint types, ordered source columns, referenced tables/columns, validation state and the parent-user `ON DELETE SET NULL` action.
- [x] Require `permissions.name` to have a valid, ready, live, non-partial, non-expression unique index over the complete column.
- [x] Add scoped identity, tenant, dataset, DatasetDatabase and ACL SELECT inspection.
- [x] Add operator-only CLI, redacted JSON report and stable exit codes.
- [x] Add a pure immutable bootstrap planner with fail-closed state classification and fixed phase labels (no I/O or apply path).
- [x] Add offline unittest coverage for the pure bootstrap planner (execution status tracked separately from implementation).
- [x] Add offline unittest coverage for pure configuration, report, classification and exit-code contracts.
- [x] Run the complete offline test set on the user's development environment: 60 tests passed on 2026-12-02.
- [x] Validate both Draft 2020-12 JSON Schemas, the example configuration and the saved live preflight report on the user's development environment (2026-12-02).
- [x] Remove Pydantic field-shadow warnings while preserving the external `schema` JSON key; user reran the contract and planner-adapter suites (36 tests passed) and the live preflight without those warnings on 2026-12-02.
- [x] Run the expanded preflight-to-planner adapter suite locally: 19 tests passed on 2026-12-02.
- [x] Implement a pure read-only adapter that maps complete preflight observations into planner phase states; reject stale fingerprints and incomplete/contradictory evidence.
- [x] Add fail-closed adapter tests for fingerprint mismatch, selector/entity mismatch, missing critical checks and unknown observations.
- [x] Cross-check top-level EMPTY/PARTIAL/CONSISTENT report state against selected phase observations before planning.
- [x] Rerun the expanded 19-test preflight adapter suite after report-state consistency hardening: 19/19 passed on 2026-12-02.
- [x] Run the offline PostgreSQL catalog regression suite: 14 tests passed in the user's local environment on 2026-12-02.
- [x] Review host-specific Cognee constraint definitions and index metadata against the strict catalog contract; the live catalog checks passed on 2026-12-02.
- [x] Review the pinned Cognee 1.6.11 DatasetDatabase model and handler semantics for both graph (`neo4j` / `neo4j_community`) and vector (`pgvector` / `pgvector_shared`) storage; confirm persisted field names and provisioning side effects.
- [x] Extend preflight config, report and read-only inspection to validate both graph and vector provider/handler pairs.
- [ ] Run the full offline suite and validate the updated JSON Schemas, example config and a freshly generated report after vector-metadata hardening.
- [ ] Validate the first persisted DatasetDatabase row against both approved pairs before enabling memory operations or considering further provisioning.
- [x] Run the read-only preflight on Debian and review the redacted report: `EMPTY`, exit 2; all applicable checks passed, inspected counts were zero, and no mutations were reported.
- [x] Re-run the CLI and validate the saved report against the report JSON Schema: `EMPTY` (expected exit 2), no warnings, schema validation passed on 2026-12-02.
- [ ] Verify installed-host DatasetDatabase persistence, tenant validation, container recovery and concurrency behavior.
- [ ] SQLite schema and migrations for sessions, messages and transactional state.
- [x] Add the initial SELECT-only MemoryGateway scope validator for trusted identity, tenant membership/ownership, service least privilege, exact dataset ACL and storage metadata.
- [x] Align validator SQL identifiers and selected fields with the existing operator preflight inspection queries (source-level review only).
- [x] Add an initial trusted read-only PostgreSQL connection factory with `NullPool`, server-enforced read-only transactions, bounded timeouts, schema search-path validation and effective role privilege checks; it is not wired to chat or Cognee memory calls.
- [ ] Review the validator and connection factory against the installed Cognee 1.6.11 schema and validate them on the host before any integration.
- [ ] Implement approved, serialized and recoverable provisioning for the human tenant, Alice service identity and personal dataset (blocked pending credential policy and ORM unit-of-work verification).
- [ ] Require an explicit Cognee service-user identity on every memory operation; reject missing identity rather than falling back to Cognee's default user.
- [ ] Scope every memory operation to the selected tenant and an allowlisted dataset.
- [ ] Provision a non-superuser Alice identity with no tenant-admin capabilities and no `admin` role.
- [ ] Grant only the dataset ACL permissions required by the implemented memory operations; do not grant `share` or `delete` by default.
- [ ] Avoid `create_authorized_dataset` until its automatic `read/write/delete/share` grants and `parent_user_id` auto-sharing are explicitly handled.
- [ ] Retrieval with provenance and relevance boundaries.
- [ ] User-directed remember, correct and forget flows.
- [ ] Asynchronous memory consolidation and graceful degradation.
- [ ] No memory operation changes tool permissions.

## A4 — Tool subsystem

- [ ] Typed ToolRegistry and provenance metadata.
- [ ] Tool risk classification and explicit permission requirements.
- [ ] MCP client integration with constrained server processes.
- [ ] Direct API adapter pattern where MCP adds unnecessary complexity.
- [ ] ToolExecutor accepts only an authorized invocation.
- [ ] Timeouts, output limits, idempotency rules and bounded retries.

## A5 — Policy Gateway

- [ ] PolicyEngine independent of the LLM.
- [ ] Least-privilege grants scoped to tool/action/resource.
- [ ] Approval workflow with unique ID, expiration, exact argument binding and single use.
- [ ] Revalidate policy and arguments when consuming approval.
- [ ] Fail closed if policy or approval storage is unavailable.
- [ ] Append-only audit events with actor, tool provenance, decision and outcome.
- [ ] Explicit deny rules and protected configuration paths.
- [ ] Keep Cognee user/tenant management, capability grants and dataset ACL grant/revoke operations outside model-accessible tools.
- [ ] Enforce same-tenant recipient checks in Alice before any Cognee ACL sharing operation.

## A6 — Integration and release

- [ ] Connect existing Open WebUI to Alice Core without replacing it.
- [ ] Verify restart persistence and backup/restore procedure.
- [ ] Verify degraded behavior for unavailable Ollama, Cognee and tools.
- [ ] Verify denial, approval, expiration and replay protection.
- [ ] Document deployment, rollback, backup and operational recovery.
- [ ] Define v0.1 release checklist and known limitations.

## Validation ownership

The user runs tests and host-level validation on Debian. Repository work must not be described as tested unless the user supplies the actual results. No tests are run as part of routine GitHub edits.
