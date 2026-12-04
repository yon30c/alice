# Alice Core — first local API

**Status:** the local API, Bearer authentication and non-streaming chat have been manually validated on Debian. OpenAI-compatible SSE streaming is now implemented in the repository and awaits local validation.

## Included

- `GET /health`: confirms the API process is alive. It does not check Ollama connectivity and remains unauthenticated for local liveness checks.
- `GET /v1/models`: exposes the single configured model as `alice-local`; requires a Bearer token.
- `POST /v1/chat/completions`: sends a bounded text conversation to the configured local Ollama model through PydanticAI; supports both regular JSON responses and OpenAI-compatible Server-Sent Events (SSE); requires a Bearer token.

The API accepts only plain-text `user` and `assistant` messages. It accepts at most 20 messages, each at most 4,000 characters, with a total prompt limit of 12,000 characters. The final message must be from the user. The model is fixed by server configuration; callers cannot select another Ollama model.

## Authentication

Alice v0.1 is deliberately single-owner. `ALICE_API_KEY` is the bearer credential for the one configured owner; it is not a multi-user account system and it does not identify separate Open WebUI users. Open WebUI's own browser login is not a trusted identity assertion to Alice because Open WebUI forwards a shared API credential. Do not expose this backend to untrusted users or the public LAN. Keep Alice bound to loopback or a dedicated, access-restricted Docker network, and restrict who can use the Open WebUI instance.

The server-side owner-to-Cognee UUID mapping is separate from this credential and must be stored in protected process environment. The initial resolver requires `ALICE_MEMORY_HUMAN_USER_ID`, `ALICE_MEMORY_TENANT_ID`, `ALICE_MEMORY_SERVICE_USER_ID` and `ALICE_MEMORY_DATASET_ID`, plus the existing `ALICE_MEMORY_DATABASE_URL`. The client, chat body, model, retrieved memories and arbitrary headers must never choose `human_user_id`, `tenant_id`, `service_user_id` or `dataset_id`. Until all four identifiers are explicitly configured and verified by the operator-controlled bootstrap, memory operations remain disabled; ordinary chat may continue.

Set `ALICE_API_KEY` to a private random value of at least 32 characters. Generate one with:

```bash
openssl rand -hex 32
```

Do not commit the key or paste it into chat. The API rejects OpenAI-compatible requests when the key is missing or shorter than 32 characters (HTTP 503), and rejects missing or incorrect Bearer tokens (HTTP 401). The health endpoint intentionally remains unauthenticated. Future memory endpoints can use `require_memory_authorization()`, which authenticates first and then performs read-only identity/scope validation; it is not attached to chat.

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
- There is no enabled Cognee integration or long-term memory. Identity resolution, read-only scope authorization and a lazy Cognee configuration/service-user adapter exist as disconnected building blocks; they are not called by chat or an HTTP memory endpoint.
- MemoryGateway remains blocked: pinned Cognee 1.6.11 source review found Neo4j initialization DDL and a Docker-dependent handler that can start/stop containers, PGVector collection DDL on missing stores, and several relational writes during remember/rollback. Public recall also records operations, search history and session state by default; a pinned internal `authorized_search()` path is the safer read candidate. The lazy adapter now fails closed unless telemetry, search history, session caching/feedback, last-access tracking and optional provenance tracking are disabled, and it verifies local Ollama providers plus a non-default Neo4j encryption key. These gates are not host-validated. The shared PGVector handler couples vector credentials to relational credentials. The current Neo4j Community backend cannot enforce least-privilege roles, so the runtime adapter now rejects it. A no-DDL adapter/no-Docker resolver would reduce side effects but would not solve Community's full-access privilege model; an Enterprise edition or another graph backend is required. See `docs/memory-gateway-contract.md` and `docs/cognee-1.6.11-call-path-review.md`; no Cognee runtime operation or memory provisioning has been performed.
- There are no tools, MCP servers, approvals or autonomous actions.
- `/health` is a liveness check, not a dependency readiness check.
- Streaming errors occurring after the HTTP response starts are delivered as SSE error frames rather than HTTP error statuses.

These limitations are intentional for this first increment. Add only what is needed for the next verified integration step.
