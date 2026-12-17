# Alice

Alice is a local-first personal assistant running on the user's own Debian infrastructure. It exposes an OpenAI-compatible FastAPI Gateway backed by PydanticAI and local Ollama models. Open WebUI remains an existing client; a native Windows desktop client (`alice-desktop`) is being adapted from the Bender prototype.

The project favors simple integrations with mature components over custom infrastructure.

## Model instruction boundaries

The derived `alice-mimo-v2.6:latest` model's Modelfile contains stable knowledge that should apply across Alice's interactions: her identity and conversational character, professional judgment, capability literacy, and durable principles for distinguishing facts, inferences, hypotheses, opinions, unknowns, proposals, decisions, and action outcomes. These principles guide the Alice agent model. Background summarization still uses the separate base `mimo-v2.6:latest`, so its compact operation prompt retains the minimum task-specific rules it needs; the Alice-derived model's Modelfile is not inherited by that model.

Alice Core remains authoritative for dynamic context: the current request, retrieved memories and transcript excerpts, active work state, available tools and schemas, permissions, and operation-specific instructions. Summarization prompts therefore provide only the information needed for the current summary (such as the previous summary, the new bounded transcript range, sequence coverage, and the required output structure). The base `mimo-v2.6:latest` remains the configured memory/summarization model; this separation is intentional, and the Alice-derived model is not implicitly used for those background operations.


Alice is designed first as a close, trusted conversational companion and friend, and also as a capable personal assistant. Conversation is the default: she can share ideas, show curiosity, disagree respectfully, joke, and maintain continuity without turning every interaction into an agenda or task. When the user actually asks for help, she uses her capabilities with judgment, respects authorization boundaries, and reports only confirmed outcomes.

## Current architecture

| Concern | Choice |
|---|---|
| User interface | Existing Open WebUI and native Windows `alice-desktop` client |
| API | FastAPI |
| Agent/tool integration | PydanticAI |
| Local inference | Existing Ollama service |
| Agent model | Ollama-derived `alice-mimo-v2.6:latest`, based on the local MiMo model |
| Stable model foundation | Ollama Modelfile holds Alice's identity, conversational character, and durable knowledge-integrity principles; Alice Core supplies task-specific instructions and all dynamic runtime context |
| Long-term memory | Mem0 OSS 2.2.1 |
| Memory LLM | Ollama; currently configured as `mimo-v2.6:latest` |
| Embeddings | `embeddinggemma-2:740m-q8_0` |
| Vector storage | Existing PostgreSQL 17 + pgvector |
| Mem0 operation history | Local SQLite |
| Tool authorization | Alice Policy Gateway |
| Speech recognition | faster-whisper on CUDA through the authenticated Gateway |
| Speech synthesis | Phonon 0.8.1 CUDA CLI through the authenticated Gateway; five selectable Spanish voices |
| Messaging | Private Telegram text and voice transport through the same persistent Alice Core agent; durable outbox delivery for completed background work |
| Calendar and tasks | Existing Nextcloud through CalDAV; Alice Core tools for events and VTODO tasks |

Memory is integrated directly into Alice through one shared `AliceAsyncMemory` adapter over Mem0 OSS 2.2.1. The adapter keeps Mem0's add/update lifecycle while providing language-neutral lexical indexing and hybrid semantic/keyword retrieval. There is no separate Mem0 server, Memory Gateway, graph database or additional vector database.

## Memory design

- Mem0 stores and retrieves Alice's durable personal memories.
- Ollama runs memory extraction and embedding locally.
- EmbeddingGemma 2 produces 768-dimensional vectors; pgvector is configured for the same dimension.
- PostgreSQL stores vectors; SQLite stores Mem0's own operation/history records.
- Mem0 telemetry is disabled.
- Retrieval combines pgvector semantic search and PostgreSQL full-text search with reciprocal-rank fusion; lexical normalization preserves Spanish accents and English terms without an English-only lemmatizer.
- Alice prevents Mem0 from downloading spaCy models at runtime. Its optional entity extraction gracefully falls back when the English model is absent.
- Existing lexical payloads are normalized by the explicit, dry-run-first `scripts/reindex_mem0_lexical.py` utility; it does not change vectors, memory IDs, or other metadata.
- Mem0's SQLite file is not Alice's canonical conversation transcript or conversation-history store. Protect and back it up as private Mem0 data.
- Alice uses the fixed Mem0 identity `user_id="alice"`.
- Alice can autonomously add, search, list, update and delete her own memories.
- The embedding model must already exist in Ollama. Alice checks before initializing Mem0 so startup never triggers an implicit model download.
- If memory is unavailable, chat can continue, but memory tools report failure instead of pretending success.

