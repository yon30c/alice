# Roadmap

## Deferred — Future work capability

The previous background-work subsystem has been removed from Alice Core, Telegram, and the conversation database. No replacement is implemented in this phase. Alice remains a straightforward conversational agent that completes one request before accepting the next. Any future work capability is deferred until explicitly resumed.

- [x] Remove the previous Work Manager modules, routing, recovery, and Telegram outbox delivery.
- [x] Remove its persistence tables and clarification linkage through migration 006.
- [x] Preserve canonical conversations, requests, transcript messages, and Telegram polling offsets.
- [ ] Do not implement a replacement until the user explicitly asks to resume that work.


## Completed phase — Mem0 personal memory integration

Repository implementation is in place. Server validation and deployment status must be tracked separately from repository implementation.

- [x] Select Mem0 OSS 2.2.1.
- [x] Select direct embedded `AsyncMemory` integration; no Memory Gateway.
- [x] Configure Ollama as the local Mem0 LLM and embedding provider.
- [x] Configure EmbeddingGemma 2 and pgvector for 768 dimensions.
- [x] Configure local SQLite history and disable Mem0 telemetry.
- [x] Replace Cognee-specific memory tools in Alice Core.
- [x] Remove Cognee/LadybugDB/LanceDB runtime dependencies and integration modules.
- [x] Update active architecture and deployment documentation.
- [x] Regenerate `uv.lock` on Debian with `uv lock` and install the locked voice extra in the dedicated `/srv/alice/voice/venv` environment.
- [ ] Verify PostgreSQL database, role and pgvector extension on Debian.
- [ ] Create and permission `/srv/alice/mem0`.
- [ ] Update the installed systemd unit and private `.env`.
- [ ] Install/synchronize dependencies on Debian.
- [ ] Verify Mem0 startup and local model detection.
- [ ] Verify remember, recall, list, update, forget and clear operations.
- [ ] Verify persistence after an Alice service restart.
- [ ] Verify chat remains available when memory initialization fails.
- [ ] Perform later model comparisons (MiMo, Qwen and Gemma) with real Alice tasks.

## Memory retrieval correction — implemented in repository

The repository now contains the Alice-owned adapter for Mem0 2.2.1, language-neutral lexical normalization, reciprocal-rank fusion, and a safe reindex utility. This is repository implementation only; no host data has been changed and no runtime validation is claimed.

- [x] Preserve the existing Mem0/pgvector/SQLite configuration and dependency pin.
- [x] Prevent automatic spaCy model downloads from terminating Uvicorn.
- [x] Use one Unicode-aware normalizer for memory writes, updates, queries, and reindexing.
- [x] Merge semantic and PostgreSQL full-text candidates before ranking.
- [x] Use reciprocal-rank fusion instead of applying BM25 sigmoid normalization to PostgreSQL `ts_rank_cd`.
- [x] Add unit coverage for normalization, candidate union, threshold behavior, rank fusion, and expiry filtering.
- [x] Add a dry-run-first utility to normalize existing lexical payload fields.
- [x] Pull the repository update on Debian and run the reindex utility in dry-run mode.
- [x] Back up the Mem0 PostgreSQL database and explicitly apply the lexical payload reindex.
- [x] Restart Alice and verify memory recall in Spanish (8 December 2026); broader write and bilingual retrieval checks remain pending.
- [ ] Verify keyword-only and semantic-only recall, restart stability, and graceful behavior without spaCy.

## Completed repository phase — Alice-owned conversation context

**Transactional storage, explicit persistent API, transcript retrieval, and semantic checkpoints are implemented in the feature branch. Host provisioning and client integration remain pending.**

