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

**Decision:** use Cognee directly through its native APIs and native storage adapters: LadybugDB for graph memory and LanceDB for vector memory. PostgreSQL may serve Cognee's relational metadata if required; it is not the vector backend. Use SQLite for Alice-owned conversation and transactional state.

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

**Status:** superseded for Alice-owned memory lifecycle by ADR-012. Server, infrastructure, credentials and deployment administration remain operator-controlled; ordinary memory provisioning and management do not require human approval.

**Decision:** Cognee identity, tenant, membership, dataset and ACL provisioning is a separate operator-controlled administrative workflow. It is not part of chat, a MemoryGateway request or a model-accessible tool. Bootstrap must be read-before-write, idempotent, serialized, phase-based and fail closed on conflicting or ambiguous state.

**Identity model:** the human is a normal user and owner of the personal tenant. Alice is a distinct active non-superuser service user, an explicit tenant member but not owner, with `parent_user_id=NULL`, no `admin` role and no tenant-administration capabilities. Both explicit membership and active `tenant_id` selection must be verified.

**Dataset policy:** the service identity receives only `read` and `write` on its configured personal dataset. Do not grant `delete` or `share`. Do not use Cognee's broad `create_authorized_dataset` defaults without a reviewed replacement.

**Authentication:** the initial in-process Python integration passes the explicit Cognee service User object and does not require a Cognee API key. Never pass `user=None` or rely on the default-user fallback. If a future HTTP topology requires API keys, `HASH_API_KEY=true` is mandatory and keys must be managed as secrets.

**Recovery constraints:** Cognee's tenant helper spans multiple commits; membership and active tenant are separate; dataset/ACL creation is not one atomic operation; ACL tuples lack a uniqueness constraint; graph-store provisioning/deletion can affect Docker containers and volumes. Bootstrap must reconcile partial state, protect ACL writes from races, never perform destructive cleanup, and stop for operator intervention when physical and relational state disagree.

**Reason:** source inspection of Cognee 1.6.11 revealed default-user fallback, broad helper ACLs, tenant membership/selection separation, a non-atomic tenant creation sequence, raw API-key storage by default and an incomplete same-tenant sharing check. A repeatable reconciler is safer than a one-shot provisioning script.

See [Cognee identity and bootstrap contract](cognee-bootstrap-contract.md) for state transitions, recovery and acceptance criteria, and [Cognee bootstrap preflight](cognee-bootstrap-preflight.md) for the strictly read-only first implementation step.

## ADR-012 — Cognee-first memory integration and proportional safeguards

**Decision:** connect Alice directly to Cognee 1.6.11 and use Cognee's native APIs and native LadybugDB/LanceDB adapters. Do not build custom graph/vector workers, query protocols, adapter factories or a second memory orchestration layer unless direct integration evidence requires a specific extension.

**Storage:** LadybugDB 0.22.3 is the graph backend; LanceDB 0.39.0 is the vector backend. PostgreSQL may remain the relational metadata backend required by Cognee. Neo4j and PGVector are not selected memory backends.

**Autonomy:** Alice may create, read, update, reorganize, consolidate and delete her own memories and datasets without human approval. Human approval remains reserved for administration of the host, infrastructure, services, credentials, permissions and deployment configuration.

**Implementation constraints:**
- Start with Cognee's public/high-level APIs and native backends.
- Keep Alice's Gateway thin: request integration, identity/context handoff where required, and result adaptation.
- Do not duplicate Cognee's memory processing, indexing, graph/vector orchestration or lifecycle behavior.
- Do not add broad preventive security layers. If a direct integration test reveals a concrete risk or failure, add the smallest targeted safeguard at that operation.
- Test against disposable datasets before using personal memory.
- Resolve the pinned LanceDB 0.39.0 and matching Pylance 12.0.0 CPU compatibility on the i7-3770 before enabling the Cognee memory path.
- Keep unvalidated custom workers, proxies, factory patches and bootstrap machinery disabled/frozen until the direct path is proven; remove them after confirming they are unnecessary.
- Do not enable the Gateway runtime or claim compatibility until the user has run the local acceptance checks.

**Reason:** Alice should reuse mature external tools and remain simple. The initial goal is to establish what Cognee already does correctly, then address demonstrated gaps rather than preemptively implementing a parallel memory platform.

## ADR-013 — Preserve LanceDB while validating the complete Lance 12 CPU build path

**Status:** active; supersedes only the vector-backend fallback wording in ADR-004/009/012. LadybugDB remains the graph backend.

**Decision:** keep Cognee 1.6.11, LanceDB 0.39.0 and its matching Pylance 12.0.0 dependency. The user successfully built the exact LanceDB 0.39.0 source with the upstream-documented `x86-64-v2` baseline, imported it in a disposable environment, and completed a local vector-table create/insert/search check on the i7-3770. Pylance 12.0.0 is a separate native extension whose upstream Cargo configuration also targets Haswell by default; build it from the exact `v12.0.0` source tag with the same lower baseline before installing Cognee.

**PGVector fallback:** Cognee 1.6.11 includes a native PGVector adapter and handlers, and Alice already has the Python dependencies through `cognee[postgres-binary]`. However, the default handler needs a PostgreSQL server with per-dataset database-creation and extension-install privileges. The shared handler requires PostgreSQL as Cognee's relational database plus backend access control; Alice's documented relational store is SQLite. Therefore PGVector would add or require PostgreSQL infrastructure and is not currently simpler than completing the compatible Lance build path.

**Switch condition:** if either the LanceDB or Pylance source build cannot be validated, inspect actual PostgreSQL availability, version, extension and privileges on Debian, then decide whether to switch. Do not install/start PostgreSQL, alter relational storage, change the lockfile or modify server configuration without explicit approval.

**Reason:** upstream Lance documents a supported pre-Haswell source-build target. Building both pinned native components preserves the selected Cognee dependency contract and avoids introducing a second database service before there is evidence it is needed.

**Validation boundary:** only LanceDB 0.39.0 has passed the limited user-run import and vector CRUD/search checks. Pylance 12.0.0 and the complete Cognee/LadybugDB/LanceDB runtime remain unvalidated. No project tests or server changes are claimed. See [LanceDB CPU compatibility investigation](lancedb-cpu-compatibility-investigation.md) and `scripts/build_pylance_cpu_compat.sh`.