The current model configuration is provisional until the user performs the planned model comparisons on Debian. Do not download, remove or replace models as part of repository work.

## Conversation context

Alice owns canonical conversation history and progressive summaries independently of Open WebUI. The repository implements transactional PostgreSQL transcript storage, explicit create/continue requests, idempotent turn IDs, summary-aware context assembly, incremental summary jobs, and controlled PostgreSQL FTS retrieval through the existing OpenAI-compatible `POST /v1/chat/completions` endpoint. Conversation transcripts and summaries remain separate from Mem0 personal memories.

The implementation and operating contract are documented in [Conversation history and progressive context](docs/conversation-context.md). Conversation persistence uses ordered startup migrations with a separate schema-owner credential; server-side application and client validation must still be confirmed after deployment. Summary jobs enforce one active job per conversation: older failed jobs are marked `superseded` when a newer range is queued, superseded jobs are never retried, and failed candidates are skipped while another job for the conversation is active. Claim-time uniqueness conflicts are handled without taking down the worker. Individual claim errors do not block later candidates; repeated worker-iteration failures use exponential polling backoff (2, 4, 8, 16, 32, then 60 seconds), with a traceback logged only for the first failure in each consecutive-failure streak. Summary batching now selects the oldest complete turns that fit the configured Ollama input budget after reserving prompt instructions and the existing summary; token estimates use the same per-message transcript truncation as generation. If the oldest single turn is too large, its transcript excerpt is reduced so progress can continue. After each summary is committed, Alice immediately checks the uncovered transcript and queues the next bounded fragment when the trigger is still exceeded. Prompt construction progressively reduces per-message excerpts (3,000, 1,500, 800, then 400 characters) if needed and logs the selected limit and estimated input size. If Ollama stops a summary because of its output limit, Alice retries once with a shorter-summary instruction (maximum 500 tokens); a second failure is recorded as `summary_output_limit`.

## Work Manager (implementación anterior)

> **En reconstrucción:** el diseño y la implementación descritos en esta sección corresponden al Work Manager anterior. No son el objetivo vigente. Se ha decidido sustituirlo desde cero; consulta [Reconstrucción del sistema de trabajo](docs/work-system-rebuild.md). Alice normal permanece independiente y `WORK_ENABLED = False` se mantiene durante el diseño y la construcción del reemplazo.

The Work Manager routes genuinely multi-part requests to a durable, phase-based workflow. New work is planned into small ordered phases with a dedicated planning schema and a lightweight tool-free agent. Each phase declares `needs_tools`: phases that only require drafting use the lightweight agent, while phases that must read external data use the full Alice agent and its read-only tools. Final consolidation uses the lightweight agent to produce only a brief synthesis from one-line phase summaries; Alice assembles the complete phase results in code and persists the entire assembled body as the final assistant message in the canonical conversation history. If a lightweight phase signals that it needs an external operation or fails twice, Alice escalates its next attempt to the full agent. The choice and escalation state are persisted in the existing `conversation_work.work_state` JSONB field. Older phase records without `needs_tools` default to `false`, and records without `depends_on` default to an empty dependency list; work records without the phase-plan marker continue through the legacy checkpoint flow.

### Conversation and inference independence

Alice Core runs accepted work in a detached background task. The user can continue sending messages in the same conversation while the work proceeds. A global `InferenceGate` serializes Ollama generations but gives interactive turns priority: the router and the answer generation of one turn share a single interactive reservation, so a background phase cannot take the slot between them. Background work yields the slot between bounded generations. An interactive turn waits at most `ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS`; if the queue remains occupied, Alice returns `inference_busy` without cancelling the generation already in progress. There is no preemption: a background phase already using inference can hold it until its generation timeout or output-token limit is reached.

The default interactive generation timeout remains `ALICE_CHAT_TIMEOUT_SECONDS=120`. Planning, phase execution and final consolidation use the separate `ALICE_WORK_GENERATION_TIMEOUT_SECONDS=150`. The interactive queue timeout defaults to `ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS=240` and must be at least 30 seconds greater than the work-generation timeout, ensuring an interactive turn can wait for a background generation to finish and still acquire inference. The fixed request/work lease is 390 seconds and is renewed by an independent heartbeat while background work waits for or uses inference. Startup validates both the queue/generation margin and that the interactive queue timeout plus chat timeout leaves at least 30 seconds within the lease.

