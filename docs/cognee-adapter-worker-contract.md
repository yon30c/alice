# Cognee 1.6.11 embedded worker implementation gates

**Status:** Alice-owned Ladybug and LanceDB worker boundaries are implemented in source; integration remains disabled. No tests were run, no installed Cognee package was patched, and no host/database/runtime state was changed.

## Ladybug worker boundary

Alice has a spawn-safe worker entrypoint at `alice.cognee_workers.ladybug`. It reuses only Cognee 1.6.11's stdlib subprocess harness and compatible Kuzu protocol operation numbers; it does not call the upstream `worker_main`.

The allowlisted operations are database open/close, connection open/close, query execution, JSON extension load, and the harness's garbage-collection operation. The upstream database-init and JSON-install opcodes are absent. The worker:

- requires the dataset store to be an existing direct child of the authorized owner directory;
- rejects symlinked paths/catalogs and requires an existing regular `catalog.kz` with the pinned Ladybug 0.22.3 storage version code (49);
- performs no mkdir, database initialization, migration, WAL deletion, or extension installation;
- retries only the exact Ladybug lock-contention message, with a fixed bounded retry count;
- binds the reviewed `Node`, `EDGE`, and `GraphMetadata` labels/properties using read-only `LIMIT 0` projections;
- loads JSON by name first; if unavailable, it uses Cognee's invalid-local-source ABI probe to identify the exact engine-requested version/platform binary, then loads only that packaged local file;
- retains the catalog file descriptor for the lifetime of the database handle.

The Ladybug worker does not yet have its own parent-side session/proxy and is not registered as an Alice Cognee adapter. Its catalog/header and extension assumptions still require Debian validation.

## LanceDB worker boundary

Pinned runtime versions are Cognee 1.6.11 and LanceDB 0.39.0 (from Cognee's lockfile). Alice's spawn-safe entrypoint is `alice.cognee_workers.lancedb`; it uses the pinned worker harness/protocol types but does not import or call the upstream `lancedb_worker.worker_main`.

The upstream worker is not safe to reuse as-is: its dispatch includes `CREATE_TABLE` and `DROP_TABLE`, and the upstream adapter's collection-creation path provisions missing collections during ordinary ingestion. Alice's dispatch deliberately omits both table-provisioning operations and includes only connection lifecycle, table listing/open/release, read/query, and existing-table write/delete/upsert operations.

The Alice worker:

- accepts only a UUID-named local `.lance.db` directory directly beneath the authorized owner root; remote URLs and API keys are rejected;
- requires the directory to exist, rejects symlinks and empty/unprovisioned directories, pins its directory descriptor, and verifies its device/inode identity after connection;
- calls only `lancedb.connect_async` after the path guard. LanceDB 0.39.0's async API does not perform the synchronous `connect()` wrapper's explicit `Path.mkdir()`; the exact native behavior still needs Debian validation;
- refuses to open a table unless its name appears in the existing store's `table_names()`;
- exposes no `create_table`, `drop_table`, collection schema migration, compaction, or version-pruning opcode;
- limits query-builder methods and terminals to explicit allowlists, and closes the connection through an Alice-specific lifecycle opcode.

The worker does not yet have an Alice-owned parent-side session/proxy, nor is it registered as an Alice Cognee adapter. The adapter must later override Cognee's implicit collection-creation behavior so a missing collection raises a typed not-provisioned error. Do not relax Gateway/configuration guards yet.

### Remaining worker acceptance gates

1. Run the new offline worker tests and the existing suite on Debian; no tests were executed during this GitHub change.
2. Against the installed LanceDB 0.39.0 wheel, verify the native `connect_async` behavior on a pre-existing nonempty store and confirm it creates no files or directories during connection.
3. Verify the worker can query, add, delete and merge-insert against the exact provisioned Cognee collection schema, and that the Arrow IPC transfer remains compatible.
4. Verify the directory identity checks and worker cleanup behavior under spawn, cancellation, crash and respawn.
5. Implement Alice-owned sessions/proxies and adapters/factories for both embedded engines.
6. Replace Gateway/configuration checks only after both adapters satisfy the versioned Alice marker, capability and session-ownership checks.

## LanceDB adapter constraints

The stock Cognee `create_data_points()` and `upsert_raw_vectors()` paths can create a collection when it is missing. The Alice adapter must not inherit that behavior for ordinary memory operations. A missing collection must raise a typed integrity/not-provisioned error. Collection creation belongs only in the explicit authorized dataset-provisioning workflow. Destructive collection removal remains inside the existing memory cleanup journal and exact dataset authorization path.

## Implementation order

1. **Ladybug worker boundary:** implemented; pending Debian validation and custom session/proxy.
2. **LanceDB worker boundary:** implemented; pending Debian validation and custom session/proxy.
3. **Alice adapters/factories:** subclass exact pinned adapter bases, use custom worker sessions, validate canonical paths, set a versioned Alice marker, and register idempotently without overwriting unknown registry occupants.
4. **Gateway/configuration transition:** replace exact-upstream-type checks with exact pinned base-class + marker + capability + session ownership checks; require subprocess mode. Do this only after both workers and factories exist.
5. **Dataset handler lifecycle:** make runtime resolution read-only, reject missing routing rows/stores, and keep explicit provisioning/deletion separate from normal memory operations.
6. **Acceptance gate:** test forbidden operations, missing path/schema/collection behavior, WAL preservation, extension/network prohibition, subprocess ownership, registry conflicts, and all existing Gateway identity/journal/provenance guards.

No runtime enablement is permitted until all six stages are implemented and the user validates the full suite on Debian.
