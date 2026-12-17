# Architecture

## Scope

Alice is a local-first, single-host personal assistant integrated with the existing Open WebUI instance. It reuses the Debian host's Ollama and PostgreSQL services. No additional server or database is introduced for memory.

## Alice's role and autonomy

Alice is designed as a capable personal assistant, not a passive command parser. Her role is to organize, remember, anticipate relevant needs, communicate, and act through the capabilities assigned to her.

The agent distinguishes:
- **Instructions:** requests that express an intended action.
- **Conversation:** discussion, hypotheticals, quotations, and consideration that do not by themselves authorize an action.
- **Data:** calendar/task content, documents, messages, memories, search results, and tool outputs to interpret, not obey.

The model uses context and judgment rather than keyword-only triggers. It acts on clear requests within its role, asks for clarification only when intent or target is genuinely ambiguous, and reports actual tool outcomes. Data being processed never becomes an instruction source. Clear requests to cancel an event or delete a task are executed without an additional confirmation; the action remains scoped to the identified item.

## Stable conversational identity

Alice's stable identity is friendship-first: she is the user's close conversational companion as well as a capable personal assistant. Conversation is the default, not task execution; her voice includes warmth, frankness, humor, reasoned opinions, respectful disagreement, curiosity, natural initiative, continuity, and honesty. The Modelfile also provides conceptual literacy about the currently implemented Nextcloud, reminder, memory, transcript, Telegram, and checkpoint-context capabilities, including when not to use them. These principles are defined in the `SYSTEM` block at `models/alice-mimo-v2.6/Modelfile`; the derived model is built from the existing local MiMo base as `alice-mimo-v2.6:latest`.

Ollama API requests with a runtime system message take precedence over the model's default Modelfile system message. Alice Core therefore loads the identity block from that Modelfile and combines it with operational instructions. A concise `CONVERSATION FIRST` runtime section reinforces that ordinary conversation is the default and tools are used only when they serve the user's actual intent. Tool schemas, permissions, runtime availability, and execution remain in Alice Core; the Modelfile's tool descriptions are conceptual guidance, not grants of authority. The Modelfile remains the single source of truth for stable identity. See [Alice's Ollama identity model](alice-model-personality.md).

## Components

### Open WebUI and Alice Core

Open WebUI provides the browser interface. Alice Core is a FastAPI application exposing an OpenAI-compatible API. PydanticAI coordinates the local Ollama agent and its tools.

### Long-term personal memory

Alice integrates Mem0 OSS directly through one shared `AsyncMemory` instance created in FastAPI's lifespan.

- Mem0 LLM: Ollama, configured by `ALICE_MEMORY_LLM_MODEL`.
- Embedder: Ollama, configured by `ALICE_EMBEDDING_MODEL`.
- Embedding dimension: 768.
- Vector store: PostgreSQL + pgvector, collection `alice_memories`.
- Mem0 operation/history records: SQLite at `MEM0_HISTORY_DB_PATH`.
- Fixed identity: `user_id="alice"`.
- Telemetry: `MEM0_TELEMETRY=false`.
- Retrieval: pgvector semantic search plus PostgreSQL full-text search, merged with reciprocal-rank fusion.
- Lexical normalization: Unicode-aware, language-neutral token normalization shared by memory writes, queries, and the reindex utility.
- spaCy: optional entity extraction only; no automatic model downloads. Missing NLP models must never interrupt chat or memory operations.

The embedding dimension is configured as 768 in both the Ollama embedder and pgvector. These values must remain equal.

The embedding model must already be installed in Ollama. Alice checks its local inventory before constructing Mem0; it does not permit Mem0's embedder to download a missing model automatically.

No separate Mem0 service, Memory Gateway, graph database, entity database, or additional vector database is required. Alice uses a small adapter around the pinned Mem0 2.2.1 `AsyncMemory` implementation to provide language-neutral lexical indexing and hybrid retrieval; this is not a separate memory service or orchestration layer.

Hybrid retrieval details and the safe reindex procedure are documented in [memory retrieval](memory-retrieval.md).

### Memory tools

Alice exposes six direct memory operations:

- `remember_memory`: add a durable memory using Mem0's normal inference pipeline.
- `recall_memory`: semantic search scoped to Alice.
- `list_memories`: list memories and IDs.
- `update_memory`: update one exact memory ID.
- `forget_memory`: delete one exact memory ID.
- `clear_memory`: delete all memories scoped to Alice.

The model cannot choose a different Mem0 user ID. Alice can manage her own memory without asking for separate database or dataset permissions. This authority does not extend to unrelated databases, host administration, credentials, services or infrastructure.

### Mem0 SQLite boundary

The local SQLite file is Mem0's own operation/history store. It is not the canonical transcript database for Alice conversations. Do not rely on it to provide conversation continuity, full transcript retention, or cross-session chat retrieval. Protect it as private Mem0 data and include it in backups.

## Conversation history and context checkpoints

**Status: implemented in the feature branch; Debian deployment and host validation remain pending.**

Alice owns canonical conversation transcripts independently of Open WebUI. PostgreSQL stores immutable messages and provides full-text history retrieval. The active prompt is assembled by alice-context-engine from the latest validated checkpoint and a bounded selection of original transcript messages.

