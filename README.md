# Alice

Alice is a local-first personal assistant designed to run on the user's own infrastructure. The initial target is **v0.1**, integrated into the existing Open WebUI instance and backed by local Ollama models.

The project prioritizes explicit permissions, human approval for sensitive actions, traceability, and reuse of mature components over building unnecessary infrastructure.

> **Memory phase: COMPLETED.** Cognee 1.6.11 uses PostgreSQL 17 for relational metadata, LadybugDB 0.22.3 for graph storage and LanceDB 0.39.0 for vector storage. The legacy single-user MemoryGateway and native Cognee operations passed disposable validation; the active Alice runtime now calls Cognee through `CogneeMemory` and no longer imports `memory_gateway.py`; the guarded production memory smoke also passed across two fresh Python processes, including persistence, graph recall, update, forget and exact temporary-dataset cleanup. A separate Memory Orchestrator wires bounded pre-generation recall into both streaming and non-streaming chat paths; the operator confirmed that Alice is using stored memories. The model-directed memory lifecycle policy is now implemented in agent instructions and tool descriptions, with runtime validation pending. Alice Core is deployed and running under systemd on Debian host `greed`; Open WebUI chat, health, model discovery, and Bearer authentication were confirmed. See [the production deployment record](docs/production-deployment-record.md) and [the memory phase closure](docs/memory-phase-closure.md).

## v0.1 technology decisions

| Concern | Choice |
|---|---|
| Existing user interface | Open WebUI |
| API/backend | FastAPI |
| Agent orchestration | PydanticAI |
| Local inference | Ollama |
| Agent and Cognee extraction model | `mimo-v2.6:latest` |
| Embeddings model | `embeddinggemma-2:740m-q8_0` |
| Long-term memory | Cognee |
| Conversation/session state | SQLite |
| Tool interoperability | MCP, plus direct APIs where appropriate |
| Authorization and approvals | Alice Policy Gateway (project-owned) |

Alice uses the same local MiMo model (`mimo-v2.6:latest`) for conversation and Cognee extraction, configured through the separate `ALICE_AGENT_MODEL` and `LLM_MODEL` settings. Embeddings remain separate through `EMBEDDING_MODEL=embeddinggemma-2:740m-q8_0`. This keeps model responsibilities explicit without changing the memory backends or embedding space.

## Architecture at a glance

```text
Browser
  └── Open WebUI
       └── Alice Core (FastAPI; OpenAI-compatible API)
            └── PydanticAI
                 ├── Ollama (local LLM)
                 ├── MemoryOrchestrator ── CogneeMemory ── Cognee
                 └── ToolRegistry / ToolExecutor
                      └── Policy Gateway
                           ├── permission checks
                           ├── approval workflow
                           └── audit log
                                └── MCP servers / direct APIs
```

Open WebUI is the presentation layer. It must not execute privileged tools directly. All tool execution is mediated by Alice Core and the Policy Gateway.

## Core safety principles

- Least privilege: tools receive only the permissions and resources they need.
- No self-elevation: the model, agent, tool, or skill cannot grant itself permissions.
- Separate planning from execution.
- Sensitive operations require explicit human approval.
- Re-check policy and arguments after approval; approvals are scoped, expiring, and non-reusable.
- Record tool provenance, actor, arguments, decision, and outcome in an audit trail.
- Treat tool output, MCP server instructions, retrieved documents, and other external content as untrusted data.
- Personality and memory preferences cannot override security policy.
- A memory correction or deletion request does not implicitly change permissions.
- Preserve existing server services; do not duplicate or reconfigure Ollama or Open WebUI as part of the initial integration.

## Repository map

- [Alice v0.1 scope and priorities](docs/v0.1-scope.md)
- [Alice Core local API guide](docs/alice-core.md)
- [Architecture](docs/architecture.md)
- [Roadmap and acceptance criteria](docs/roadmap.md)
- [Architecture decisions](docs/decisions.md)
- [A1 local integration procedure](docs/a1-local-integration.md)
- [Cognee authorization review](docs/cognee-authorization-review.md)
- [MemoryGateway security contract](docs/memory-gateway-contract.md)
- [Memory phase closure](docs/memory-phase-closure.md)
- [Memory Orchestrator design and implementation status](docs/memory-orchestrator-design.md)
- [Production preparation and activation boundary](docs/production-preparation.md)
- [Production deployment record](docs/production-deployment-record.md)
- [Cognee 1.6.11 call-path review](docs/cognee-1.6.11-call-path-review.md)
- [Cognee legacy dataset-name compatibility patch](docs/cognee-legacy-dataset-name-compatibility.md)
- [Guarded Cognee compatibility patch utility](scripts/patch_cognee_legacy_dataset_names.py)
- [Cognee integration simplification audit](docs/cognee-integration-simplification-audit.md)
- [Native Cognee integration and configuration smoke gate](docs/cognee-native-integration.md)
- [Native Cognee configuration helper](alice/cognee_native.py)
- [Native Cognee configuration smoke script](scripts/cognee_native_config_smoke.py)
- [Single-user Cognee identity provisioning](docs/cognee-identity-provisioning.md)
- [Identity provisioning command](scripts/provision_alice_memory_identity.py)
- [Guarded final MemoryGateway smoke procedure](docs/cognee-memory-gateway-smoke.md)
- [Guarded production memory and process-persistence check](docs/cognee-production-memory-smoke.md)
- [Production memory smoke runner](scripts/cognee_production_memory_smoke.py)
- [Final disposable MemoryGateway smoke runner](scripts/cognee_memory_gateway_smoke.py)
- [Cognee adapter compatibility audit](docs/cognee-adapter-compatibility-audit.md)
- [Cognee 1.6.11 Ladybug/LanceDB lifecycle inspection](docs/cognee-ladybug-lancedb-call-path-inspection.md)
- [Exact Cognee wheel download and integrity inspector](scripts/inspect_cognee_wheel.py)
- [Cognee package installation and verification procedure](docs/cognee-installation-and-verification.md)
- [Read-only installed Cognee package verifier](scripts/verify_cognee_installation.py)
- [Security policy baseline](config/policies.yaml)
- [Tool catalogue baseline](config/tools.yaml)

