# Alice

Alice is a local-first personal assistant designed to run on the user's own infrastructure. The initial target is **v0.1**, integrated into the existing Open WebUI instance and backed by local Ollama models.

The project prioritizes explicit permissions, human approval for sensitive actions, traceability, and reuse of mature components over building unnecessary infrastructure.

> **Status:** A0 documentation baseline and A1 dependency pins, local configuration template and manual integration scripts are in GitHub. A1 compatibility and end-to-end memory validation on Debian remain incomplete. The Cognee 1.6.11 read-only preflight has been implemented and run against the host's empty database; the pure bootstrap planner and its preflight adapter are implemented. The expanded 19-test preflight-adapter suite and 14-test PostgreSQL catalog helper suite passed in the user's local environment on 2026-12-02. After renaming the internal Pydantic schema attributes while retaining the public JSON key, the user reran the contract and planner-adapter suites: 36 tests passed, and the live read-only CLI ran without the previous Pydantic warnings. The hardened catalog inspector was then run against the live PostgreSQL schema: reviewed constraints, the full-column `permissions.name` unique index, and the parent-user foreign key all passed. The read-only report was `EMPTY` (exit 2), all inspected counts were zero, and `mutations_performed` was false. This does not validate the runtime memory path, graph persistence, or provisioning. No apply path or MemoryGateway authorization is implemented.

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

- [Architecture](docs/architecture.md)
- [Roadmap and acceptance criteria](docs/roadmap.md)
- [Architecture decisions](docs/decisions.md)
- [A1 local integration procedure](docs/a1-local-integration.md)
- [Cognee authorization review](docs/cognee-authorization-review.md)
- [MemoryGateway security contract](docs/memory-gateway-contract.md)
- [Cognee 1.6.11 call-path review](docs/cognee-1.6.11-call-path-review.md)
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
- [Bootstrap planner offline tests](tests/test_cognee_bootstrap_planner.py)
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
- A1 direct dependencies: `pydantic-ai-slim[openai]==2.77.0` and `cognee==1.6.11`; the preflight also declares `pydantic>=2.10,<3`, `psycopg[binary]>=3.2,<4` and `sqlalchemy>=2.0.36,<3`.
- A1 manual scripts added for a real PydanticAI tool cycle and Cognee local memory round trip.
- Local Ollama/Cognee settings documented in `.env.example`; no secrets are required for the local Ollama placeholder.
- Cognee 1.6.11 authorization review completed against upstream tag; see [review](docs/cognee-authorization-review.md).
- MemoryGateway least-privilege contract documented; legacy Cognee smoke script disabled because it used embedded stores and omitted explicit identity.
- Cognee identity and bootstrap contract documented: explicit human/service separation, tenant membership invariants, read/write-only ACLs, fail-closed recovery and operator-controlled provisioning.
- Read-only bootstrap preflight now has typed contracts, JSON Schemas, static checks, a read-only PostgreSQL connection, catalog/role inspection, scoped identity/dataset/ACL queries and an operator-only CLI. A pure planner classifies supplied observations and proposes fixed phase labels without an apply capability. The preflight-to-planner adapter binds reports to the exact configuration fingerprint and rejects incomplete, stale, contradictory or non-read-only evidence. Its expanded 19 focused offline tests passed locally on 2026-12-02. PostgreSQL catalog inspection now validates expected constraint types, ordered columns, foreign-key targets, parent-user delete behavior and constraint validation state; the `permissions.name` index must be unique, valid, ready, non-partial and non-expression-based. The 14 catalog regression tests passed in the user's environment, and the hardened inspector passed against the live PostgreSQL schema. The adapter and planner still do not execute operations. The complete offline test set and validation of both JSON Schemas remain pending; end-to-end runtime validation also remains pending.
- `uv.lock` must be generated on Debian and committed after dependency resolution.
- No FastAPI runtime, container deployment, or completed A1 validation is claimed.