Unattended phases are read-only by default. PydanticAI's `PrepareTools` capability hides side-effecting tools from background generations; a ContextVar guard is retained as defense in depth. If a phase needs a side effect, it pauses in `waiting` and asks the user to reply `CONFIRMO` or `CANCELAR`. A confirmation exposes only the exact proposed tool and arguments for one execution. Set `ALICE_WORK_ALLOW_WRITE_TOOLS=true` only when explicitly authorizing side effects during unattended work. Alice also caps active or waiting work globally; when the cap is reached, the router keeps the turn conversational and explains that existing work must finish first.

Alice includes up to three compact recent work summaries in the `BACKGROUND WORK` section of each conversation prompt. Alice Desktop treats `processing` as acceptance rather than a final answer, releases the composer, polls persisted history with a 3–15 second backoff, and displays the final result, a clarification request or a failure automatically. Restoring a conversation resumes polling active work without blocking new messages.

Structurally valid planning output is sanitized before creating `WorkPhase` records: titles, instructions and `done_when` text are truncated to their configured model-contract limits, and phases beyond `ALICE_WORK_MAX_PHASES` are discarded rather than causing a length/list-limit rejection. After sanitization, the plan is rejected if fewer than two phases remain or any required phase field is empty; malformed structured output still follows the normal validation/retry path. Alice assigns consecutive IDs and runtime statuses; the model does not generate them. Phase output is similarly sanitized before validation: `result` is capped at `ALICE_WORK_PHASE_RESULT_MAX_CHARS` and `phase_summary` is reduced to one line of at most 200 characters. Every phase result, including an empty result, is checkpointed under its phase ID; a phase cannot be marked done when its result is empty.

Planning and phase-failure diagnostics include the number of model requests and input-token counts per model response. Pydantic validation diagnostics record only error locations and error types, never rejected values or generated/user content.

Configuration (defaults shown):

| Variable | Default | Purpose |
|---|---:|---|
| `ALICE_WORK_MANAGER_ROUTING_MODE` | `auto` | `auto` lets the router choose `normal`, `tools`, or `work`; `work` forces new persistent requests through Work Manager; `normal` disables Work Manager and always uses the normal agent. |
| `ALICE_TOOLS_MODE_MAX_CALLS` | `4` | Maximum read-only tool calls in `tools` mode. |
| `ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS` | `240` | Maximum time an interactive turn waits for the priority-aware InferenceGate before returning `inference_busy`; must be at least 30 seconds greater than the work-generation timeout. |
| `ALICE_WORK_GENERATION_TIMEOUT_SECONDS` | `150` | Timeout for each background planning, phase or finalization generation; independent of chat timeout. |
| `ALICE_WORK_MAX_ACTIVE` | `2` | Global maximum of processing or waiting background works. |
| `ALICE_WORK_ALLOW_WRITE_TOOLS` | `false` | Explicitly allow side-effecting tools during unattended work; read-only is the default. |
| `ALICE_WORK_MAX_PHASES` | `4` | Maximum number of phases in a new plan (2–12). |
| `ALICE_WORK_PHASE_MAX_ATTEMPTS` | `2` | Maximum unfinished generations allowed per phase (1–5). |
| `ALICE_WORK_PHASE_RESULT_MAX_CHARS` | `3000` | Maximum stored result characters per phase (1–12000 and no greater than three times `ALICE_WORK_PHASE_MAX_TOKENS`). |
| `ALICE_WORK_PLAN_MAX_TOKENS` | `1536` | Output-token limit for planning (256–`ALICE_AGENT_MAX_TOKENS`). |
| `ALICE_WORK_PHASE_MAX_TOKENS` | `1536` | Output-token limit for each phase and final consolidation; must be greater than 768 and no greater than `ALICE_AGENT_MAX_TOKENS`. |
| `ALICE_WORK_FULL_AGENT_FIXED_PROMPT_TOKENS` | `5500` | Context reserve for the full agent's system prompt and tool definitions; calibrate with Ollama's tokenizer. |
| `ALICE_WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS` | `0` | Context reserve for the tool-free Work Manager agent. |
| `ALICE_LOG_LEVEL` | `INFO` | Python logging level applied to Alice Core (for example `DEBUG`, `INFO`, `WARNING`). |

The router returns a short `reason` (at most 160 characters) before `mode`, and logs both without logging the user message. `normal` handles conversation and supplied context; `tools` runs the full agent with side-effecting tools hidden and a bounded `ALICE_TOOLS_MODE_MAX_CALLS` limit (default 4); `work` starts durable background execution. If the router output is empty or fails schema validation, Alice falls back to the normal agent. Output-token or usage-limit exhaustion during routing or a normal/tools turn escalates the same objective to Work Manager when capacity permits. `normal` in `ALICE_WORK_MANAGER_ROUTING_MODE` bypasses routing and disables Work Manager.

