# Production deployment record

**Status:** deployed and operational. Recorded 2026-12-05 (server local time).

## Confirmed deployment

Alice Core is running on the Debian 13 host `greed` as a systemd service.

| Item | Confirmed value |
|---|---|
| systemd unit | `alice.service` |
| Unit file | `/etc/systemd/system/alice.service` |
| Service account | `greed` (non-root) |
| Working directory | `/home/greed/alice` |
| Python environment | `/home/greed/alice/.venv` |
| ASGI application | `alice.main:app` |
| Listener | `172.21.0.1:8000` |
| Docker network | `open-webui_default` bridge; host gateway `172.21.0.1` |
| Cognee environment selector | `COGNEE_ENV_FILE=/home/greed/alice/.env` |
| HTTP model ID | `alice-local` |
| Agent model | `gemma4:e2b-it-q4_K_M` |
| Cognee | `1.6.11` |

The unit is enabled for automatic startup and was observed as `active (running)`. The service is bound to the Open WebUI Docker bridge address, not `0.0.0.0` or the host LAN address.

## Environment and secret handling

The private environment file is `/home/greed/alice/.env`, owned by `greed:greed` with mode `0600`. It contains `ALICE_API_KEY`; its value is intentionally not recorded here. The unit loads the file using systemd `EnvironmentFile` and explicitly sets the absolute `COGNEE_ENV_FILE` path.

Do not copy secrets, API-key values, database credentials, or the Cognee identity UUID into Git, logs, issue comments, or this document. The previous empty masked unit was preserved at `/etc/systemd/system/alice.service.masked-backup`.

## Deployment verification

The operator confirmed all of the following:

- systemd reports `alice.service` as `loaded`, `enabled`, and `active (running)`;
- Uvicorn listens on `172.21.0.1:8000`;
- `GET /health` returned HTTP 200 with `{"status":"ok","service":"alice-core"}`;
- unauthenticated `GET /v1/models` returned HTTP 401;
- authenticated `GET /v1/models` returned the model ID `alice-local`;
- Cognee loaded settings from `/home/greed/alice/.env`;
- Alice's Cognee identity and native memory configuration initialized successfully during application startup;
- Open WebUI successfully completed a conversation with Alice; the operator confirmed Alice is working.

These checks establish service startup, HTTP authentication, model discovery and a successful Open WebUI chat path. They are not a benchmark of memory retrieval quality or a backup/restore validation.

## Runtime behavior and caveats

- `/health` is a liveness endpoint; HTTP 200 alone does not prove Ollama or memory backends are available.
- Cognee graph/vector engines remain lazy and initialize when a memory operation requires them. Startup validates the Cognee configuration and Alice identity but does not eagerly initialize both engines.
- Cognee emitted a warning that `gemma4:e2b-it-q4_K_M` has not been validated for structured graph extraction. Alice can continue operating, but extraction quality may vary. This warning is not a startup failure.
- Cognee logged backend access control and multi-tenant mode as enabled, inherited from `ENABLE_BACKEND_ACCESS_CONTROL`. Alice still uses one configured, dedicated Cognee identity; this setting does not mean that Alice has a human multi-account product.
- The production memory persistence smoke was completed before deployment under the operator's shell identity. The systemd process has since initialized the same configured identity successfully, but the smoke test was not repeated under systemd, in accordance with the decision not to repeat completed memory tests.

## Operator commands

Run these on `greed`:

```bash
sudo systemctl status alice.service --no-pager
sudo systemctl is-enabled alice.service
sudo journalctl -u alice.service -n 100 --no-pager
sudo journalctl -u alice.service -f
sudo systemctl restart alice.service
sudo systemctl stop alice.service
sudo systemctl start alice.service
```

Restarting or stopping Alice interrupts the Open WebUI connection. Service lifecycle and host administration remain operator-controlled; Alice's autonomy over her personal memory does not grant permission to administer systemd, credentials, Docker, PostgreSQL, host permissions, or infrastructure.

## Remaining operational work

The initial deployment is operational. The following are separate hardening tasks and are not represented as completed:

- coordinated backup and restore procedure for PostgreSQL metadata and both Cognee storage roots;
- restore rehearsal and documented recovery objectives;
- monitoring/alerting beyond systemd journal and the current liveness endpoint;
- separate validation/benchmarking of vector and hybrid retrieval quality;
- evaluation of graph extraction quality with the current Gemma model.

No migrations, dependency reinstall, model replacement, database/backend substitution, or additional memory smoke test is part of this deployment record.
