# Native Cognee integration — first gate

**Status:** additive configuration integration; not enabled by the active MemoryGateway.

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
- The helper is additive and is not yet called by `MemoryGateway`. The active route and its current authorization flow are unchanged.

## Run the configuration-only gate

Use the existing disposable Python environment containing the compatible local builds of Cognee, LanceDB and Pylance. Create a dedicated directory under the repository's `.artifacts` directory, with separate existing `system` and `data` subdirectories. Put a complete Cognee test environment file inside that disposable directory.

The configuration-only gate does **not** require a running PostgreSQL server or a real database. Cognee's relational settings are read during configuration, but this script never creates a relational engine or opens a connection. Set `DB_PROVIDER=postgres` and use clearly fake, non-secret connection placeholders for this gate. A real, separately provisioned disposable PostgreSQL database is required only for the later functional `remember()/recall()` gate.
- `GRAPH_DATABASE_PROVIDER=ladybug`;
- `GRAPH_DATASET_DATABASE_HANDLER=ladybug`;
- `VECTOR_DB_PROVIDER=lancedb`;
- `VECTOR_DATASET_DATABASE_HANDLER=lancedb`;
- `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` pointing to the two pre-created directories under the disposable root;
- `ENABLE_BACKEND_ACCESS_CONTROL=true`.

Do not copy production credentials or point this test at the active database. Keep the placeholder values until the functional gate is designed and a dedicated test database is explicitly provisioned.

Set `COGNEE_ENV_FILE` before starting Python. Cognee uses that file instead of searching for the normal project/package `.env`; it does not merge the two files.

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

A passing result proves configuration only. The next gate will use a separately provisioned disposable database and an explicitly scoped test identity/dataset to exercise Cognee's native `remember()` and `recall()` APIs. The production MemoryGateway remains disabled until that round trip and the subsequent deletion/update checks are validated by the user.

No tests were run while preparing this change.
