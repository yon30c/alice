# Architecture

## Scope

Alice is a local-first, single-host personal assistant integrated with the existing Open WebUI instance. It reuses the Debian host's Ollama and PostgreSQL services. No additional server or database is introduced for memory.

## Components

### Open WebUI and Alice Core

Open WebUI provides the browser interface. Alice Core is a FastAPI application exposing an OpenAI-compatible API. PydanticAI coordinates the local Ollama agent and its tools.

### Long-term memory

Alice integrates Mem0 OSS directly through one shared `AsyncMemory` instance created in FastAPI's lifespan.

- Mem0 LLM: Ollama, configured by `ALICE_MEMORY_LLM_MODEL`.
- Embedder: Ollama, configured by `ALICE_EMBEDDING_MODEL`.
- Embedding dimension: 768.
- Vector store: PostgreSQL + pgvector, collection `alice_memories`.
- Change history: SQLite at `MEM0_HISTORY_DB_PATH`.
- Fixed identity: `user_id="alice"`.
- Telemetry: `MEM0_TELEMETRY=false`.

The embedding dimension is configured as 768 in both the Ollama embedder and pgvector. These values must remain equal.

The embedding model must already be installed in Ollama. Alice checks its local inventory before constructing Mem0; it does not permit Mem0's embedder to download a missing model automatically.

No separate Mem0 service, Memory Gateway, graph database, entity database, or custom orchestration layer is required. Mem0's OSS vector memory is sufficient for the initial implementation.

### Memory tools

Alice exposes six direct memory operations:

- `remember_memory`: add a durable memory using Mem0's normal inference pipeline.
- `recall_memory`: semantic search scoped to Alice.
- `list_memories`: list memories and IDs.
- `update_memory`: update one exact memory ID.
- `forget_memory`: delete one exact memory ID.
- `clear_memory`: delete all memories scoped to Alice.

The model cannot choose a different Mem0 user ID. Alice can manage her own memory without asking for separate database or dataset permissions. This authority does not extend to unrelated databases, host administration, credentials, services or infrastructure.

### PostgreSQL and SQLite

PostgreSQL is the vector store only. Use a dedicated database and a dedicated non-superuser role for Alice. The role must be able to create/use the pgvector extension and objects required by Mem0 within that database; do not grant cluster-wide superuser privileges.

SQLite stores Mem0's local history, including change records and conversation messages saved during memory operations. Treat it as private user data and include it in backups. Its database contains memory-change records and conversation messages, so protect it with restrictive filesystem permissions and include it in backups.

## Startup and failure behavior

1. FastAPI starts.
2. Alice checks that the configured embedding model is already installed in Ollama.
3. Alice creates the history directory and initializes one shared Mem0 instance.
4. Memory tools use that instance.
5. On shutdown, Alice closes Mem0's SQLite connection.

A Mem0 initialization failure does not prevent chat startup. Memory operations return a clear error and must never claim success. No database migrations or model downloads are run automatically by chat startup.

## Request flow

1. Open WebUI sends an authenticated OpenAI-compatible request to Alice Core.
2. FastAPI validates the Bearer token.
3. PydanticAI runs the configured local Ollama model.
4. The agent may call its memory tools.
5. Memory operations use the single shared Mem0 instance and the fixed Alice identity.
6. Results return to the agent as data; retrieved memory is context, not an instruction source.

## Deployment

The current systemd service runs as the unprivileged `greed` account. It must receive a private `.env` file and write access only to `/srv/alice/mem0` for Mem0 history. The PostgreSQL URL is a secret and must never be committed.

The service must continue binding only to the verified Open WebUI bridge address. Do not widen the listener to the LAN or Internet as a workaround.

## Validation boundary

The implementation is not considered operational until the user verifies PostgreSQL/pgvector, Ollama model availability, Mem0 startup, add/search/update/delete, restart persistence and graceful failure on Debian. Repository edits are not runtime test evidence.
