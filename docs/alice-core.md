# Alice Core — first local API

**Status:** the local API, Bearer authentication and non-streaming chat have been manually validated on Debian. OpenAI-compatible SSE streaming is now implemented in the repository and awaits local validation.

## Included

- `GET /health`: confirms the API process is alive. It does not check Ollama connectivity and remains unauthenticated for local liveness checks.
- `GET /v1/models`: exposes the single configured model as `alice-local`; requires a Bearer token.
- `POST /v1/chat/completions`: sends a bounded text conversation to the configured local Ollama model through PydanticAI; supports both regular JSON responses and OpenAI-compatible Server-Sent Events (SSE); requires a Bearer token.

The API accepts only plain-text `user` and `assistant` messages. It accepts at most 20 messages, each at most 4,000 characters, with a total prompt limit of 12,000 characters. The final message must be from the user. The model is fixed by server configuration; callers cannot select another Ollama model.

## Authentication

Set `ALICE_API_KEY` to a private random value of at least 32 characters. Generate one with:

```bash
openssl rand -hex 32
```

Do not commit the key or paste it into chat. The API rejects OpenAI-compatible requests when the key is missing or shorter than 32 characters (HTTP 503), and rejects missing or incorrect Bearer tokens (HTTP 401). The health endpoint intentionally remains unauthenticated.

## Streaming behavior

When `stream=true`, Alice uses PydanticAI's `Agent.run_stream()` and streams text deltas as OpenAI-compatible `chat.completion.chunk` SSE frames. The stream ends with a final chunk containing `finish_reason: "stop"` and the `data: [DONE]` terminator.

The configured chat timeout applies to the streaming run. If the model fails or times out after the HTTP stream has started, Alice emits a bounded SSE error object and then the `[DONE]` terminator; it cannot change the already-sent HTTP status. Client cancellation closes the stream context.

For manual inspection, use `curl -N` so curl does not buffer the event stream.

## Install and run

After syncing the repository on Debian:

```bash
uv sync --locked
ALICE_API_KEY='your-private-key' uv run uvicorn alice.main:app --host 127.0.0.1 --port 8000
```

Keep the process bound to loopback until the Docker integration network has been reviewed. Do not change the bind address to `0.0.0.0` or expose port 8000 to the LAN. Open WebUI container connectivity is a separate integration step; use a dedicated Docker bridge gateway and restrict the listener to that interface rather than exposing Alice broadly.

## Manual smoke check

In another terminal, verify liveness:

```bash
curl -fsS http://127.0.0.1:8000/health
```

Verify that unauthenticated model access is rejected:

```bash
curl -i http://127.0.0.1:8000/v1/models
```

Then test with the same private key, without putting the literal key in shell history:

```bash
read -rsp 'Alice API key: ' ALICE_API_KEY; echo
curl -fsS http://127.0.0.1:8000/v1/models \
  -H "Authorization: Bearer $ALICE_API_KEY"
```

Non-streaming chat:

```bash
curl -X POST http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $ALICE_API_KEY" \
  -d '{
    "model": "alice-local",
    "messages": [{"role": "user", "content": "Hola, ¿quién eres?"}],
    "stream": false
  }'
```

Streaming chat:

```bash
curl -N -X POST http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $ALICE_API_KEY" \
  -d '{
    "model": "alice-local",
    "messages": [{"role": "user", "content": "Saluda en una frase."}],
    "stream": true
  }'
```

Unset the key when finished:

```bash
unset ALICE_API_KEY
```

## Current limitations

- Conversation/session persistence is not implemented.
- There is no Cognee integration or long-term memory.
- There are no tools, MCP servers, approvals or autonomous actions.
- `/health` is a liveness check, not a dependency readiness check.
- Streaming errors occurring after the HTTP response starts are delivered as SSE error frames rather than HTTP error statuses.

These limitations are intentional for this first increment. Add only what is needed for the next verified integration step.
