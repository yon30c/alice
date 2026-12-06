# Final disposable MemoryGateway integration check

**Purpose:** exercise the current single-user `MemoryGateway` end to end against the already provisioned disposable Cognee database and identity. This is not a production deployment or provisioning command.

## Safety boundary

The runner is intentionally pinned to the existing local smoke setup:

- PostgreSQL host `127.0.0.1` or `localhost`, port `55432`;
- database `alice_cognee_smoke`, user `alice_smoke`;
- Cognee identity UUID `b1fb4f85-c962-4e12-ad6b-b11d046a712c`;
- reserved smoke email beginning `alice-gateway-smoke-` and ending `.invalid`;
- `COGNEE_ENV_FILE` and both Cognee storage roots inside `ALICE_COGNEE_SMOKE_ROOT`;
- backend access control enabled and automatic migrations disabled.

The script refuses to run if these values do not match. It never creates users, runs migrations, changes ACLs, or accesses the production identity. It generates a unique dataset name, operates only on that dataset, and removes it in a `finally` cleanup path.

## Run on Debian

Use the existing Alice project virtual environment with Cognee 1.6.11 and the compatible local LanceDB/Pylance wheels installed.

From the repository root:

```bash
cd ~/alice

SMOKE="$PWD/.artifacts/cognee-native-smoke"

export ALICE_COGNEE_SMOKE_ROOT="$(realpath "$SMOKE")"
export COGNEE_ENV_FILE="$(realpath "$SMOKE/functional.env")"
export ALICE_MEMORY_USER_ID="b1fb4f85-c962-4e12-ad6b-b11d046a712c"
export ALICE_COGNEE_USER_EMAIL="alice-gateway-smoke-9b645f01@example.invalid"
export SYSTEM_ROOT_DIRECTORY="$ALICE_COGNEE_SMOKE_ROOT/system"
export DATA_ROOT_DIRECTORY="$ALICE_COGNEE_SMOKE_ROOT/data"

python scripts/cognee_memory_gateway_smoke.py
```

The selected `functional.env` must already contain the isolated PostgreSQL settings listed above, as well as the native LadybugDB/LanceDB and local Ollama configuration. Do not display or share that file; it contains a database credential.

## Expected result

The runner reports separate PASS lines for:

1. `remember`;
2. listing and reading the source item;
3. `update`, including preservation of the original item UUID;
4. graph `recall` returning the replacement fact;
5. exact-item `forget`;
6. dataset deletion and verification that the dataset is absent.

The final line is:

```text
PASS: final disposable MemoryGateway integration check.
```

If a step fails after the unique dataset name is selected, the runner attempts to delete only that exact dataset. It does not delete other datasets. A failure is not evidence that production is ready; inspect the local Cognee logs and report the sanitized output before proceeding.

## Production remains separate

A successful disposable check does not provision the production identity, migrate PostgreSQL, change host storage permissions, start Alice, or activate the Gateway. Those remain explicit operator actions after reviewing production paths, database state, service environment, and permissions.


## Recorded execution

The user successfully ran this final disposable runner after replacing the incompatible prebuilt LanceDB binary in the main virtual environment with the verified CPU-compatible LanceDB 0.39.0 and Pylance 12.0.0 wheels. The runner completed remember, source read, update with ID preservation, graph recall, exact-item deletion, dataset deletion and absence verification. This result applies only to the isolated smoke environment; it does not activate or validate production.
