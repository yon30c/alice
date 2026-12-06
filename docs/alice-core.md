# Alice Core — first local API

**Status:** Alice Core is deployed and operational on Debian. The local API, Bearer authentication, model discovery and Open WebUI chat were verified. The Cognee-backed memory engine and Gateway are completed. A source review found that chat does not yet perform automatic pre-generation memory retrieval; the Memory Orchestrator is designed separately and its implementation is pending. OpenAI-compatible SSE streaming remains implemented but awaits its separate local validation.

## Included

- `GET /health`: confirms the API process is alive. It does not check Ollama connectivity and remains unauthenticated for local liveness checks.
- `GET /v1/models`: exposes the single configured model as `alice-local`; requires a Bearer token.
- `POST /v1/chat/completions`: sends a bounded text conversation to the configured local Ollama model through PydanticAI; supports both regular JSON responses and OpenAI-compatible Server-Sent Events (SSE); requires a Bearer token.

The API accepts only plain-text `user` and `assistant` messages. It accepts at most 20 messages, each at most 4,000 characters, with a total prompt limit of 12,000 characters. The final message must be from the user. The model is fixed by server configuration; callers cannot select another Ollama model.

## Authentication

Alice v0.1 is deliberately single-owner. `ALICE_API_KEY` is the bearer credential for the one configured owner; it is not a multi-user account system and it does not identify separate Open WebUI users. Open WebUI's own browser login is not a trusted identity assertion to Alice because Open WebUI forwards a shared API credential. Do not expose this backend to untrusted users or the public LAN. Keep Alice bound to loopback or a dedicated, access-restricted Docker network, and restrict who can use the Open WebUI instance.

The Cognee identity is separate from HTTP authentication. Alice uses one dedicated, non-superuser Cognee user selected by the protected `ALICE_MEMORY_USER_ID` setting. `ALICE_COGNEE_USER_EMAIL` must match its reserved `.invalid` email. `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` must point to existing, separate safe directories, and `COGNEE_ENV_FILE` must select the exact protected Cognee environment file. The model, chat body, retrieved memories and HTTP headers cannot select or override the Cognee identity, storage roots or dataset owner. The agent distinguishes a successful empty recall from a memory-backend error and treats `remember_memory` status `stored` as confirmation of a completed write. The operator-only provisioning command creates/verifies the identity; model tools cannot administer Cognee users or roles.

Set `ALICE_API_KEY` to a private random value of at least 32 characters. Generate one with:

```bash
openssl rand -hex 32
```

Do not commit the key or paste it into chat. The API rejects OpenAI-compatible requests when the key is missing or shorter than 32 characters (HTTP 503), and rejects missing or incorrect Bearer tokens (HTTP 401). The health endpoint intentionally remains unauthenticated. Memory tools are exposed only through the typed, owner-scoped MemoryGateway functions registered on the local agent; they do not accept a Cognee user ID from the client.

## Streaming behavior

When `stream=true`, Alice uses PydanticAI's `Agent.run_stream()` and streams text deltas as OpenAI-compatible `chat.completion.chunk` SSE frames. The stream ends with a final chunk containing `finish_reason: "stop"` and the `data: [DONE]` terminator.

The configured chat timeout applies to the streaming run. If the model fails or times out after the HTTP stream has started, Alice emits a bounded SSE error object and then the `[DONE]` terminator; it cannot change the already-sent HTTP status. Client cancellation closes the stream context.

For manual inspection, use `curl -N` so curl does not buffer the event stream.

## Install and run

After syncing the repository on Debian, select the protected Cognee environment file in the process environment before starting Uvicorn. The example assumes the private file is the repository's `.env`; adapt the path if it is stored elsewhere. Do not print or commit its contents.

```bash
uv sync --locked
export COGNEE_ENV_FILE="$(realpath .env)"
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
- Automatic pre-generation recall is wired through the Memory Orchestrator for both streaming and non-streaming requests. It uses the existing MemoryGateway, bounds retrieved context, marks it as untrusted reference data, and degrades gracefully when retrieval is unavailable. Source implementation and focused tests are committed; operator test/host validation remains pending. See `docs/memory-orchestrator-design.md`; the Cognee memory phase itself remains closed.
- Automatic post-turn memory formation is not implemented; `remember_memory` remains model-invoked. Its presence does not guarantee automatic capture.
- The local agent exposes typed, owner-scoped Cognee MemoryGateway tools for dataset listing/creation, literal-text memory, recall, item inspection, update, exact-item forgetting and dataset deletion. Cognee owns its native dataset and graph/vector lifecycle; Alice does not add a parallel worker, proxy or recovery engine. The FastAPI lifespan performs a read-only startup configuration/identity check. If Cognee or its relational backend is unavailable at startup, Alice logs a sanitized warning and continues serving chat; Gateway operations retry identity/configuration on demand. LadybugDB and LanceDB engine availability is checked lazily on the first operation that needs them; tool failures are logged without raw backend details and do not fail chat. Startup does not create users, datasets, memories or migrations, and graph/vector engines remain lazy until a memory operation. The memory integration and guarded production persistence validation are complete, and Alice Core is deployed. The production memory smoke was executed as a separately guarded operator action; routine documentation or deployment work must not repeat production writes. Alice may manage its own memory and datasets autonomously; human approval remains reserved for server administration (software, services, Docker, PostgreSQL administration, OS/network/credentials/deployment). Cognee logical deletion does not guarantee immediate byte-level erasure from LanceDB/Ladybug files. The selected design is embedded Ladybug graph + embedded LanceDB vectors + PostgreSQL relational metadata + local Ollama. The service still requires a non-root process, dedicated system/data roots, disabled automatic migrations, and the compatible Ladybug JSON extension available locally. See `docs/memory-gateway-contract.md` and `docs/cognee-native-integration.md`.
- There are no MCP servers, approval workflows or general-purpose autonomous server actions. The local agent exposes only typed, owner-scoped memory tools; it has no shell, Docker, PostgreSQL administration or host-management capability.
- `/health` is a liveness check, not a dependency readiness check.
- Streaming errors occurring after the HTTP response starts are delivered as SSE error frames rather than HTTP error statuses.

These limitations are intentional for this first increment. Add only what is needed for the next verified integration step.
