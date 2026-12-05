# Cognee integration simplification audit

**Status:** updated 2026-12-05 after disposable native Cognee validation. Repository source review and user-run runtime checks are distinguished below. No tests were run by the assistant and no production server, database, or personal-memory state was changed.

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

- `alice/memory_gateway.py` began at 3,171 lines. The first simplification pass reduced it to 490 lines. The remaining Gateway exposes dataset listing, remember, recall, item listing/reading, exact-item forget, and dataset forget. It no longer contains custom recovery, replacement/merge, rebuild/repair, derived-store clearing, source-file cleanup journals, or graph provenance deletion.
- The Gateway's runtime check insists on Cognee's native `LadybugAdapter` and `LanceDBAdapter` classes and rejects shared-Ladybug-lock/subprocess mode.
- The Gateway currently implements much more policy and lifecycle machinery than is justified by the validated native path. The desired end state is a thin Gateway that invokes Cognee and adds only the minimum Alice-specific identity/context handling and result adaptation that a concrete requirement proves necessary.
- The first simplification commits removed Alice's monkey patch of the private `cognee_db_workers._kuzu_helpers` functions. The bundled Ladybug JSON extension was independently loaded from the installed package, and native `LadybugAdapter` creation succeeded.
- Item and dataset deletion now delegate to public `cognee.forget()` with explicit item/dataset IDs and user identity.
- Remember and recall now use Cognee's public top-level APIs. Dataset listing uses Cognee's native authorized-dataset helper.
- The Gateway no longer holds a global PostgreSQL advisory lock; Cognee owns its operation lifecycle.
- Permanent memory ingestion now calls public `cognee.remember()` and relies on its native first-use dataset creation instead of manually creating Cognee Dataset/ACL rows.
- The model-facing memory tools were reduced to seven essential operations. Custom recovery, replacement/merge, clear, rebuild, and repair tools were removed.
- The explicit owner identity and canonical storage boundary remain under review. The remaining authorization/configuration layer is not yet considered minimal.

### Custom workers, proxies and factory patch

