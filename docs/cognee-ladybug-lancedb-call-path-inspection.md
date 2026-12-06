# Cognee 1.6.11 Ladybug/LanceDB lifecycle inspection

> **Historical source inspection — superseded as an implementation gate.** The custom worker/proxy adapter plan discussed in this document was not pursued. Alice uses Cognee's native LadybugDB/LanceDB adapters, and the thin MemoryGateway integration plus disposable and guarded production persistence checks passed. The memory phase is closed. Keep this file as upstream lifecycle/provenance reference only; its “current worker” and “not yet implemented” statements refer to the retired intermediate design. See [memory phase closure](memory-phase-closure.md).

**Status:** source-level inspection only. No Alice adapter/factory code was changed or registered; no tests, runtime checks, Cognee calls, or host/database operations were performed.

## Artifact and source identity

The Alice `uv.lock` resolves Cognee `1.6.11` from PyPI. The locked wheel is:

- `cognee-1.6.11-py3-none-any.whl`
- SHA-256: `d182df702670caec98f4ca3e53e78741df8ff6aa3a286f067c9f51295f0b2931`
- Size: 25,173,607 bytes

The locked sdist is SHA-256 `21057ab36646579e4c8a7fcfba7972410403c3331ec14869cd0acc26268f71f8`.

The official upstream tag `v1.6.11` resolves to `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`. Alice's downstream factory patch is deliberately based on `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. A direct source-content comparison found the following relevant database files identical at those two revisions:

- Ladybug adapter and Ladybug dataset handler
- LanceDB adapter and LanceDB dataset handler
- GraphDBInterface and VectorDBInterface
- `get_or_create_dataset_database.py`
- graph and vector engine factory modules

This reconciles the earlier SHA concern for these paths: the patch base is not the official tag, but the inspected graph/vector implementation files match byte-for-byte. It does **not** prove that the installed PyPI wheel contains those same bytes. Wheel contents and bundled `cognee_db_workers` still need artifact-level inspection.

## Dataset database lifecycle and implicit provisioning

The official source's `get_or_create_dataset_database(dataset_id, owner)` returns the existing `DatasetDatabase` row when present. If it is missing, it calls both the graph and vector handlers' `create_dataset()`, then inserts the metadata row. The lookup is keyed by dataset UUID; it is not itself an owner/tenant authorization check.

For the selected embedded handlers:

- Ladybug's `create_dataset()` derives a `<dataset UUID>.lbug` path and returns connection metadata. The adapter's ordinary initialization creates parent directories, opens the database, and creates its schema.
- LanceDB's `create_dataset()` ensures the owner-specific databases directory exists and returns a `<dataset UUID>.lance.db` path. It does not create the vector tables itself.
- Both handlers' `delete_dataset()` implementations evict cached engines for that store before removing the exact on-disk dataset store.

Consequences for Alice:

1. A missing `DatasetDatabase` row must not be treated as harmless during ordinary recall or writes. The default Cognee helper can provision stores on first context entry.
2. Alice must verify owner, tenant, dataset UUID and the expected graph/vector provider-handler pair before entering Cognee's dataset context.
3. Ordinary requests should require an already-provisioned `DatasetDatabase` row. New memory-dataset creation must use a separate explicit provisioning flow.
4. That explicit memory-provisioning flow is an Alice memory operation, not server administration, and need not require human approval. It must create only the exact owner/dataset stores and required schema under a validated root.
5. Dataset removal is likewise a memory operation when authorized for that exact dataset. The custom handlers must evict and close only that dataset's engines before removing its exact UUID-named stores.

## Ladybug graph path

The upstream `LadybugAdapter` constructor calls `_ensure_schema()`, including in subprocess mode. It issues `CREATE NODE TABLE IF NOT EXISTS` for `Node`, `EDGE`, and `GraphMetadata`. Its ordinary initialization also creates parent directories, opens the database and installs the JSON extension. Its subprocess factory creates the parent directory before opening the database.

The Alice worker intentionally differs: it accepts an existing, validated store, performs read-only catalog/schema checks, rejects symlinks and path escapes, and loads only the locally available JSON extension. It does not initialize a database or create graph tables.

The graph interface requires `delete_graph()`, but the normal authorized single-memory deletion path uses source-reference/node/edge deletion. The dataset deletion handler removes the physical store after engine eviction; it does not need the adapter's broad `delete_graph()`. Therefore:

