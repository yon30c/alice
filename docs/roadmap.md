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

- [x] Resolve the pinned local inference and Cognee dependencies for Python 3.13.5.
- [x] Verify the PydanticAI/Ollama chat path on Debian through Alice Core.
- [x] Configure Cognee's LLM and embedding providers to use the existing local Ollama service.
- [x] Validate the i7-3770-compatible LanceDB 0.39.0 and Pylance 12.0.0 builds.
- [x] Validate native Cognee configuration with LadybugDB 0.22.3 and LanceDB 0.39.0.
- [x] Complete disposable native Cognee and MemoryGateway remember, recall, update, forget and dataset-cleanup checks.

**Final memory stack:** Cognee 1.6.11, PostgreSQL 17 for relational metadata, LadybugDB 0.22.3 for graph storage, and LanceDB 0.39.0 for vector storage. Neo4j and PGVector are not selected backends. The 2026-12-02 Neo4j/PGVector and AVX2-blocked-Lance checkpoint below earlier in the project history is superseded by the successful CPU-compatible build and final production validation. See [memory phase closure](memory-phase-closure.md).

## A2 — Alice Core

- [x] Add FastAPI application and `/health` liveness endpoint; manually validated on Debian.
- [x] Add OpenAI-compatible `GET /v1/models` for the fixed `alice-local` model ID.
- [x] Add non-streaming `POST /v1/chat/completions` through PydanticAI and the configured Ollama model; manually validated on Debian.
- [x] Add Bearer authentication to OpenAI-compatible endpoints; user manually verified unauthenticated rejection (401) and authenticated model listing.
- [x] Implement OpenAI-compatible SSE streaming using PydanticAI `Agent.run_stream()`; local validation pending.
- [x] Bound request messages and prompt context; request/session persistence and correlation remain pending.
- [x] Return bounded errors for non-streaming model failures and timeouts; streaming errors are delivered as bounded SSE error frames.
- [ ] Validate streaming chat locally on Debian with `curl -N`.
- [x] Connect existing Open WebUI to Alice Core through the restricted Docker bridge; the operator confirmed a successful conversation on Debian.

## A3 — Long-term memory

**Status: COMPLETED.**

- [x] Select and pin Cognee 1.6.11 with PostgreSQL 17 relational metadata, LadybugDB 0.22.3 graph storage and LanceDB 0.39.0 vector storage.
- [x] Validate CPU-compatible LanceDB/Pylance builds on the target i7-3770.
- [x] Implement the single-user MemoryGateway using Cognee's public APIs and native authorization.
- [x] Bind every operation to Alice's explicit, configured, non-privileged Cognee identity; prohibit default-user fallback.
- [x] Implement bounded remember, recall, dataset listing, source-item listing/reading, update, exact-item forget and dataset forget.
- [x] Keep memory-content autonomy separate from server, database, credential, permission and infrastructure administration.
- [x] Enforce local-only model providers, disabled Cognee telemetry/search-history logging and read-only startup configuration checks.
- [x] Pass the targeted Gateway/configuration unit suite: 24 tests.
- [x] Pass disposable native Cognee and MemoryGateway integration checks, including incremental update, full rebuild, controlled failure/retry behavior and exact cleanup.
- [x] Provision and verify the production Cognee identity.
- [x] Pass the guarded production memory/persistence smoke across two fresh Python processes, including persistence, graph recall, update, forget and exact temporary-dataset cleanup.
- [x] Confirm the deployed Alice systemd service loads the same configured Cognee identity and native memory configuration.

**Exit result:** all tests and runtime checks executed for the memory phase passed. The implementation and guarded production persistence validation are complete. No memory-phase test rerun, additional audit, backend substitution or feature expansion is planned. See [memory phase closure](memory-phase-closure.md), [MemoryGateway contract](memory-gateway-contract.md), and [production memory smoke](cognee-production-memory-smoke.md).

## A3.1 — Session and transactional persistence (separate scope)

- [ ] SQLite schema and migrations for sessions, messages and transactional state.

This remaining session-state item is not an open task in the completed Cognee long-term-memory phase.

## A3.2 — Conversation memory orchestration (new scope)

**Status: M0 IMPLEMENTATION COMMITTED; operator validation pending.** The Cognee memory engine and Gateway remain complete. The newly identified gap is that Alice Core does not automatically retrieve relevant memories before invoking the agent.

- [x] Inspect both streaming and non-streaming chat paths and confirm the missing pre-generation retrieval stage.
- [x] Define the Memory Orchestrator boundary, failure behavior, bounded context rules and streaming parity.
- [x] Implement a shared pre-generation retrieval path through MemoryGateway.
- [x] Add bounded, untrusted memory-context injection to the agent prompt.
- [x] Add sanitized retrieval outcome diagnostics without logging memory or prompt content.
- [x] Add focused unit tests and source-level streaming/non-streaming wiring checks; full endpoint behavior coverage remains pending.
- [ ] Validate the behavior on Debian; the user runs host tests.

See [Memory Orchestrator design](memory-orchestrator-design.md). This work integrates the completed memory system; it does not reopen or replace the Cognee implementation phase.

## A3.3 — Model-directed memory lifecycle

**Status: IMPLEMENTATION COMMITTED; operator validation pending.**

- [x] Confirm that all personal-memory operations are already exposed as model-invoked PydanticAI tools.
- [x] Explicitly assign semantic decisions about remembering, updating, retaining and forgetting to the model.
- [x] Clarify durable-value guidance, explicit user intent, duplicate avoidance and correction/forgetting workflows in agent instructions.
- [x] Improve memory-tool descriptions so the model uses exact item and dataset references and inspects existing items before mutation.
- [x] Document that no application-side candidate extractor or automatic post-turn memory capture is permitted.
- [ ] Validate model decisions through conversational scenarios on Debian, including remember, no-op, duplicate avoidance, correction and explicit forgetting.

The model owns memory-content decisions. Memory tools execute those decisions; MemoryGateway enforces technical ownership and bounds; Cognee stores and retrieves; the Memory Orchestrator only performs pre-generation recall. Ordinary personal-memory operations remain autonomous and do not require administrative approval. Server, database, credential, permission and infrastructure operations remain operator-controlled.

- [x] Add sanitized start/completion diagnostics around every registered memory tool, including operation correlation ID, outcome and duration without logging arguments or memory content.
- [ ] Validate tool invocation and stored/error outcomes in the Debian journal using controlled conversational scenarios.

See [Memory Orchestrator design](memory-orchestrator-design.md), section 8.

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
