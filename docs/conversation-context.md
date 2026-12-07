# Conversation history and progressive context

## Status

**Design proposal — implementation not started.**

This document records the conversation-context direction agreed in project discussion. It is not evidence that the API, database schema, Open WebUI integration, or runtime behavior has been implemented or validated.

## Ownership and boundaries

- Alice owns the canonical conversation history. A user interface is a client, not the source of truth.
- Open WebUI and the planned `alice-desktop` client must use Alice's existing authenticated OpenAI-compatible API: `POST /v1/chat/completions`.
- Conversation history, summaries, and message metadata are separate from Mem0 personal memory.
- Mem0 remains responsible for durable personal memories. It is not the canonical transcript store.
- Original messages are retained; summaries are derived, versioned context artifacts and never replace transcripts.
- Conversation storage must remain persistent on disk/database. VRAM is only an inference/runtime optimization and is not durable storage.

## API direction

Keep the existing `POST /v1/chat/completions` endpoint and evolve its request contract compatibly.

A future optional conversation identifier is expected to be a UUID named `conversation_id`. The identifier must remain stable for the lifetime of one conversation.

Proposed behavior:

- A request with no `conversation_id` remains on the legacy stateless compatibility path and creates no implied link to an earlier conversation.
- A client that explicitly starts a conversation supplies a new identifier.
- A client that continues a conversation supplies its existing identifier.
- Invalid identifiers are rejected.
- A continuation request must never silently attach to a different conversation if its identifier cannot be resolved.

**Not yet specified:** the exact create-versus-continue discriminator and how the server distinguishes an intentional new identifier from a mistyped or unknown existing identifier. This must be settled before implementation.

Legacy clients may continue sending their existing message arrays during transition. The adapter must avoid appending a full client transcript repeatedly and duplicating messages. The exact deduplication/turn-ingestion contract for Open WebUI is still open; do not assume Open WebUI already sends `conversation_id` or that its existing chat identifier maps directly to this field. Inspect actual integration behavior before implementing the adapter.

## Conversation lifecycle and summaries

### Trigger

Generate summaries based on context size (tokens or a measured token estimate), not a fixed number of messages and not on every turn.

1. Build the candidate context from stable instructions, relevant personal memories, the current conversation summary, recent complete turns, and the new user message.
2. Estimate or measure the context size against a configurable budget.
3. When the summarization threshold is exceeded, summarize only the older messages that are leaving the active recent window.
4. Prefer generating/updating the summary after the assistant response. If the context cannot safely fit before inference, summarize before the next inference instead.
5. A failed summary operation must not delete messages or replace the last valid summary.

### Recent window

Initial tuning target: approximately 4,000–6,000 tokens of recent conversation, subject to actual MiMo context, latency, and RTX 3060 VRAM measurements.

- Treat the target as a tunable starting point, not a fixed product limit.
- Preserve complete user/assistant turns rather than arbitrary message fragments.
- Allow important exchanges to remain in the active window when appropriate.
- Do not summarize the recent messages that are still retained verbatim.

### Summary content

Use a compact structured summary with stable sections:

- goals and relevant context;
- confirmed decisions and constraints;
- current state;
- important problems and verified solutions;
- pending work and next steps;
- still-relevant technical facts and configuration.

Distinguish confirmed facts from proposals, inferences, pending checks, and discarded alternatives. Never convert a suggestion into an accepted decision or claim an operation was performed when it was only proposed.

### Incremental versioning

Each summary version should record at least:

- conversation ID;
- monotonically increasing version;
- sequence number through which it is complete (`covers_through_sequence`);
- creation timestamp;
- predecessor/version relationship;
- generation status.

A new summary incorporates the prior valid summary plus only the newly eligible message range. The original transcript remains immutable. Updates must be idempotent and protected against concurrent requests so that messages are not skipped, duplicated, or covered by conflicting summaries.

If summarization fails, retain the previous valid summary and retry later. The transcript remains authoritative and recoverable.

## Retrieving older information

Use three levels:

1. **Active context:** current summary plus recent complete turns.
2. **Exact transcript retrieval:** PostgreSQL full-text search scoped to the conversation, optionally constrained by date/sequence. Return original messages when the user asks for a specific earlier detail.
3. **Semantic transcript retrieval:** defer vector indexing of conversation history until measured evidence shows full-text search is insufficient.

Do not confuse transcript retrieval with Mem0 recall. Mem0 searches durable personal memories; transcript retrieval searches what was actually said in conversations.

## Model and inference configuration

Keep summarization model selection independent from the agent and Mem0 model settings:

- `ALICE_AGENT_MODEL`: conversational agent.
- `ALICE_SUMMARY_MODEL`: conversation summarization.
- `ALICE_MEMORY_LLM_MODEL`: Mem0 memory operations.

Initially, the summary model may reuse the configured local Ollama model. Do not download or replace models as part of this design. Measure prompt caching, KV-cache reuse, VRAM residency, latency, and interaction with voice workloads before making GPU-residency claims or setting a fixed VRAM budget.

Stable personality instructions and carefully selected priority memories may be placed in a stable prompt prefix to improve cache reuse, but durable copies remain in persistent storage.

## Storage and migration questions still open

- Decide whether conversation tables belong in a dedicated PostgreSQL database or a separately permissioned schema/database boundary alongside the existing Mem0 deployment. Do not mix transcript tables into Mem0's own tables or assume current role grants are sufficient.
- Finalize the conversation/message/summary schema, indexing, retention, backup, and migration strategy.
- Define transactional sequence allocation and concurrency control.
- Define Open WebUI request adaptation and client-message deduplication.
- Define cross-conversation retrieval authorization and ranking.
- Define inactivity behavior. Current recommendation: do not auto-close or auto-summarize solely due to inactivity; preserve the existing summary and resume from it when the user returns.

## Proposed implementation order

1. Finalize lifecycle, recent-window, and retrieval policy.
2. Finalize explicit create/continue API semantics and Open WebUI compatibility.
3. Choose PostgreSQL isolation boundary and schema.
4. Implement persistent conversation/message storage and transactional sequencing.
5. Replace the stateless prompt builder with a context assembler while preserving legacy requests.
6. Implement incremental summaries and failure recovery.
7. Add transcript search and controlled cross-conversation retrieval.
8. Adapt Open WebUI and the future `alice-desktop` client to the stable conversation contract.
9. Measure context latency, Ollama cache behavior, VRAM, and voice coexistence on the Debian host.

## Validation boundary

Repository documentation and code changes are not runtime validation. The user runs tests and host-level checks on Debian. Do not claim persistence, concurrency safety, Open WebUI continuity, or GPU cache behavior until verified with actual server output.