- [x] Establish that Alice, not Open WebUI, owns canonical conversation history.
- [x] Keep transcript history, context checkpoints, and Mem0 personal memory separate.
- [x] Define PostgreSQL full-text search as the initial transcript retrieval approach.
- [x] Define explicit create/continue request semantics and idempotent turn request IDs.
- [x] Define no automatic inactivity closure and controlled cross-conversation retrieval.
- [x] Select a separate PostgreSQL conversation database and least-privilege application role.
- [x] Preserve migrations 001–005 as immutable history and add migration 006 for retired schema cleanup.
- [ ] Inspect actual deployed Open WebUI request IDs, chat IDs, payload and retry behavior.
- [ ] Validate transcript reads, checkpoints, and database grants on Debian.
- [ ] Provision `alice_conversations` and `alice_chat_app` on Debian after reviewing grants and backups.
- [x] Accept and document the future operator-driven first-run database bootstrap design (read-only inspection, dry-run plan, explicit provisioning, versioned migrations, least-privilege runtime roles, and verification); implementation remains deferred. See [database bootstrap design](database-bootstrap.md).
- [ ] Implement and validate the database bootstrap command; do not make normal Alice startup perform privileged provisioning or automatic migrations.
- [x] Draft the low-level async PostgreSQL repository for conversation creation/continuation, idempotent request claims, append-only transcript writes, leases, and atomic turn completion.
- [x] Integrate explicit persistent conversation requests into the existing API while preserving legacy stateless requests.
- [x] Implement summary-aware context assembly, durable summary jobs, leases/retries, and immutable incremental summary versions.
- [ ] Calibrate the provisional token estimator and summary thresholds against Ollama prompt-evaluation metrics on Debian.
- [x] Implement same-conversation and controlled cross-conversation transcript search with PostgreSQL FTS and the search_conversation_history agent tool.
- [ ] Validate FTS ranking, query behavior, least-privilege grants, and retrieval relevance against the deployed PostgreSQL database.
- [ ] Adapt Open WebUI to the persistent request contract.
- [ ] Validate idempotency, persistence, concurrency, streaming, retrieval and failure recovery on Debian.
- [ ] Measure MiMo context latency, Ollama cache behavior, VRAM use and future voice coexistence.

## Alice Desktop adaptation — implementation complete; validation pending

- [x] Preserve the original Bender prototype under `Bender/` as the migration reference.
- [x] Inspect the prototype and classify reusable UI/audio capture modules versus legacy provider, memory, agenda, organizer, and voice components to retire.
- [x] Document the target Gateway contract, audio architecture, migration boundaries, and known API gaps.
- [x] Create the renamed `alice-desktop` package scaffold and authenticated Gateway HTTP client.
- [x] Port the dark theme and three procedural particle cores under the Alice package.
- [x] Add a desktop-only preferences allowlist and live core selector.
- [x] Add the initial Tkinter chat window, asynchronous Gateway calls, explicit create/continue behavior, and same-request retry handling.
- [x] Replace Tkinter in the desktop launch path with a PySide6 voice-first shell, a chat visibility toggle, and unboxed assistant messages while retaining Python Gateway/audio logic; Windows validation remains pending.
- [x] Remove legacy local provider, memory, learning, agenda, notes, and task behavior from the new desktop shell.
- [x] Document transcript restoration, first-turn recovery, and remote audio/cancellation API gaps.
- [x] Add a Windows PowerShell setup script and CMD launcher; create an isolated Python 3.13 environment and install desktop audio dependencies.
- [x] Move Gateway URL and API key entry into Alice Desktop settings; keep the API key in memory only, add an authenticated connection/storage test, and make the launcher start the UI without credential prompts.
- [ ] Consider a signed standalone Windows installer after validating the script-based launcher on the target PC.
- [x] Implement transcript restoration through a paginated GET representation on the existing `/v1/chat/completions` resource; persist the conversation UUID before the first POST.
- [x] Include request IDs and request states in transcript pages so the desktop can recover and retry an interrupted turn idempotently.
- [x] Define the Gateway audio contract for remote faster-whisper STT, Phonon TTS, streamed PCM playback, and HTTP-disconnect cancellation. See `docs/audio-gateway-contract.md`.
- [x] Set the initial inference policy to GPU-only for Ollama, faster-whisper, and Phonon; CPU fallback is not permitted.
- [x] Keep the optional GPU voice extra limited to the active faster-whisper and PyTorch runtime dependencies; Phonon is an external CUDA executable. See `docs/voice-runtime.md`.
- [x] Regenerate `uv.lock` after removing legacy Kokoro/Misaki pins; `uv tree --locked --package alice-assistant` resolves successfully and confirms faster-whisper 1.2.1 plus PyTorch 2.6.0+cu124 (commit `bac135d`).
- [x] Implement repository-side lazy faster-whisper CUDA lifecycle, local-model validation, WAV upload validation, and serialized GPU STT access. Debian STT API smoke test passed on 7 December 2026.
- [x] Implement the Phonon 0.8.1 CUDA subprocess, PCM16 conversion, approved voice allowlist, and serialized GPU TTS access. The integrated Gateway TTS endpoint returned HTTP 200 with valid PCM on Debian on 8 December 2026.
- [x] Capture bounded Phonon stderr diagnostics, finish synthesis before sending HTTP response headers, return explicit synthesis errors, and validate the declared PCM byte count in Alice Desktop.
- [x] Recover and integrate the supplied standard-library Spanish TTS normalizer at the Gateway synthesis boundary; normalize only the spoken copy and split long responses into ordered Phonon chunks. Windows pronunciation validation remains pending.
- [x] Add interruptible persistent SSE chat streaming and HTTP disconnect cancellation to Alice Desktop.
- [x] Add client-only Windows PCM16 microphone capture and streamed PCM playback; do not include local Whisper/Piper engines.
- [x] Integrate continuous voice-view listening with local pause detection → remote STT → automatic persistent chat turns → remote Phonon playback, including pause/resume and spoken barge-in.
- [x] Add authenticated `GET /v1/conversations` backed by the canonical PostgreSQL transcript store; return recent non-empty conversations and short previews.
- [x] Add a collapsible desktop conversation drawer that loads and switches canonical Gateway conversations without storing transcripts locally.
- [x] Add a one-second local Windows clock in the desktop header; server timestamps remain timezone-aware UTC values.
- [x] Add the desktop main menu and delayed contextual tooltips for navigation, chat, and audio controls.
- [x] Add Windows microphone/output device selection in preferences; device IDs remain local and STT/TTS inference stays on the Gateway.
- [x] Add a manual Windows validation runbook covering connection, transcript restore, continuous voice capture, automatic remote STT submission, chat, TTS and interruption. See `docs/alice-desktop-validation.md`.
- [x] Confirm an integrated Phonon response is audible in Alice Desktop on Windows (8 December 2026; Regina voice).
- [ ] Validate transcript pagination, restoration, first-turn recovery, continuous listening and spoken interruption, SSE cancellation, recovery, and all five voice choices on Windows against the provisioned Gateway.

