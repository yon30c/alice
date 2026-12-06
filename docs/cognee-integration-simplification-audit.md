# Cognee integration simplification audit

**Status:** historical implementation/simplification audit; the memory phase is now COMPLETED. All user-run tests and disposable/production memory validations recorded in the final phase closure passed. Alice's production identity was provisioned, guarded production persistence was verified across two fresh Python processes, and Alice Core was subsequently deployed. Some sections below intentionally preserve intermediate checkpoints and are historical, not current blockers. See [memory phase closure](memory-phase-closure.md) and [production deployment record](production-deployment-record.md).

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

- `alice/memory_gateway.py` began at 3,171 lines. The first simplification pass reduced it to 490 lines. The remaining Gateway exposes dataset listing, remember, native item update, recall, item listing/reading, exact-item forget, and dataset forget. It no longer contains custom recovery, replacement/merge, rebuild/repair, derived-store clearing, source-file cleanup journals, or graph provenance deletion.
- `alice/cognee_native.py` verifies the effective LadybugDB/LanceDB provider and dataset handlers, local roots, embedded graph URL, and disabled subprocess/shared-lock settings through Cognee's public configuration API.
- The active Gateway now loads one configured Cognee user and delegates dataset permissions to Cognee's native authorized-dataset helper. Its remaining custom work is bounded input/result handling and safe local source-file access.
- The first simplification commits removed Alice's monkey patch of the private `cognee_db_workers._kuzu_helpers` functions. The bundled Ladybug JSON extension was independently loaded from the installed package, and native `LadybugAdapter` creation succeeded.
- Item and dataset deletion now delegate to public `cognee.forget()` with explicit item/dataset IDs and user identity.
- Remember and recall now use Cognee's public top-level APIs. Dataset listing uses Cognee's native authorized-dataset helper.
- The Gateway no longer holds a global PostgreSQL advisory lock; Cognee owns its operation lifecycle.
- Permanent memory ingestion now calls public `cognee.remember()` and relies on its native first-use dataset creation instead of manually creating Cognee Dataset/ACL rows.
- The model-facing memory tools now expose eight essential operations. Custom recovery, replacement/merge, clear, rebuild, and repair tools were removed.
- The single-user identity and local storage boundary are implemented in `memory_single_user.py`, `memory_storage.py`, and `cognee_native.py`; the user validated the configured non-superuser identity and completed the reduced Gateway's disposable end-to-end flow.

### Custom workers, proxies and factory patch

- The custom `alice/cognee_workers/` spawn/RPC layer was not registered as Cognee adapters and was not used by the active Gateway.
- The factory patch targeted a source commit different from the official Cognee `v1.6.11` tag and was never applied.
- Native Cognee integration has now been exercised with the selected LadybugDB/LanceDB backends. The unused workers, proxies, their dedicated tests, the unapplied patch, its helper script and its patch-only test have therefore been removed.
- Historical worker/protocol design documents remain as provenance only; they are not implementation requirements.

### Single-user identity and thin Gateway: implementation pass 1

The active Gateway path now uses a single configured Cognee user:

- New `alice/memory_single_user.py` resolves `ALICE_MEMORY_USER_ID` from process configuration and validates the existing local system/data roots.
- The loader configures Cognee's native LadybugDB/LanceDB adapters, loads the exact user by UUID, and rejects missing, inactive, mismatched, or superuser identities. It never calls `get_default_user()`.
- New `alice/memory_storage.py` holds the storage target independently of the legacy authorization module.
- `alice/memory_gateway.py` delegates dataset permission filtering to Cognee's `get_authorized_existing_datasets()` for read and delete operations. It no longer opens the second read-only authorization connection, compares human/service principals, or checks tenant membership itself.
- Dataset item listing and reading remain bounded and scoped to the resolved dataset and Alice's exact Cognee user. Local source-file reads still reject non-file URLs, traversal, symlinks, non-text data, and oversized content.
- `alice/main.py` retains Bearer authentication for the HTTP API and no longer imports or exposes the obsolete owner-authorization dependency.
- New tests cover the single configured user, local storage roots, exact Cognee UUID lookup, rejection of superuser identity, and failure before Cognee import when identity configuration is absent. Tests have not been run by the assistant.

