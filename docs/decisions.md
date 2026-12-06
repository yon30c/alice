# Architecture decisions

This file records decisions for Alice v0.1. Revisit a decision only when new evidence or an explicit user request warrants it.

## ADR-001 — Reuse the existing user interface

**Decision:** use the existing Open WebUI instance on port 3000. Alice Core will expose an OpenAI-compatible API.

**Reason:** avoid building and maintaining a separate frontend for the first release.

**Constraint:** Open WebUI is not the privileged tool executor; all actions pass through Alice Core and Policy Gateway.

## ADR-002 — Local model runtime

**Decision:** use the existing local Ollama service. Agent model: `gemma4:e2b-it-q4_K_M`. Embedding model: `embeddinggemma-2:740m-q8_0`.

**Reason:** these are the user's selected models and the target server already has them.

**Constraint:** do not compare models, download alternatives, duplicate Ollama or change its service configuration for v0.1.

## ADR-003 — Agent orchestration

**Decision:** use PydanticAI.

**Reason:** typed agent/tool interfaces and an established orchestration framework reduce custom code.

**Open item:** verify real tool execution and exact Ollama compatibility during A1.

## ADR-004 — Long-term memory

**Decision:** use Cognee directly through its native APIs and native storage adapters: LadybugDB for graph memory and LanceDB for vector memory. PostgreSQL 17 is Cognee's relational metadata backend; it is not the vector backend. Use SQLite for Alice-owned conversation and transactional state.

**Reason:** delegate memory processing and storage to the mature external component instead of maintaining parallel database adapters and memory orchestration.

**Constraint:** Alice keeps only a thin integration boundary. Add operation-specific safeguards only when direct integration tests demonstrate a concrete need. Neo4j and PGVector are not selected memory backends.

## ADR-005 — API and tool interoperability

**Decision:** FastAPI for Alice Core; MCP where it provides useful interoperability, with direct API adapters allowed.

**Reason:** use standard interfaces without forcing every integration through an unnecessary protocol layer.

## ADR-006 — Project-owned authorization boundary

**Decision:** implement a Policy Gateway owned by Alice. No tool is executed based solely on model intent or model-generated claims of authorization.

**Reason:** permissions and approvals must remain deterministic, auditable and independent of the LLM.

## ADR-007 — Mixed autonomy

**Decision:** previously authorized low-risk operations may run automatically. Sensitive operations require human approval. Prohibited operations are denied.

**Reason:** useful autonomy without granting the agent unrestricted authority.

## ADR-008 — Single-host, incremental deployment

**Decision:** target the existing Debian host and Docker environment, but inspect actual networks and mounts before deployment.

**Reason:** preserve existing services and avoid premature infrastructure.

**Constraint:** no Kubernetes, no duplicate Ollama/Open WebUI, and no additional database service without demonstrated need.

## ADR-009 — Reproducible local A1 integration

**Decision:** pin `pydantic-ai-slim[openai]==2.77.0` and `cognee==1.6.11` as direct A1 dependencies. Cognee's pinned transitive storage versions are LadybugDB 0.22.3 and LanceDB 0.39.0. Use uv for the isolated environment and generate the lockfile on the target Debian host.

**Reason:** PydanticAI's Ollama provider uses Ollama's OpenAI-compatible chat endpoint. Cognee uses local Ollama for generation and embeddings, LadybugDB for graph storage and LanceDB for vector storage. PostgreSQL is retained only for Cognee relational metadata if required; it is not PGVector storage. Configure both Cognee providers explicitly to prevent default OpenAI routing; keep the existing models and Ollama service unchanged; verify the live embedding dimension before ingesting; do not claim A1 complete until the user supplies host output.

## ADR-010 — Explicit Cognee service identity and least-privilege memory access

**Status:** superseded for memory-content autonomy and initial integration simplicity by ADR-012. Retain source findings as cautions, not as a requirement to build a parallel authorization framework.

**Decision:** all Alice MemoryGateway operations must use an explicit, non-superuser Cognee service identity. The human user owns the personal tenant; the Alice service identity is only a tenant member. The service receives no tenant-administration capabilities and no role named `admin`. Dataset access is explicitly provisioned for the operations Alice actually needs.

