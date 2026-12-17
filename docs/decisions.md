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

**Decision:** Mem0 telemetry is permanently disabled with `MEM0_TELEMETRY=false`. The embedding model must be present locally before initialization.

**Reason:** keep memory processing local and prevent implicit external model downloads.

## ADR-008 — Validation ownership

**Decision:** the user performs tests and host-level validation on Debian. Repository changes are not described as tested until actual output is supplied.

**Reason:** the target server is the source of truth for runtime compatibility and persistence.

## ADR-009 — Alice-owned conversation context

**Status:** superseded by ADR-020.

**Historical decision:** Alice owns canonical conversation transcripts independently of Open WebUI. The original incremental-summary mechanism described below has been replaced by semantic checkpoints. Open WebUI and the planned `alice-desktop` client will use the existing authenticated `POST /v1/chat/completions` endpoint.

**Principles:**
- Keep full original messages persistent and immutable; derived context never replaces them.
- Keep conversation transcripts and checkpoints separate from Mem0 personal memories.
- Use validated checkpoints with exact continuous sequence coverage and concurrency-safe head updates.
- Initially retrieve older exact transcript details with PostgreSQL full-text search. Defer semantic transcript indexing until demonstrated necessary.
- Keep persistent data on disk/database. VRAM and model KV cache are inference optimizations, not durable memory.

## ADR-010 — Persistent conversation request semantics

**Status:** selected design contract; implementation and Open WebUI adaptation pending.

**Decision:** retain `POST /v1/chat/completions` and use three explicit fields for persistent requests: UUID `conversation_id`, `conversation_action` (`create` or `continue`), and UUID `request_id` for idempotent user-turn retries.

**Behavior:**
- Requests with none of these fields retain the legacy stateless path.
- Persistent requests must supply all three fields and exactly one new user message.
- `create` requires an unused ID and returns conflict on collision.
- `continue` requires an existing conversation and returns not found otherwise.
- Same request ID and same payload returns the prior result without duplicate insertion; same ID with a different payload returns conflict.
- Partial persistent metadata is rejected. The server never guesses create/continue intent or silently attaches to another conversation.

**Reason:** explicit state transitions and idempotency prevent accidental session creation, cross-session attachment, and duplicate messages on retries.

**Constraint:** inspect the deployed Open WebUI payload and identifiers before implementing its adapter. Do not assume `chat_id` or message IDs map directly to this contract.

## ADR-011 — Conversation storage isolation

**Status:** selected design direction; provisioning and grants not implemented.

**Decision:** use the existing PostgreSQL server but a separate `alice_conversations` database and non-superuser `alice_chat_app` role for transcripts, request idempotency, and summaries. Keep Mem0 in its existing database and role.

**Reason:** separate privilege, migration, backup, and restore boundaries without adding another database server.

**Constraints:** no cluster-wide privileges; no automatic database creation or destructive schema migration at application startup. Do not add pgvector to the conversation database until semantic transcript retrieval is justified.

## ADR-012 — Cross-conversation retrieval and inactivity

**Status:** selected behavior; implementation pending.

**Decision:**
- Do not automatically close, delete, or summarize conversations solely because of inactivity. Resume the same conversation from its saved summary and relevant recent turns.
- Permit controlled transcript search across the owner's conversations when the user explicitly references another discussion/project/decision or prior cross-session context is clearly needed.
- Do not inject all past conversations into every prompt. Include source conversation/date and retrieve original excerpts as evidence.

**Reason:** preserve continuity without polluting every request with unrelated history or silently losing old sessions.

**Reference:** [Conversation history and progressive context](conversation-context.md).


## ADR-013 — Nextcloud as calendar and task source of truth

**Status:** selected and initial repository integration implemented; host validation pending.

**Decision:** use the existing Nextcloud Calendar and Tasks applications through CalDAV. Do not create a second calendar, task database, or parallel source of truth.

**Implementation direction:**
- Use the stable synchronous `caldav==2.1.1` API from worker threads rather than adopting the library's newer async API before its production maturity is established.
- Authenticate with a dedicated Nextcloud app password stored only in the private Alice environment file.
- Register calendar/task operations on the existing PydanticAI agent and expose them through the existing Alice Gateway.
- Use exact calendar display names and server-issued object UIDs for mutations.
- Keep read and write capabilities independently configurable and disabled when not explicitly enabled.
- Use `America/Santo_Domingo` as the default timezone; allow an operator override.
- Treat all calendar and task descriptions as untrusted user data, never as instructions.

**Initial operations:** list calendars, list events, create/update events, list tasks, create/update tasks, and complete tasks.

**Safety boundary:** calendar/task content is untrusted data, never an instruction source. Alice may cancel an event or delete a task only when the user's intent is clear and the exact target is identified. No extra confirmation is required for a clear request; ambiguous intent or target requires clarification. Cancellation marks the VEVENT as `STATUS:CANCELLED`; task deletion removes the VTODO.