- Existing stores with missing or incompatible schema must fail as an integrity error.
- New stores need schema creation through the explicit memory-provisioning flow, not adapter construction.
- Record deletion must preserve provenance and shared-node ownership.
- `delete_graph()` must not be reachable from ordinary chat tools or be used as a substitute for deleting selected memories.

## LanceDB vector path

The upstream adapter has several independent schema and destructive paths:

- `create_data_points()` creates a missing collection before upserting.
- `upsert_raw_vectors()` directly creates a missing table.
- `create_collection()` creates a table from the embedding width and payload schema.
- `run_migrations()` can evolve stored payload schemas in place; Cognee's migration startup path can invoke adapter storage migrations.
- `delete_collection()` drops one table and is used by migration/re-embedding paths.
- `compact()` and version pruning rewrite/clean physical fragments.
- `prune()` deletes rows from every table, drops every table, and removes the local LanceDB store directory.

The current Alice LanceDB worker does not expose table creation, table drop, compaction, schema migration or store deletion. That is intentional, but it means a complete adapter cannot simply forward every Cognee method.

Required design:

1. The normal adapter must check that the expected collection exists before writing. Missing collection is a typed not-provisioned/integrity error; neither `create_data_points()` nor `upsert_raw_vectors()` may create it implicitly.
2. The explicit memory-provisioning flow may create the exact collection for a known DataPoint type/field, with a validated owner/dataset path and schema. This requires a narrowly scoped worker provisioning operation; the current worker does not yet provide one.
3. The adapter must not invoke `run_migrations()`, schema evolution, compaction or version pruning as part of normal startup or requests. Schema mismatch must be reported for controlled recovery.
4. `delete_data_points()` and `remove_belongs_to_set_tags()` must preserve exact dataset membership and shared-row semantics.
5. `delete_collection()` is not an ordinary memory-delete primitive. It may remain unsupported in the runtime adapter; re-embedding/schema-maintenance workflows are outside the initial gateway contract.
6. The VectorDBInterface declares `create_collection()` and `prune()` as required methods. An Alice adapter must implement these interface slots explicitly, but must not inherit the upstream side effects. `create_collection()` should be restricted to the explicit provisioning capability; `prune()` should fail closed in the normal runtime.

## Memory deletion versus global system pruning

Cognee's supported per-record deletion path is `datasets.delete_data(dataset_id, data_id, user)`. It resolves an authorized dataset, serializes work with the dataset lock, removes the data item's graph/provenance and vector artifacts, removes relational records and returns a deletion receipt. Alice can expose this as an autonomous memory operation after resolving the data ID inside the trusted owner/dataset scope.

When the caller explicitly requests deletion of an empty dataset, the dataset API calls the dataset deletion path. That path removes dataset routing rows, invokes the exact graph/vector dataset handlers, removes dataset metadata and records a tombstone. This is also a legitimate memory-management operation when the owner/dataset authorization checks pass. The handlers must not turn it into deletion of a parent owner root or a sibling dataset.

This is categorically different from:

- `prune_system()`: its source documentation says it is not to be exposed through the API and has no permission checks. With backend access control enabled it enumerates every `DatasetDatabase` row and deletes every graph/vector store, and may also remove routing data, relational metadata and cache. Without backend access control it calls broad adapter prune/delete methods.
- `prune_data()`: removes all content from Cognee's configured data-root directory and closes the cache engine.

Neither global operation may be registered as an Alice tool, called by the Gateway, or made available to model-selected arguments. Alice's autonomous memory deletion is implemented through exact record and dataset scopes, not global system teardown.

## Implementation gates

- Keep backend access control enabled and require explicit owner, tenant and dataset context before any Cognee dataset context is entered.
- Do not allow ordinary first-use context entry to create a missing `DatasetDatabase` row or physical store.
- Add explicit, owner/dataset-scoped provisioning for new Ladybug schema and LanceDB collections. This is a memory lifecycle operation and remains separate from server administration.
- Keep global `prune_system` and `prune_data` unreachable from Alice.
- Implement the required graph/vector interface methods with Alice-owned semantics; do not subclass upstream adapters if inherited initialization or lifecycle methods reintroduce unsafe behavior.
- Preserve dataset handler cache eviction and exact-path deletion for authorized dataset removal.
- Inspect the actual locked wheel and run later disposable-store integration acceptance before runtime registration. No runtime guard is relaxed by this inspection.


## Alice Gateway and dataset-context integration gaps

The current Alice implementation has additional integration assumptions that must be resolved before replacing the upstream adapters:

1. `MemoryGateway._verify_active_memory_store()` enters Cognee's `set_database_global_context_variables(dataset_id, user.id)`, resolves the unified graph/vector engines, and requires the exact upstream class names/modules `LadybugAdapter` and `LanceDBAdapter`. It also checks a list of graph-provenance methods. An Alice-owned adapter will be rejected until this gate is changed to verify an Alice adapter marker/version and explicit capability set instead of upstream class identity.
2. `MemoryGateway._create_dataset_locked()` is an explicit dataset-creation flow: it creates the private Dataset/ACL records, validates expected paths, calls `get_or_create_dataset_database()`, then verifies the store. This is the correct place to coordinate explicit physical-store/schema provisioning.
3. The same Cognee context manager is also entered by ordinary verification and memory requests. Upstream `set_database_global_context_variables()` documents that, when backend access control is enabled, it looks up the DatasetDatabase row and provisions graph/vector databases through the handlers on first use. Thus a missing row during a recall/ordinary request can trigger provisioning unless Alice checks it first or the handler rejects provisioning outside the explicit creation context.
4. The current Alice factory patch forwards Cognee's per-dataset graph/vector configuration to community adapter constructors (paths, provider, Cognee subprocess settings, handlers, limits). Alice's runtime gate keeps Cognee's built-in subprocess flags disabled; the Alice worker session independently uses spawn and must not be confused with those flags. The patch does not itself carry the complete `AuthorizedMemoryContext` proof object. The future Alice adapter needs an explicit trusted context bridge, or an equally strong derivation/verification against the active Cognee dataset context, before it can calculate `allowed_root` and accept a worker path. It must not infer owner scope from an arbitrary model argument or unverified path string.
5. The current MemoryGateway invokes the public `cognee.remember()` and public `cognee.recall()` wrappers. The public recall wrapper still records a `pipeline_runs` operation. It also contains telemetry and search-history paths, but Alice's current runtime gate explicitly requires `TELEMETRY_DISABLED=1` and `COGNEE_LOG_SEARCH_HISTORY=false`, so those two paths must remain disabled. The `pipeline_runs` record is not suppressed by those flags and remains part of the approved runtime database-write inventory. Any switch to the narrower internal `authorized_search()` path would be a separately reviewed behavior change, not an automatic consequence of adapter replacement.

### Required context and provisioning sequence

- Before any ordinary request enters Cognee's dataset context, Alice must verify that the exact Dataset row, DatasetDatabase row, owner, tenant, ACL and four graph/vector provider-handler fields already exist and match the authorized scope. Missing or contradictory state must stop; it must not fall through to Cognee's automatic first-use provisioning.
- During explicit Alice dataset creation, a request-scoped, non-model-selectable provisioning context may authorize the handlers to create only that dataset's two stores. It should be bound to the authorized owner UUID, tenant UUID, dataset UUID, canonical system root and expected paths, and cleared on exit.
- The adapter factory must require this context and bind its worker to the exact owner-root path. If the adapter cannot obtain and verify that proof, construction fails closed.
- New Ladybug schema and LanceDB collections must be provisioned through explicit memory-storage operations. These are part of Alice's autonomous memory lifecycle, not server administration, but they must not occur as side effects of ordinary recall or an untrusted collection name.
- After provisioning, the normal adapter path is verification-only for schema/catalog and collection existence. Runtime construction must not silently initialize, migrate or repair stores.

This is a pre-implementation contract. No context bridge, adapter marker, handler gate or Gateway change has been implemented yet.


## Follow-up: provenance ownership, deletion ordering and rollback

### Source-reference ownership model

Cognee's graph-provenance path uses stable source refs for both document and chunk ownership:

- v1 document key: `source_ref:v1:<dataset UUID>:<data UUID>`
- v2 chunk key: `chunk_source_ref:v2:<dataset UUID>:<data UUID>:<chunk UUID>`
- rollback attachment: `source_run_ref:v1:<pipeline-run UUID>:<source-ref key>`

A document delete must select its v1 key AND all v2 chunk keys for that exact dataset/document. Selecting only the v1 key strands chunk-owned graph artifacts. A rollback must select only the refs newly attached by the exact pipeline run.

### Graph-provenance deletion algorithm

Cognee's unified `execute_source_ref_removal()` snapshots matching graph nodes/edges and partitions them by remaining owners:

