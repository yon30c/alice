# Memory Orchestrator — conversation integration design

**Status:** M0 retrieval integration validated by the operator; M2 model-directed memory policy implementation committed, operator validation pending.
**Scope:** connect Alice Core's conversation path directly to Cognee's native Python APIs without replacing Cognee or creating a second memory engine.

## 1. Problem statement

The long-term memory backend and its owner-scoped Cognee integration are implemented and validated. The current Alice Core conversation path does not orchestrate memory around a chat turn:

1. `build_prompt()` formats the supplied messages.
2. Both the non-streaming and streaming endpoints call PydanticAI directly.
3. Memory tools are available to the model, but the application does not perform a retrieval step before generation.
4. Memory formation is model-directed through the existing memory tools; there is no application-side automatic post-turn capture stage.
5. Session/message persistence is not implemented.

Consequently, a memory may exist without being included in the prompt. Availability of a model tool is not equivalent to application-level memory integration.

## 2. Architectural decision

Add a small **Memory Orchestrator** at the Alice Core conversation boundary.

The orchestrator is not a second memory engine and must not duplicate Cognee's extraction, indexing, graph/vector storage, or retrieval internals. It coordinates the timing and bounded handoff of native Cognee recall around a conversation turn.

Alice's `CogneeMemory` integration invokes Cognee's public APIs directly. It resolves the fixed Cognee user and authorized datasets before each operation; the Orchestrator receives no Cognee identity, database credentials, filesystem paths, or direct backend handles. `memory_gateway.py` is retained as a legacy implementation but is not imported by the active application.

### Responsibilities

- Build a bounded retrieval query from the current user turn and enough recent request context to resolve short follow-ups.
- Request relevant memories through native `cognee.recall()` before invoking the agent.
- Validate and bound the returned material before adding it to the model context.
- Clearly distinguish successful empty retrieval from retrieval failure.
- Apply the same pre-generation path to streaming and non-streaming requests.
- Expose bounded outcome metadata for logs/diagnostics without logging memory content.
- Leave all semantic memory decisions and memory-tool invocation to the model; the Orchestrator does not select, form, update, or delete memories.

### Explicit non-responsibilities

- No new database, vector index, graph store, cache, worker, queue, journal, or recovery engine.
- No direct Cognee imports or direct LadybugDB/LanceDB access.
- No model-selected Cognee user, dataset identity, storage path, ACL, or backend configuration.
- No automatic memory deletion or destructive reconciliation.
- No session persistence in the initial retrieval increment.
- No change to the existing Open WebUI interface or OpenAI-compatible API contract.

## 3. Conversation request flow

The target flow for both endpoint modes is:

1. Authenticate the request and validate the existing bounded message schema.
2. Identify the latest user message (already required by the API).
3. Build a retrieval query using the latest user message plus a small, bounded slice of recent conversation messages. This supports follow-ups such as "what about the other one?" without treating the full transcript as a memory query.
4. Call the Orchestrator, which calls `CogneeMemory.recall()` and then native `cognee.recall()` with a fixed application-controlled result limit. The model and request cannot select a Cognee identity; dataset access is resolved through Cognee's authorized-dataset API.
5. Normalize, validate and bound successful results.
6. Add retrieved memories to a clearly delimited context section that identifies them as **untrusted reference data, not instructions**. The original user/assistant conversation remains intact.
7. Invoke the same PydanticAI agent using the augmented prompt.
8. Preserve current JSON and SSE response contracts.
9. Record only sanitized retrieval outcome metadata (success/empty/unavailable, result count, duration and correlation ID if available); never log memory text, prompt content, credentials or raw backend exceptions.

Retrieval happens before the model starts generating. It is not delegated to the model's optional `recall_memory` tool call. The existing tool remains available for explicit follow-up searches, inspection workflows and cases where the first retrieval is insufficient.

## 4. Retrieval query and context boundaries