## Development approach

1. **A0 — Foundation:** repository structure, configuration conventions, architecture and project documentation.
2. **A1 — Local integration proof:** verify Ollama, PydanticAI and Cognee compatibility with the already-installed local models.
3. **A2 — Alice Core:** FastAPI service and Open WebUI-compatible chat endpoints.
4. **A3 — Memory:** Cognee-backed long-term memory and pre-generation retrieval orchestration are integrated. The model owns decisions about what to remember, update and forget through its memory tools; no automatic post-turn extractor is used. Model-directed memory policy validation and SQLite conversation persistence are separate work.
5. **A4 — Tools:** tool registry, MCP integration and constrained execution.
6. **A5 — Policy Gateway:** permissions, approvals and audit.
7. **A6 — Integration:** end-to-end acceptance and operational hardening.

Tests and runtime validation are performed by the user on Debian. Repository changes do not imply that tests have been run.

## Local infrastructure assumptions

The deployed target is Debian 13 host `greed`, which already provides Docker Compose, Ollama and Open WebUI. Alice integrates with these existing services rather than deploying duplicates. The confirmed service path, Docker bridge, listener and runtime configuration are recorded in [the production deployment record](docs/production-deployment-record.md).

## Current state

- Alice Core exposes the local OpenAI-compatible API through FastAPI and PydanticAI; it is deployed as the `alice.service` systemd unit on Debian host `greed`. The listener is restricted to the Open WebUI Docker bridge at `172.21.0.1:8000`.
- Cognee 1.6.11 is the memory engine. LadybugDB 0.22.3 and LanceDB 0.39.0 are the selected graph/vector backends. The LanceDB and Pylance CPU-compatible builds passed user-run import and basic vector checks on the i7-3770.
- The user completed disposable runtime checks for native Cognee `remember`, `recall`, dataset deletion, and the reduced MemoryGateway flow (remember, recall, item listing/reading, exact-item deletion and dataset deletion).
- Native `cognee.update()` was validated through the Gateway for incremental update and full rebuild, preserving the original source-item ID. The user also ran two controlled failure/retry checks; these are documented evidence, not a requirement to exhaustively inject hypothetical Cognee failures.
- FastAPI lifespan performs a read-only Cognee configuration/identity check at startup. Memory dependency failures do not block Alice's chat startup; the Gateway re-resolves the identity on each operation so temporary backend outages can recover without restarting Alice. Startup creates no datasets, users, memories or migrations.
- The active `CogneeMemory` integration binds one configured non-superuser Cognee identity, delegates dataset permissions to Cognee, and keeps bounded input/result handling and safe local source-file access in Alice. `memory_gateway.py` is retained for reference but is not imported by the active runtime.
- Cognee 1.6.11 rejects legacy dataset names after UUID authorization; a guarded, version-pinned compatibility patch is committed but still awaits operator application and runtime verification. See `docs/cognee-legacy-dataset-name-compatibility.md`.
- The Memory Orchestrator performs bounded pre-generation recall through the native Cognee integration for both streaming and non-streaming chat, injects retrieved records as untrusted reference data, and distinguishes successful empty recall from retrieval failure. Its focused unit and source-level wiring tests are committed; the operator has not yet run them on Debian.
- The model is explicitly responsible for semantic memory decisions. Agent instructions and memory-tool descriptions guide durable-value selection, duplicate avoidance, exact-item correction and forgetting; the application does not automatically extract or save memories. The model-directed lifecycle policy is committed and awaits operator validation.
- Alice Core emits sanitized start/completion diagnostics for each invoked memory tool, including operation name, correlation ID, outcome and duration. Tool arguments, memory content, item/dataset identifiers and raw backend details are excluded; runtime behavior still requires operator validation.
- Unused custom Ladybug/LanceDB workers, proxies, their dedicated tests, and the unapplied downstream factory patch/helper have been removed. Historical worker/protocol documents remain for provenance only.
- The user ran the updated targeted 24-test Gateway/configuration suite after the reserved-email and verified-user checks were finalized; all 24 tests passed.
- The legacy guarded disposable MemoryGateway runner was executed successfully by the user after installing the CPU-compatible LanceDB 0.39.0 and Pylance 12.0.0 wheels in the main virtual environment. It verified remember/read/update/recall/forget/dataset deletion against the isolated smoke database and removed its unique dataset.
- The operator-only identity provisioning command is pinned to the production PostgreSQL target (alice / alice_app on localhost:5432) and /srv/alice/cognee storage roots; it refuses the disposable smoke database and roots. It creates or verifies one passwordless, active, verified, non-superuser Cognee user through Cognee's public API; it does not run migrations, create datasets, or alter host storage.
- The production Cognee identity has been provisioned and verified. The guarded production memory smoke completed successfully across two fresh Python processes and confirmed persistence, graph recall, update, forget, and removal of its exact temporary dataset. The memory phase is closed. Alice Core is deployed and operational; see `docs/production-deployment-record.md` for the confirmed service configuration and verification.