**Reason:** Cognee 1.6.11 falls back to a lazily created default superuser when some permission checks receive `user=None`. Its `create_authorized_dataset` helper grants `read`, `write`, `delete` and `share` to the user, and also grants all four to `parent_user_id` when configured. Its authorized dataset-sharing helper checks the sharer's `share` permission but does not enforce that the recipient belongs to the same tenant. These defaults are broader than Alice's security model.

**Constraints:**
- Missing Cognee identity must fail closed; never use the implicit default user.
- Do not set `parent_user_id` merely to associate Alice with the human owner.
- Do not expose Cognee user/tenant management, capability grants, or ACL grant/revoke APIs to the model.
- Alice must not receive `share` or `delete` by default.
- Enforce same-tenant recipient checks in Alice before any ACL sharing operation.
- Do not provision users, tenants, datasets or ACLs until the required memory operations and exact permissions have been verified.

See [Cognee authorization review](cognee-authorization-review.md) for source references and [MemoryGateway contract](memory-gateway-contract.md) for the trusted identity context, initial operation surface, failure behavior and implementation sequence.

## ADR-011 — Operator-controlled, recoverable Cognee bootstrap

**Status:** superseded by ADR-012 and the completed single-user memory implementation.

The earlier dual-principal human/service-user, tenant reconciler, read-only preflight and planner proposal was retired. It is retained here as decision history only; it is not the active Alice memory architecture or a remaining implementation requirement. The active design uses one explicitly configured Alice Cognee identity, Cognee-native dataset authorization and native memory APIs. Alice may autonomously manage her own memories and datasets. Host, database schema/migrations, credentials, permissions, services and infrastructure administration remain operator-controlled.

## ADR-012 — Cognee-first memory integration and proportional safeguards

**Status:** implemented and validated; the memory phase is closed. See [memory phase closure](memory-phase-closure.md).

**Decision:** connect Alice directly to Cognee 1.6.11 and use Cognee's native APIs and native LadybugDB/LanceDB adapters. Do not build custom graph/vector workers, query protocols, adapter factories or a second memory orchestration layer unless direct integration evidence requires a specific extension.

**Storage:** LadybugDB 0.22.3 is the graph backend; LanceDB 0.39.0 is the vector backend. PostgreSQL may remain the relational metadata backend required by Cognee. Neo4j and PGVector are not selected memory backends.

**Autonomy:** Alice may create, read, update, reorganize, consolidate and delete her own memories and datasets without human approval. Human approval remains reserved for administration of the host, infrastructure, services, credentials, permissions and deployment configuration.

**Implementation constraints:**
- Start with Cognee's public/high-level APIs and native backends.
- Keep Alice's Gateway thin: request integration, identity/context handoff where required, and result adaptation.
- Do not duplicate Cognee's memory processing, indexing, graph/vector orchestration or lifecycle behavior.
- Do not add broad preventive security layers. If a direct integration test reveals a concrete risk or failure, add the smallest targeted safeguard at that operation.
- Test against disposable datasets before using personal memory.
- The pinned LanceDB 0.39.0 and Pylance 12.0.0 CPU-compatible builds were validated on the i7-3770.
- The unused custom workers, proxies, factory patch and obsolete dual-principal bootstrap machinery were removed after the native path was proven unnecessary to replace.
- The user completed the disposable and guarded production acceptance checks; the deployed service subsequently initialized the same configured identity and native Cognee settings.

**Reason:** Alice should reuse mature external tools and remain simple. The initial goal is to establish what Cognee already does correctly, then address demonstrated gaps rather than preemptively implementing a parallel memory platform.

## ADR-013 — Preserve LanceDB and complete the CPU-compatible native stack

**Status:** completed and validated; this decision's compatibility gate is closed.

**Decision:** keep Cognee 1.6.11, LadybugDB 0.22.3 and LanceDB 0.39.0 with Pylance 12.0.0. The user built the pinned LanceDB and Pylance native components with a CPU-compatible baseline for the Intel i7-3770, installed them in the project environment, and completed the required import/vector checks and Cognee integration validation.

**Storage:** LadybugDB remains the graph backend; LanceDB remains the vector backend; PostgreSQL 17 is used for Cognee relational metadata. Neo4j and PGVector are not selected memory backends.

