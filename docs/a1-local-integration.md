# Mem0 server validation

This procedure is for the user's Debian server after the repository changes have been synchronized. It is a manual validation checklist, not evidence that the commands have already run.

## 1. Review PostgreSQL without deleting anything

Confirm PostgreSQL 17 is running and pgvector is available:

```bash
sudo -u postgres psql -d postgres -c "SELECT version();"
sudo -u postgres psql -d postgres -c "SELECT name, default_version, installed_version FROM pg_available_extensions WHERE name = 'vector';"
```

Use a dedicated database and non-superuser role for Mem0. Do not reuse a Cognee schema or drop existing Cognee objects as part of the first cutover. Configure the private `MEM0_DATABASE_URL` in `/home/greed/alice/.env`.

## 2. Prepare local history storage

```bash
sudo install -d -o greed -g greed -m 0700 /srv/alice/mem0
```

The private environment should contain:

- `MEM0_DATABASE_URL` — PostgreSQL connection string for the dedicated Mem0 database.
- `MEM0_HISTORY_DB_PATH=/srv/alice/mem0/history.db`.
- `MEM0_TELEMETRY=false`.
- `ALICE_MEMORY_LLM_MODEL=mimo-v2.6:latest`.
- `ALICE_EMBEDDING_MODEL=embeddinggemma-2:740m-q8_0`.

Keep credentials out of shell history, logs and Git.

## 3. Resolve dependencies

From the repository checkout:

```bash
uv lock
uv sync --locked
```

Review and commit the resulting `uv.lock` change before treating dependency resolution as complete.

## 4. Preserve the current service boundary

Update the installed systemd unit from `deploy/systemd/alice.service.in`, retaining the already verified Open WebUI bridge bind address. Ensure the unit has `ReadWritePaths=/srv/alice/mem0` and `MEM0_TELEMETRY=false`.

Do not widen the listener or change Ollama/Open WebUI configuration.

## 5. Start and inspect

```bash
sudo systemctl daemon-reload
sudo systemctl restart alice.service
sudo systemctl status alice.service --no-pager
sudo journalctl -u alice.service -n 100 --no-pager
```

Expected startup log: `Alice Mem0 client initialized`. PostgreSQL uses a lazy connection pool, so actual database connectivity is confirmed by the first memory operation. If it reports memory unavailable, inspect the sanitized startup warning and verify the database URL and installed embedding model. A database connection or pgvector permission problem may only appear on the first memory operation. Chat may remain available while memory is unavailable.

## 6. Memory operation checks

Using Open WebUI, ask Alice to:
1. Remember a clearly identifiable test fact.
2. Recall that fact using a related query.
3. List memories and identify the new memory ID.
4. Update that exact memory.
5. Recall the updated content.
6. Forget that memory and verify it no longer appears.
7. Only after the individual checks, optionally test clearing the entire Alice memory if the database contains no valuable records.

Restart Alice and verify that the remaining memory persists. Confirm that `/srv/alice/mem0/history.db` exists and is owned by `greed`.

## 7. Failure and privacy checks

- Stop PostgreSQL temporarily only if safe to do so; confirm chat remains available and memory operations report failure.
- Confirm the configured embedding model is detected locally and that Alice does not trigger an Ollama pull.
- Confirm `MEM0_TELEMETRY=false` is present in the service environment.
- Confirm no secrets appear in the journal.

Do not drop Cognee tables, schemas, roles, files or directories until Mem0 passes validation and the user explicitly approves cleanup.

## Validation ownership

The user runs all commands and tests on Debian. Do not mark this procedure complete until actual server output has been reviewed.
