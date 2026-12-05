# Cognee 1.6.11 embedded worker implementation gates

**Status:** Alice-owned Ladybug and LanceDB workers, a shared fail-closed parent session, and restricted parent-side proxy interfaces are implemented in source. The locked Cognee package is already declared in `pyproject.toml` and `uv.lock` as `cognee[postgres-binary]==1.6.11`; no second dependency declaration is needed. Cognee adapters/factories and runtime enablement remain disabled. No tests were run, no installed Cognee package was patched, and no host/database/runtime state was changed.

## Parent-side proxies

- Ladybug: `alice.cognee_workers.ladybug_proxy` exposes a database proxy, connection proxy and QueryResult-like materialized iterator. The database init method is intentionally a compatibility no-op: the worker opens an existing catalog and validates the reviewed schema with read-only projections when opening a connection. JSON extension loading is the only extension operation exposed.
- LanceDB: `alice.cognee_workers.lancedb_proxy` exposes a restricted async connection/table API, Arrow IPC decoding, read/query/vector-search builders and existing-table add/delete/merge-insert calls.
- Both proxy sets use `AliceWorkerSession` and the Alice-owned worker entrypoints. They register no ReplayStep, do not remap handles, and do not retry calls. A transport failure invalidates all proxy handles; the owner must close the session and construct a new proxy set explicitly.
- Neither proxy exposes database/table creation, drop, migration, optimize, compaction or version pruning. Missing stores/tables are errors, not implicit provisioning.

These are engine-facing proxy surfaces only. They are not yet drop-in Cognee adapters. The source-derived mapping is in [Cognee typed adapter operation matrix](cognee-typed-adapter-operation-matrix.md). Do not register these proxies or relax runtime guards yet.

## Session lifecycle and source provenance

AliceWorkerSession uses the `cognee_db_workers.harness` request/response contract (request IDs, response correlation, readiness, bounded RPC waits and process reaping), but sets no respawn factory and zero retries. This avoids retrying a write whose completion is uncertain. The session requires a top-level importable target, uses multiprocessing spawn, and applies positive finite startup/call/shutdown timeouts.

The locked Cognee 1.6.11 wheel's PyPI publish attestation identifies official source commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`. At that commit, `pyproject.toml` includes `cognee_db_workers` in the wheel package list, and the release workflow builds with `uv build` after fetching and checking bundled Ladybug JSON extension binaries. The wheel archive itself has not yet been downloaded/unpacked. Run `python scripts/inspect_cognee_wheel.py` to download the exact hash-pinned artifact to ignored `.artifacts/`, verify size/SHA/ZIP integrity, confirm worker entries, and report extension hashes. The script does not import, execute or install the wheel. The official tag and downstream factory-patch base (`f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`) remain distinct source identities.

## Ladybug worker boundary

Alice has a spawn-safe worker entrypoint at `alice.cognee_workers.ladybug`. Its operation numbers and request shapes are aligned to the Cognee `v1.6.11` source-tree Kuzu protocol, but it does not call the upstream `worker_main`. It requires an existing direct-child dataset store, validates `catalog.kz` and Ladybug 0.22.3 storage version code 49, performs read-only schema probes, and avoids database initialization, migrations, WAL repair, remote extension installation and implicit directory creation. Only JSON extension loading is exposed.

## LanceDB worker boundary

Pinned runtime versions are Cognee 1.6.11 and LanceDB 0.39.0. Alice's spawn-safe entrypoint is `alice.cognee_workers.lancedb` and omits upstream table create/drop, optimize, compaction, schema evolution and version-pruning operations. It accepts only an existing UUID-named local `.lance.db` store beneath the authorized owner root, verifies directory identity, refuses missing tables, and exposes only existing-table operations. The connect_async native side effects still require Debian validation.

## Acceptance gates

1. Download and inspect the exact locked Cognee wheel using `python scripts/inspect_cognee_wheel.py`; compare extracted worker files and extension hashes with the attested source and engine artifacts.
2. Run the offline worker, session and proxy tests plus the existing suite on Debian; no tests were executed during this GitHub change.
3. Verify LanceDB 0.39.0 connect_async does not create or mutate store paths.
4. Verify graph/vector proxy request shapes, Arrow IPC, exact graph schema and provisioned collection schema on the installed wheels.
5. Implement Alice-owned Cognee adapters/factories from the [typed operation matrix](cognee-typed-adapter-operation-matrix.md), including explicit owner-root propagation, missing-collection typed errors, and lifecycle cleanup.
6. Verify cancellation, concurrent async calls, worker crash, shutdown, and explicit reconnect. Do not replay writes or native handles.
7. Only after both adapters satisfy the versioned Alice marker, capability and session-ownership checks may Gateway/configuration runtime guards be reconsidered.
8. Keep dataset provisioning/deletion separate from ordinary memory resolution and operations.

No runtime enablement is permitted until all stages are implemented and the user validates the full suite on Debian.

## Typed semantic protocol design

See [Typed Cognee worker protocol design](cognee-typed-worker-protocol-design.md), [Cognee typed adapter operation matrix](cognee-typed-adapter-operation-matrix.md), and [Cognee 1.6.11 wheel provenance and worker protocol audit](cognee-1.6.11-wheel-provenance-and-worker-protocol.md). The current generic Ladybug query and LanceDB predicate/query-builder APIs remain transitional and must not be exposed to MemoryGateway or model-facing tools. They must be replaced by typed operations with worker-bound owner/tenant/dataset context, fixed query templates, enforced scope predicates, bounded inputs/results, structured errors and resumable exact-dataset deletion.

The typed protocol is a prerequisite to adapter implementation/registration. Gateway runtime guards remain unchanged.


## Minimal Gateway scope

The current Gateway call paths and the smallest justified adapter surface are inventoried in [Cognee Gateway call-site inventory](cognee-gateway-callsite-inventory.md). Implement only methods traced from those pinned Cognee 1.6.11 entrypoints; the broader operation matrix is a source-derived candidate map, not a requirement to implement every optional interface method. Alice's own dataset provisioning, reorganization, repair, and deletion remain autonomous memory lifecycle operations and do not require human approval.
