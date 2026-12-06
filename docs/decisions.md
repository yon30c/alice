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

**Decision:** keep Mem0's change history in a local SQLite file at `/srv/alice/mem0/history.db`.

**Reason:** it is part of Mem0 OSS and does not justify a second storage abstraction.

**Constraint:** include it in backups; it contains change history and stored conversation messages.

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
