# Guarded production MemoryGateway validation

**Status:** completed successfully by the operator. The production identity check had already passed; this guarded procedure then validated a temporary production memory dataset and persistence across two fresh Python processes. The exact temporary dataset was removed and its absence verified.

## Scope and safety

The command requires the explicit `--confirm-production-write` acknowledgement. It performs the following sequence:

1. Validates the exact private `COGNEE_ENV_FILE` selected by the process.
2. Refuses any target except PostgreSQL `alice` on localhost:5432 as `alice_app`, the existing Alice identity, local Ollama endpoints, and existing storage roots below `/srv/alice/cognee`.
3. Requires backend access control, telemetry disabled, search-history logging disabled, and `ENABLE_AUTO_MIGRATIONS=false`.
4. Starts a fresh Python process that creates one uniquely named `alice_prod_validation_<uuid>` dataset and stores one harmless marker memory.
5. Exits that process completely, then starts a second fresh Python process. It verifies the dataset, PostgreSQL source metadata, local text file, and graph recall survived the process boundary; updates the marker; verifies the replacement through source read and graph recall; then deletes the exact source item and exact dataset.
6. Verifies that the temporary dataset is absent.

The script never calls migrations, changes schema, provisions users, modifies ACLs, changes host permissions, starts/restarts services, or accesses any pre-existing dataset for mutation. Its cleanup is restricted to the unique `alice_prod_validation_<32 lowercase hex characters>` name generated for that run. If automatic cleanup cannot be confirmed, it prints the exact dataset name and leaves a mode-0600 recovery state file in `/tmp`; do not delete unrelated datasets.

The check validates access using the Unix account that runs the command. Because Alice's service is not deployed/active, it does not claim to validate a future systemd service account.

## Historical execution procedure

Run as the existing Unix account that owns or has read/write/traverse access to the configured Cognee storage roots (currently the `greed` account), from the Alice repository root:

```bash
cd ~/alice
export COGNEE_ENV_FILE="$(realpath .env)"
.venv/bin/python scripts/cognee_production_memory_smoke.py --confirm-production-write
```

Do not print, paste, or share `.env`, database credentials, or the identity UUID. The command prints only validation results and sanitized exception classes.

Expected final line:

```text
PASS: production memory validation across two fresh Python processes.
```

If it fails, preserve the complete sanitized terminal output. If it reports `MANUAL CLEANUP REQUIRED`, retain the named state file and report the exact dataset name; do not manually remove files from LadybugDB/LanceDB or delete PostgreSQL rows.

## What the successful result proved

- The current execution account can access the configured production storage roots.
- The Gateway can load Alice's existing identity and use the approved PostgreSQL target with migrations disabled.
- A newly created production dataset and its source metadata/text survive after the first Python process exits.
- A fresh process can read the source and perform graph recall.
- The Gateway can update, recall, forget, and delete that exact temporary dataset.

It did not activate Alice, deploy the Gateway, validate a future service-manager identity, or authorize schema changes. The disposable runner remains separate and pinned to its own database on port 55432.

**Observed final result:**

```text
PASS: exact validation dataset removed and absence verified.
PASS: production memory validation across two fresh Python processes.
```

Do not rerun this production-write procedure as part of routine deployment. Any future production memory test requires a separate, explicit operator decision.