Each phase runs as a sequence of independent generations. Every generation completes one bounded step and returns a compact `step_summary`; Alice checkpoints that summary and appends the step's useful result before starting a fresh generation. The next prompt receives only the latest compact step summaries, never the previous generation's full result or reasoning. A phase-level `phase_summary` is required only when the phase is complete. If a generation is truncated, the next attempt is explicitly instructed to reduce the scope to one smaller, verifiable action. The full useful phase output remains persisted (within the configured result cap) for final assembly, independently of the compact context passed to subsequent generations. Each phase prompt also includes the current conversation summary, capped at approximately 1,200 estimated tokens and fitted inside the existing phase prompt budget. Summary-job transcripts cap each message at `ALICE_SUMMARY_MAX_TRANSCRIPT_MESSAGE_CHARS` characters (default 3,000) before sending it to the summarizer, preventing oversized final assistant results from exceeding its input context. Summary failure logs include the number of messages and estimated tokens in the processed range; fixed `RuntimeError` messages are included for diagnosis.

Planning generations use a configurable output limit, separate from phase/finalization generations. Normal chat generation limits are unchanged. New plans contain at most four compact phases; previously persisted phase plans remain readable with their original field limits. For phase prompt budgeting, Alice subtracts the selected agent's fixed context cost (system prompt plus tool definitions) before fitting phase text: the full-agent reserve defaults to 5,500 tokens and the tool-free light-agent reserve defaults to zero. These are configurable estimates and should be calibrated with the Ollama tokenizer on the host. Alice validates at startup that `ALICE_WORK_PHASE_MAX_TOKENS`, the safety reserve and the full-agent fixed reserve leave at least 256 tokens for phase text; otherwise startup fails with a configuration error. These values are validated during Alice Core startup; phase plans, tool requirements, escalation flags, attempt counters, summaries and results require no SQL migration.

## Core safety principles

- Least privilege for tools and external integrations.
- No self-elevation or model-controlled permission changes.
- Separate planning from execution.
- Sensitive host, service, credential and infrastructure operations remain operator-controlled.
- Treat tool output and retrieved content as untrusted data.
- Never store passwords, API keys or authentication secrets in long-term memory.

## Repository map

- [Architecture](docs/architecture.md)
- [Alice identity model and Ollama Modelfile](docs/alice-model-personality.md)
- [Memory retrieval and lexical reindexing](docs/memory-retrieval.md)
- [Architecture decisions](docs/decisions.md)
- [Roadmap](docs/roadmap.md)
- [Alice Core API](docs/alice-core.md)
- [Conversation context and API contract](docs/conversation-context.md)
- [Reconstrucción del sistema de trabajo](docs/work-system-rebuild.md) — diseño vigente.
- [Sistema de resúmenes de Alice](docs/summary-system-rebuild.md) — fiabilidad, contexto y eficiencia del resumidor.
- [Contrato histórico del Work Manager v1](docs/work-manager-contract.md) — referencia de la implementación anterior.
- [Database bootstrap and first-run provisioning design](docs/database-bootstrap.md)
- [Bender to Alice Desktop migration plan](docs/alice-desktop-migration.md)
- [Gateway audio contract](docs/audio-gateway-contract.md)
- [Nextcloud calendar and task integration](docs/nextcloud-calendar-tasks.md)
- [Agent context diagnostics and optimization](docs/agent-context-diagnostics.md)
- [Persistent reminder scheduler](docs/scheduler.md)
- [Private Telegram integration](docs/telegram.md)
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

