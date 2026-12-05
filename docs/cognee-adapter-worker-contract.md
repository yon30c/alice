# Cognee 1.6.11 embedded worker implementation gates

**Status:** source audit and implementation sequencing only. No worker, adapter, registry, installed Cognee package, database, or runtime was changed.

## Why workers precede adapter factories

The approved embedded-store design requires Alice-owned graph and vector factories to use subprocess isolation. A registered factory must not silently fall back to the in-process Ladybug or LanceDB clients. The pinned Cognee integration patch now forwards the local-engine context needed by those factories, but it does not make the stock workers safe.

There is a current implementation mismatch that must remain visible until the custom workers and adapters are ready:

- `alice/memory_cognee.py` currently rejects `graph_database_subprocess_enabled=True` and `vector_db_subprocess_enabled=True`.
- `alice/memory_gateway.py::_verify_active_memory_store()` rejects the shared Ladybug lock mode and accepts only the exact upstream `LadybugAdapter` and `LanceDBAdapter` concrete types.
- The downstream adapter contract in `docs/memory-gateway-contract.md` requires Alice-owned adapters, a versioned Alice marker, and subprocess isolation.

This is not a supported dual mode. It is an unfinished transition. Do not enable subprocess in configuration, relax the current checks, or deploy the patched Cognee wheel until the custom workers, factories, marker verification, and acceptance tests are complete.

## Ladybug worker findings

Pinned upstream files:

- `cognee_db_workers/kuzu_worker.py`
- `cognee/infrastructure/databases/graph/kuzu/subprocess/proxy.py`
- `cognee/infrastructure/databases/graph/ladybug/adapter.py`

The upstream worker's open path retries a narrowly recognized lock-contention error, but its general error branch is unsafe for Alice: WAL-related failures can remove the database WAL file; other failures can invoke a Ladybug migration with overwrite enabled before retrying the open. The upstream dispatch also exposes an install-JSON operation, and its JSON load path can fall back to a remote extension installation. The upstream proxy's subprocess startup hardcodes the stock worker entrypoint.

The upstream Ladybug adapter's subprocess constructor also creates the parent directory, asks the worker to install/load JSON, opens the database, and calls initialization. Its subprocess-mode constructor still calls `_ensure_schema()`, which creates missing graph tables. Merely reusing `create_subprocess()` therefore does not satisfy Alice's no-provisioning runtime contract.

### Alice worker requirements

1. Use a dedicated top-level spawn-safe worker entrypoint and dispatch table. Reuse the upstream request/response protocol or proxy primitives only after their imports and lifecycle are proven safe; do not call the stock `worker_main`.
2. Before spawning, validate the exact canonical graph path against the already-authorized owner and dataset IDs, reject symlinks and unexpected parent directories, and require the graph database to exist. Do not create parent directories or a new database.
3. Open the existing database without deleting, truncating, renaming, migrating, or repairing its WAL or database files. Retry only a narrowly identified transient lock-contention error with bounded retries. All other errors propagate unchanged to a sanitized gateway error.
4. Do not expose the install-JSON protocol operation. Load JSON only when it is already built in or from a locally bundled binary whose compatibility with the exact Ladybug version and platform is verified. No network access or remote extension installation.
5. Verify the expected graph schema and Alice metadata read-only before serving requests. Do not call upstream schema bootstrap or any path that executes `CREATE NODE TABLE IF NOT EXISTS`.
6. Preserve explicit resource limits and own the entire worker/session/proxy lifecycle. Shutdown and failure paths must not orphan workers or resurrect closed handles.

## LanceDB worker findings

Pinned upstream files:

- `cognee/infrastructure/databases/vector/lancedb/LanceDBAdapter.py`
- `cognee/infrastructure/databases/vector/lancedb/subprocess/proxy.py`
- the pinned LanceDB worker module and protocol

The upstream adapter supports subprocess mode by injecting both a remote connection and its owning session. Its ordinary `create_data_points()` path creates a missing collection before inserting points. That behavior violates Alice's runtime contract even when the database itself is opened in a worker. The adapter's subprocess constructor delegates connection opening to the stock worker; the exact local `connect_async` behavior for a missing path must be verified against the pinned LanceDB dependency rather than assumed.

### Alice worker requirements

1. Use an Alice-owned spawn-safe worker/session boundary with explicit lifecycle ownership. Reuse the upstream protocol only after reviewing every operation exposed to the worker.
2. Validate the exact canonical per-dataset LanceDB store path and require the existing store before opening. Do not create owner directories or a missing database as a side effect of recall/remember.
3. Prove the pinned `lancedb.connect_async` behavior with offline/temporary-directory tests. If it creates a missing store, add a pre-open existence guard in the worker and fail before calling it.
4. Change normal ingestion semantics so a missing collection raises a typed not-provisioned/integrity error. No `create_table` or implicit collection creation is allowed in ordinary remember/recall.
5. Keep table/collection/schema provisioning in the explicit operator bootstrap workflow. Alice's autonomous memory repair may rebuild derived data only inside an already authorized, existing dataset and only under the existing cleanup journal contract.
6. Ensure close, cancellation, worker crash, and cache eviction release the connection and worker exactly once; no local-mode fallback is allowed.

## Implementation order

1. **Ladybug worker boundary:** define the spawn-safe entrypoint, safe dispatch table, read-only open/schema verification, local-only JSON extension loading, and worker lifecycle tests.
2. **LanceDB worker boundary:** define the spawn-safe worker/session, pre-existing-store guard, and tests proving open does not provision.
3. **Alice adapters/factories:** subclass the exact pinned upstream adapter bases, use the custom worker sessions, validate all factory arguments and canonical paths, set a versioned Alice marker, and register idempotently without overwriting unknown registry occupants.
4. **Gateway and configuration transition:** replace exact-upstream-type checks with exact pinned base-class + marker + capability + session ownership checks; update configuration validation so subprocess is required rather than forbidden. Do this only after both workers and factories exist.
5. **Dataset handler lifecycle:** make runtime resolution read-only, reject missing routing rows/stores, and keep explicit provisioning/deletion separate from normal memory operations.
6. **Acceptance gate:** add offline tests for worker imports, forbidden operations, missing path/schema/collection behavior, WAL preservation, extension/network prohibition, subprocess ownership, registry conflicts, and all existing Gateway identity/journal/provenance guards.

No runtime enablement is permitted until all six stages are implemented and the user validates the full suite on Debian.

## Known unresolved verification

- The exact LanceDB pinned dependency version and `connect_async` missing-path behavior must be established from Alice's resolved lock/dependency metadata and a controlled temporary-store test.
- The minimum Ladybug schema/metadata verification queries must be derived from the pinned adapter's actual schema and provenance marker contract. Do not invent a partial schema check.
- Reusing upstream proxy classes is conditional. If their startup or replay lifecycle cannot target an Alice worker without monkey-patching or unsafe assumptions, implement a narrow Alice-owned protocol/session rather than modifying Cognee at runtime.

## Validation boundary

This document records source-level findings and a staged implementation contract. No tests were run, no Cognee source was patched or installed, and no host/database/runtime state was changed.
