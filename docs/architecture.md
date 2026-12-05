# Architecture

## Scope

Alice v0.1 is a local-first assistant integrated with the existing Open WebUI instance. The first release is intentionally a single-host system. It does not require Kubernetes, a second Ollama instance, or a newly built web frontend.

## Logical components

### Open WebUI

Provides the browser interface, chat experience and user-facing model selection. It communicates with Alice Core through an OpenAI-compatible API. It is not a trusted execution environment for privileged tools.

### Alice Core

A FastAPI application exposing the chat API and internal service boundaries. Alice v0.1 is single-owner: its configured Bearer API key authenticates the one owner, and the server maps that credential to a fixed owner identity. Open WebUI's browser login is not forwarded as a trusted per-user identity. Alice does not accept identity, tenant, service-user or dataset selectors from HTTP request fields or model output. Multi-user sessions are deferred.

### Agent and model gateway

PydanticAI coordinates model calls and typed tool invocation. The LLM gateway talks to the existing local Ollama service using the selected agent model `gemma4:e2b-it-q4_K_M`. The model is not an authority for permissions.

### Memory gateway

Cognee provides long-term knowledge and retrieval. SQLite stores Alice-owned conversation/session state, approval state and other transactional metadata. The gateway isolates the rest of Alice from Cognee-specific APIs and schemas.

