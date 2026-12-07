# Operations

## Existing deployment

Alice Core is deployed as a systemd service on Debian host `greed`, running as user `greed` from `/home/greed/alice`. It uses the existing Open WebUI bridge listener and existing Ollama service. Preserve the current bind address and network boundary.

The repository now contains the Mem0 integration, but the installed service has not yet been switched or validated. Follow the pending host checklist in [the roadmap](roadmap.md).

## Memory data

- PostgreSQL 17 + pgvector: Mem0 vector collection `alice_memories`.
- SQLite: `/srv/alice/mem0/history.db`.
- Private environment: `/home/greed/alice/.env`.
- Mem0 telemetry: disabled.
- The embedding model must already exist in Ollama; Alice will not pull it automatically.

Back up both PostgreSQL and the SQLite history file. SQLite contains change history and conversation messages. Keep the history directory private (mode 0700) and the database file private (mode 0600).

## Host transition checklist

1. Inspect PostgreSQL databases, roles and pgvector availability without deleting existing objects.
2. Create or select a dedicated Mem0 database and non-superuser role.
3. Create `/srv/alice/mem0` owned by `greed:greed`, mode 0700.
4. Update the private `.env` with `MEM0_DATABASE_URL`, `MEM0_HISTORY_DB_PATH`, model names and existing Alice settings.
5. Regenerate `uv.lock` and synchronize the virtual environment.
6. Update the installed systemd unit from the repository template while preserving the verified Open WebUI bind address.
7. Restart Alice and inspect the journal.
8. Run the memory operation and persistence checks from the user-run server test procedure.

Do not drop Cognee tables, schemas, roles, files or directories until the new Mem0 setup has been verified and the user explicitly approves cleanup. Cognee data is disposable, but cleanup should not be mixed into the first service cutover.

## Service commands

```bash
sudo systemctl status alice.service --no-pager
sudo journalctl -u alice.service -n 100 --no-pager
sudo systemctl restart alice.service
```

The user owns host validation. Repository work does not imply that tests or deployment have succeeded.
