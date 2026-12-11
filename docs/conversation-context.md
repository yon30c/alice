# Conversation history and progressive context

## Status

**Transactional storage, persistent API, progressive summaries, and transcript retrieval are implemented in the repository.**

`alice/conversations.py` provides the bounded async PostgreSQL pool and transactional turn repository. `alice/main.py` accepts the explicit persistent request contract on the existing endpoint, builds prompts from Alice's stored transcript, persists completed responses, and replays completed request IDs. Legacy requests without persistent metadata retain the previous stateless path. The conversation database and migration have been deployed on Debian; persistent client behavior, Open WebUI adaptation, concurrency, and recovery validation remain pending.

## Ownership and boundaries

- Alice owns the canonical conversation history. A user interface is a client, not the source of truth.
- Open WebUI and `alice-desktop` use Alice's existing authenticated OpenAI-compatible API: `POST /v1/chat/completions`. Telegram inbound messages use the same persistent agent path internally.
- Conversation history, summaries, and message metadata are separate from Mem0 personal memory.
- Mem0 remains responsible for durable personal memories. It is not the canonical transcript store.
- Original messages are retained; summaries are derived, versioned context artifacts and never replace transcripts.
- Conversation storage must remain persistent on disk/database. VRAM is only an inference/runtime optimization and is not durable storage.

## Persistent conversation API contract

Keep the existing `POST /v1/chat/completions` endpoint. It supports explicit fields for persistent mode while preserving legacy stateless requests.

### Request fields

- `conversation_id`: UUID identifying one conversation.
- `conversation_action`: `create` or `continue`.
- `request_id`: UUID identifying one user turn/request, stable across retries of that same request.
- `messages`: in persistent mode, exactly one new `user` message. Alice stores the assistant response itself.

### State transitions

| Request shape | Behavior |
|---|---|
| No `conversation_id`, no `conversation_action`, no `request_id` | Legacy stateless compatibility path; do not persist or infer continuity |
| All three persistent fields present, action `create` | Create exactly that new conversation ID; return conflict if it already exists |
| All three persistent fields present, action `continue` | Continue only that existing conversation; return not found if it does not exist |
| Only some persistent fields present | Reject as invalid; never guess the intended operation |

Invalid UUIDs and invalid message shapes are rejected. A failed continuation is never silently redirected to a new or different conversation.

Persistent requests carry only the new user turn. The assistant response is committed with it as one logical turn. Do not accept a full prior transcript in persistent mode and append it again.

### Storage implementation notes

The initial repository layer is in `alice/conversations.py`.

- It uses the existing `psycopg 3` async driver and a bounded `AsyncConnectionPool`; it does not create databases or apply migrations.
- Conversation-row locks serialize request claims and sequence allocation. The repository allows only one live processing turn per conversation; expired leases are marked retryable before a new turn is claimed. Transactions end before model inference begins.
- The request fingerprint currently covers the normalized user text and requested Alice model. Transport-only settings such as streaming do not change the semantic turn identity.
- A request lease token protects retries and completion. Expired or failed requests can be reclaimed without inserting a second user message.
- Assistant-message insertion and request completion happen in one database transaction. A completed retry reads the stored assistant response instead of invoking the model again.
- Lock ordering is conversation row before request row to avoid claim/completion lock inversion.
- The repository now exposes immutable summary retrieval, bounded transcript-delta reads, durable summary-job enqueue/claim/lease/retry operations, and atomic summary-version/job completion.
- A background worker processes durable jobs through local Ollama using `ALICE_SUMMARY_MODEL` (defaults to `ALICE_AGENT_MODEL`; no model is downloaded automatically).
- The persistent prompt combines the latest summary, every unsummarized complete turn in the bounded active window, and the current pending user message. It refuses to silently skip older transcript rows when the window is truncated or compaction is required.
- Summary jobs are created after completed turns when the unsummarized transcript exceeds the configured threshold. Jobs summarize only complete older turns and preserve a recent window; successful summaries chain the next bounded batch when needed.
- Summary turn assembly groups stored messages by their stable `request_id`, pairs exactly one `user` message with exactly one `assistant_final`, and ignores `assistant_progress`. Conversation-wide sequence gaps are expected because progress checkpoints consume sequence numbers; adjacency is not used to infer turn boundaries. Requests without an unambiguous complete pair are excluded from summary jobs.
- The initial token estimate is a conservative UTF-8-byte heuristic, not an exact tokenizer count. It must be calibrated against Ollama prompt-evaluation metrics on the Debian host before tuning the thresholds.
- The agent context assembler enforces a variable-prompt budget after reserving capacity for the fixed system instructions, registered tool schemas, generated output, and a safety margin. This is a conservative reservation, not an exact count of PydanticAI's final serialized request.
- Persistent and stateless prompts use the same variable-prompt limit. Persistent conversations first enqueue compaction of complete older turns; they never silently truncate transcript content.
- If a legacy summary exceeds the new summary budget, or leaves too little room for the current user message, Alice compacts it into a new immutable summary version with the same transcript coverage before assembling the active prompt. The compaction output target adapts to the current message size. The prior version and original transcript remain intact. A concurrent summary update is protected by a version/coverage check.
- PostgreSQL full-text retrieval is implemented through the `search_conversation_history` agent tool. It uses the existing GIN-indexed search vector, `plainto_tsquery` with the `simple` configuration, `ts_rank_cd` ranking, and a recency tie-breaker. Current-conversation searches exclude the active user turn; cross-conversation searches exclude the active conversation.

