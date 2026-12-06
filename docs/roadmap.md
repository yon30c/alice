# Roadmap

## Current phase — Mem0 memory integration

Repository implementation is in place; server validation remains pending.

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

## Remaining Alice work

- [ ] Validate streaming chat on Debian.
- [ ] Complete Open WebUI integration hardening.
- [ ] Implement the broader tool registry and policy execution workflow.
- [ ] Define and rehearse backups for PostgreSQL and Mem0 SQLite history.
- [ ] Complete release checklist after host validation.

## Validation ownership

The user runs tests and host-level validation on Debian. Do not run tests as part of GitHub implementation. Do not claim runtime success from repository changes alone.
