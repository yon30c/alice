# Alice Core — first local API

**Status:** initial implementation; not yet run or validated on Debian.

## Included

- `GET /health`: confirms the API process is alive. It does not check Ollama connectivity.
- `GET /v1/models`: exposes the single configured model as `alice-local`.
- `POST /v1/chat/completions`: sends a bounded text conversation to the configured local Ollama model through PydanticAI and returns a non-streaming OpenAI-compatible response.

The API accepts only plain-text `user` and `assistant` messages. It accepts at most 20 messages, each at most 4,000 characters, with a total prompt limit of 12,000 characters. The final message must be from the user. The model is fixed by server configuration; callers cannot select another Ollama model.

## Install and run

After syncing the repository on Debian, regenerate the lockfile because FastAPI and Uvicorn were added:

```bash
uv lock
uv sync --locked
uv run uvicorn alice.main:app --host 127.0.0.1 --port 8000
```

The service binds to loopback by default in this example. Do not change the bind address to `0.0.0.0` or expose port 8000 to the LAN before an authentication and deployment-network review. Open WebUI container connectivity is a separate integration step; do not guess Docker network names or alter existing containers.

## Manual smoke check

In another terminal:

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/v1/models
curl -fsS http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "alice-local",
    "messages": [{"role": "user", "content": "Hola, ¿quién eres?"}],
    "stream": false
  }'
```

Expected behavior: health returns `{"status":"ok","service":"alice-core"}`; the model list contains `alice-local`; chat returns an assistant message. A missing/unavailable local model produces a bounded service error rather than a fabricated answer.

## Current limitations

- Streaming is not implemented. Requests with `stream=true` return HTTP 501.
- There is no API authentication yet. Keep the process on loopback.
- There is no conversation/session persistence yet.
- There is no Cognee integration or long-term memory.
- There are no tools, MCP servers, approvals or autonomous actions.
- `/health` is a liveness check, not a dependency readiness check.

These limitations are intentional for this first increment. Add only what is needed for the next verified integration step.