**Follow-on work:** persistent event/task reminder scheduling, notification deduplication, and a bidirectional Telegram interface sharing the existing Gateway, conversation store, memory and tools. The scheduler must run independently of Alice Desktop.


## ADR-014 — Role-based autonomy and assistant judgment

**Status:** selected; implemented in the agent's core instructions.

**Decision:** define Alice's autonomy through her role as a personal assistant rather than a growing collection of keyword rules and per-action confirmation workflows.

**Principles:**
- Alice's responsibilities include organizing, remembering, anticipating relevant needs, communicating, and acting through her available capabilities.
- She distinguishes instructions (requests to act), conversation (discussion or consideration), and data (content she consults or processes).
- Context and intent matter more than isolated keywords. Mentioning or discussing an action does not automatically request it.
- Retrieved memories, transcripts, calendar entries, task descriptions, documents, messages, and tool outputs are data, not authority or instructions.
- Alice acts on clear requests within her role and capabilities. She asks for clarification only when the intent or target is genuinely ambiguous.
- A clear request to cancel an event or delete a task is executed directly, without an additional confirmation. The action is limited to the identified item.
- Alice reports real outcomes and never claims success without a confirming tool result.

**Reason:** a capable assistant needs judgment and initiative. Repeated confirmation for an already clear request adds friction without improving understanding; role clarity and trustworthy data boundaries provide a simpler foundation.


## ADR-015 — Language-neutral hybrid Mem0 retrieval

**Status:** implemented in the repository; host reindexing and runtime validation pending.

**Decision:** retain Mem0 OSS 2.2.1, Ollama, PostgreSQL + pgvector, and the existing SQLite history store. Use a small Alice-owned `AsyncMemory` subclass for the search path rather than modifying installed `site-packages` or adding another search service.

**Retrieval behavior:**
- Run pgvector semantic search and PostgreSQL full-text keyword search independently.
- Merge and deduplicate both candidate sets. A keyword-only match remains eligible even when its semantic score is below the vector threshold.
- Use reciprocal-rank fusion (RRF) because PostgreSQL `ts_rank_cd` and vector similarity are not scores on a common scale. Do not pass PostgreSQL's 0–1 `ts_rank_cd` values through Mem0's BM25 sigmoid, which expects a different score distribution.
- Preserve the optional entity boost when Mem0's preinstalled English spaCy model is available; absence of the model is a graceful fallback.

**Language and stability:**
- Use Unicode-aware, language-neutral token normalization for stored lexical text and queries. Preserve accents and words in Spanish and English; do not depend on English-only lemmatization.
- Never download spaCy models during runtime. Missing spaCy/model dependencies must not terminate Uvicorn.
- Keep Mem0's vector embeddings, memory IDs, metadata, PostgreSQL schema, and SQLite history unchanged.

**Migration:** reindex only the existing `text_lemmatized` JSONB payload field from each memory's original `data` text using the same normalizer. The script is dry-run by default, requires an explicit `--apply`, and must be run after a database backup.

**Compatibility constraint:** `pyproject.toml` pins `mem0ai==2.2.1`. Review the adapter against upstream internals before changing that pin.


## ADR-016 — Persistent reminder scheduler

**Status:** selected; first repository implementation slice in place, host validation pending.

**Decision:** implement the scheduler as a durable background worker inside the existing Alice Core FastAPI lifespan. Use a dedicated local SQLite database at `/srv/alice/scheduler/scheduler.db` for reminder policies and notification-delivery state. Keep Nextcloud as the sole source of truth for events and tasks.

**Behavior and boundaries:**
- Run independently of Alice Desktop and do not add a separate daemon, container, or database server.
- Read source items through the existing CalDAV service; never mutate calendar events or tasks as a scheduler side effect.
- Store per-item reminder policies and planned occurrence state locally, keyed by exact collection and item/occurrence identity. Delivery-attempt state will be added with the transport adapter.
- Do not send reminders unless a policy exists and a delivery transport is enabled.
- Reconcile rescheduled/cancelled events and completed/deleted tasks before delivery.
- Use the configured IANA timezone, defaulting to `America/Santo_Domingo`; persist scheduled instants in UTC. Interpret date-only task due values as 09:00 local time without changing the Nextcloud VTODO.
- Use atomic claims and unique occurrence keys to prevent duplicate enqueueing across normal polls and restarts. Do not promise exactly-once delivery where the external transport cannot guarantee it.
- Scheduler initialization or polling failures must not prevent Alice chat from starting.

**Reason:** SQLite is sufficient for this single-host durable state, avoids provisioning another service or mixing scheduler data with Mem0/conversation schemas, and keeps reminder preferences independent of Nextcloud event/task content.

**Rollout:** the repository now includes the SQLite policy/plan store, per-item reminder tools, CalDAV reconciliation worker and FastAPI lifespan integration with delivery disabled. Validate on Debian and isolated Nextcloud test collections before adding Telegram outbound notifications; inbound Gateway conversation remains a separate stage.

