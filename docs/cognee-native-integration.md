# Native Cognee integration — first gate

**Status:** COMPLETED. Native configuration and exact identity validation are integrated into FastAPI lifespan and the single-user Gateway. Disposable integration checks and guarded production memory/persistence validation passed; the deployed Alice systemd service initialized the same identity and native configuration successfully. See [memory phase closure](memory-phase-closure.md) and [production deployment record](production-deployment-record.md).

## Purpose

Alice should configure and call Cognee directly. Cognee owns graph/vector adapter selection and engine lifecycle. Alice should not add worker processes, RPC protocols, adapter factories, private monkey patches, or a parallel storage implementation unless a reproducible test demonstrates a need.

The selected storage remains:

- Cognee 1.6.11
- LadybugDB 0.22.3 for graph storage
- LanceDB 0.39.0 for vector storage
- PostgreSQL only for Cognee relational metadata, if required

## What was added

- `alice.cognee_native.configure_native_cognee()` applies Cognee's public configuration setters for the system/data roots and disables graph/vector subprocess mode.
- It checks the effective roots, selected LadybugDB/LanceDB providers and handlers, absence of a remote Ladybug URL, and disabled subprocess/shared-lock settings.
- `scripts/cognee_native_config_smoke.py` exercises that configuration in a disposable environment.
- The configuration helper now fails closed unless PostgreSQL relational metadata is selected, backend access control is explicitly enabled, and Cognee automatic migrations are explicitly disabled.
- The helper is called by `load_alice_cognee_user()` before the exact configured Cognee user is loaded. The Gateway then delegates dataset authorization and memory operations to Cognee's native APIs.

## FastAPI startup behavior

FastAPI's lifespan performs a read-only startup check:

1. Validate `COGNEE_ENV_FILE`, import Cognee so it loads that exact file, and verify Cognee resolved the same absolute path.
2. Resolve the configured Alice Cognee UUID and validate the existing, separate local storage roots from the now-loaded environment.
3. Apply and verify Cognee's native LadybugDB/LanceDB configuration through the public API.
4. Load the exact configured Cognee user by UUID and verify its reserved email and non-privileged state.

The same environment bootstrap runs before every MemoryGateway identity resolution. The bootstrap is idempotent: Python reuses the imported Cognee module, while Alice verifies the selected file before reading identity or storage settings. The process also pins the canonical environment-file path and the four identity/storage settings on first success; changing either later fails closed instead of silently mixing configuration from different sources.

The check does not create a Cognee user, dataset, source item or memory, and it does not run migrations. After loading the explicitly selected environment file, the native configuration gate also requires `TELEMETRY_DISABLED=1` and `COGNEE_LOG_SEARCH_HISTORY=false`; it rejects missing or enabled settings before any memory operation. It does not eagerly create graph/vector engines; those remain lazy until a memory operation. If Cognee configuration or the relational identity lookup is unavailable, Alice logs a sanitized warning and continues starting the chat API. The Gateway resolves and verifies the identity again on each operation, so it can recover after a temporary backend outage without an Alice restart. The startup flag is diagnostic only and does not disable or authorize memory tools. LadybugDB and LanceDB engines remain lazy, so their actual engine availability is first observed when a memory operation needs them. A failure in any memory tool is returned as a bounded error and logged by operation name and exception class only; it does not affect the chat endpoint.

Set `COGNEE_ENV_FILE` in the Alice process environment to the absolute path of the protected Cognee environment file before starting Uvicorn. It must be the same file used by the Gateway; Cognee does not merge it with another `.env`.

## Run the configuration-only gate

Use the existing disposable Python environment containing the compatible local builds of Cognee, LanceDB and Pylance. Create a dedicated directory under the repository's `.artifacts` directory, with separate existing `system` and `data` subdirectories. Put a complete Cognee test environment file inside that disposable directory.

The configuration-only gate does **not** require a running PostgreSQL server or a real database. Cognee's relational settings are read during configuration, but this script never creates a relational engine or opens a connection. Set `DB_PROVIDER=postgres` and use clearly fake, non-secret connection placeholders for this gate. A real, separately provisioned disposable PostgreSQL database is required only for the later functional `remember()/recall()` gate.
- `GRAPH_DATABASE_PROVIDER=ladybug`;
- `GRAPH_DATASET_DATABASE_HANDLER=ladybug`;
- `VECTOR_DB_PROVIDER=lancedb`;
- `VECTOR_DATASET_DATABASE_HANDLER=lancedb`;
- `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` pointing to the two pre-created directories under the disposable root;
- `DB_PROVIDER=postgres`.
- `ENABLE_BACKEND_ACCESS_CONTROL=true`.
- `ENABLE_AUTO_MIGRATIONS=false`; schema upgrades remain an explicit operator action.
- `TELEMETRY_DISABLED=1`;
- `COGNEE_LOG_SEARCH_HISTORY=false`.

Do not copy production credentials or point this test at the active database. Keep the placeholder values until the functional gate is designed and a dedicated test database is explicitly provisioned.

Set `COGNEE_ENV_FILE` to the exact absolute private environment file before starting Python (including in the Alice service environment). Cognee uses that file instead of searching for a project/package `.env`; it does not merge the two files.

Example (adapt only the disposable path):

```bash
VENV="$PWD/.artifacts/lancedb-0.39.0-cpu-compat/test-venv"
SMOKE="$PWD/.artifacts/cognee-native-smoke"
mkdir -p "$SMOKE/system" "$SMOKE/data"
export ALICE_COGNEE_SMOKE_ROOT="$(realpath "$SMOKE")"
export COGNEE_ENV_FILE="$ALICE_COGNEE_SMOKE_ROOT/cognee.env"
export SYSTEM_ROOT_DIRECTORY="$ALICE_COGNEE_SMOKE_ROOT/system"
export DATA_ROOT_DIRECTORY="$ALICE_COGNEE_SMOKE_ROOT/data"
"$VENV/bin/python" scripts/cognee_native_config_smoke.py
```

Before running, create `cognee.env` at the shown path with the isolated settings above. Include the two root-directory values in the file itself because Cognee loads this file with override enabled. Do not place production secrets in it.

## Gate boundary

This first gate only imports Cognee and verifies effective in-process configuration. It does not connect to PostgreSQL, initialize schemas, create users/datasets, create graph/vector engines, call Ollama, or read/write memory.

This configuration-only check was an initial gate. The user subsequently completed the functional disposable-database checks for native `remember()`, `recall()`, `forget()`, Gateway item listing/reading/deletion, native `update()` (incremental and full rebuild), and Gateway update behavior. See the [simplification audit](cognee-integration-simplification-audit.md) for the exact scope and limitations. The functional memory phase and guarded production validation are complete. Alice Core has since been deployed; the service deployment is documented in [the production deployment record](production-deployment-record.md).

This document records the original configuration gate; subsequent user-run tests and runtime checks are recorded in the linked phase-closure and production-validation documents.
