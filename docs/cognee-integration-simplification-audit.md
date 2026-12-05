# Cognee integration simplification audit

**Status:** source audit completed on 2026-12-05. This document records the current repository state and the simplification direction. No tests, Cognee runtime operations, server changes, database changes or personal-memory changes were performed.

## 1. Confirmed target

- Cognee 1.6.11 is the memory engine.
- LadybugDB 0.22.3 is the graph backend.
- LanceDB 0.39.0 is the vector backend.
- PostgreSQL may be used for Cognee's relational metadata. It is not the vector backend.
- Neo4j and PGVector are not selected memory backends.
- Alice owns the integration boundary, not a second implementation of Cognee.
- Alice can manage its own memory content and datasets autonomously. Human approval is reserved for host, infrastructure, service, credential, permission and deployment administration.

## 2. Findings by repository area

### Dependencies and deployment

- `pyproject.toml` declared Neo4j as a direct dependency even though the selected graph backend is LadybugDB.
- `docker/neo4j-community/Dockerfile` is a leftover Neo4j deployment artifact.
- `uv.lock` pins Cognee 1.6.11, LadybugDB 0.22.3 and LanceDB 0.39.0. Cognee's `postgres-binary` extra also brings PostgreSQL-related packages, including the `pgvector` Python package; that package presence does not mean PGVector is the selected vector backend.
- The direct Neo4j dependency and Dockerfile are removed by this audit. The lockfile's Neo4j root dependency and package record are also removed; PostgreSQL's `pytz` dependency remains where required by other packages.

### Cognee Gateway

- `alice/memory_gateway.py` is approximately 150 KB. It already calls Cognee's high-level `remember()` and `recall()` APIs, but also directly uses numerous Cognee internal models, database functions, provenance APIs, ACL logic, lifecycle journaling, file snapshots, cleanup, routing and search-history internals.
- The Gateway's runtime check insists on Cognee's native `LadybugAdapter` and `LanceDBAdapter` classes and rejects shared-Ladybug-lock/subprocess mode.
- The Gateway currently implements much more policy and lifecycle machinery than is justified by a first direct integration. The desired end state is a thin Gateway that invokes Cognee and adds only the minimum Alice-specific identity/context handling and result adaptation that tests prove necessary.
- Do not rewrite the Gateway destructively before a direct Cognee path is demonstrated. First establish a disposable native Cognee remember/recall round trip, then remove obsolete paths safely.

### Custom workers, proxies and factory patch

- `alice/cognee_workers/ladybug.py`, `lancedb.py`, `session.py` and their proxy modules implement a separate spawn/RPC layer.
- These workers are not registered as Cognee adapters and are not used by the current Gateway path.
- The Ladybug worker still exposes a generic query-text execution operation. The LanceDB proxy/worker exposes generic query-builder steps and predicate strings. Those surfaces are not the desired simple direct-Cognee integration.
- `patches/cognee-1.6.11/0001-alice-adapter-factory-context.patch` is not applied. Its checker targets source commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, which is different from the official Cognee `v1.6.11` tag commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`.
- **Disposition:** stop expanding these components. Keep them frozen until native Cognee integration has been tested; then remove the workers, proxies, custom protocol tests, factory patch and helper if no concrete requirement remains.

### Identity, authorization, bootstrap and recovery

- `alice/memory_cognee.py`, `memory_identity.py`, `memory_db.py`, `memory_journal.py`, `memory_paths.py`, `memory_recovery.py`, the cleanup migration, and the bootstrap/preflight scripts collectively implement a substantial parallel lifecycle and authorization subsystem.
- Some source findings remain useful (notably Cognee's implicit default-user behavior and its actual local storage configuration). They should inform the smallest necessary integration checks.
- The current operator-controlled bootstrap model and default read/write-only ACL assumptions conflict with the user's explicit requirement that Alice manage her own memory, including modifications and deletions, without human approval.
- **Disposition:** retain source findings temporarily, but simplify the implementation after direct runtime validation. Memory operations and memory-dataset lifecycle are autonomous; host/server administration is not.

### Documentation drift

- `README.md`, ADR-004/009, the roadmap, and older bootstrap/preflight documents still contain superseded Neo4j/PGVector assumptions or overly broad operator-controlled memory-bootstrap requirements.
- ADR-012 records the Cognee-first direction. Historical source reviews may remain for provenance, but must be clearly treated as historical evidence rather than active architecture requirements.

## 3. Keep / freeze / simplify

| Area | Disposition | Reason |
|---|---|---|
| Cognee 1.6.11 | Keep | Primary memory engine and orchestration |
| LadybugDB 0.22.3 | Keep | Selected graph backend |
| LanceDB 0.39.0 | Keep | Selected vector backend |
| PostgreSQL relational metadata | Keep if Cognee requires it | Not a graph/vector replacement |
| Thin Alice Gateway | Keep, simplify | Alice integration point |
| Neo4j direct dependency and Docker artifact | Remove | Conflicts with the selected architecture |
| Custom Ladybug/LanceDB workers and proxies | Freeze, then likely remove | Not wired into Cognee; duplicate native infrastructure |
| Downstream factory patch | Freeze, then likely remove | Unapplied and tied to a different source commit |
| Typed worker protocol and broad operation matrix | Freeze, then likely remove | Unneeded if native adapters work |
| Large ACL/bootstrap/preflight framework | Simplify after direct test | More machinery than the current integration requires |
| Targeted safeguards | Add only when demonstrated | Proportional to actual failure modes |

## 4. Direct integration acceptance sequence

1. Run the new configuration-only smoke gate in the disposable Python environment. It applies Cognee's public root/subprocess setters and verifies the effective LadybugDB/LanceDB configuration. It does not connect to PostgreSQL or create engines/datasets. The helper is additive and is not wired into the active MemoryGateway.
2. Retain the LanceDB 0.39.0 CPU-compatible build for the i7-3770, which lacks AVX2. The user has already validated imports and basic LanceDB vector CRUD/search in the disposable venv.
3. Prepare a dedicated disposable PostgreSQL database and test identity; then test native Cognee dataset creation, ingestion, persistence and recall without using the active database or personal dataset.
4. Verify local Ollama is used for generation and embeddings and that no cloud provider is selected.
5. Test update/replace, exact-item deletion, derived-memory reset/rebuild and dataset deletion against disposable data.
6. Record actual behavior and failures. Add a targeted Alice safeguard only where a reproducible issue justifies it; simplify/remove duplicate workers, proxies and lifecycle machinery where native Cognee covers the requirement.
7. Enable the simplified Gateway only after the user validates the complete local acceptance sequence.

## 5. Validation boundary

This audit is based on repository source and lockfile inspection only. It does not establish that Cognee, LadybugDB or LanceDB imports or runs successfully on Debian. No tests were executed, no Cognee package was imported, no database or dataset was opened, and no server or personal-memory state was changed.