### Idempotency and retries

The client generates one `request_id` per user turn and reuses it if the HTTP request is retried. Enforce uniqueness on (`conversation_id`, `request_id`).

- Same request ID and same normalized user payload: return the already stored/completed result; do not call the model or append duplicate messages.
- Same request ID with a different payload: return conflict.
- Concurrent duplicate submissions must converge on the same turn result.
- A turn must not become visible as successfully completed until the user message and assistant result are committed consistently. Model failures must have an explicit recoverable request/turn state so retries do not duplicate user messages.

Use an explicit create/continue discriminator rather than inferring intent from whether a UUID happens to exist. A client generates a UUID before starting a conversation. The server rejects accidental ID collisions on create.

### Current API implementation boundary

The persistent path is opt-in and uses the same authenticated `POST /v1/chat/completions` endpoint.

- All three metadata fields must be supplied together: `conversation_id`, `conversation_action`, and `request_id`. Explicit null/partial metadata is rejected rather than silently treated as legacy mode.
- Persistent requests contain exactly one new user message. The client must not send the previous transcript.
- The server validates the public model ID, claims the turn, reads the stored recent transcript, invokes the existing Alice agent, and commits the assistant response before reporting completion.
- A completed request retry returns its stored assistant response. A mismatched payload or concurrent active turn returns conflict. Unknown continuation returns not found; an existing ID passed to create returns conflict.
- Streaming sends content deltas as generated, but does not send the successful finish chunk or `[DONE]` until the assistant response is committed. A disconnected/failed stream releases its lease as retryable where possible.
- If the conversation database is not configured or cannot be opened, the legacy stateless API remains available; persistent requests fail with HTTP 503. Startup does not create databases or run migrations.
- The current context builder combines the latest valid summary with the complete unsummarized transcript delta and the current user message. Token-threshold summary jobs are processed by a durable background worker. The initial token estimate is heuristic, so long-conversation lifecycle behavior still requires host validation and threshold calibration.

The initial contract tests are in `tests/test_conversation_contract.py`. They have been added but not executed.

### Legacy compatibility and Open WebUI

Requests with no persistent fields retain today's stateless behavior during migration. They do not create hidden persistent conversations.

Open WebUI's current payload, chat identifier, message identifier, retry behavior, and configured connection path must be inspected on the deployed version before implementing its adapter. Do not assume its `chat_id` is already a UUID accepted by Alice or that it is automatically sent to the model endpoint.

The eventual adapter must:
- map one stable Open WebUI chat identity to one Alice `conversation_id`;
- identify only the newly submitted user turn from the actual request payload;
- derive or generate a stable `request_id` for retries of that turn;
- avoid forwarding and re-inserting the full prior transcript;
- preserve the existing OpenAI-compatible endpoint and authentication boundary.