- Direct Mem0 integration and the project-owned hybrid retrieval adapter are implemented in Alice Core; server reindexing and runtime validation remain pending.
- PostgreSQL connection, database role, pgvector extension and persistent history directory must be configured/verified on the Debian host before memory can initialize.
- `uv.lock` is synchronized with `pyproject.toml`; legacy Kokoro/Misaki dependencies were removed while retaining faster-whisper 1.2.1 and PyTorch 2.6.0+cu124 (commit `bac135d`).
- Runtime tests, model compatibility comparisons, persistence checks and backup/restore validation remain pending user execution on Debian.
- The existing systemd deployment has not yet been switched from Cognee to Mem0.
- Canonical conversation storage, progressive summaries, transcript retrieval and stable conversation identifiers are implemented in the repository; provisioning `alice_conversations`, configuring the service, and runtime validation remain pending.
- The Work Manager now supports phase plans for new work, one bounded generation per phase, per-phase summaries/results/attempt limits, and final consolidation. Existing work records without the phase-plan marker retain the legacy checkpoint flow. Structured routing, PostgreSQL checkpoints, clarification/waiting and resume flow, priority-aware inference coordination, and Desktop background-work polling are implemented. Desktop transcript restoration distinguishes active work from an interrupted request, restores polling for active work, and keeps the composer available while the worker continues. Desktop retains the original task identity across clarification, so a failed resumed task can be retried from its confirmed checkpoint. Telegram processes updates sequentially and advances its durable offset only after successful processing and delivery; deterministic request IDs support replay after interruption, including replay of a persisted clarification question. Starting a background task returns an acknowledgement independently of its worker, but the poller does not fetch the next update until the current update has been processed and delivered. A later conversational turn can therefore wait for an Ollama generation already in progress; the inference coordinator gives interactive turns priority between generations and does not preempt an active generation. Background workers now clear inherited interactive inference context so their phases cannot bypass that coordinator. In a real Telegram run reported on 11 December 2026, a long task completed and its multi-message result was delivered, but Alice did not answer another message sent during the work; the new context-isolation fix requires local verification. Delivery remains at-least-once. Telegram `/status` identifies work origin and expired leases, while Desktop restoration distinguishes active leases from retryable interrupted turns; cross-interface clarification remains tied to the original conversation. Technical review fixes are recorded in [the Work Manager contract](docs/work-manager-contract.md). Automatic migration and expired-work recovery are implemented in the repository; neither has been deployed or verified on the Debian host. Tests have not been run. Token-by-token persistent streaming and cross-interface clarification of a Desktop-originated task remain known limitations.
- The Bender prototype is preserved under `Bender/`. Alice Desktop's PySide6 launch path is voice-first, restores the animated core, and can hide/show chat while retaining Python for the Gateway client, persistence contract, preferences, and audio transport. Assistant messages are unboxed; only user messages use bubbles. The interface includes transcript restoration, a conversation drawer backed by authenticated `GET /v1/conversations`, selectable Windows audio devices, click-to-speak capture with local pause detection, remote STT with automatic submission of non-empty transcripts, interruptible SSE chat, and remote Phonon PCM playback. Debian STT endpoint smoke test passed on 7 December 2026. On 8 December 2026, the integrated Phonon TTS endpoint returned valid PCM and an assistant response was confirmed audible in Alice Desktop on Windows after correcting the local PortAudio output-device selection. Full Windows client validation (including STT, interruption/recovery, conversation workflows, and all five voices) and persistent streaming chat validation remain pending. Windows setup and launch scripts are provided in `alice-desktop/`; a standalone `.exe` installer is not included. See the [manual desktop validation guide](docs/alice-desktop-validation.md).
- A safe, operator-driven first-run database bootstrap has been accepted as a future design and documented in [database bootstrap](docs/database-bootstrap.md); no bootstrap command or automatic provisioning has been implemented.

Speech synthesis uses the existing Phonon 0.8.1 CUDA executable on Debian. Alice Desktop selects one of five approved Spanish voices (Danae, Regina, Rebeca, Alba, Alicia) through persistent local preferences and sends the selected ID to the authenticated Gateway. STT remains faster-whisper; the desktop does not run inference locally. See [voice runtime](docs/voice-runtime.md).

Nextcloud calendar/task tools are implemented in Alice Core using the stable CalDAV 2.1.1 client from worker threads. Alice can cancel an event by marking it CANCELLED and delete a task when the user clearly requests it; neither action requires a redundant confirmation. Read/write access is controlled by private environment settings. The persistent reminder scheduler is implemented in planning-only mode. The private Telegram transport supports text and voice-note input, local faster-whisper transcription, and text-plus-Phonon audio replies through Alice's persistent agent/conversation path; automatic migrations 001–004 and restart recovery still require deployment and verification on Debian, as does end-to-end audio validation. Outbound reminder delivery through Telegram is still a separate future stage.


Phase plans may declare `depends_on` with only earlier phase IDs whose actual content is required. Invalid, self, later and nonexistent references are discarded. A phase prompt receives only its declared dependency summaries; without dependencies it receives the objective, the one-line plan and its current phase. The final body is assembled from stored phase results in phase order, while the lightweight finalizer sees only one-line summaries and returns a brief synthesis. The complete assembled body is retained in `work_state.assembled_body` and persisted without truncation as Alice's final assistant message in the conversation history. See sections 46–50 of the [Work Manager contract](docs/work-manager-contract.md).