A1 pins Cognee and configures both of its model providers explicitly:
- LLM: Ollama, selected Gemma4 tag, base endpoint `http://127.0.0.1:11434` (no `/v1` suffix for Cognee's default native structured-output backend).
- Embeddings: Ollama, selected EmbeddingGemma tag, native endpoint `http://127.0.0.1:11434/api/embed`.
- Embedding dimensions: `768` is the documented native output for EmbeddingGemma 2; the existing host metadata's `embedding_length: 512` is not by itself the final API vector length. A1 measures the live `/api/embed` response and refuses ingestion on a mismatch. If the host returns a different dimension, align configuration to the measured value before using the vector store.
- Graph storage: LadybugDB 0.22.3. Vector storage: LanceDB 0.39.0 with its matching Lance/Pylance 12.0.x core. The i7-3770 lacks AVX2. The exact LanceDB 0.39.0 source has been built with the x86-64-v2 baseline and passed user-run import plus basic vector CRUD/search checks in a disposable environment. Cognee also pins the separate native `pylance==12.0.0` package; its published wheel must not be assumed safe, so build and validate the exact Pylance 12.0.0 source with the same baseline before testing Cognee. PGVector is only a contingency if either native component cannot be validated. It requires a PostgreSQL server and the pgvector extension; Alice's current relational metadata store is SQLite, so the shared-PGVector handler is not immediately available. See [LanceDB CPU compatibility investigation](lancedb-cpu-compatibility-investigation.md).
- Telemetry: `TELEMETRY_DISABLED=1`.

Cognee defaults to OpenAI if a provider is omitted; configuring both local providers prevents an accidental cloud fallback. The selected Gemma4 tag is not listed in Cognee's validated model matrix, so Cognee may emit an advisory warning and structured graph extraction must be verified on the host. This is not authorization to substitute another model.

Memory classes to support incrementally:
- conversational/episodic: events and relevant interaction context;
- semantic: durable facts and relationships;
- preferences: user-approved behavior preferences.

Memory extraction/consolidation should not block the primary chat response. A failed memory subsystem must degrade gracefully and must not silently fabricate successful writes.

**Authorization boundary:** every MemoryGateway operation must use a trusted, server-created identity context containing the explicit Cognee service-user UUID, expected tenant and allowlisted dataset. The gateway verifies active status, explicit tenant membership and active tenant selection, dataset owner/tenant and provider/handler before calling Cognee; it never accepts these identifiers from model-generated arguments and never passes `user=None`. The human owns the personal tenant; Alice's separate non-superuser service identity is a member, not owner, has no parent-user inheritance, no `admin` role and no tenant-administration capabilities. Initial dataset ACLs are limited to `read` and `write`; no `delete` or `share`. Avoid ambient tenant state unless the relevant Cognee call path is isolated and concurrency-safe.

Cognee HTTP API keys are unnecessary for the initial in-process Python integration: Alice loads the service User explicitly. If a split-process HTTP topology is introduced later, API-key hashing must be enabled (`HASH_API_KEY=true`) and the key must be handled as a secret. Never expose Cognee's optional-auth default-user fallback.

The model-facing tools must not expose Cognee user/tenant management, capability grants, ACL grants/revocation, dataset provisioning or deletion. Bootstrap is a separate operator-controlled administrative workflow, not a model tool or request-time side effect. Its idempotency, partial-failure recovery and fail-closed invariants are specified in [Cognee identity and bootstrap contract](cognee-bootstrap-contract.md). The operation contract and implementation sequence are in [MemoryGateway contract](memory-gateway-contract.md); source-level Cognee findings are in [Cognee authorization review](cognee-authorization-review.md).

### Tool subsystem

ToolRegistry describes available tools, their provenance, input schema, risk classification and required permissions. ToolExecutor invokes tools only after Policy Gateway authorization. MCP is the interoperability standard where useful; direct APIs are acceptable when they are simpler or safer.

MCP servers and their outputs are untrusted. Run integrations with constrained credentials, filesystem access, network access and process privileges. Never give a third-party MCP server general host access.

### Policy Gateway

A project-owned boundary that evaluates every tool invocation independently of model intent. It checks identity, tool, arguments, resource scope, risk class and current policy. It owns approval creation/consumption and audit events.

## Request flow

1. The single owner accesses Open WebUI; Open WebUI sends a chat request to Alice Core using its configured Alice Bearer credential.
2. Alice Core validates the Bearer credential and binds the request to the server-configured owner identity; no client-supplied identity fields are trusted.
3. PydanticAI runs the agent using the configured Ollama model.
4. A proposed tool call is normalized and sent to Policy Gateway.
5. Policy either denies it, authorizes it under a pre-existing grant, or creates an approval request.
6. Only an authorized invocation reaches ToolExecutor.
7. The result is treated as untrusted tool output and returned to the agent as data.
8. Alice records the conversation and audit events. Long-term memory processing may happen asynchronously.

## Internal interfaces

Keep these boundaries explicit even if early implementations are small:

- `LLMGateway`: model requests, streaming and provider health.
- `MemoryGateway`: the sole application boundary for bounded ingest/retrieval. Provisioning is a separate operator-controlled process; consolidation and correction/deletion remain unavailable until separately designed and audited.
- `ToolRegistry`: discover and describe tools and provenance.
- `ToolExecutor`: execute an already-authorized invocation.
- `PolicyEngine`: evaluate a proposed operation.
- `ApprovalManager`: create, inspect, approve, reject, expire and consume approvals.
- `AuditLogger`: append structured security and execution events.

## API direction

OpenAI-compatible endpoints for Open WebUI:
- `GET /v1/models`
- `POST /v1/chat/completions` (streaming and non-streaming)

Internal API areas, to be added only when needed:
- `/api/v1/sessions`
- `/api/v1/memory`
- `/api/v1/tools`
- `/api/v1/approvals`
- `/api/v1/health`

## Persistence and deployment

Keep source code separate from persistent data. The proposed host data root is `/srv/docker/alice/`, subject to a read-only inspection of the existing host before creating it. Do not assume Docker network names, container DNS names, volume ownership or Ollama reachability; verify these on Debian before writing deployment configuration.

SQLite is the initial transactional store for Alice-owned sessions and approvals and is also the documented relational store for Cognee in this project configuration. Cognee graph storage targets LadybugDB 0.22.3 and vector storage targets LanceDB 0.39.0, subject to the documented CPU-compatible build and user-run validation. PGVector is a contingency, not the selected backend; it would require a PostgreSQL server with the required extension and privileges. Do not add another database service unless the LanceDB path fails and the user approves the infrastructure change.

## Failure behavior

- Ollama unavailable: return a clear service-unavailable response; do not claim completion.
- Cognee unavailable: allow chat to continue where safe, mark memory operations unavailable and log the failure.
- Tool unavailable: return a bounded error; never retry a non-idempotent action blindly.
- Policy unavailable: fail closed for tool execution.
- Approval unavailable or expired: do not execute the operation.