## Persistent reminder scheduler — implementation and validation

The selected design is documented in [Persistent reminder scheduler](scheduler.md) and ADR-016.

- [x] Keep Nextcloud Calendar and Tasks as the only source of truth.
- [x] Select an in-process background worker managed by the existing Alice Core lifespan, independent of Alice Desktop.
- [x] Select a dedicated local SQLite store for per-item reminder policies and durable notification state; do not add a database server.
- [x] Define timezone, reconciliation, cancellation/completion, recurrence, and duplicate-delivery boundaries.
- [x] Implement the SQLite scheduler store, per-item policy tools, reconciliation engine, and in-process worker with delivery disabled (repository implementation; host validation pending).
- [x] Validate event discovery and one event reminder end-to-end against the dedicated Nextcloud test collection on Debian (8 December 2026): a cancelled event was excluded; after restoring the same UID to CONFIRMED, the scheduler persisted one 10-minute reminder with the expected UTC timestamps (09:50 AST for a 10:00 AST event).
- [x] Validate discovery/read of a pending VTODO in the dedicated `Alice Task Test` collection (UID `39a69deb-c28b-42ae-bbc3-6f58adadde03`, status `NEEDS-ACTION`).
- [ ] Resolve the CalDAV `DUE` DATE versus DATE-TIME representation: the test task entered with a date-only UI value is currently exposed by the client as `2026-12-11T04:00:00+00:00` with no value-type parameters. Do not apply the 09:00 date-only convention until the raw iCalendar property is inspected and semantics are clear.
- [ ] Validate task reminder planning, task completion, due-date changes, event rescheduling/cancellation, recurring events, and restart recovery on Debian.
- [ ] Add Telegram outbound delivery with durable retry and deduplication for scheduler reminders.

## Current phase — Telegram inbound integration

- [x] Create the BotFather bot and configure its token in the private Debian environment (host configuration completed by the user; token is not stored in the repository).
- [x] Configure a numeric Telegram user-ID allowlist in the private Debian environment.
- [x] Implement private long polling, private-chat authorization, persistent update offsets, deterministic per-chat conversation IDs, and per-update idempotency through the existing Alice agent path.
- [ ] Apply migration 002 to alice_conversations and verify the alice_chat_app grants.
- [ ] Deploy on Debian and validate replies, transcript persistence, unauthorized-user rejection, and restart recovery.
- [ ] Add Telegram outbound delivery for scheduler reminders with durable retry and deduplication.

## Remaining Alice work

- [ ] Validate persistent streaming chat, cancellation and retry behavior on Debian.
- [ ] Complete Open WebUI integration hardening.
- [ ] Implement the broader tool registry and policy execution workflow.
- [ ] Define and rehearse backups for PostgreSQL and Mem0 SQLite history.
- [ ] Complete release checklist after host validation.

## Validation ownership

The user runs tests and host-level validation on Debian. Do not run tests as part of GitHub implementation. Do not claim runtime success from repository changes alone.


### Phonon 0.8.1 migration