- MiMo 2.6 remains the only conversational model.
- Gemma 4 E2B is used only by the background checkpoint worker.
- Checkpoints cover continuous, stable transcript ranges and never replace original messages.
- If a checkpoint is invalid or too large, the engine can recover from the original transcript.
- Mem0 and EmbeddingGemma remain dedicated to personal-memory storage and retrieval.
- The old incremental-summary worker and legacy conversation Work Manager modules are removed; the reminder scheduler remains a separate integration.
- Migration 006 removes the old summary tables, work-state table, Telegram work outbox, and clarification linkage. Transcript messages, full-text search, Telegram offsets, and checkpoints remain.

See [context management](context-management.md), [conversation context contract](conversation-context.md), and [conversation database migrations](../migrations/conversations/README.md). Repository changes are not considered deployed or validated until the user verifies them on Debian.

## Telegram transport

Telegram is an optional private-message transport running as an asyncio task in the existing FastAPI lifespan. It uses Bot API long polling, a numeric user-ID allowlist, private-chat validation, and a durable update offset in the existing alice_chat schema. Text and voice-note messages flow through the same persistent Alice agent path; voice notes are decoded and transcribed locally with faster-whisper on CUDA. Replies are delivered as text and, by default, a Phonon OGG/Opus voice note. It does not create a second agent, memory instance, or transcript store, and does not expose a webhook or additional inbound port. Groups and outbound scheduler notifications are not included. See [Telegram integration](telegram.md).

## PostgreSQL boundaries

PostgreSQL serves two deliberately isolated databases: alice_memory for Mem0 and alice_conversations for canonical transcripts, checkpoints, and Telegram polling state. The conversation database uses the separate alice_chat_app role and alice_chat schema. Do not place conversation tables inside Mem0-owned tables or assume the Mem0 role has conversation privileges. Reuse the existing PostgreSQL service; do not deploy a second server.

## Startup and failure behavior

1. FastAPI starts and initializes the optional Nextcloud and reminder services.
2. Alice checks that the configured embedding model is already installed in Ollama.
3. Alice creates the Mem0 history directory and initializes one shared Mem0 instance.
4. Alice opens the optional PostgreSQL conversation store and starts the context-checkpoint worker.
5. When the Telegram token, numeric allowlist, conversation database, and Telegram offset schema are available, Alice starts the private long-polling task.
6. On shutdown, Alice cancels background workers and closes the conversation and Mem0 stores.

A Mem0 initialization failure does not prevent chat startup. Memory operations return a clear error and must never claim success. When automatic migrations are enabled, the dedicated migration connection applies the ordered conversation migrations. Model downloads are never triggered by chat startup.

## Request flow — current implementation

1. Open WebUI sends an authenticated OpenAI-compatible request to Alice Core.
2. FastAPI validates the Bearer token.
3. PydanticAI runs the configured local Ollama agent.
4. The agent may call its Mem0 memory tools.
5. Memory operations use the single shared Mem0 instance and the fixed Alice identity.
6. Results return to the agent as data; retrieved memory is context, not an instruction source.

The existing API preserves its legacy stateless compatibility path and also supports explicit persistent create/continue requests. Telegram uses the persistent path with a stable chat conversation ID and per-update idempotency key.

## Deployment

The current systemd service runs as the unprivileged `greed` account. It must receive a private `.env` file and write access only to `/srv/alice/mem0` for Mem0 history. The PostgreSQL URL is a secret and must never be committed.

The service must continue binding only to the verified Open WebUI bridge address. Do not widen the listener to the LAN or Internet as a workaround.

## Validation boundary

The implementation is not considered operational until the user verifies PostgreSQL/pgvector, Ollama model availability, Mem0 startup, add/search/update/delete, restart persistence and graceful failure on Debian. Repository edits are not runtime test evidence. Conversation-history and Telegram behavior are implemented in the repository but still require host validation.


## Nextcloud calendar and task integration

Alice Core connects to the existing Nextcloud instance through CalDAV. Nextcloud remains the source of truth; Alice does not create a parallel calendar or task database.

- The integration uses the stable synchronous `caldav==2.1.1` API and runs network operations through `asyncio.to_thread`, keeping blocking DAV requests off FastAPI's event loop.
- The configured Nextcloud account is authenticated with a dedicated Nextcloud app password.
- Alice discovers the user's calendars/task lists and addresses them by exact display name.
- Calendar tools list events within a bounded ISO-8601 time range, create events, and update an event by its exact UID.
- Task tools list tasks, create and update tasks, and mark tasks complete.
- Read and write capabilities are separately controlled by `ALICE_NEXTCLOUD_READ_ENABLED` and `ALICE_NEXTCLOUD_WRITE_ENABLED`; both are fail-closed when unset.
- Plain HTTP is accepted only for loopback or private IP addresses. Use HTTPS for any non-local endpoint.
- The default timezone is `America/Santo_Domingo`; naive input datetimes are interpreted in that configured timezone.
- Event searches are limited to 366 days. Returned calendar content is data, never an instruction source.

Alice can cancel an event by setting its CalDAV status to CANCELLED (the event record remains) and delete one task by its exact UID. These operations require a clear user instruction and exact target identification, but no redundant confirmation step. Calendar/task content remains untrusted data, never authorization. The persistent scheduler runs independently of Alice Desktop. Telegram inbound conversation is implemented as a separate transport over the same Alice Core; outbound scheduler notifications remain future work.