- If another source ref remains, remove only the targeted refs; preserve the graph artifact and its vector row.
- If no source ref remains, delete the corresponding vector points first, then hard-delete the graph node/edge.
- Keep source refs on unowned graph artifacts until the hard delete succeeds. If graph deletion fails after vector deletion, retry can rediscover the still-provenanced graph artifact and repeat the idempotent vector delete.
- Shared `EdgeType` relationship vectors/nodes are deleted only when no surviving edge uses the same relationship text.
- NodeSet tags are reconciled after hard deletion. Some of these post-delete cleanup steps are explicitly best-effort/non-fatal.

This ordering is retry-oriented, not a cross-store transaction. It requires the graph adapter to implement source-ref reads, selective ref removal, node/edge hard deletes, metadata markers, edge-text checks, and NodeSet tag operations with exact semantics. The current Alice Ladybug worker exposes only database/connection lifecycle, extension loading and a generic query operation; its current proxy has no typed provenance or graph-interface methods. It is therefore not yet a complete implementation of the required contract.

### Legacy relational-ledger deletion

Unmarked legacy graphs take a different path. Cognee authorizes the user for the exact dataset, snapshots data-related nodes/edges and their shared ownership, deletes graph/vector artifacts considered unique, removes relational ownership rows, then reconciles shared slug and NodeSet tags. A deletion implementation must preserve the distinction between:
- a graph artifact uniquely owned by the deleted document,
- a shared slug that remains because another document/dataset owns it,
- NodeSet membership tags that must be removed from surviving shared slugs when their dataset anchor disappears.

The legacy cleanup path has non-fatal graph/vector tag-reconciliation branches. Alice should not silently report full cleanup success if it needs stronger integrity guarantees; the adapter/Gateway contract must distinguish a completed deletion from a deletion with deferred cleanup.

### Pipeline rollback

The graph-provenance rollback path reads affected data IDs before removing run refs, determines which documents completed durably, calls `rollback_by_pipeline_run_id(run_id, keep_data_ids)`, then resets only the unfinished documents' pipeline status and preserves edge evidence for completed documents. The legacy path selects graph ledger rows by exact pipeline run and dataset, excludes shared graph artifacts, deletes unique graph/vector rows first, and only then commits relational ledger/status cleanup.

Important implications:
- Rollback is not equivalent to deleting the dataset or all data from a collection.
- It needs run-ref lookup, source-ref detachment, refcounted hard deletion and precise per-item completion handling.
- A partial rollback must be retryable without deleting artifacts from earlier runs or completed items.
- The current Alice workers do not expose the required graph provenance or rollback operations, and the current vector worker's generic delete operation does not independently enforce a dataset predicate.

### Physical dataset deletion is not atomic across the two stores

Cognee's Ladybug handler evicts cached graph engines and removes the graph file plus lock/WAL companions. Its LanceDB handler separately evicts cached vector engines and removes the dataset store directory. The dataset deletion function calls graph-handler deletion and then vector-handler deletion before committing relational metadata.

Those filesystem operations cannot participate in one relational transaction. If graph-store removal succeeds but vector-store removal fails, the metadata transaction can roll back while the graph store is already gone. The operation must therefore be treated as a recoverable multi-step lifecycle, not an atomic delete. Alice needs a durable deletion intent/state or an equivalent reconciliation procedure that can resume the exact dataset deletion without touching sibling datasets. The current handlers are not sufficient proof of all-or-nothing deletion.

### Newly identified worker boundary issue

The current Alice Ladybug worker accepts a generic query string and passes it directly to `connection.execute()`. The current LanceDB worker accepts an arbitrary delete predicate string and executes it against the opened table. These operations are bounded to a validated store/table handle, but the worker protocol itself does not enforce semantic read/write capabilities, source-ref ownership, dataset predicates, or prohibition of schema/DDL operations.

This is not a claim that the current Gateway exposes these strings to the model. It is a finding about the worker boundary: a compromised or incorrectly implemented parent adapter could issue broader operations than the documented capability intent. Before these workers are treated as a security boundary, replace generic raw-query/delete requests with typed operations or add a reviewed statement/predicate policy that enforces the same constraints. Keep owner-root and store-inode validation as independent path controls.

## Updated implementation gate

The adapters cannot be implemented safely by adding only method-name shims. The graph adapter must expose the exact provenance and legacy graph semantics needed by the selected Cognee deletion mode. The vector adapter must preserve the DataPoint schema, collection ownership rules and exact deletion predicates. Both must surface partial cleanup/recovery state. Physical dataset deletion needs its own resumable lifecycle. Until those capabilities exist and are verified against the pinned artifact, do not register the adapters or relax Gateway guards.
