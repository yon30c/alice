# Alice

Alice is a local-first personal assistant designed to run on the user's own infrastructure. The initial target is **v0.1**, integrated into the existing Open WebUI instance and backed by local Ollama models.

The project prioritizes explicit permissions, human approval for sensitive actions, traceability, and reuse of mature components over building unnecessary infrastructure.

> **Current memory direction:** Cognee 1.6.11 with its native LadybugDB graph backend (0.22.3) and LanceDB vector backend (0.39.0). PostgreSQL may remain Cognee’s relational metadata store; it is not the vector backend. Neo4j and PGVector are not selected memory backends. The repository still contains legacy custom workers, bootstrap/security machinery and historical documentation; see [the Cognee integration simplification audit](docs/cognee-integration-simplification-audit.md). Runtime compatibility and memory operations remain unvalidated.

## v0.1 technology decisions

| Concern | Choice |
|---|---|
| Existing user interface | Open WebUI |
| API/backend | FastAPI |
| Agent orchestration | PydanticAI |
| Local inference | Ollama |
| Agent model | `gemma4:e2b-it-q4_K_M` |
| Embeddings model | `embeddinggemma-2:740m-q8_0` |
| Long-term memory | Cognee |
| Conversation/session state | SQLite |
| Tool interoperability | MCP, plus direct APIs where appropriate |
| Authorization and approvals | Alice Policy Gateway (project-owned) |

The selected models are fixed for the initial implementation. Model comparisons and additional model downloads are out of scope for v0.1.

## Architecture at a glance