- [x] Reuse the already-built Phonon CUDA CLI; no Rust/Python bindings or second TTS engine.
- [x] Replace the Gateway Kokoro runtime with an offline Phonon subprocess while preserving the authenticated PCM16 mono 24 kHz endpoint.
- [x] Add a strict allowlist for Danae, Regina, Rebeca, Alba, and Alicia.
- [x] Add persistent Alice Desktop voice selection; changes apply to the next speech request without restarting Alice.
- [ ] Configure the private Debian service environment and verify executable, model/catalog cache, temporary-file access, and NVIDIA device permissions.
- [x] Validate one authenticated Gateway synthesis request and PCM response on Debian (8 December 2026).
- [ ] Validate synthesis cancellation on Debian; measure per-process model startup and total latency.
- [ ] Validate all five voice choices and persistence on Windows; Regina has been confirmed in an integrated audible response.
- [x] Remove unused Kokoro/Misaki pins from `pyproject.toml`.


## Assistant role and autonomy

- [x] Define Alice as a capable personal assistant whose responsibilities establish her judgment and initiative.
- [x] Distinguish instructions, conversation, and consulted data in the internal agent prompt.
- [x] Treat retrieved content and tool outputs as untrusted data, not instructions or authorization.
- [x] Prefer contextual intent over keyword-only triggers; clarify only genuinely ambiguous requests or targets.
- [x] Execute clearly requested event cancellation and task deletion without redundant confirmation.

## Current phase — Nextcloud calendar and task tools

**Repository integration slice implemented on `main`; dependency locking and Debian host validation remain pending.**

- [x] Select existing Nextcloud Calendar and Tasks as the source of truth.
- [x] Select CalDAV and a dedicated Nextcloud app password; do not create a parallel agenda/task store.
- [x] Add a bounded CalDAV adapter using the stable synchronous client from worker threads.
- [x] Register calendar discovery, bounded event listing, event creation/update, task listing, task creation/update, and task completion tools on Alice's existing PydanticAI agent.
- [x] Add separate fail-closed read/write configuration and a default Dominican Republic timezone.
- [x] Document the Nextcloud integration and operational configuration.
- [ ] Run `uv lock` on Debian and synchronize the existing Alice virtual environment.
- [ ] Add the Nextcloud app password to the private `.env` and verify CalDAV discovery against the existing Nextcloud instance.
- [ ] Validate event and task read/write operations on a dedicated test calendar/list before using normal personal data.
- [x] Implement event cancellation (mark VEVENT as CANCELLED) and task deletion by exact UID; clear user requests execute without redundant confirmation.
- [ ] Validate event cancellation and task deletion against the dedicated Nextcloud test calendar/list on Debian.
- [x] Implement the persistent scheduler and per-item reminder policies (delivery remains disabled).
- [ ] Implement outbound Telegram delivery for scheduler notifications with durable retry and deduplication.
- [x] Implement Telegram inbound text messages through the same Alice Gateway, conversation store, memory and tools.
- [x] Add Telegram voice-note/audio reception, local faster-whisper CUDA transcription, and text-plus-Phonon OGG/Opus replies (repository implementation; host validation pending).
- [ ] Validate restart recovery, duplicate prevention, timezone handling and service operation on Debian.


## Current phase — Context engine integration

**Implemented on feature/context-engine-replace-summaries; Debian validation remains pending.** See [Context management](context-management.md).

- [x] Keep the original PostgreSQL transcript as the canonical, immutable source.
- [x] Add alice-context-engine as a pinned dependency and persist validated checkpoints separately.
- [x] Add a bounded checkpoint worker that processes only stable, contiguous transcript ranges.
- [x] Use Gemma 4 E2B only for checkpoint generation; unload MiMo during that background operation and unload Gemma afterward.
- [x] Give interactive inference priority over checkpoint generation.
- [x] Build conversation prompts through the context engine, retaining the full transcript for fallback.
- [x] Remove the old summary worker, summary queue, and summary tables.
- [x] Remove the old background-work subsystem and Telegram outbox; preserve ordinary conversation and transcript search.
- [ ] Validate migration 006 and the new context schema on Debian.
- [ ] Verify Gemma model swapping, GPU memory, voice interaction, and normal MiMo chat on the RTX 3060.
- [ ] Validate long conversations, missing/oversized checkpoints, incomplete requests, and checkpoint-generation failures.

Historical summary-system failure modes are retained in [Summary system rebuild](summary-system-rebuild.md) for reference only; the old summarizer is no longer part of the runtime.
- [ ] Simplify queue/retry/compaction behavior and prevent repeated work without progress.
- [ ] Validate incremental coverage, compaction, large turns, concurrency, Ollama failures and recovery.
- [ ] Confirm that a failed summary never replaces the last valid version or compromises the canonical transcript.