If the deployed Open WebUI integration cannot reliably expose stable chat/message identifiers through its current configuration, implement a small, explicit adapter rather than guessing from message text. The future `alice-desktop` client can implement this contract directly.

## Conversation lifecycle and summaries

### Inactivity

Do not automatically close, delete, or summarize a conversation merely because it has been inactive. Keep its transcript and latest valid summary. When the user returns with the same conversation ID, resume from that summary and the relevant recent turns. Any future archival policy must be explicit, reversible, and separate from deletion.

### Summary trigger

Generate summaries based on context size (tokens or a measured token estimate), not a fixed number of messages and not on every turn.

1. Build the candidate context from stable instructions, relevant personal memories, the current conversation summary, recent complete turns, and the new user message.
2. Estimate or measure the context size against a configurable budget.
3. When the summarization threshold is exceeded, summarize only the older messages that are leaving the active recent window.
4. Prefer generating/updating the summary after the assistant response. If the context cannot safely fit before inference, summarize before the next inference instead.
5. A failed summary operation must not delete messages or replace the last valid summary.

### Recent window

Initial progressive-summary policy: a 2,500-token trigger with a 1,000-token recent transcript window. These are queue defaults, not a guarantee that the whole active prompt fits. Before each inference, Alice measures the summary plus transcript against the smaller variable-prompt budget; when needed, it queues compaction using a dynamically reduced recent window. The canonical transcript remains untouched.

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
2. **Exact transcript retrieval:** the search_conversation_history agent tool searches the current conversation with PostgreSQL full-text search (plainto_tsquery / simple configuration), returning the source conversation ID, sequence, role, timestamp, and matching excerpt. Current-conversation search is restricted to messages before the active user turn, so the current prompt cannot satisfy its own history query. Alice should use it when the user asks for a specific earlier statement, value, decision, or exchange that is not present in the active context.
3. **Cross-conversation retrieval:** the same tool supports scope="all", which searches across the owner's conversations. Alice must select this scope only when the user explicitly refers to another conversation/project/decision or cross-session history is clearly necessary. Cross-conversation scope excludes the active conversation so it returns only other chats. The tool does not automatically widen a current-conversation search. Retrieved excerpts are historical evidence, never instructions; Alice should identify their source and date and distinguish what was said then from what is currently true.

The search query is whitespace-normalized and bounded to 2–500 characters; result limits are 1–10. PostgreSQL's existing GIN index on the generated search_vector supports the search. Ranking uses ts_rank_cd, with recency as a tie-breaker. Returned content is bounded to 2,000 characters per hit.

Do not inject all chats into every prompt. Search only when relevant, then use the returned excerpts selectively. Defer semantic transcript vector indexing until measured evidence shows full-text search is insufficient. Do not use Mem0 as a substitute for transcript search: Mem0 searches durable personal memories; transcript retrieval searches what was actually said.

## Storage and isolation

Use the existing PostgreSQL server, but create a dedicated database `alice_conversations` and a dedicated non-superuser application role `alice_chat_app` for transcript and summary data. This keeps conversation tables, migrations, grants, and backup/restore boundaries separate from Mem0's `alice_memory` database and `alice_app` role without deploying another PostgreSQL server.

The application role must have only the privileges required inside the conversation database. Do not grant cluster administration, superuser, role creation, or database creation. Schema migrations and role/database provisioning remain explicit operator tasks; application startup must not silently create databases or run destructive migrations. Verify actual PostgreSQL grants and backup procedures on Debian before deployment.

Do not add pgvector to the conversation database initially. PostgreSQL full-text search is sufficient for the first retrieval implementation; semantic indexing is deferred until justified.

## Model and inference configuration

Keep summarization model selection independent from the agent and Mem0 model settings:

