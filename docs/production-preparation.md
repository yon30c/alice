# Production preparation and activation boundary

**Status:** preparation in GitHub only. No production service has been installed, started, restarted, or enabled. Applying host configuration and activating Alice require separate explicit operator approval.

## Purpose

Prepare the existing Alice Core for a controlled single-owner deployment on the Debian host, integrating with the already-running Ollama and Open WebUI services. This document is a deployment plan, not an instruction to execute it now.

## Fixed production architecture

| Concern | Selected configuration |
|---|---|
| Host | Existing Debian 13 server `greed` |
| Application | Alice Core, FastAPI + Uvicorn + PydanticAI |
| Python environment | Repository-managed `.venv`, Python 3.13, installed from committed `uv.lock` with `uv sync --locked --no-dev` |
| HTTP API | OpenAI-compatible API, model ID `alice-local` |
| Inference | Existing Ollama at `127.0.0.1:11434` |
| Agent model | `gemma4:e2b-it-q4_K_M` |
| Embeddings | `embeddinggemma-2:740m-q8_0` |
| Memory | Cognee 1.6.11; PostgreSQL 17 metadata; LadybugDB 0.22.3 graph; LanceDB 0.39.0 vectors |
| Memory data roots | Existing `/srv/alice/cognee/system` and `/srv/alice/cognee/data` |
| Private environment | `/home/greed/alice/.env`, selected explicitly through `COGNEE_ENV_FILE` |
| HTTP authentication | One private `ALICE_API_KEY` bearer credential, at least 32 characters |
| Owner | One Alice instance; no multi-user identity or tenant system |

Do not add a second Ollama, Open WebUI, PostgreSQL, graph or vector service. Do not substitute Neo4j or PGVector.

## Reproducible Python environment

The repository already contains both `pyproject.toml` and the committed `uv.lock`; lockfile creation is not a remaining task. The project requires Python `>=3.13`. On the target host, confirm the checked-out revision and Python/uv versions before syncing. The intended install operation is `uv sync --locked --no-dev`, which must fail rather than silently rewrite an out-of-date lockfile. Do not run `uv lock` as part of deployment, because that would resolve dependencies instead of consuming the reviewed lock. Do not install globally or reuse an unrelated virtual environment. The command is documented for a later approved deployment; it has not been run on the host as part of this preparation.

Before deployment, verify that the locked dependency set installs on the actual Debian 13 / i7-3770 host. In particular, do not infer CPU compatibility from the lockfile alone: the existing AVX2 limitation means native packages must be checked on the target hardware. Keep the already selected LadybugDB and LanceDB backends; do not substitute databases to work around an installation issue without an explicit architecture decision.

## Deployment identity and filesystem

The application must run as a non-root Unix identity. The current repository checkout and Cognee storage are owned by the existing `greed` account, so the initial deployment plan is to run the service as `greed`, without creating a second service user or changing storage ownership.

Before installing a service, the operator must confirm that this account can:
- read the repository and its `.venv`;
- read the private environment file without exposing it to other users;
- traverse and write only to the existing Cognee system/data roots as required;
- access the local Ollama and PostgreSQL endpoints.

Do not recursively change ownership or permissions to make a service start. Resolve any mismatch explicitly and narrowly.

## Network boundary

The API must not listen on `0.0.0.0` or be exposed to the LAN or Internet. The intended consumer is the existing Open WebUI container through its dedicated Docker bridge path. A previous local integration used the host bridge gateway `172.21.0.1:8000`, but the bridge address and network membership must be confirmed immediately before deployment.

The final service unit must bind only to the verified host-side address reachable by Open WebUI. Keep `/health` as an unauthenticated liveness endpoint; protect `/v1/models` and `/v1/chat/completions` with the bearer key. Do not treat Open WebUI browser login as Alice API authentication.

## Environment contract

The private `.env` remains outside Git. The process must receive an absolute `COGNEE_ENV_FILE=/home/greed/alice/.env` before importing/initializing Cognee. The Cognee bootstrap validates the selected file and pins the identity/storage settings for the process.