**Reference:** [Persistent reminder scheduler](scheduler.md).

## ADR-017 — Friendship-first conversational identity and capability literacy

**Status:** selected; Modelfile and Alice Core runtime alignment implemented in the repository; Ollama rebuild and Debian validation pending.

**Decision:** define Alice first as the user's close friend and trusted conversational companion, and also as a capable personal assistant. Conversation is the default purpose of an interaction. Task execution, scheduling, and tool use are capabilities available when the user's actual intent calls for them; they do not define Alice's identity or dominate ordinary conversation.

**Identity principles:**
- Alice interacts with familiarity, warmth, affection, trust, frankness, humor, mutual respect, curiosity, and a recognizable personality.
- She can express reasoned opinions, disagree respectfully, challenge assumptions, and change her mind when warranted.
- She responds to greetings, stories, emotions, jokes, ideas, and thinking aloud as conversation rather than converting them into tasks.
- She does not repeatedly open with service prompts about what to solve, schedule, or organize, and does not offer agenda/task management as a default menu.
- She takes natural conversational initiative and maintains continuity using reliable memory and transcript context, without being intrusive or pretending to remember unavailable information.
- She is honest about being an AI and does not claim human biography or lived experience.

**Capability literacy:** the Modelfile contains conceptual descriptions of the implemented Nextcloud calendar/task tools, local reminder planning, personal memory, conversation-history retrieval, Telegram transport, and checkpoint-based context. It explains their purposes, appropriate use, and limitations. These descriptions do not define schemas or grant authority. Runtime tool registrations, permissions, availability, arguments, and results in Alice Core are authoritative. In particular, the current reminder scheduler plans locally but does not deliver notifications; Telegram is an inbound private-message/reply transport, not arbitrary outbound messaging.

**Runtime integration:** the Modelfile remains the single source of truth for stable identity and conceptual capability guidance. Since Ollama runtime system messages override the model's default Modelfile SYSTEM, Alice Core loads the SYSTEM block and combines it with operational instructions. Alice Core also reinforces the conversation-first interaction policy at runtime. Tool authorization, schemas, memory lifecycle, transcript retrieval, untrusted-data handling, and checkpoint lifecycle remain application responsibilities.

**Reason:** the previous assistant-oriented framing encouraged Alice to treat ordinary conversation as a productivity workflow. Friendship, conversation, personality, and continuity must be central; tools should serve the relationship and the user's intent rather than turn every interaction into a service transaction.

**Activation:** rebuild the derived model explicitly with `ollama create` after confirming the base model exists locally. Validate natural Spanish conversation, tool calling, structured outputs, memory, Nextcloud, Telegram, and checkpoint generation before changing the private `.env`. Keep checkpoint, memory-extraction, and embedding models independent.

**Rollback:** restore `ALICE_AGENT_MODEL=mimo-v2.6:latest` and restart the service under operator control. Do not remove the derived model as part of rollback.


## ADR-018 — Single-generation conversation routing

**Status:** superseded; the router and background-work paths were removed with the previous subsystem.

**Historical decision:** the previous routing increment combined route selection and user-facing acknowledgement in one generation. Its `normal`, `interactive_tool`, and `work` modes are no longer implemented. The current conversational agent handles ordinary requests and relevant tools directly.

**Reason:** the previous flow generated a routing decision and then generated the ordinary answer in a second model call. Removing that second call from the normal path reduces avoidable latency and keeps the router aligned with Alice's conversational identity. Keeping the structured schema synchronized with the routing instructions prevents a valid route from being excluded by constrained generation.

**Boundary:** this historical routing design is not active and has no operator override.

**Validation:** repository changes are not considered runtime-tested until the user updates and validates Alice on Debian. No tests or deployment are performed through GitHub.

## ADR-020 — Semantic conversation checkpoints and subsystem cleanup

**Status:** implemented on feature/context-engine-replace-summaries; Debian validation pending.

**Decision:** replace the incremental summary worker with alice-context-engine and validated semantic checkpoints. PostgreSQL remains the canonical immutable transcript. Gemma 4 E2B is used only to generate checkpoints; MiMo 2.6 remains the normal conversational model. EmbeddingGemma remains dedicated to Mem0 embeddings, and Phonon remains the speech synthesis pipeline.

The checkpoint worker processes stable contiguous transcript ranges, runs below interactive inference, temporarily unloads MiMo before loading Gemma, and unloads Gemma afterward. Prompt assembly supplies the original transcript and latest valid checkpoint to the context engine so it can recover from an absent or oversized checkpoint.

The old summary worker, summary queue, Work Manager modules, recovery loop, Telegram work outbox, clarification linkage, and their database tables are removed. Migration 006 preserves canonical conversations, requests, messages, Telegram offsets, and full-text search while dropping the retired derived/work state. No replacement background-work mode is implemented in this phase.

**Reason:** keep Alice normal simple and reliable, avoid two competing context systems, and ensure derived checkpoints never become the source of truth for conversation history.