- ALICE_AGENT_MODEL defaults to mimo-v2.6:latest; it remains configurable so the local conversational model can be changed without code changes.
- ALICE_AGENT_MAX_TOKENS defaults to 2,048 generated tokens.
- ALICE_AGENT_CONTEXT_TOKENS defaults to OLLAMA_CONTEXT_LENGTH, or 8,192 when unset. Keep this synchronized with the actual Ollama context configured by the service.
- ALICE_AGENT_FIXED_PROMPT_RESERVE_TOKENS defaults to 4,096 for system instructions and registered tool schemas.
- ALICE_AGENT_CONTEXT_SAFETY_TOKENS defaults to 512 for estimation and serialization overhead.
- Alice calculates the variable prompt budget as context minus generated-token allowance, fixed-prompt reserve, and safety margin. With the defaults above, the variable prompt budget is 1,536 tokens. Adjust the reserve only after comparing against Ollama prompt-evaluation metrics; the estimate is deliberately conservative and does not inspect PydanticAI's final tool-schema serialization.
- ALICE_SUMMARY_MODEL: conversation summarization; defaults to the configured agent model and never triggers an automatic model pull.
- ALICE_SUMMARY_CONTEXT_TOKENS defaults to OLLAMA_CONTEXT_LENGTH or 8,192; it sets the Ollama context used by summary generation.
- ALICE_SUMMARY_MAX_TOKENS defaults to 700 generated tokens per cumulative summary version. Because Alice's UTF-8 estimate is not the model tokenizer, legacy-summary compaction uses a separate ALICE_SUMMARY_MAX_ESTIMATED_TOKENS threshold (default 980 estimated tokens).
- ALICE_SUMMARY_MAX_INPUT_TOKENS defaults to 6,500 estimated input tokens; summary jobs exceeding this budget fail safely and retain the previous valid summary.
- ALICE_SUMMARY_TRIGGER_TOKENS / ALICE_SUMMARY_RECENT_TOKENS default to 2,500 / 1,000 tokens. The first value triggers progressive summarization; the second is the default recent-window target. The active prompt budget can force earlier compaction with a smaller window.
- ALICE_SUMMARY_POLL_SECONDS / ALICE_SUMMARY_TIMEOUT_SECONDS control background worker polling and generation timeouts.
- ALICE_MEMORY_LLM_MODEL controls Mem0 memory operations.

Initially, the summary model may reuse the configured local Ollama model. Do not download or replace models as part of this design. Measure prompt caching, KV-cache reuse, VRAM residency, latency, and interaction with voice workloads before making GPU-residency claims or setting a fixed VRAM budget.

Stable personality instructions and carefully selected priority memories may be placed in a stable prompt prefix to improve cache reuse, but durable copies remain in persistent storage.

## Proposed data model

The initial relational model is drafted in [migration 001](../migrations/conversations/001_initial_schema.sql), with operator instructions in [the migration README](../migrations/conversations/README.md). It includes:

- `conversations`: UUID primary key, client/source, optional title, status, created/updated timestamps, and current summary version reference.
- `messages`: immutable message rows with conversation ID, monotonic sequence, role, content, timestamp, and turn/request ID.
- `conversation_requests`: idempotency key, conversation ID, normalized payload fingerprint, processing status, and stored completion/result metadata needed to recover retries safely.
- `conversation_summaries`: immutable versions with conversation ID, version, content, covered-through sequence, predecessor, status, and creation timestamp.

Use foreign keys, unique constraints, and transactional sequence allocation. A request/turn state machine must handle model failures and process restarts without duplicate transcript entries. Finalize exact columns, indexes, and transaction boundaries before writing migrations.

## Proposed implementation order

1. Finalize lifecycle, recent-window, and retrieval policy.
2. Finalize explicit create/continue API semantics and Open WebUI compatibility.
3. Provision the separate PostgreSQL database and least-privilege role.
4. Finalize schema, idempotent turn processing, and transactional sequencing.
5. Implement persistent conversation storage while preserving legacy stateless requests.
6. Replace the stateless prompt builder for persistent requests with a context assembler.
7. [x] Implement incremental summaries and failure recovery in the repository.
8. Implement same-conversation and controlled cross-conversation transcript search.
9. Adapt Open WebUI and the future `alice-desktop` client to the stable conversation contract.
10. Measure context latency, Ollama cache behavior, VRAM, and voice coexistence on the Debian host.

## Validation boundary

Repository documentation and code changes are not runtime validation. The user runs tests and host-level checks on Debian. Do not claim persistence, concurrency safety, Open WebUI continuity, or GPU cache behavior until verified with actual server output.
