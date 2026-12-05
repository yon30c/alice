# Cognee 1.6.11 embedded worker implementation gates

**Status:** Ladybug worker boundary implemented in source; integration remains disabled. No tests were run, no installed Cognee package was patched, and no host/database/runtime state was changed.

## Ladybug worker boundary

Alice now has a spawn-safe worker entrypoint at `alice.cognee_workers.ladybug`. It reuses only Cognee 1.6.11's stdlib subprocess harness and compatible Kuzu protocol operation numbers; it does not call the upstream `worker_main`.

The allowlisted operations are database open/close, connection open/close, query execution, JSON extension load, and the harness's garbage-collection operation. The upstream database-init and JSON-install opcodes are absent. The worker:

- requires the dataset store to be an existing direct child of the authorized owner directory;
- rejects symlinked paths/catalogs and requires an existing regular `catalog.kz` with the pinned Ladybug 0.22.3 storage version code (49);
- performs no mkdir, database initialization, migration, WAL deletion, or extension installation;
- retries only the exact Ladybug lock-contention message, with a fixed bounded retry count;
- binds the reviewed `Node`, `EDGE`, and `GraphMetadata` labels/properties using read-only `LIMIT 0` projections before returning a connection;
- loads JSON by name first; if unavailable, it uses Cognee's invalid-local-source ABI probe to identify the exact engine-requested version/platform binary, then loads only that packaged local file. It never runs a plain remote `INSTALL JSON` fallback;
- retains the catalog file descriptor for the lifetime of the database handle and releases it on close.

The worker does not yet create its own parent-side session/proxy, nor is it registered as an Alice Cognee adapter. Those are deliberately deferred until the worker protocol and pinned-runtime behavior have been validated on Debian. Existing Gateway/configuration guards remain unchanged.

### Remaining Ladybug acceptance gates

1. Run the new offline unit tests and existing suite on Debian; no tests were executed during this GitHub change.
2. Against the installed pinned Ladybug 0.22.3 wheel, verify the catalog header assumptions and that `Database(database_path=...)` opens an existing catalog without provisioning when called after the guard.
3. Verify the three `LIMIT 0` probes bind correctly on the pinned engine and add exact column-type checks if the engine exposes a stable read-only schema-introspection API.
4. Verify the engine-announced JSON extension binary is present and loadable from the packaged local artifact on the target Linux platform; absence/incompatibility must remain a hard failure.
5. Implement and test the Alice-owned session/proxy lifecycle, including spawn, crash, bounded respawn, handle replay, close, and cancellation.
6. Only after the LanceDB worker and Alice adapters/factories are complete may Gateway/configuration transition.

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

1. **Ladybug worker boundary:** completed as source implementation; pending Debian validation and custom session/proxy.
2. **LanceDB worker boundary:** define the spawn-safe worker/session, pre-existing-store guard, and tests proving open does not provision.
3. **Alice adapters/factories:** subclass the exact pinned upstream adapter bases, use the custom worker sessions, validate all factory arguments and canonical paths, set a versioned Alice marker, and register idempotently without overwriting unknown registry occupants.
4. **Gateway and configuration transition:** replace exact-upstream-type checks with exact pinned base-class + marker + capability + session ownership checks; update configuration validation so subprocess is required rather than forbidden. Do this only after both workers and factories exist.
5. **Dataset handler lifecycle:** make runtime resolution read-only, reject missing routing rows/stores, and keep explicit provisioning/deletion separate from normal memory operations.
6. **Acceptance gate:** add offline tests for worker imports, forbidden operations, missing path/schema/collection behavior, WAL preservation, extension/network prohibition, subprocess ownership, registry conflicts, and all existing Gateway identity/journal/provenance guards.

No runtime enablement is permitted until all six stages are implemented and the user validates the full suite on Debian.