Required production properties:
- PostgreSQL metadata provider and the already provisioned Alice identity.
- Native LadybugDB and LanceDB provider/handler pairs.
- Backend access control enabled.
- Automatic Cognee migrations disabled.
- Local Ollama endpoints for both LLM and embeddings.
- Existing, separate absolute Cognee system/data roots.
- `TELEMETRY_DISABLED=1` and `COGNEE_LOG_SEARCH_HISTORY=false`.
- A private `ALICE_API_KEY` with at least 32 characters.

Never copy real values from `.env` into repository files, terminal transcripts, issue comments or documentation. Do not regenerate or replace the existing Cognee identity. Do not place secrets in systemd unit text; use a root-readable/private environment-file mechanism appropriate to the final service design.

## Service lifecycle design

A non-installable starting template is kept at [`deploy/systemd/alice.service.in`](../deploy/systemd/alice.service.in). It contains the known checkout/storage paths and a deliberate `@ALICE_BIND_HOST@` placeholder. It must not be copied into `/etc/systemd/system` or enabled as-is.

Before converting that template into a final unit, confirm that systemd can parse the actual private `.env` as an `EnvironmentFile`, and check whether Cognee/Hugging Face libraries need writable cache paths outside the two Cognee roots. `ProtectHome=read-only` and `ProtectSystem=strict` are intentionally restrictive; adjust writable paths only from observed runtime requirements, not speculatively.

The eventual systemd unit should:
- run as the confirmed non-root service identity;
- use `/home/greed/alice` as its working directory;
- start the repository's installed Uvicorn executable directly;
- set the absolute `COGNEE_ENV_FILE`;
- bind only to the confirmed Open WebUI bridge address and the intended port;
- restart on unexpected process failure with a bounded delay;
- use a restrictive umask and systemd filesystem protections while allowing writes only to the two existing Cognee roots;
- stop cleanly and avoid running migrations or provisioning commands.

Do not install or enable a unit from this document. The exact unit and any systemd drop-ins will be finalized only after the Docker bridge address, effective filesystem access, and environment-file loading behavior are confirmed on the host.

## Operational behavior and limitations

- `GET /health` is liveness only; it does not establish Ollama or memory readiness.
- Memory is optional during Gateway startup. A memory startup failure is logged in sanitized form and does not block chat; memory operations retry identity/configuration on demand.
- A model/backend request failure must return a bounded error and must not be reported as a successful answer or memory mutation.
- The API key is required for OpenAI-compatible endpoints. Rotate it only through an explicit operator-managed secret change.
- The current API does not implement conversation/session persistence. Do not claim that Open WebUI history is equivalent to Alice-owned server-side session storage.
- Backups must include PostgreSQL metadata and both Cognee storage roots in a coordinated, documented manner. No backup or restore procedure is considered validated yet.
- The production memory smoke passed under the operator's shell identity; it did not validate the eventual systemd execution context.

## Preparation checklist

- [x] Close the memory implementation phase and record the successful production memory/persistence result.
- [x] Fix the application architecture and local-only model/backend choices.
- [x] Keep production memory startup validation read-only and automatic migrations disabled.
- [x] Keep service deployment and activation separate from memory validation.
- [x] Confirm that `pyproject.toml` and the committed `uv.lock` are present in the deployment branch; target-host revision and install validation remain pending.
- [ ] Confirm the current Open WebUI Docker bridge gateway and the narrow listener address.
- [ ] Confirm the service process identity and effective access to the repository, private environment file and Cognee roots.
- [x] Add a non-installable systemd template with a non-root account, restrictive defaults and an explicit bind-address placeholder.
- [ ] Validate the environment-file format and any required cache paths without exposing secrets.
- [ ] Finalize a systemd unit and its filesystem/network restrictions from those host facts.
- [ ] Define and document backup/restore and rollback procedures.
- [ ] Prepare a deployment command sequence that does not run migrations or provisioning.
- [ ] Obtain explicit approval before applying any host changes.
- [ ] Obtain a separate explicit approval before starting/enabling the Gateway.

## Activation gate

Activation is the final operator-controlled step, not part of repository preparation. Until the operator explicitly approves it, do not install or enable systemd units, start Uvicorn, change the Open WebUI connection, alter firewall/network settings, change file ownership, run migrations, or perform production memory writes.

The memory phase is closed. Remaining tasks belong to deployment and operational readiness; they must not reopen or expand the memory implementation scope.
