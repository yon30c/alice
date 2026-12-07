# Production preparation

## Current deployment

Alice Core is already deployed on Debian host `greed` as `alice.service`, running under user `greed` from `/home/greed/alice`. It uses the existing Open WebUI bridge address and local Ollama service. Preserve those settings during the memory transition.

## Pending Mem0 activation

The repository implementation now uses Mem0 OSS directly. The running server has not yet been switched or validated.

| Concern | Target configuration |
|---|---|
| Memory SDK | Mem0 OSS 2.2.1 |
| Integration | Shared `AsyncMemory` in FastAPI lifespan |
| LLM | Local Ollama; configured by `ALICE_MEMORY_LLM_MODEL` |
| Embedder | Local Ollama; EmbeddingGemma 2, 768 dimensions |
| Vector store | Existing PostgreSQL 17 + pgvector |
| History | `/srv/alice/mem0/history.db` |
| Telemetry | Disabled |
| Identity | Fixed `user_id="alice"` |

## Before restarting the service

- Verify pgvector is installed and available to the selected database.
- Create a dedicated database and non-superuser role for Mem0.
- Ensure the role can create/use the extension and required objects within that database; do not grant cluster-wide superuser.
- Create `/srv/alice/mem0` with owner `greed:greed` and mode 0700.
- Set the private `MEM0_DATABASE_URL` and history path.
- Confirm the configured embedding model is present in Ollama.
- Regenerate `uv.lock`, synchronize dependencies and inspect the systemd unit.
- Preserve the existing Open WebUI listener and authentication settings.

## Cutover and rollback

Do not delete Cognee databases, schemas, roles or files during the initial cutover. Keep them untouched until Mem0 passes user-run checks for startup, add/search/update/delete, restart persistence and graceful failure. If Mem0 fails, restore the previous systemd unit and environment file; do not perform destructive database cleanup as part of rollback.

## Validation

The user performs all tests and host operations on Debian. This document describes the target configuration, not a claim that it is already active.
