# Cognee 1.6.11 embedded worker implementation gates

**Status:** Alice-owned Ladybug and LanceDB worker boundaries and a shared parent-side worker-session lifecycle are implemented in source; custom engine proxies/adapters remain disabled. No tests were run, no installed Cognee package was patched, and no host/database/runtime state was changed.

## Alice worker session

The module alice.cognee_workers.session.AliceWorkerSession owns one worker process and its request/response queues. It uses the pinned Cognee harness for request IDs, response correlation, startup readiness, bounded RPC waits and process termination, but intentionally sets no respawn factory and zero retries.

This is a deliberate safety difference from Cognee's stock sessions. The upstream SubprocessSession can replay registered ReplaySteps after a crash and retry the failed request. Alice does not yet have operation-level idempotency guarantees, so it must not replay a request that may have been a write whose result was lost. On timeout or transport failure the Alice session closes permanently; a later explicit connection may create a fresh session. Native handle IDs from the dead process are invalid and are never silently reused.

The session requires an importable top-level worker target, always uses the spawn multiprocessing context, and applies positive finite startup, call and shutdown timeouts. Queue finalization is best-effort and nonblocking. It does not register a global session, perform automatic recovery, or alter Gateway/runtime guards.

## Ladybug worker boundary

Alice has a spawn-safe worker entrypoint at alice.cognee_workers.ladybug. It reuses only Cognee 1.6.11's stdlib subprocess harness and compatible Kuzu protocol operation numbers; it does not call the upstream worker_main.

The allowlisted operations are database open/close, connection open/close, query execution, JSON extension load, and the harness's garbage-collection operation. The upstream database-init and JSON-install opcodes are absent. The worker:

- requires the dataset store to be an existing direct child of the authorized owner directory;
- rejects symlinked paths/catalogs and requires an existing regular catalog.kz with the pinned Ladybug 0.22.3 storage version code (49);
- performs no mkdir, database initialization, migration, WAL deletion, or extension installation;
- retries only the exact Ladybug lock-contention message, with a fixed bounded retry count;
- binds the reviewed Node, EDGE, and GraphMetadata labels/properties using read-only LIMIT 0 projections;
- loads JSON by name first; if unavailable, it uses Cognee's invalid-local-source ABI probe to identify the exact engine-requested version/platform binary, then loads only that packaged local file;
- retains the catalog file descriptor for the lifetime of the database handle.

The Ladybug worker does not yet have engine-specific parent-side proxies and is not registered as an Alice Cognee adapter. Its catalog/header and extension assumptions still require Debian validation.

## LanceDB worker boundary

Pinned runtime versions are Cognee 1.6.11 and LanceDB 0.39.0 (from Cognee's lockfile). Alice's spawn-safe entrypoint is alice.cognee_workers.lancedb; it uses the pinned worker harness/protocol types but does not import or call the upstream lancedb_worker.worker_main.

The upstream worker is not safe to reuse as-is: its dispatch includes CREATE_TABLE and DROP_TABLE, and the upstream adapter's collection-creation path provisions missing collections during ordinary ingestion. Alice's dispatch deliberately omits both table-provisioning operations and includes only connection lifecycle, table listing/open/release, read/query, and existing-table write/delete/upsert operations.

The Alice worker:

- accepts only a UUID-named local .lance.db directory directly beneath the authorized owner root; remote URLs and API keys are rejected;
- requires the directory to exist, rejects symlinks and empty/unprovisioned directories, pins its directory descriptor, and verifies its device/inode identity after connection;
- calls only lancedb.connect_async after the path guard. LanceDB 0.39.0's async API does not perform the synchronous connect() wrapper's explicit Path.mkdir(); the exact native behavior still needs Debian validation;
- refuses to open a table unless its name appears in the existing store's table_names();
- exposes no create_table, drop_table, collection schema migration, compaction, or version-pruning opcode;
- limits query-builder methods and terminals to explicit allowlists, and closes the connection through an Alice-specific lifecycle opcode.

The LanceDB worker does not yet have an engine-specific parent-side proxy, nor is it registered as an Alice Cognee adapter. The adapter must later override Cognee's implicit collection-creation behavior so a missing collection raises a typed not-provisioned error. Do not relax Gateway/configuration guards yet.

### Remaining worker acceptance gates

1. Run the new offline worker/session tests and the existing suite on Debian; no tests were executed during this GitHub change.
2. Against the installed LanceDB 0.39.0 wheel, verify the native connect_async behavior on a pre-existing nonempty store and confirm it creates no files or directories during connection.
3. Verify the worker can query, add, delete and merge-insert against the exact provisioned Cognee collection schema, and that the Arrow IPC transfer remains compatible.
4. Verify directory identity checks and worker cleanup behavior under spawn, cancellation, crash and explicit reconnect.
5. Implement Alice-owned Ladybug and LanceDB parent-side proxies and adapters/factories. Proxies must not add transparent write replay.
6. Replace Gateway/configuration checks only after both adapters satisfy the versioned Alice marker, capability and session-ownership checks.
7. Keep dataset provisioning/deletion separate from ordinary runtime resolution and memory operations.

## LanceDB adapter constraints

The stock Cognee create_data_points() and upsert_raw_vectors() paths can create a collection when it is missing. The Alice adapter must not inherit that behavior for ordinary memory operations. A missing collection must raise a typed integrity/not-provisioned error. Collection creation belongs only in the explicit authorized dataset-provisioning workflow. Destructive collection removal remains inside the existing memory cleanup journal and exact dataset authorization path.

## Implementation order

1. **Ladybug worker boundary:** implemented; pending Debian validation and custom proxy.
2. **LanceDB worker boundary:** implemented; pending Debian validation and custom proxy.
3. **Shared Alice session:** implemented with spawn-only startup, bounded timeouts, no automatic retry/replay, and permanent close on transport failure.
4. **Engine-specific proxies/adapters:** pending; preserve native handle ownership and forbid automatic write replay.
5. **Gateway/configuration transition:** only after both adapters and factories exist; require exact pinned base-class, versioned Alice marker, capability and session-ownership checks.
6. **Acceptance gate:** test forbidden operations, missing path/schema/collection behavior, WAL preservation, extension/network prohibition, subprocess ownership, registry conflicts, and all existing Gateway identity/journal/provenance guards.

No runtime enablement is permitted until all stages are implemented and the user validates the full suite on Debian.