Retired the dual-principal implementation modules (`memory_identity.py`, `memory_db.py`, `memory_cognee.py`, and the old SQL authorization models in `memory.py`) together with their obsolete PostgreSQL privilege tests. `MemoryStorageTarget` now lives in the small `memory_storage.py` module. The native configuration smoke script and Cognee adapter use that standalone type.

**Historical checkpoint (superseded):** at this point in the implementation, production identity provisioning and production memory validation had not yet been performed. They were subsequently completed; the production identity passed its read-only check and the guarded production memory smoke passed. The private UUID remains outside repository documentation.

### Native item replacement: validated

- Cognee 1.6.11 exports public `cognee.update(data_id, data, dataset_id, user=...)`; it is the documented replacement API for an existing source item, and preserves the same `data_id`.
- The user validated the API against the disposable PostgreSQL/LadybugDB/LanceDB environment: `remember` created one source item, `update` returned `status=incremental`, preserved the original ID, replaced the source text, and `recall` returned the new fact. The disposable dataset was then deleted and absence verified.
- Cognee's incremental path requires both dataset write and delete permissions. It stages and validates new content, updates graph/vector chunks, and publishes source location, hashes, size, token count and processed stamp in one relational transaction. If interrupted before publication, the old source row remains; a later update detects chunks that no longer tile the stored source and falls back to full rebuild.
- Cognee's full-rebuild path is not equivalent to the incremental path: it removes derived memory for the item, resets pipeline status, re-adds the replacement pinned to the same `data_id`, then runs `cognify()`. The relational Data row is not intentionally deleted. If cognification reports an errored run, Cognee returns `status=failed` with the item/dataset IDs, run ID and error details; the upstream `update()` contract says the operation can be retried. An interruption between clearing memory and completing re-add/cognify can leave the item without complete derived memory. Preserve and report Cognee's `full_rebuild`/`failed` status and fallback reason; never silently treat `failed` as success. A controlled exception injected immediately after the derived-memory clear has now been tested with the configured LadybugDB/LanceDB backends: the source row remained intact, and a Gateway retry detected `NO_BASELINE`, performed a full rebuild, preserved the same `data_id`, and restored graph recall. This validates that specific exception/retry boundary, not abrupt process termination or power loss.
- The thin Gateway exposes `update_memory_item(dataset_ref, data_id, text)`, checks Alice's native write and delete authorization, verifies exact source-item ownership and plain-text type in the selected dataset, then delegates replacement to `cognee.update()`. The model-facing tool uses the same exact item ID; `remember` remains an add operation.
- The user then validated the update through `MemoryGateway` itself: native `incremental` status, stable `data_id`, source replacement, graph recall of the new fact, and disposable dataset cleanup all passed. The targeted 20-test unit suite also passed after the tool was wired into `main.py`.

### Recovery and mutation semantics

- Native item replacement is validated for the incremental happy path, forced full-rebuild happy path, and two controlled failure/retry boundaries: (1) a Python exception immediately after derived-memory clearing and before replacement ingestion, and (2) a synthetic `PipelineRunErrored` returned at the `cognify()` boundary after replacement ingestion. In both cases the source row and `data_id` survived, a later Gateway retry detected `NO_BASELINE`, rebuilt memory, and restored graph recall. The second test validates Cognee's interpretation of a reported pipeline failure and Gateway's propagation of `failed`; it does not simulate a real internal extraction, embedding, graph-write, or vector-write failure. Neither test proves resilience to SIGKILL, process crash, power loss, every possible failure during cognify, or physical secure erasure.
- Keep custom recovery/replacement/merge absent. On uncertain mutation outcomes, report the uncertainty and inspect native state before retrying; never replay mutations blindly.
- Memory and dataset deletion remain autonomous Alice memory operations. Server, database, credential, permission, and infrastructure administration remain separately protected.

### Documentation drift

- **Historical finding (resolved):** at the time of this audit, `README.md`, ADRs and roadmap still contained superseded Neo4j/PGVector assumptions or broad operator-controlled memory-bootstrap requirements. The active README, ADR-004/012/013 and roadmap have since been aligned with the validated PostgreSQL/LadybugDB/LanceDB single-user architecture. Retired bootstrap/preflight documents are not active requirements.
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
| Custom Ladybug/LanceDB workers and proxies | Removed | Native Cognee adapters are used directly |
| Downstream factory patch and helper | Removed | Unapplied and tied to a different source commit |
| Typed worker protocol and broad operation matrix | Historical documentation only | No active worker transport remains |
| Large ACL/bootstrap/preflight framework | Simplify after direct test | More machinery than the current integration requires |
| Targeted safeguards | Add only when demonstrated | Proportional to actual failure modes |

