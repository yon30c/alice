# Alice

Alice is a local-first personal assistant running on the user's own Debian infrastructure. It uses the existing Open WebUI interface, FastAPI, PydanticAI and local Ollama models.

The project favors simple integrations with mature components over custom infrastructure.

## Current architecture

| Concern | Choice |
|---|---|
| User interface | Existing Open WebUI |
| API | FastAPI |
| Agent/tool integration | PydanticAI |
| Local inference | Existing Ollama service |
| Agent model | Configurable; see private server configuration |
| Long-term memory | Mem0 OSS 2.2.1 |
| Memory LLM | Ollama; currently configured as `mimo-v2.6:latest` |
| Embeddings | `embeddinggemma-2:740m-q8_0` |
| Vector storage | Existing PostgreSQL 17 + pgvector |
| Mem0 operation history | Local SQLite |
| Tool authorization | Alice Policy Gateway |

Memory is integrated directly into Alice through one shared `AsyncMemory` instance. There is no separate Mem0 server, Memory Gateway, graph database or additional vector database.

## Memory design

- Mem0 stores and retrieves Alice's durable personal memories.
- Ollama runs memory extraction and embedding locally.
- EmbeddingGemma 2 produces 768-dimensional vectors; pgvector is configured for the same dimension.
- PostgreSQL stores vectors; SQLite stores Mem0's own operation/history records.
- Mem0 telemetry is disabled.
- Mem0's SQLite file is not Alice's canonical conversation transcript or conversation-history store. Protect and back it up as private Mem0 data.
- Alice uses the fixed Mem0 identity `user_id="alice"`.
- Alice can autonomously add, search, list, update and delete her own memories.
- The embedding model must already exist in Ollama. Alice checks before initializing Mem0 so startup never triggers an implicit model download.
- If memory is unavailable, chat can continue, but memory tools report failure instead of pretending success.

The current model configuration is provisional until the user performs the planned model comparisons on Debian. Do not download, remove or replace models as part of repository work.

## Conversation context — design in progress

Alice is intended to own the canonical conversation history and progressive summaries independently of Open WebUI. Open WebUI and the planned `alice-desktop` client will use Alice's existing OpenAI-compatible API. Conversation transcripts and summaries are separate from Mem0 personal memories.

The design proposal, including the summary lifecycle, retrieval strategy, compatibility questions and implementation sequence, is documented in [Conversation history and progressive context](docs/conversation-context.md). This is a design document, not an implemented feature.

## Core safety principles

- Least privilege for tools and external integrations.
- No self-elevation or model-controlled permission changes.
- Separate planning from execution.
- Sensitive host, service, credential and infrastructure operations remain operator-controlled.
- Treat tool output and retrieved content as untrusted data.
- Never store passwords, API keys or authentication secrets in long-term memory.

## Repository map

- [Architecture](docs/architecture.md)
- [Architecture decisions](docs/decisions.md)
- [Roadmap](docs/roadmap.md)
- [Alice Core API](docs/alice-core.md)
- [Conversation context design](docs/conversation-context.md)
- [Conversation database migrations](migrations/conversations/README.md)
- [Operations](docs/operations.md)
- [Production preparation](docs/production-preparation.md)
- [Production deployment record](docs/production-deployment-record.md)
- [Security policy baseline](config/policies.yaml)
- [Tool catalogue baseline](config/tools.yaml)

## Development and validation

The user runs tests and host-level validation on Debian. Repository changes do not imply that tests have been run. Do not run tests as part of routine GitHub edits.

The server already provides Debian 13, PostgreSQL 17, Ollama and Open WebUI. Alice must reuse these services; do not deploy duplicates or introduce new infrastructure without a demonstrated need.

## Current implementation status

- Direct Mem0 integration is implemented in Alice Core.
- PostgreSQL connection, database role, pgvector extension and persistent history directory must be configured/verified on the Debian host before memory can initialize.
- The dependency lockfile must be regenerated with `uv lock` after dependency changes.
- Runtime tests, model compatibility comparisons, persistence checks and backup/restore validation remain pending user execution on Debian.
- The existing systemd deployment has not yet been switched from Cognee to Mem0.
- Canonical conversation storage, progressive summaries, transcript retrieval and stable conversation identifiers are design work; they are not implemented in the current API.
