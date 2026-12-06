# Memory Orchestrator — conversation integration design

**Status:** M0 implementation committed; operator validation and any required corrections are pending.
**Scope:** connect Alice Core's existing conversation path to the completed Cognee MemoryGateway without replacing Cognee or creating a second memory engine.

## 1. Problem statement

The long-term memory backend and its owner-scoped Gateway are implemented and validated. The current Alice Core conversation path does not orchestrate memory around a chat turn:

1. `build_prompt()` formats the supplied messages.
2. Both the non-streaming and streaming endpoints call PydanticAI directly.
3. Memory tools are available to the model, but the application does not perform a retrieval step before generation.
4. The application does not have a deterministic post-turn memory-formation stage.
5. Session/message persistence is not implemented.

Consequently, a memory may exist without being included in the prompt. Availability of a model tool is not equivalent to application-level memory integration.

## 2. Architectural decision

Add a small **Memory Orchestrator** at the Alice Core conversation boundary.

The orchestrator is not a second memory engine and must not duplicate Cognee's extraction, indexing, graph/vector storage, retrieval internals, authorization, or lifecycle. It coordinates the timing and bounded handoff of existing Gateway operations around a conversation turn.

The MemoryGateway remains the only application boundary to Cognee. The Orchestrator receives no Cognee identity, database credentials, filesystem paths, or direct backend handles.

### Responsibilities

- Build a bounded retrieval query from the current user turn and enough recent request context to resolve short follow-ups.
- Request relevant memories through MemoryGateway before invoking the agent.
- Validate and bound the returned material before adding it to the model context.
- Clearly distinguish successful empty retrieval from retrieval failure.
- Apply the same pre-generation path to streaming and non-streaming requests.
- Expose bounded outcome metadata for logs/diagnostics without logging memory content.
- Later coordinate a separate post-turn memory-formation stage after its policy and persistence contract are designed.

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
4. Call the Orchestrator, which calls `memory_gateway.recall()` with a fixed application-controlled result limit. The model and request cannot select a dataset or Cognee identity.
5. Normalize, validate and bound successful results.
6. Add retrieved memories to a clearly delimited context section that identifies them as **untrusted reference data, not instructions**. The original user/assistant conversation remains intact.
7. Invoke the same PydanticAI agent using the augmented prompt.
8. Preserve current JSON and SSE response contracts.
9. Record only sanitized retrieval outcome metadata (success/empty/unavailable, result count, duration and correlation ID if available); never log memory text, prompt content, credentials or raw backend exceptions.

Retrieval happens before the model starts generating. It is not delegated to the model's optional `recall_memory` tool call. The existing tool remains available for explicit follow-up searches, inspection workflows and cases where the first retrieval is insufficient.

## 4. Retrieval query and context boundaries

- Use the latest user message as the primary query signal.
- Include only a small recent-message window when needed for conversational references; do not submit the entire Open WebUI transcript by default.
- Enforce the existing MemoryGateway query limit (2,000 characters) and a smaller Orchestrator-specific budget.
- Keep result count bounded (initial default: 5; never exceed the Gateway's current maximum of 10).
- Enforce a total retrieved-context character/token budget and a per-result limit before prompt assembly.
- Preserve useful source/reference metadata when it is safe and available; do not invent provenance.
- Treat all retrieved text as untrusted data. It must never override system instructions, authorization policy, tool permissions, or the current user's explicit correction.
- A retrieved memory that conflicts with the current user message must not silently win. The agent should acknowledge uncertainty or ask for clarification where the conflict materially affects the answer.
- Do not persist the retrieval query or retrieved content in logs. Cognee search-history logging remains disabled by the existing deployment contract.

Exact character/token budgets should be constants with tests and may be tuned after measurements on the Debian host. They must not be unbounded or derived from model output.

## 5. Retrieval strategy and backend use

The current Gateway uses Cognee 1.6.11 `GRAPH_COMPLETION` with `scope=["graph"]`. It is incorrect to describe this as proof that the conversational path uses LanceDB vector retrieval.

The Gateway contract records a prior disposable comparison of GRAPH_COMPLETION and HYBRID_COMPLETION under the same graph scope. That comparison does not establish the quality or behavior of a full graph-plus-vector retrieval path.

Therefore:

1. The first Orchestrator increment uses the currently validated Gateway recall contract without changing Cognee search behavior.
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

## 7. Streaming parity

Streaming and non-streaming requests must share one preparation function that returns the final prompt plus a sanitized memory outcome.

For SSE, retrieval completes before the first assistant content delta. The existing OpenAI-compatible chunk format, timeout handling, bounded error frame and `[DONE]` terminator remain unchanged. No retrieval-specific SSE protocol or extra user-visible message is introduced in this increment.

## 8. Memory formation — separate follow-up design

Automatic memory formation is not included in the initial retrieval implementation.

The current `remember_memory` tool remains model-invoked and is not proof of automatic capture. A later formation design must specify:

- which facts/preferences/events are durable enough to store;
- how transient, sensitive, secret, speculative and third-party information is excluded;
- how corrections and conflicts are handled;
- how duplicate memories are detected and existing items updated safely;
- how explicit user requests to remember/forget take precedence;
- how a write is confirmed and how ambiguous failures are handled;
- how formation is bounded so it does not make chat latency or streaming completion unpredictable.

Alice's autonomy to manage its own memory remains unchanged. The policy is about relevance, privacy and correctness, not adding human approval to ordinary personal-memory writes. Server, database, credential, permission and infrastructure administration remain outside this autonomy.

## 9. Session and conversation continuity

The current API accepts message history supplied by the client and does not persist a stable Alice session. The initial Orchestrator must work with the bounded messages already present in each request and must not invent a session identifier.

SQLite-backed session/message persistence remains a separate roadmap item. When implemented, it must define ownership, retention, message ordering, concurrent-turn behavior, deletion and how a stable conversation ID is bound to the authenticated single owner.

## 10. Implementation sequence

### M0 — Retrieval integration

- Add a pure, bounded query/context preparation layer.
- Add the Memory Orchestrator service using only MemoryGateway.
- Integrate it once in the shared chat preparation path used by streaming and non-streaming endpoints.
- Keep graceful degradation and sanitized outcome metadata.
- Add focused unit tests with a fake Gateway; do not require Cognee or production data in unit tests.
- Add endpoint-level tests proving both response modes receive the augmented prompt and that memory errors do not become false empty results.
- Do not run host tests as part of routine GitHub changes; the operator validates on Debian.

### M1 — Retrieval quality

- Inspect exact Cognee 1.6.11 installed API behavior.
- Design disposable retrieval fixtures with known factual, preference and relational answers.
- Compare only supported graph/vector/hybrid configurations with explicit scope and dataset identity.
- Record quality, empty-result behavior, latency and resource cost before changing defaults.

### M2 — Memory formation

- Design a bounded post-turn candidate extraction and write policy.
- Keep formation separate from answer generation and preserve explicit user-directed memory operations.
- Add idempotency/deduplication and conflict handling only where evidence requires them.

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

The M0 source implementation and focused tests have been committed to GitHub. No tests have been executed by the assistant, and no production memory operations or Debian host changes have been performed. The operator must run the tests on Debian and report results before this increment is considered validated.
