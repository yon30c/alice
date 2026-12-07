# Production deployment record

**Last confirmed server state:** 2026-12-05, before the Mem0 repository cutover.

## Existing deployment

Alice Core was confirmed running on Debian 13 host `greed` as a systemd service.

| Item | Last confirmed value |
|---|---|
| systemd unit | `alice.service` |
| Service account | `greed` |
| Checkout | `/home/greed/alice` |
| Python environment | `/home/greed/alice/.venv` |
| ASGI application | `alice.main:app` |
| Listener | `172.21.0.1:8000` |
| Docker network | `open-webui_default` |
| HTTP model ID | `alice-local` |
| Agent model | `gemma4:e2b-it-q4_K_M` |
| Previous memory engine | Cognee 1.6.11 |

The unit was enabled and active. It listened on the Open WebUI Docker bridge address, not on all interfaces. Authenticated model discovery and an Open WebUI chat were confirmed.

## Current repository state

The repository has since been changed to use Mem0 OSS directly. This is a code change only; it does not mean the running Debian service has been updated.

The existing private environment file and installed systemd unit still require an operator-controlled update. The new target uses PostgreSQL + pgvector and `/srv/alice/mem0/history.db`. No server database, package, environment, service or storage changes are claimed here.

## Cutover safety

- Preserve the existing listener `172.21.0.1:8000`.
- Keep the existing Open WebUI and Ollama services unchanged.
- Configure a dedicated Mem0 database and role.
- Keep the previous Cognee database objects and storage untouched during the first Mem0 validation.
- Keep a backup of the current private environment and systemd unit before replacing them.
- If Mem0 does not initialize, restore the previous unit and environment. Do not perform destructive cleanup as part of rollback.

## Operator commands

```bash
sudo systemctl status alice.service --no-pager
sudo journalctl -u alice.service -n 100 --no-pager
sudo systemctl restart alice.service
```

## Pending verification

The user must confirm dependency installation, Mem0 startup, PostgreSQL/pgvector access, local embedding-model detection, all memory operations, restart persistence and graceful failure before this record can be updated to show the new deployment as operational.
