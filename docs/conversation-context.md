# Conversation persistence and context contract

## Canonical history

PostgreSQL is the source of truth for persistent conversations. The transcript is append-only:
- each conversation has a UUID and a monotonically increasing message sequence;
- each request has a stable request UUID, payload fingerprint, status, and processing lease;
- each message belongs to one request and retains its original role, type, content, and sequence;
- assistant progress messages remain distinguishable from the final assistant response;
- PostgreSQL full-text search retrieves historical messages without replacing the transcript.

Mem0 is separate personal memory. Conversation checkpoints are separate derived context. Neither one replaces the original messages.

## Persistent request contract

POST /v1/chat/completions accepts the existing OpenAI-compatible message format. Persistent mode requires all three fields:
- conversation_id: UUID identifying the conversation;
- conversation_action: create or continue;
- request_id: UUID used as an idempotency key.

The request contains exactly one new user message. Clients do not send assistant history; Alice loads its own transcript from PostgreSQL.

A request ID is bound to a SHA-256 fingerprint of the model and user text. Reusing it with a different payload is rejected. A completed request replays its persisted final response. A failed request may be retried under the same ID; an active lease prevents duplicate inference. Only one request can be processing in a conversation at a time.

The request lease covers the configured inference queue and generation timeout. If a request is cancelled or fails, Alice records a terminal failed status; it does not append a false assistant completion.

## Prompt assembly

Before inference, Alice:
1. Reads the complete source transcript through the current user message.
2. Loads the latest valid checkpoint for that conversation.
3. Calls alice-context-engine to validate checkpoint coverage and select the messages that fit the prompt budget.
4. Renders the selected messages and checkpoint into the variable conversation prompt.
5. Checks the final rendered prompt against the configured variable-prompt budget.

The full transcript is supplied to the context engine so it can fall back to original messages if a checkpoint is invalid or too large. Checkpoint generation is asynchronous and uses Gemma 4 E2B with BACKGROUND inference priority. Normal chat remains on MiMo 2.6.

The context worker reads only stable transcript prefixes. It stops before an active request and saves only continuous message ranges. The engine validates generated content before persistence, and checkpoint-head updates use compare-and-swap to avoid overwriting a newer checkpoint.

## Historical transcript retrieval

GET /v1/conversations lists non-empty conversations with a bounded preview.

GET /v1/conversations/{conversation_id}/messages returns an ascending page of the original transcript. after_sequence is an exclusive cursor; limit is bounded. The response includes sequence, role, message_type, content, created_at, request_id, request_status, and whether the processing lease is still active.

The search_conversation_history agent tool uses PostgreSQL full-text search. Its scope is explicit: current conversation, another specified conversation, or all conversations. Progress messages are excluded from search results. Search results are excerpts from the original transcript, not checkpoint text.

## Schema and migration history

Migrations 001–004 are retained as immutable historical migrations. They created the initial conversation schema, Telegram offsets, semantic message types, and the retired summary/work tables.

Migration 005 creates the alice_context schema, checkpoints, and checkpoint heads.

Migration 006 removes the retired incremental-summary tables, background-work state, Telegram work outbox, and clarification linkage. It preserves:
- conversations and request idempotency records;
- all original transcript messages and message search indexes;
- Telegram polling offsets;
- semantic checkpoints and their coverage.

The migration marks interrupted legacy background requests as failed before dropping their work state. No replacement background-work implementation is part of this change.

## Operational guarantees

- Transcript messages remain authoritative and are not deleted when checkpoints are created.
- A checkpoint generation or validation failure does not invalidate the transcript.
- A missing checkpoint is a normal state; the context engine can construct context from source messages.
- Mem0 and its EmbeddingGemma model remain independent of conversation checkpoints.
- Telegram text and voice use the same persistent conversation path and deterministic request IDs.
- Repository code and migrations are not proof of deployment or host validation; verify the migration and model swap on Debian before considering the change operational.
