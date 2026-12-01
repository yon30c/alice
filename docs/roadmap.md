# Roadmap

## A0 — Foundation

- [x] Initialize repository on `main`.
- [x] Record v0.1 architecture and fixed technology choices.
- [x] Establish security principles and configuration baselines.
- [ ] Add application package and dependency lockfile after A1 compatibility decisions.
- [ ] Add deployment configuration only after inspecting the Debian host's existing Docker networks and service configuration.

**Exit criteria:** the design, scope, decisions and safety boundaries are documented without changing the user's server.

## A1 — Local integration proof

- [ ] Install/use `uv` for isolated Python environment and dependency management.
- [ ] Verify current compatible PydanticAI and Cognee releases and pin exact versions.
- [ ] Configure PydanticAI to call the existing Ollama instance with `gemma4:e2b-it-q4_K_M`.
- [ ] Verify a real PydanticAI tool execution cycle (not merely model-generated tool-call JSON).
- [ ] Configure Cognee explicitly for local Ollama inference and `embeddinggemma-2:740m-q8_0`.
- [ ] Verify embedding dimension (512) and local persistence/retrieval.
- [ ] Inspect outbound network behavior and disable cloud providers/telemetry where supported.
- [ ] Document exact environment variables and storage dependencies.

**Constraints:** do not download or compare other models; do not alter the existing Ollama service or models; do not change other Docker services.

## A2 — Alice Core

- [ ] FastAPI application and health endpoint.
- [ ] OpenAI-compatible `GET /v1/models`.
- [ ] `POST /v1/chat/completions` with streaming and non-streaming behavior.
- [ ] Request/session correlation and bounded context handling.
- [ ] Clear errors and timeouts for unavailable dependencies.

## A3 — Memory and persistence

- [ ] SQLite schema and migrations for sessions, messages and transactional state.
- [ ] MemoryGateway implementation backed by Cognee.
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

## A6 — Integration and release

- [ ] Connect existing Open WebUI to Alice Core without replacing it.
- [ ] Verify restart persistence and backup/restore procedure.
- [ ] Verify degraded behavior for unavailable Ollama, Cognee and tools.
- [ ] Verify denial, approval, expiration and replay protection.
- [ ] Document deployment, rollback, backup and operational recovery.
- [ ] Define v0.1 release checklist and known limitations.

## Validation ownership

The user runs tests and host-level validation on Debian. Repository work must not be described as tested unless the user supplies the actual results. No tests are run as part of routine GitHub edits.
