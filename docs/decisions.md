# Architecture decisions

## ADR-001 — Reuse existing services

**Decision:** use the existing Open WebUI, FastAPI, PydanticAI, Ollama and PostgreSQL services.

**Reason:** avoid duplicate infrastructure and unnecessary operational work.

## ADR-002 — Direct Mem0 integration

**Decision:** use Mem0 OSS 2.2.1 directly inside Alice through one shared `AsyncMemory` instance.

**Reason:** Mem0 provides the required memory operations without a separate server or a project-owned gateway.

**Constraints:** no Memory Gateway, custom memory orchestrator, graph database or second vector database. Add an abstraction only if real use demonstrates a concrete need.

## ADR-003 — Local model providers

**Decision:** use Ollama for both Mem0's LLM and embedding provider. The current memory LLM is configured as `mimo-v2.6:latest`; the embedder is `embeddinggemma-2:740m-q8_0`.

**Reason:** keep inference and embeddings on the local server.

**Constraints:** model compatibility and quality comparisons are deferred until user-run server tests. Do not download, replace or remove models during repository implementation. Alice checks that the embedding model is installed before initializing Mem0 to prevent implicit pulls.

## ADR-004 — PostgreSQL + pgvector

**Decision:** use the existing PostgreSQL 17 service with pgvector as Mem0's vector store. Configure 768 dimensions in both the embedder and vector store.

**Reason:** reuse the existing database service and match EmbeddingGemma 2's output dimension.

**Constraints:** use a dedicated database and non-superuser role. No new PostgreSQL server. No Neo4j, LadybugDB or LanceDB.

## ADR-005 — Local SQLite history

**Decision:** keep Mem0's operation/history records in a local SQLite file at `/srv/alice/mem0/history.db`.

**Reason:** it is part of Mem0 OSS and does not justify a second storage abstraction.

**Constraint:** this file is not Alice's canonical conversation transcript store. Protect it as private Mem0 data and include it in backups.

## ADR-006 — Memory autonomy boundary

**Decision:** Alice may create, search, list, update and delete her own memories, including clearing her own memory when explicitly requested.

**Reason:** Alice owns her personal memory; ordinary memory management should not require separate operator approval.

**Constraint:** this does not grant general administration of Debian, unrelated databases, credentials, services or infrastructure.

## ADR-007 — Telemetry and model downloads

**Decision:** Mem0 telemetry is permanently disabled with `MEM0_TELEMETRY=false` before importing Mem0. The embedding model must be present locally before initialization.

**Reason:** keep memory processing local and prevent implicit external model downloads.

## ADR-008 — Validation ownership

**Decision:** the user performs tests and host-level validation on Debian. Repository changes are not described as tested until actual output is supplied.

**Reason:** the target server is the source of truth for runtime compatibility and persistence.

## ADR-009 — Alice-owned conversation context (design direction)

**Status:** design direction documented; implementation and several contract details remain pending.

**Decision direction:** Alice will own canonical conversation transcripts and progressive summaries independently of Open WebUI. Open WebUI and the planned `alice-desktop` client will use the existing authenticated `POST /v1/chat/completions` endpoint.

**Principles:**
- Keep full original messages persistent and immutable; summaries are versioned derivatives, not replacements.
- Keep conversation transcripts and summaries separate from Mem0 personal memories.
- Trigger incremental summaries by context/token threshold, not by a fixed message count or every turn.
- Preserve a tunable window of recent complete turns. An initial 4,000–6,000-token target is provisional and requires measurement with the selected local model and RTX 3060.
- Track summary version and `covers_through_sequence`; make updates idempotent and concurrency-safe.
- Initially retrieve older exact transcript details with PostgreSQL full-text search. Defer semantic transcript indexing until demonstrated necessary.
- Keep persistent data on disk/database. VRAM and model KV cache are inference optimizations, not durable memory.

**Still undecided:** create-versus-continue semantics for `conversation_id`, Open WebUI identifier/deduplication adaptation, cross-conversation retrieval policy, inactivity lifecycle, and PostgreSQL database/schema/role isolation. These must be resolved before implementing the conversation API and schema.

**Reference:** [Conversation history and progressive context](conversation-context.md).