## 4. Runtime validation already completed by the user

All operations below used the disposable Cognee environment, temporary PostgreSQL database, and test identity; they did not use Alice's production memory.

1. Cognee 1.6.11, LanceDB 0.39.0, and Lance 12.0.0 imported successfully in the Python 3.13.5 disposable environment. The LanceDB/Pylance CPU-compatible wheels passed import, dependency checks, and a basic vector insert/search check on the i7-3770.
2. Native `LadybugAdapter` and `LanceDBAdapter` instances were created with subprocess mode disabled.
3. Native `cognee.remember()` followed by `cognee.recall()` completed; recall returned the expected LadybugDB/LanceDB architecture fact.
4. Native `cognee.forget(dataset=..., user=...)` deleted the exact test dataset. A subsequent read-only check confirmed that the dataset row was absent and the test user remained active.
5. The local Ladybug JSON extension was found and loaded from the installed bundled extension path. No Alice monkey patch is required for this tested environment.

These checks validate native create/recall/dataset-forget, reduced Gateway end-to-end operations, native incremental item replacement, the model-facing Gateway update path, the full-rebuild happy path, and two controlled full-rebuild failure/retry scenarios. They do **not** validate abrupt process/host failure, real internal failure handling at every graph/vector stage, rollback of every graph/vector failure mode, or physical secure erasure.

6. The user validated Alice's configured Cognee identity through the Gateway loader: exact UUID, active, non-superuser, with separate dedicated temporary system/data roots.
7. The user completed the reduced `MemoryGateway` end-to-end flow against the disposable environment: `remember`, graph `recall`, item listing, bounded source-text read, exact-item `forget`, dataset deletion, and post-deletion absence check. Cognee confirmed `data_remaining: false` for the item and `status: success` for dataset deletion.
8. The user ran the targeted unit suite after adding the update tool: 20 tests, all passing (`Ran 20 tests ... OK`).
9. The user completed a separate disposable Gateway update smoke: `remember`, `update_memory_item` (`incremental`), stable source ID, exact source replacement, graph recall of the new value, and dataset cleanup all passed.
10. The user completed a separate forced full-rebuild smoke by requesting `chunk_level_diff=False`: Cognee returned `status=full_rebuild`, `fallback.reason=disabled` (the incremental path was deliberately disabled, not an error), `error=None`, and preserved the original `data_id`. The source row was updated, ingestion/indexing/entity extraction completed, graph recall returned the new fact, and the disposable dataset was deleted. This validates the full-rebuild happy path.
11. The user completed a controlled interruption/retry smoke in a unique disposable dataset. After the original item was remembered, the test injected `RuntimeError("INJECTED_REBUILD_INTERRUPTION")` by replacing Cognee's `update.add` callable. Cognee had already cleared the item's derived memory, but the failure occurred before replacement ingestion. The original relational source row and `data_id` remained intact. A subsequent `MemoryGateway.update_memory_item()` detected the missing chunk baseline (`NO_BASELINE`), delegated to Cognee's full-rebuild path, and returned `status=full_rebuild` with the same `data_id`. Ingestion, indexing and entity extraction completed; graph recall returned `El sector Omega está en mantenimiento`; and the exact disposable dataset was deleted successfully. This proves recovery from the injected Python exception at that point. It is **not** a SIGKILL, process-crash, or power-loss test, and does not prove every cognify failure mode.

12. The user completed a second controlled failure/retry smoke in a unique disposable dataset through `MemoryGateway`. The test explicitly forced Cognee's full-rebuild route by injecting `_full_rebuild_reason()`, then replaced the update module's `cognify()` callable with one returning a synthetic `PipelineRunErrored`. Cognee returned `status=failed` with `error_class=InjectedCognifyFailure`; Gateway propagated that status and error class without reporting success. At that point the replacement source text was already stored and the original `data_id` remained unchanged. After restoring the real Cognee callables, a Gateway retry detected `NO_BASELINE`, completed a real full rebuild (including indexing, embedding and graph entity extraction), and graph recall returned `El sector Sigma está en mantenimiento`. The exact disposable dataset was deleted successfully. This validates the reported-failure contract and recovery after a synthetic error result at the `cognify()` return boundary. It does **not** simulate an actual internal cognify task failure or an abrupt process/host interruption.

