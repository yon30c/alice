# Production deployment and operational status

**Status:** initial production deployment completed and verified on Debian host `greed`. See [the production deployment record](production-deployment-record.md) for the exact observed results.

## Deployed architecture

| Concern | Production configuration |
|---|---|
| Host | Debian 13 server `greed` |
| Service | systemd unit `alice.service`, enabled and active |
| Unix account | `greed` (non-root) |
| Checkout | `/home/greed/alice` |
| Python environment | `/home/greed/alice/.venv` |
| ASGI application | `alice.main:app`, served by Uvicorn |
| Listener | `172.21.0.1:8000` |
| Consumer | Existing Open WebUI container through `open-webui_default` |
| HTTP model ID | `alice-local` |
| Inference | Existing local Ollama |
| Agent model | `gemma4:e2b-it-q4_K_M` |
| Private environment | `/home/greed/alice/.env` |
| Cognee environment selector | `COGNEE_ENV_FILE=/home/greed/alice/.env` |
| Memory | Cognee 1.6.11; PostgreSQL metadata; LadybugDB graph; LanceDB vectors |

Alice does not deploy duplicate Ollama, Open WebUI, PostgreSQL, graph, or vector services. Neo4j and PGVector are not part of this design.

## Environment and authentication

The service loads the private `.env` through systemd `EnvironmentFile` and explicitly selects the same absolute file through `COGNEE_ENV_FILE`. The file is owned by `greed:greed` with mode `0600`. It contains `ALICE_API_KEY`; secret values and the Cognee identity UUID must never be copied into repository documentation.

The HTTP API uses Bearer authentication for OpenAI-compatible endpoints. Verification returned HTTP 401 for `GET /v1/models` without a token and returned the `alice-local` model when authenticated. `GET /health` is an unauthenticated liveness endpoint.

## Network boundary

Uvicorn binds only to `172.21.0.1:8000`, the host-side gateway address of the existing `open-webui_default` Docker bridge. It does not bind to `0.0.0.0` or the host LAN address. Open WebUI successfully completed a conversation with Alice after the service transition.

If Docker networks are recreated, verify the bridge address and Open WebUI connectivity before changing the unit. Do not widen the listener to the LAN or Internet as a workaround.

## Memory startup and autonomy boundary

FastAPI lifespan performs a read-only Cognee configuration and identity bootstrap. The production logs confirmed that Cognee loaded `/home/greed/alice/.env` and that Alice's configured Cognee identity and native memory configuration were ready.

Graph and vector engines remain lazy and initialize when a memory operation requires them. The successful pre-deployment production memory smoke is recorded in [the memory phase closure](memory-phase-closure.md); it is not repeated as part of routine deployment.

Alice may autonomously manage her own personal memory items and datasets. This does not authorize administration of PostgreSQL schema/migrations, credentials, host files, permissions, Docker, systemd, or infrastructure. Those operations remain operator-controlled.

## Service operations

Inspect the service and logs:

```bash
sudo systemctl status alice.service --no-pager
sudo systemctl is-enabled alice.service
sudo journalctl -u alice.service -n 100 --no-pager
sudo journalctl -u alice.service -f
```

Operator-controlled lifecycle:

```bash
sudo systemctl restart alice.service
sudo systemctl stop alice.service
sudo systemctl start alice.service
```

Restarting or stopping Alice interrupts the Open WebUI connection. Do not run lifecycle commands from Alice's model tools.

## Confirmed deployment checks

- systemd reported the unit as loaded, enabled, and active (running).
- Uvicorn listened on `172.21.0.1:8000`.
- `GET /health` returned HTTP 200 with `{"status":"ok","service":"alice-core"}`.
- Unauthenticated `GET /v1/models` returned HTTP 401.
- Authenticated `GET /v1/models` returned `alice-local`.
- Cognee 1.6.11 loaded the selected private environment file.
- Alice's Cognee identity and native configuration initialized successfully.
- The operator confirmed a successful conversation from Open WebUI.

These checks verify the initial service deployment and chat path. They do not constitute a backup/restore rehearsal, a retrieval-quality benchmark, or a full memory engine startup benchmark.

## Known caveats and remaining hardening

- Cognee warned that `gemma4:e2b-it-q4_K_M` has not been validated for structured graph extraction. Alice starts and responds, but extraction quality may vary.
- Cognee logged backend access control and multi-tenant mode as enabled. Alice still uses one configured dedicated Cognee identity; this is not a human multi-account feature.
- The production memory persistence smoke ran under the operator's shell identity before deployment. It was not repeated under systemd; the service startup did confirm the same configured identity.
- `/health` is liveness only and does not prove that Ollama or memory backends are available for every operation.
- A coordinated backup and restore procedure for PostgreSQL metadata and both Cognee storage roots remains to be designed and rehearsed.
- Monitoring/alerting beyond systemd and the current health endpoint remains future operational hardening.
- Vector/hybrid retrieval quality and graph extraction quality have not been comprehensively benchmarked.

## Deployment boundary

The initial deployment is complete. Do not reinstall dependencies, rerun the completed memory smoke, change database backends, replace models, or modify the server configuration merely to update documentation. Any future host, credential, permission, service, database, or infrastructure change remains a separate operator-controlled action.
