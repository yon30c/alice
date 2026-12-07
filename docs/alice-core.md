# Alice Core

## API

Alice Core exposes an OpenAI-compatible API through FastAPI and PydanticAI.

- `GET /health`: process liveness.
- `GET /v1/models`: exposes `alice-local`; Bearer authentication required.
- `POST /v1/chat/completions`: local Ollama chat, streaming and non-streaming; Bearer authentication required.

The current API accepts plain-text user/assistant messages, up to 20 messages of 4,000 characters each, with a 12,000-character prompt limit. The final message must be from the user.

**Current limitation:** Alice does not yet assign persistent conversation IDs or own canonical conversation history. The current request is stateless; clients resend the message context on each call.

## Planned conversation contract

The intended direction is to preserve `POST /v1/chat/completions` and add an optional stable UUID `conversation_id` for persistent conversations. Open WebUI and the planned `alice-desktop` client should use this same API; the UI must not own the canonical transcript.

The detailed design and unresolved compatibility points are documented in [Conversation history and progressive context](conversation-context.md).

The following are design intentions, not implemented API guarantees:

- Requests without a conversation ID retain the legacy stateless compatibility behavior and do not silently attach to an earlier conversation.
- Explicit conversation creation and continuation will use a stable client-supplied identifier.
- Invalid IDs must be rejected, and a failed continuation must never be silently redirected to another conversation.
- The exact create-versus-continue discriminator remains undecided.
- Open WebUI's actual request shape, identifier availability, and full-history deduplication behavior must be inspected before implementation. Do not assume its chat ID is already mapped to `conversation_id`.
- Persistent requests must not append a client's entire prior transcript on every turn and thereby duplicate messages.

## Authentication

Alice is single-owner. `ALICE_API_KEY` is the Bearer credential for the owner. It must be a private random value of at least 32 characters and must never be committed or logged.

Generate a key with:

```bash
openssl rand -hex 32
```

The API returns HTTP 503 when the key is not configured and HTTP 401 for missing or incorrect credentials. `/health` remains an unauthenticated liveness endpoint.

Keep Alice reachable only through loopback or the dedicated, access-restricted Open WebUI Docker network. Do not expose it to the public LAN or Internet.

## Memory integration

Alice uses Mem0 OSS directly through one shared `AsyncMemory` instance. It is initialized in FastAPI's lifespan and closed at shutdown. There is no separate Mem0 server or Memory Gateway.

The agent has six memory tools: remember, recall, list, update, forget and clear. All operations use the fixed `user_id="alice"`; the model cannot select another identity.

Mem0 uses the existing local Ollama service for its LLM and embedder, PostgreSQL + pgvector for vectors, and a local SQLite file for Mem0's own operation/history records. That SQLite file is not Alice's canonical conversation transcript store. The embedding model must already be installed in Ollama. Telemetry is disabled before Mem0 is imported.

Memory initialization is optional for chat. If PostgreSQL or the embedding model is unavailable, Alice logs a sanitized warning and continues serving chat; memory tools return an error and never claim success.

## Streaming

When `stream=true`, Alice uses PydanticAI's `Agent.run_stream()` and emits OpenAI-compatible SSE chunks. The stream ends with `data: [DONE]`. Errors after streaming begins are returned as bounded SSE error frames.

## Manual API checks

Health:

```bash
curl -fsS http://127.0.0.1:8000/health
```

Authenticated model listing:

```bash
read -rsp 'Alice API key: ' ALICE_API_KEY; echo
curl -fsS http://127.0.0.1:8000/v1/models -H "Authorization: Bearer $ALICE_API_KEY"
```

Non-streaming and streaming chat can be checked with `curl` using `/v1/chat/completions`; use `curl -N` for SSE.

## Validation status

The API and existing Open WebUI path were previously validated on Debian. The Mem0 integration in the repository has not yet been activated or tested on the server. See [Mem0 server validation](a1-local-integration.md) before switching the service.