The exact-item deletion log included two warnings worth retaining as observations, not as failures: the Ladybug adapter lacks native `find_edge_texts_in_use`, so Cognee reads the whole graph when deleting edges (O(graph) memory); and Cognee logged that the source file was already gone during cleanup. The operation returned success and the subsequent dataset deletion and absence check passed. Monitor these behaviors under larger datasets; do not add a custom layer without a demonstrated need.

## 5. Current scope and next boundary

- The Cognee integration is considered functionally validated for its initial scope: remember, recall, list/read source items, update an existing item, forget an item, and forget a dataset through the thin Gateway.
- Alice delegates graph/vector derivation and memory lifecycle to Cognee. The remaining Gateway code is limited to identity binding, native authorization, bounded arguments/results, and safe local source-file access.
- The obsolete recovery journal, reconciliation/rebuild workflows, private adapter introspection, direct graph/vector manipulation, worker/proxy transport, and unapplied factory patch have been removed.
- Alice has one personal Cognee user. Multiuser isolation workflows and cross-user recovery are not product requirements.
- `remember()` remains the add operation. Corrections to an existing source item use Cognee's native `update()`; deletion uses native `forget()`.
- The user has chosen not to pursue further artificial failure injection. The two controlled failure/retry checks remain documented as historical evidence, not as a requirement to exhaustively test Cognee's internal failure modes. Add a new safeguard or test only when an actual issue is observed or a concrete contract requires it.
- On a real uncertain mutation outcome, Alice must report the error and inspect native state before retrying; it must not replay a mutation blindly.
- **Historical checkpoint (superseded):** production identity/storage configuration and Gateway activation were still pending when this section was first written. The operator later provisioned and verified the production identity, completed the guarded production persistence smoke, and deployed Alice Core. See the linked final records.


## 6. Final identity/bootstrap simplification pass

- Removed the previous dual-principal bootstrap contract, tenant/membership state machine, read-only PostgreSQL preflight, typed planner, preflight schemas/configuration and their dedicated tests. They modeled a separate human Cognee principal and Alice service principal, which is no longer the selected architecture.
- Added an operator-only identity command, `scripts/provision_alice_memory_identity.py`. It uses Cognee 1.6.11's public `create_user(password=None, is_superuser=False, is_active=True, is_verified=True, parent_user_id=None)` and native lookup APIs. `--check` is read-only; `--create` creates only the missing reserved Alice identity. It never invokes default-user creation, migrations, dataset creation, ACL changes or host operations.
- The identity loader now rejects a Cognee user with a parent or an `admin` role, in addition to the existing active/non-superuser/exact-UUID checks.
- `configure_native_cognee()` now fails closed unless the relational provider is PostgreSQL, backend access control is explicitly enabled, automatic migrations are explicitly disabled, and the native LadybugDB/LanceDB configuration and separate storage roots match.
- The first dataset remains Cognee-native: the first `remember()` allows Cognee to create it. Cognee 1.6.11 grants read/write/delete/share to the creator by default; Alice exposes no sharing or ACL mutation tools. No custom ACL manager was added.
- **Historical checkpoint (superseded):** identity creation and production memory validation were still pending at the time. They have since completed successfully; the guarded smoke removed its exact temporary dataset and verified absence. Schema migrations and infrastructure administration remain operator-controlled.
- The user subsequently ran the focused Gateway/configuration suite (24 tests, all passed), completed the disposable and guarded production memory checks, and verified the deployed service startup. The assistant does not claim to have executed those tests.


## Final phase status — 2026-12-05

The historical intermediate states in this audit are superseded. The final single-user Cognee integration is implemented and validated for its defined scope: remember, recall, dataset listing, source-item listing/reading, native update, exact-item forget and dataset forget. The 24-test targeted Gateway/configuration suite passed; disposable integration and controlled update/failure-retry checks passed; the guarded production persistence smoke passed across two fresh Python processes; and the deployed systemd service loaded the configured identity and native settings. The memory phase is closed. Remaining backup/restore, monitoring and retrieval-quality work is operational hardening, not unfinished memory implementation.
