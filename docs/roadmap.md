# Roadmap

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
- [ ] Regenerate `uv.lock` on Debian with `uv lock`.
- [ ] Verify PostgreSQL database, role and pgvector extension on Debian.
- [ ] Create and permission `/srv/alice/mem0`.
- [ ] Update the installed systemd unit and private `.env`.
- [ ] Install/synchronize dependencies on Debian.
- [ ] Verify Mem0 startup and local model detection.
- [ ] Verify remember, recall, list, update, forget and clear operations.
- [ ] Verify persistence after an Alice service restart.
- [ ] Verify chat remains available when memory initialization fails.
- [ ] Perform later model comparisons (MiMo, Qwen and Gemma) with real Alice tasks.

## Current phase — Alice-owned conversation context design

**Design in progress; implementation has not started.**

- [x] Establish that Alice, not Open WebUI, owns canonical conversation history.
- [x] Keep transcript history and progressive summaries separate from Mem0 personal memory.
- [x] Define token-threshold incremental summarization as the proposed lifecycle.
- [x] Define a tunable recent complete-turn window (initial 4,000–6,000-token target).
- [x] Define versioned summaries with sequence coverage and transcript preservation.
- [x] Define PostgreSQL full-text search as the initial exact-history retrieval approach.
- [x] Document failure safety and concurrency/idempotency requirements.
- [ ] Finalize explicit conversation create/continue API semantics.
- [ ] Inspect actual Open WebUI request identifiers and transcript behavior.
- [ ] Define safe full-history adaptation and duplicate-message prevention.
- [ ] Decide cross-conversation retrieval policy.
- [ ] Decide inactivity lifecycle.
- [ ] Choose PostgreSQL database/schema isolation and role grants for transcripts.
- [ ] Finalize conversation, message and summary schema.
- [ ] Implement persistent conversation storage and transactional sequencing.
- [ ] Implement context assembly and incremental summary generation.
- [ ] Implement transcript retrieval.
- [ ] Adapt Open WebUI and future `alice-desktop` client.
- [ ] Validate persistence, concurrency, streaming, retrieval and failure behavior on Debian.
- [ ] Measure MiMo context latency, Ollama cache behavior, VRAM use and future voice coexistence.

## Remaining Alice work

- [ ] Validate streaming chat on Debian.
- [ ] Complete Open WebUI integration hardening.
- [ ] Implement the broader tool registry and policy execution workflow.
- [ ] Define and rehearse backups for PostgreSQL and Mem0 SQLite history.
- [ ] Complete release checklist after host validation.

## Validation ownership

The user runs tests and host-level validation on Debian. Do not run tests as part of GitHub implementation. Do not claim runtime success from repository changes alone.
