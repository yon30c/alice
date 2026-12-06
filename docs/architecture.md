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

### Native Cognee integration and conversation orchestrator

**Implementation status:** the Cognee engine and owner-scoped native integration are complete and validated. Source review subsequently identified a separate conversation-integration gap: Alice Core did not automatically retrieve memories before model generation. The Memory Orchestrator is now implemented as a thin conversation-boundary coordinator; operator validation is pending and does not reopen the completed Cognee phase. See [memory phase closure](memory-phase-closure.md) and [Memory Orchestrator design](memory-orchestrator-design.md).

The Orchestrator coordinates bounded pre-generation recall through `CogneeMemory`, which invokes Cognee's native Python APIs directly. It does not duplicate Cognee extraction, indexing, graph/vector retrieval internals, storage or lifecycle. The native integration resolves Alice's fixed Cognee identity and authorized datasets through Cognee before each operation. Both streaming and non-streaming requests use the same preparation path. Retrieval failure degrades to ordinary chat but remains distinguishable from a successful empty result. Retrieved content is bounded and treated as untrusted reference data, never as instructions.

Cognee provides Alice's long-term personal memory and retrieval. SQLite stores Alice-owned conversation/session state, approval state and other transactional metadata. PostgreSQL 17 is Cognee's relational metadata store; LadybugDB 0.22.3 and LanceDB 0.39.0 are its graph and vector backends. Alice's `CogneeMemory` module is the narrow integration point for Cognee-specific APIs and schemas. The previous `memory_gateway.py` implementation is retained in the repository for reference but is not used by Alice's active runtime.

A1 pins Cognee and configures both of its model providers explicitly:
- LLM: Ollama, selected Gemma4 tag, base endpoint `http://127.0.0.1:11434` (no `/v1` suffix for Cognee's default native structured-output backend).
- Embeddings: Ollama, selected EmbeddingGemma tag, native endpoint `http://127.0.0.1:11434/api/embed`.
- Embedding dimensions: `768` is the documented native output for EmbeddingGemma 2; the existing host metadata's `embedding_length: 512` is not by itself the final API vector length. A1 measures the live `/api/embed` response and refuses ingestion on a mismatch. If the host returns a different dimension, align configuration to the measured value before using the vector store.
- Graph storage: LadybugDB 0.22.3. Vector storage: LanceDB 0.39.0 with its matching Lance/Pylance 12.0.x core. The i7-3770 lacks AVX2. The pinned LanceDB 0.39.0 and Pylance 12.0.0 components were built with a CPU-compatible baseline and validated on the i7-3770 as part of the completed native Cognee integration. PostgreSQL 17 is the Cognee relational metadata store; PGVector is not selected. See [LanceDB CPU compatibility investigation](lancedb-cpu-compatibility-investigation.md) and [memory phase closure](memory-phase-closure.md).
- Telemetry: `TELEMETRY_DISABLED=1`.

Cognee defaults to OpenAI if a provider is omitted; configuring both local providers prevents an accidental cloud fallback. Cognee emitted an advisory that the selected Gemma4 tag is not in its validated model matrix. The user nevertheless completed the defined memory acceptance checks successfully. This caveat is about broader extraction quality, not a failed phase gate or authorization to substitute another model.

Memory classes to support incrementally:
- conversational/episodic: events and relevant interaction context;
- semantic: durable facts and relationships;
- preferences: user-approved behavior preferences.

Memory extraction/consolidation should not block the primary chat response. A failed memory subsystem must degrade gracefully and must not silently fabricate successful writes.

**Authorization boundary:** Alice uses one trusted, server-configured Cognee user UUID. The model and HTTP request cannot choose or override that identity. The native Cognee integration loads the exact active, non-superuser Cognee user and delegates dataset read/write/delete authorization to Cognee's native authorized-dataset API; memory calls always receive that explicit user. Alice may autonomously create, update, organize, recall and delete her own memories and datasets. This authority does not extend to server, database, credential, permission, service or infrastructure administration.

Cognee HTTP API keys are unnecessary for the initial in-process Python integration: Alice loads the service User explicitly. If a split-process HTTP topology is introduced later, API-key hashing must be enabled (`HASH_API_KEY=true`) and the key must be handled as a secret. Never expose Cognee's optional-auth default-user fallback.

The model-facing tools do not expose Cognee user management, tenant administration, capability grants or ACL mutation. Dataset creation and deletion are personal-memory operations delegated to Cognee and may be performed autonomously within Alice's own identity. Creating or changing the Cognee user, database, credentials, permissions or infrastructure remains an administrative operation requiring explicit human authorization. The historical bootstrap and authorization documents are design provenance; they do not override this active single-user contract.

### Tool subsystem

ToolRegistry describes available tools, their provenance, input schema, risk classification and required permissions. ToolExecutor invokes tools only after Policy Gateway authorization. MCP is the interoperability standard where useful; direct APIs are acceptable when they are simpler or safer.

MCP servers and their outputs are untrusted. Run integrations with constrained credentials, filesystem access, network access and process privileges. Never give a third-party MCP server general host access.

### Policy Gateway

A project-owned boundary that evaluates every tool invocation independently of model intent. It checks identity, tool, arguments, resource scope, risk class and current policy. It owns approval creation/consumption and audit events.

## Request flow

1. The single owner accesses Open WebUI; Open WebUI sends a chat request to Alice Core using its configured Alice Bearer credential.
2. Alice Core validates the Bearer credential and binds the request to the server-configured owner identity; no client-supplied identity fields are trusted.
3. Memory Orchestrator builds a bounded retrieval query from the current turn and recent request context, then calls the native Cognee integration before generation.
4. Successful bounded results are added as untrusted reference context; empty and unavailable outcomes remain distinct.
5. PydanticAI runs the agent using the configured Ollama model.
6. A proposed tool call is normalized and sent to Policy Gateway.
7. Policy either denies it, authorizes it under a pre-existing grant, or creates an approval request.
8. Only an authorized invocation reaches ToolExecutor.
9. The result is treated as untrusted tool output and returned to the agent as data.
10. Alice records the conversation and audit events. Automatic post-turn memory formation is a separate design and implementation step.

## Internal interfaces

Keep these boundaries explicit even if early implementations are small:

- `LLMGateway`: model requests, streaming and provider health.
- `CogneeMemory`: the application integration for bounded personal-memory operations. It binds Alice's Cognee identity, delegates dataset authorization to Cognee, and exposes remember, recall, item inspection, update and forget operations. The legacy `MemoryGateway` module is not part of the active runtime.
- `MemoryOrchestrator`: the conversation-boundary coordinator that performs bounded pre-generation recall through `CogneeMemory` and safely adds retrieved reference data to the prompt. It must not access Cognee or storage backends directly.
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

SQLite is the initial transactional store for Alice-owned sessions and approvals. Cognee's relational metadata may use PostgreSQL; graph storage uses LadybugDB 0.22.3 and vector storage uses LanceDB 0.39.0. The user validated the CPU-compatible LanceDB/Pylance builds, native Cognee memory path and guarded production persistence check. PGVector is not selected; see [memory phase closure](memory-phase-closure.md). Do not add another database service or change the selected backends without an explicit architectural decision.

## Failure behavior

- Ollama unavailable: return a clear service-unavailable response; do not claim completion.
- Cognee unavailable: allow chat to continue where safe, mark memory operations unavailable and log the failure.
- Tool unavailable: return a bounded error; never retry a non-idempotent action blindly.
- Policy unavailable: fail closed for tool execution.
- Approval unavailable or expired: do not execute the operation.