- `alice/cognee_workers/ladybug.py`, `lancedb.py`, `session.py` and their proxy modules implement a separate spawn/RPC layer.
- These workers are not registered as Cognee adapters and are not used by the current Gateway path.
- The Ladybug worker still exposes a generic query-text execution operation. The LanceDB proxy/worker exposes generic query-builder steps and predicate strings. Those surfaces are not the desired simple direct-Cognee integration.
- `patches/cognee-1.6.11/0001-alice-adapter-factory-context.patch` is not applied. Its checker targets source commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, which is different from the official Cognee `v1.6.11` tag commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`.
- **Disposition:** stop expanding these components. Keep them frozen until native Cognee integration has been tested; then remove the workers, proxies, custom protocol tests, factory patch and helper if no concrete requirement remains.

### Identity and authorization: current source findings

The single-user decision is now explicit: Alice is the only Cognee user and owns all personal-memory datasets. Alice's HTTP API authentication remains a separate boundary; it is not a second Cognee identity.

The current source has not yet been simplified to that model:

- `alice/memory_identity.py` still requires three Cognee/application selectors: `ALICE_MEMORY_HUMAN_USER_ID`, `ALICE_MEMORY_TENANT_ID`, and `ALICE_MEMORY_SERVICE_USER_ID`. It rejects equal human/service IDs and constructs a dual-principal authorization context.
- Each Gateway operation opens a separate read-only PostgreSQL connection through `alice/memory_db.py`, validates a very broad set of role and column privileges, and repeats owner/dataset checks through `alice/memory.py`.
- `alice/memory_gateway.py` additionally requires a distinct `ALICE_MEMORY_RUNTIME_DB_ROLE` and compares the runtime connection with the authorization connection.
- `alice/memory_cognee.py` contains a large second PostgreSQL runtime-role/schema privilege audit, then loads and validates the service user, its tenant membership, role list, and administrative capabilities.
- `alice/main.py` retains a memory authorization dependency that is not attached to an endpoint. The actual chat route is protected by the independent Alice API Bearer key.

These checks were designed around a human principal plus a service principal and a separately constrained SQL authorization role. That is more machinery than the selected single-user, in-process Cognee integration requires. It is not evidence that the dual-principal design must remain.

**Target simplification:**

1. Keep Alice's API Bearer authentication unchanged.
2. Configure exactly one Cognee user ID from trusted server-side configuration. Never accept it from model arguments or HTTP request data.
3. Load that exact Cognee user through Cognee's user API and pass the resulting user explicitly to every memory operation. Never pass `None` or rely on Cognee's default-user fallback.
4. Keep Cognee's native dataset authorization helpers and public `remember`, `recall`, and `forget` APIs. Do not reproduce Cognee's user/tenant/ACL model in a parallel Alice authorization subsystem.
5. Keep only Alice-specific checks that remain necessary: bounded inputs/results, fixed local LadybugDB/LanceDB configuration and roots, safe local-file reads, and exact dataset/item scoping.
6. Remove the separate read-only authorization connection, duplicate runtime-role/schema audit, and human/service identity split once the replacement path and its tests are in place.
7. Do not use Cognee's implicit default-user creation as a production fallback. A missing or invalid configured Alice user must fail closed.

Cognee may internally retain a tenant association for its own data model. That does not require Alice to maintain a second human identity or implement multi-user tenant isolation.

### Recovery and mutation semantics

- The native happy path does not prove upsert, rollback, or automatic recovery after partial failure.
- Keep custom recovery/replacement/merge absent. On uncertain mutation outcomes, report the uncertainty and inspect native state before retrying; never replay mutations blindly.
- Memory and dataset deletion remain autonomous Alice memory operations. Server, database, credential, permission, and infrastructure administration remain separately protected.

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

## 4. Runtime validation already completed by the user

All operations below used the disposable Cognee environment, temporary PostgreSQL database, and test identity; they did not use Alice's production memory.

1. Cognee 1.6.11, LanceDB 0.39.0, and Lance 12.0.0 imported successfully in the Python 3.13.5 disposable environment. The LanceDB/Pylance CPU-compatible wheels passed import, dependency checks, and a basic vector insert/search check on the i7-3770.
2. Native `LadybugAdapter` and `LanceDBAdapter` instances were created with subprocess mode disabled.
3. Native `cognee.remember()` followed by `cognee.recall()` completed; recall returned the expected LadybugDB/LanceDB architecture fact.
4. Native `cognee.forget(dataset=..., user=...)` deleted the exact test dataset. A subsequent read-only check confirmed that the dataset row was absent and the test user remained active.
5. The local Ladybug JSON extension was found and loaded from the installed bundled extension path. No Alice monkey patch is required for this tested environment.

These checks validate the basic native create/recall/dataset-forget path. They do **not** validate native upsert/replacement semantics, exact-item deletion, or automatic recovery after an interrupted/partially completed ingestion or deletion.

## 5. Remaining simplification and validation boundary

- Continue reducing `MemoryGateway` around remember, recall, inspect/list existing memories, forget one item, and forget a dataset. Cognee remains responsible for graph/vector derivation and its native lifecycle.
- The Gateway no longer uses the custom pending-cleanup journal, reconciliation/rebuild workflows, private adapter introspection, or direct graph/vector manipulation. The obsolete `memory_journal.py`, `memory_recovery.py`, `memory_reconciliation.py`, their journal migration, and their dedicated tests have been removed.
- Alice has one personal user. Multiuser isolation workflows and cross-user recovery are not product requirements. Keep only the identity binding Cognee needs to associate Alice's memories with the correct user.
- `remember()` is an ingestion/add operation, not a proven upsert. Do not claim that it automatically replaces an older memory. A correction is currently a new memory plus a separately scoped forget operation; it is not atomic.
- Native happy-path tests do not prove rollback or automatic recovery after partial failures. On uncertain outcomes, report the error and inspect the actual native dataset state before retrying; do not replay mutations blindly.
- The assistant did not execute tests. The runtime checks above were executed by the user in the disposable environment. The reduced Gateway still requires user-run validation before activation. No production server, database, or personal-memory state was changed.
