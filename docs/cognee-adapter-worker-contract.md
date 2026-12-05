# Cognee 1.6.11 embedded worker implementation gates

**Status:** Alice-owned Ladybug and LanceDB workers, a shared fail-closed parent session, and restricted parent-side proxy interfaces are implemented in source. A source-level adapter compatibility audit is documented in [Cognee adapter compatibility audit](cognee-adapter-compatibility-audit.md). Cognee adapters/factories and runtime enablement remain disabled. No tests were run, no installed Cognee package was patched, and no host/database/runtime state was changed.

## Parent-side proxies

- Ladybug: alice.cognee_workers.ladybug_proxy exposes a database proxy, connection proxy and QueryResult-like materialized iterator. The database init method is intentionally a compatibility no-op: the worker opens an existing catalog and validates the reviewed schema with read-only projections when opening a connection. JSON extension loading is the only extension operation exposed.
- LanceDB: alice.cognee_workers.lancedb_proxy exposes a restricted async connection/table API, Arrow IPC decoding, read/query/vector-search builders and existing-table add/delete/merge-insert calls.
- Both proxy sets use AliceWorkerSession and the Alice-owned worker entrypoints. They register no ReplayStep, do not remap handles, and do not retry calls. A transport failure invalidates all proxy handles; the owner must close the session and construct a new proxy set explicitly.
- Neither proxy exposes database/table creation, drop, migration, optimize, compaction or version pruning. Missing stores/tables are errors, not implicit provisioning.

These are engine-facing proxy surfaces only. They are not yet drop-in Cognee adapters: adapter lifecycle, constructor compatibility, owner-root propagation, shared-lock mode, Cognee's data conversion helpers and missing-collection error mapping still require dedicated adapter work. Do not register these proxies or relax runtime guards yet.

## Session lifecycle and source provenance

AliceWorkerSession uses the `cognee_db_workers.harness` request/response contract (request IDs, response correlation, readiness, bounded RPC waits and process reaping), but sets no respawn factory and zero retries. This avoids retrying a write whose completion is uncertain. The session requires a top-level importable target, uses multiprocessing spawn, and applies positive finite startup/call/shutdown timeouts.

The `cognee_db_workers/` directory is present in the Cognee upstream source tree at tag `v1.6.11` (`c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`); it is not a separately declared dependency in Alice's `uv.lock`. The official tag and the downstream factory-patch base (`f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`) are different source identities. Do not call the harness independently pinned to the installed PyPI wheel until wheel contents and hashes are inspected. The source-level compatibility work currently relies on the upstream tag's harness/protocol definitions; the downstream patch helper still requires its separate exact base commit.

## Ladybug worker boundary

Alice has a spawn-safe worker entrypoint at alice.cognee_workers.ladybug. Its operation numbers and request shapes are aligned to the Cognee `v1.6.11` source-tree Kuzu protocol, but it does not call the upstream `worker_main`. It requires an existing direct-child dataset store, validates catalog.kz and Ladybug 0.22.3 storage version code 49, performs read-only schema probes, and avoids database initialization, migrations, WAL repair, remote extension installation and implicit directory creation. Only JSON extension loading is exposed.

## LanceDB worker boundary

Pinned runtime versions are Cognee 1.6.11 and LanceDB 0.39.0. Alice's spawn-safe entrypoint is alice.cognee_workers.lancedb and omits upstream table create/drop, optimize, compaction, schema evolution and version-pruning operations. It accepts only an existing UUID-named local .lance.db store beneath the authorized owner root, verifies directory identity, refuses missing tables, and exposes only existing-table operations. The connect_async native side effects still require Debian validation.

## Acceptance gates

1. Run the offline worker, session and proxy tests plus the existing suite on Debian; no tests were executed during this GitHub change.
2. Verify LanceDB 0.39.0 connect_async does not create or mutate store paths.
3. Verify graph/vector proxy request shapes, Arrow IPC, exact graph schema and provisioned collection schema on the installed wheels.
4. Implement Alice-owned Cognee adapters/factories, including explicit owner-root propagation, missing-collection typed errors, and lifecycle cleanup.
5. Verify cancellation, concurrent async calls, worker crash, shutdown, and explicit reconnect. Do not replay writes or native handles.
6. Only after both adapters satisfy the versioned Alice marker, capability and session-ownership checks may Gateway/configuration runtime guards be reconsidered.
7. Keep dataset provisioning/deletion separate from ordinary memory resolution and operations.

No runtime enablement is permitted until all stages are implemented and the user validates the full suite on Debian.


## Provenance and semantic worker capabilities (pending)

The current Ladybug worker's generic `execute(query, params)` operation is limited to a validated database connection handle but is not a semantic read-only or operation allowlist. The current LanceDB table `delete(predicate)` accepts a predicate string and does not independently inject or enforce a dataset ownership filter. These interfaces must not be treated as complete security boundaries.

Before adapter registration, replace generic raw query/delete requests with typed operations or a reviewed policy enforcing:
- exact dataset and source-ref ownership,
- allowed graph/vector operations,
- no implicit table/schema creation, migration, drop, compaction or global prune,
- refcounted shared-artifact deletion,
- pipeline-run-scoped rollback,
- explicit reporting of deferred/best-effort cleanup.

The physical graph and vector store deletion handlers run sequentially and are not transactionally atomic. A dataset deletion workflow therefore needs durable progress and exact-dataset recovery. No such workflow is implemented by this worker contract yet.