**Validation:** native Cognee configuration, disposable remember/recall/update/forget flows, the 24-test targeted Gateway/configuration suite, and the guarded production persistence check across two fresh Python processes all passed. The exact temporary production dataset was deleted and its absence verified. See [memory phase closure](memory-phase-closure.md), [production memory smoke](cognee-production-memory-smoke.md), and [LanceDB CPU compatibility investigation](lancedb-cpu-compatibility-investigation.md).

**Constraint:** do not substitute database backends, change pinned versions, or modify server configuration without an explicit architectural decision. Remaining backup/restore, monitoring and retrieval-quality work is operational hardening, not an open CPU or memory integration gate.


## ADR-014 — Coordinate memory retrieval at the conversation boundary

**Status:** M0 implementation committed; operator validation pending.

**Decision:** add a thin Memory Orchestrator to Alice Core. It must retrieve bounded relevant memories through the existing MemoryGateway before agent generation and provide them as untrusted reference context. Streaming and non-streaming requests share the same preparation path. Successful empty retrieval and unavailable memory remain distinct outcomes.

**Reason:** source inspection of the current API confirmed that the model is merely offered an optional recall tool; the application does not retrieve memory before generation. A durable memory backend is not useful to ordinary conversation unless relevant memories are actually brought into the model context.

**Constraints:** do not create a second memory engine or bypass Cognee/MemoryGateway; do not expose identity or dataset selection to the model/request; bound query and context sizes; do not log memory content; do not let retrieved text override system instructions or authorization; degrade gracefully on memory failure; do not change the validated Cognee search strategy or storage backends until a separate disposable retrieval-quality evaluation supports the change. Model-directed memory lifecycle guidance is addressed separately in ADR-015; no automatic memory extractor is permitted. SQLite session persistence and the terminal console remain separate follow-up scopes.

See [Memory Orchestrator design](memory-orchestrator-design.md).


## ADR-015 — Model-owned personal memory decisions

**Status:** implementation committed; operator validation pending.

**Decision:** the model is the sole semantic decision-maker for whether information should be remembered, retained, updated or forgotten. It uses the existing PydanticAI memory tools to execute those decisions. The application, Memory Orchestrator, MemoryGateway and Cognee must not independently decide which conversational facts are important enough to save.

**Guidance:** prefer durable, reusable information; normally ignore transient conversation, speculation and unverified assumptions; never store passwords, API keys or authentication secrets; respect explicit user requests to remember or forget within those safety limits; check for existing memories before adding duplicates; inspect exact source items before updating or forgetting; and require explicit successful tool results before claiming an operation completed.

**Responsibility boundaries:**
- The model decides the semantic action and content.
- Memory tools execute the selected operation and return its result.
- MemoryGateway enforces Alice's configured identity, dataset authorization, input bounds and Cognee API contract; it does not select or rank memories.
- Cognee stores, indexes and retrieves memory through its native lifecycle.
- Memory Orchestrator performs pre-generation recall only; it does not form, select, update or delete memories.

**Constraints:** do not add deterministic candidate extraction, automatic per-message capture, a post-turn memory writer, or a second memory engine. Personal-memory operations remain autonomous and do not require human approval. This autonomy does not authorize administration of the host, databases, services, credentials, permissions or infrastructure.

See [Memory Orchestrator design](memory-orchestrator-design.md), section 8.

## ADR-016 — Sanitized memory-tool execution diagnostics

**Status:** implementation committed; operator validation pending.

**Decision:** wrap each model-invoked memory tool with operational start/completion logging. Record only the operation name, generated correlation ID, bounded outcome label, elapsed time, and exception class for unhandled failures.

**Constraints:** never log tool arguments, memory text, returned records, dataset names, item IDs, credentials, raw exception messages, or prompts. A start event proves tool-function invocation; only an explicit successful Gateway result proves the requested memory operation completed. This diagnostic layer does not select memories, alter tool results, create a separate audit store, or change Cognee's lifecycle.

**Reason:** the existing API returns only the assistant's final text and did not emit success diagnostics for model-invoked memory tools, making it impossible to distinguish a model no-op from a tool execution using the deployed journal.

See [Memory Orchestrator design](memory-orchestrator-design.md), section 8.