```text
Browser
  └── Open WebUI
       └── Alice Core (FastAPI; OpenAI-compatible API)
            └── PydanticAI
                 ├── Ollama (local LLM)
                 ├── MemoryGateway ── Cognee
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
- [Cognee 1.6.11 call-path review](docs/cognee-1.6.11-call-path-review.md)
- [Cognee integration simplification audit](docs/cognee-integration-simplification-audit.md)
- [Native Cognee integration and configuration smoke gate](docs/cognee-native-integration.md)
- [Native Cognee configuration helper](alice/cognee_native.py)
- [Native Cognee configuration smoke script](scripts/cognee_native_config_smoke.py)
- [Cognee identity and bootstrap contract](docs/cognee-bootstrap-contract.md)
- [Cognee read-only bootstrap preflight specification](docs/cognee-bootstrap-preflight.md)
- [Preflight configuration and report contract](docs/cognee-bootstrap-preflight-config.md)
- [Preflight configuration JSON Schema](docs/schemas/cognee-bootstrap-preflight-config.schema.json)
- [Preflight report JSON Schema](docs/schemas/cognee-bootstrap-preflight-report.schema.json)
- [Preflight example configuration](config/cognee-bootstrap-preflight.example.json)
- [Dedicated PostgreSQL read-only role procedure](docs/cognee-bootstrap-preflight-readonly-role.md)
- [Pure typed preflight contracts](scripts/cognee_bootstrap_preflight_contracts.py)
- [Read-only PostgreSQL schema inspection](scripts/cognee_bootstrap_preflight_db.py)
- [Scoped identity, dataset and ACL inspection](scripts/cognee_bootstrap_preflight_records.py)
- [Operator-only preflight CLI](scripts/cognee_bootstrap_preflight.py)
- [Pure non-executing bootstrap planner](scripts/cognee_bootstrap_planner.py)
- [Pure preflight-to-planner adapter](scripts/cognee_bootstrap_plan_adapter.py)
- [Preflight adapter offline tests](tests/test_cognee_bootstrap_preflight_planner_adapter.py)
- [PostgreSQL catalog inspection offline tests](tests/test_cognee_bootstrap_preflight_db_catalog.py)
- [DatasetDatabase graph/vector metadata offline tests](tests/test_cognee_bootstrap_preflight_records.py)
- [Bootstrap planner offline tests](tests/test_cognee_bootstrap_planner.py)
- [Pinned Cognee factory patch and application procedure](docs/cognee-downstream-patch.md)
- [Pinned Cognee factory patch offline tests](tests/test_cognee_factory_patch.py)
- [Cognee embedded worker implementation gates](docs/cognee-adapter-worker-contract.md)
- [Cognee adapter compatibility audit](docs/cognee-adapter-compatibility-audit.md)
- [Cognee 1.6.11 Ladybug/LanceDB lifecycle inspection](docs/cognee-ladybug-lancedb-call-path-inspection.md)
- [Typed Cognee worker protocol design](docs/cognee-typed-worker-protocol-design.md)
- [Cognee typed adapter operation matrix](docs/cognee-typed-adapter-operation-matrix.md)
- [Cognee 1.6.11 wheel provenance and worker protocol audit](docs/cognee-1.6.11-wheel-provenance-and-worker-protocol.md)
- [Exact Cognee wheel download and integrity inspector](scripts/inspect_cognee_wheel.py)
- [Cognee package installation and verification procedure](docs/cognee-installation-and-verification.md)
- [Read-only installed Cognee package verifier](scripts/verify_cognee_installation.py)
- [Alice Ladybug worker offline contract tests](tests/test_ladybug_worker.py)
- [Security policy baseline](config/policies.yaml)
- [Tool catalogue baseline](config/tools.yaml)

## Development approach

1. **A0 — Foundation:** repository structure, configuration conventions, architecture and project documentation.
2. **A1 — Local integration proof:** verify Ollama, PydanticAI and Cognee compatibility with the already-installed local models.
3. **A2 — Alice Core:** FastAPI service and Open WebUI-compatible chat endpoints.
4. **A3 — Memory:** persistent conversations and Cognee-backed long-term memory.
5. **A4 — Tools:** tool registry, MCP integration and constrained execution.
6. **A5 — Policy Gateway:** permissions, approvals and audit.
7. **A6 — Integration:** end-to-end acceptance and operational hardening.

Tests and runtime validation are performed by the user on Debian. Repository changes do not imply that tests have been run.

## Local infrastructure assumptions

The current target host already provides Debian 13, Docker Compose, Ollama and Open WebUI. Alice must integrate with these existing services rather than deploying duplicate instances. Deployment paths, Docker networks, service URLs and persistent-volume ownership must be verified on the host before deployment instructions are finalized.

## Current state

- Repository initialized on `main`.
- A0 architecture, decisions and security configuration documented.
- Direct dependencies include `fastapi>=0.115,<1` and `uvicorn>=0.34,<1` for the initial API, `pydantic-ai-slim[openai]==2.77.0` and `cognee[postgres-binary]==1.6.11`; the preflight also declares `pydantic>=2.10,<3`, `psycopg[binary]>=3.2,<4` and `sqlalchemy>=2.0.36,<3`.
- A1 manual scripts added for a real PydanticAI tool cycle and Cognee local memory round trip.
- Local Ollama/Cognee settings documented in `.env.example`; no secrets are required for the local Ollama placeholder.
- Cognee 1.6.11 authorization review completed against upstream tag; see [review](docs/cognee-authorization-review.md).
- MemoryGateway least-privilege contract documented; legacy Cognee smoke script disabled because it used embedded stores and omitted explicit identity.
- Cognee identity and bootstrap contract documented: explicit human/service separation, tenant membership invariants, read/write-only ACLs, fail-closed recovery and operator-controlled provisioning.
- Read-only bootstrap preflight now has typed contracts, JSON Schemas, static checks, a read-only PostgreSQL connection, catalog/role inspection, scoped identity/dataset/ACL queries and an operator-only CLI. A pure planner and preflight adapter fail closed on stale or contradictory evidence. The previous graph-only revision passed the complete 60-test offline suite and its schemas/config/report validation on 2026-12-02. The current revision pins and inspects both graph and vector `DatasetDatabase` provider/handler pairs; this vector-metadata expansion has not yet been run by the user. The adapter and planner still have no apply capability. End-to-end runtime validation, graph persistence and memory ingestion/retrieval remain pending.
- A source audit found that the custom Ladybug/LanceDB workers and proxies are not registered as Cognee adapters and are not used by the Gateway; the Gateway instead expects Cognee's native adapter classes. The downstream factory patch is unapplied and targets a different source commit from the official 1.6.11 tag. These components are frozen pending direct integration validation and are candidates for removal if Cognee's native adapters work. The large Gateway, authorization, bootstrap and recovery layers will be reduced after a disposable direct-Cognee round trip establishes the actual requirements. See [the simplification audit](docs/cognee-integration-simplification-audit.md). No tests or runtime validation were performed for this audit.
- `uv.lock` must be generated on Debian and committed after dependency resolution.
- A minimal FastAPI app now exposes `/health`, `/v1/models` and non-streaming `/v1/chat/completions` through the selected local Ollama model. This code has not yet been run on Debian; streaming, authentication, session persistence, Open WebUI network integration and Cognee memory remain pending. Regenerate `uv.lock` after the FastAPI/Uvicorn dependency addition. No container deployment or completed A1 validation is claimed.
