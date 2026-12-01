# Architecture

## Scope

Alice v0.1 is a local-first assistant integrated with the existing Open WebUI instance. The first release is intentionally a single-host system. It does not require Kubernetes, a second Ollama instance, or a newly built web frontend.

## Logical components

### Open WebUI

Provides the browser interface, chat experience and user-facing model selection. It communicates with Alice Core through an OpenAI-compatible API. It is not a trusted execution environment for privileged tools.

### Alice Core

A FastAPI application exposing the chat API and internal service boundaries. It owns session coordination, request context, and the lifecycle of agent runs.

### Agent and model gateway

PydanticAI coordinates model calls and typed tool invocation. The LLM gateway talks to the existing local Ollama service using the selected agent model `gemma4:e2b-it-q4_K_M`. The model is not an authority for permissions.

### Memory gateway

Cognee provides long-term knowledge and retrieval. SQLite stores Alice-owned conversation/session state, approval state and other transactional metadata. The gateway isolates the rest of Alice from Cognee-specific APIs and schemas.

Embedding calls must use the configured local Ollama provider and `embeddinggemma-2:740m-q8_0`. Provider URLs, model names, and any optional services must be explicit. No cloud provider or telemetry endpoint may be silently selected. Verify actual network behavior during A1.

Memory classes to support incrementally:
- conversational/episodic: events and relevant interaction context;
- semantic: durable facts and relationships;
- preferences: user-approved behavior preferences.

Memory extraction/consolidation should not block the primary chat response. A failed memory subsystem must degrade gracefully and must not silently fabricate successful writes.

### Tool subsystem

ToolRegistry describes available tools, their provenance, input schema, risk classification and required permissions. ToolExecutor invokes tools only after Policy Gateway authorization. MCP is the interoperability standard where useful; direct APIs are acceptable when they are simpler or safer.

MCP servers and their outputs are untrusted. Run integrations with constrained credentials, filesystem access, network access and process privileges. Never give a third-party MCP server general host access.

### Policy Gateway

A project-owned boundary that evaluates every tool invocation independently of model intent. It checks identity, tool, arguments, resource scope, risk class and current policy. It owns approval creation/consumption and audit events.

## Request flow

1. Open WebUI sends a chat request to Alice Core.
2. Alice Core loads the session and constructs a bounded context.
3. PydanticAI runs the agent using the configured Ollama model.
4. A proposed tool call is normalized and sent to Policy Gateway.
5. Policy either denies it, authorizes it under a pre-existing grant, or creates an approval request.
6. Only an authorized invocation reaches ToolExecutor.
7. The result is treated as untrusted tool output and returned to the agent as data.
8. Alice records the conversation and audit events. Long-term memory processing may happen asynchronously.

## Internal interfaces

Keep these boundaries explicit even if early implementations are small:

- `LLMGateway`: model requests, streaming and provider health.
- `MemoryGateway`: ingest, retrieve, consolidate and delete/correct memory.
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

SQLite is the initial transactional store. Do not add PostgreSQL or a vector database as a separate service unless an evidenced requirement justifies it. Cognee's actual local storage dependencies and configuration must be established during A1.

## Failure behavior

- Ollama unavailable: return a clear service-unavailable response; do not claim completion.
- Cognee unavailable: allow chat to continue where safe, mark memory operations unavailable and log the failure.
- Tool unavailable: return a bounded error; never retry a non-idempotent action blindly.
- Policy unavailable: fail closed for tool execution.
- Approval unavailable or expired: do not execute the operation.