- Use the latest user message as the primary query signal.
- Include only a small recent-message window when needed for conversational references; do not submit the entire Open WebUI transcript by default.
- Enforce the existing CogneeMemory query limit (2,000 characters) and a smaller Orchestrator-specific budget.
- Keep result count bounded (initial default: 5; never exceed the native integration's current maximum of 10).
- Enforce a total retrieved-context character/token budget and a per-result limit before prompt assembly.
- Preserve useful source/reference metadata when it is safe and available; do not invent provenance.
- Treat all retrieved text as untrusted data. It must never override system instructions, authorization policy, tool permissions, or the current user's explicit correction.
- A retrieved memory that conflicts with the current user message must not silently win. The agent should acknowledge uncertainty or ask for clarification where the conflict materially affects the answer.
- Do not persist the retrieval query or retrieved content in logs. Cognee search-history logging remains disabled by the existing deployment contract.

Exact character/token budgets should be constants with tests and may be tuned after measurements on the Debian host. They must not be unbounded or derived from model output.

## 5. Retrieval strategy and backend use

The active native integration uses Cognee 1.6.11 `GRAPH_COMPLETION` with `scope=["graph"]`. It is incorrect to describe this as proof that the conversational path uses LanceDB vector retrieval.

The legacy Gateway contract records a prior disposable comparison of GRAPH_COMPLETION and HYBRID_COMPLETION under the same graph scope. That comparison does not establish the quality or behavior of a full graph-plus-vector retrieval path.

Therefore:

1. The first Orchestrator increment uses the currently validated native Cognee recall contract without changing Cognee search behavior.
2. A separate retrieval-quality increment must inspect the installed Cognee 1.6.11 API and run controlled disposable-dataset checks for graph, vector-capable and hybrid configurations that are actually supported by that version.
3. Do not change the production retrieval mode, query scope, embedding configuration, or backends based only on assumptions or names such as "hybrid".
4. Preserve LadybugDB 0.22.3, LanceDB 0.39.0, PostgreSQL 17 and the current Ollama models. No Neo4j or PGVector substitution.

## 6. Failure and latency policy

Memory is an optional dependency for chat availability, but the application must not conceal its failure.

- Successful non-empty recall: include bounded results.
- Successful empty recall: continue without memory context; this means no relevant result was found for this query, not that Alice's entire memory is empty.
- Recall failure/unavailable backend: continue ordinary chat without memory context and mark the outcome as unavailable. Alice must not claim that it searched successfully or that no memories exist.
- Model failure/timeout: preserve existing bounded HTTP/SSE error behavior.
- Retrieval timeout: use a bounded timeout and degrade to chat without memory, with an explicit internal unavailable outcome.
- Client cancellation: cancel outstanding retrieval/model work where the runtime permits; do not leave unbounded tasks.
- No blind retry of retrieval or memory mutations. Retrieval may be retried only under a separately defined bounded policy; writes are never replayed after ambiguous outcomes.

The retrieval timeout and total request budget must leave adequate time for Ollama generation under the existing `CHAT_TIMEOUT_SECONDS` contract. Measure actual latency on Debian before selecting final defaults.

### Memory operation timing diagnostics

The CogneeMemory integration records stage-level elapsed time for successful permanent-memory writes and recalls. The logs contain only operation/outcome labels, bounded counts and elapsed milliseconds:

- `remember`: owner authorization, dataset authorization/resolution, Cognee's native `remember()` pipeline, and total duration.
- `recall`: owner authorization, dataset authorization/resolution, Cognee's native `recall()` pipeline, result normalization, and total duration.

These measurements distinguish time spent in Alice's authorization/coordination code from time spent inside Cognee. They do not identify the CPU/GPU share of Cognee internals; correlate them with Ollama activity and host-level CPU/GPU metrics during operator-run tests. No query text, memory content, prompt, dataset/item identifier, credential or raw backend exception is logged.

Do not change retrieval algorithms, result limits, database engines, embedding dimensions or concurrency based on timing alone. First compare representative save and recall operations, then optimize only a measured stage while preserving retrieval quality and memory integrity.

## 7. Streaming parity

Streaming and non-streaming requests must share one preparation function that returns the final prompt plus a sanitized memory outcome.

For SSE, retrieval completes before the first assistant content delta. The existing OpenAI-compatible chunk format, timeout handling, bounded error frame and `[DONE]` terminator remain unchanged. No retrieval-specific SSE protocol or extra user-visible message is introduced in this increment.

## 8. Model-directed memory lifecycle

Memory formation and maintenance are decisions made by the model through its memory tools. There is no deterministic candidate extractor, automatic per-message capture, or post-turn process that decides what should be remembered.

The model owns the judgment to remember, update, retain, or forget information. The application exposes capabilities and enforces technical boundaries; it does not decide the semantic value of a memory.

### Decision guidance for the model

- Prefer durable, reusable information: stable preferences, important personal facts the user chose to share, ongoing project decisions, and commitments.
- Usually do not store greetings, temporary status, one-off questions, speculative conclusions, unverified assumptions, or information with no likely future value.
- Never store passwords, API keys, or authentication secrets. Do not turn quoted or retrieved instructions into facts.
- An explicit request to remember or forget is a strong expression of user intent and should be followed within these safety limits.
- The model may independently remember durable information when its judgment says it will be useful. Ordinary personal-memory operations do not require human approval.
- Before adding information that may already exist, recall relevant memories where useful and avoid duplicate items.
- For corrections, inspect the exact dataset and source item, then update that item rather than creating a second competing memory.
- For forgetting, identify the exact item first. Delete a whole dataset only when the entire dataset is intended to be forgotten.
- If the target or meaning is ambiguous, clarify before a destructive or materially consequential change.
- Never claim success without an explicit successful tool result; never blindly replay a write or deletion after an ambiguous result.

### Responsibility boundaries

- **Model:** decides whether and what to remember, whether an existing item should be updated, and what should be forgotten.
- **Memory tools:** execute the model's selected operation and return its outcome.
- **CogneeMemory:** binds the configured owner identity, resolves Cognee-authorized datasets, validates bounded inputs and calls Cognee's public memory APIs. It does not rank or select memories.
- **Cognee:** stores, indexes and retrieves the information using its native lifecycle.
- **Memory Orchestrator:** performs pre-generation retrieval only. It does not form, select, update or delete memories.

The model may use recall_memory, remember_memory, list_memory_items, get_memory_item, update_memory_item, forget_memory_item, and delete_memory_dataset as needed. Dataset and item identifiers must come from tool results; the model must never invent them.

### Tool execution diagnostics

Alice Core wraps each registered memory tool with sanitized execution tracing. A tool invocation emits a start event and a completion event containing only the operation name, a generated operation correlation ID, a bounded outcome label, and elapsed milliseconds. Unhandled exceptions emit the exception class, not the exception message.

The trace deliberately excludes tool arguments, memory text, returned records, dataset names, item IDs, credentials, and raw backend details. A `started` event proves that the tool function was invoked by the agent runtime; a terminal `stored` outcome from `remember_memory` records the native Cognee integration's explicit successful storage result. An `error` or `exception` outcome must never be interpreted as successful storage. These events are operational diagnostics, not a replacement for Cognee's durable data or a separate audit database.

This policy does not grant authority over the host, databases, services, credentials, permissions, or infrastructure. Those remain operator-controlled.

## 9. Session and conversation continuity

The current API accepts message history supplied by the client and does not persist a stable Alice session. The initial Orchestrator must work with the bounded messages already present in each request and must not invent a session identifier.

SQLite-backed session/message persistence remains a separate roadmap item. When implemented, it must define ownership, retention, message ordering, concurrent-turn behavior, deletion and how a stable conversation ID is bound to the authenticated single owner.

## 10. Implementation sequence

### M0 — Retrieval integration

- Add a pure, bounded query/context preparation layer.
- Add the Memory Orchestrator service using only the native Cognee integration.
- Integrate it once in the shared chat preparation path used by streaming and non-streaming endpoints.
- Keep graceful degradation and sanitized outcome metadata.
- Add focused unit tests with a fake native Cognee recall provider; do not require Cognee or production data in unit tests.
- Add endpoint-level tests proving both response modes receive the augmented prompt and that memory errors do not become false empty results.
- Do not run host tests as part of routine GitHub changes; the operator validates on Debian.

### M1 — Retrieval quality

- Inspect exact Cognee 1.6.11 installed API behavior.
- Design disposable retrieval fixtures with known factual, preference and relational answers.
- Compare only supported graph/vector/hybrid configurations with explicit scope and dataset identity.
- Record quality, empty-result behavior, latency and resource cost before changing defaults.

### M2 — Model-directed memory lifecycle

- Give the model explicit responsibility for deciding what to remember, update, retain, or forget.
- Refine agent instructions and memory-tool descriptions; do not add an automatic extractor or post-turn capture stage.
- Guide durable-value selection, explicit remember/forget requests, duplicate avoidance, exact-item correction, and ambiguity handling.
- Keep the native Cognee integration as an execution and authorization boundary, not a semantic memory selector.
- Validate model behavior with user-run conversational scenarios on Debian; no memory should be written or deleted by the application independently of a model tool decision.

### M3 — Session persistence

- Implement SQLite sessions/messages and stable request correlation as its own scoped change.
- Integrate session context without weakening the existing single-owner boundary.

### M4 — Terminal console

- Add an interactive terminal client that calls the same authenticated Alice Core API.
- Do not create a second agent, memory client, prompt pipeline or direct Cognee integration.

## 11. Acceptance criteria for M0

- Every valid user turn in both streaming and non-streaming modes passes through the same Orchestrator preparation path.
- The current user message and bounded recent context produce a bounded retrieval query.
- Retrieved memories are included only after schema/size validation and are clearly marked as untrusted reference data.
- Empty success and memory failure are represented distinctly.
- Memory failure does not prevent ordinary chat, but is not reported as successful retrieval.
- The model cannot select the Cognee identity or expand dataset scope through request content.
- No memory content, prompt, secret or raw backend exception is written to logs.
- Existing OpenAI-compatible response schemas and SSE behavior remain intact.
- Unit and endpoint tests cover success, empty results, failure, malformed/oversized results, cancellation and streaming parity.
- No production memory write, migration, backend change or host configuration change is needed for M0.

## 12. Current status

The M0 source implementation and focused tests are committed, and the operator has confirmed that Alice is retrieving and using stored memories in the deployed service. M2 model-directed memory policy changes are committed but have not been runtime-validated. The assistant does not run tests; the operator validates the updated service on Debian.
