# Cognee 1.6.11 adapter compatibility audit

> **Historical audit — not the active implementation plan.** The custom Ladybug/LanceDB worker and proxy direction described below was abandoned and removed. Alice now uses Cognee's native LadybugDB/LanceDB adapters through its thin MemoryGateway. The native path, CPU-compatible dependencies, disposable Gateway operations and guarded production persistence validation passed. The memory phase is closed; see [memory phase closure](memory-phase-closure.md) and [the simplification audit](cognee-integration-simplification-audit.md). References below to “current workers”, “next coding increment” or pending adapter work describe the retired design at the time of this source review only.

**Status:** source-level compatibility audit only. No adapters or factories were registered, no runtime guards were changed, and no tests or Debian runtime checks were performed.

## Exact source baseline

- The repository lockfile resolves `cognee==1.6.11` from the PyPI registry; it does not pin Cognee as a Git dependency.
- The upstream Git tag `v1.6.11` resolves to commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`.
- The Ladybug adapter source reviewed is `cognee/infrastructure/databases/graph/ladybug/adapter.py`.
- The LanceDB adapter source reviewed is `cognee/infrastructure/databases/vector/lancedb/LanceDBAdapter.py`.
- The graph interface reviewed is `cognee/infrastructure/databases/graph/graph_db_interface.py`; the vector contract is `cognee/infrastructure/databases/vector/vector_db_interface.py`.
- The installed lock resolves Ladybug `0.22.3` and LanceDB `0.39.0`.

The previously cited commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` is a real Cognee repository commit, but its commit message is `chore: make mcp release workflow run on dev as well`; it is not the official `v1.6.11` tag and is not a database-worker release. It remains the exact base required by Alice's existing downstream factory-context patch/checker. The official tag is `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`. Alice's `uv.lock` resolves Cognee 1.6.11 from PyPI and does not identify either Git commit as the wheel's source. Keep three identities separate: (1) package version/wheel hash from `uv.lock`, (2) official upstream source tag, and (3) downstream patch-base commit. Do not claim the wheel is byte-for-byte built from either Git tree until its contents and provenance are checked.

## Ladybug graph adapter

The upstream `LadybugAdapter` is a large implementation (over 4,000 lines) of `GraphDBInterface`, not a thin database wrapper. Its required abstract API includes:

- `is_empty`, `query`
- `add_node`, `add_nodes`, `delete_node`, `delete_nodes`
- `get_node`, `get_nodes`, `add_edge`, `add_edges`, `delete_graph`
- `get_graph_data`, `get_graph_metrics`
- `has_edge`, `has_edges`, `get_edges`, `get_neighbors`
- `get_nodeset_subgraph`, `get_connections`, `get_neighborhood`, `get_filtered_graph_data`

The current graph interface also carries optional-but-operationally-important contracts for membership-tag cleanup, chunk-index-only updates, source-reference attachment/removal, run provenance, and code-graph accessors. The adapter cannot claim those capabilities merely because a generic Cypher query method exists: callers inspect capability flags and rely on method-specific semantics.

Unsafe or incompatible upstream behavior:

1. Its constructor calls `_ensure_schema()` in subprocess mode. That issues `CREATE ... IF NOT EXISTS` for `Node`, `EDGE`, and `GraphMetadata`.
2. Its ordinary initialization path creates parent directories, opens the database and installs the JSON extension.
3. Its shared-lock mode uses a Redis lock and deliberately opens/closes native handles per query. Alice's current proxy keeps one connection open and has no shared-lock lifecycle implementation.
4. `delete_graph()` removes the graph store and then permits lazy reinitialization. Alice's worker deliberately does not expose store deletion or implicit recreation.
5. The adapter has detailed cross-loop query draining, connection lifecycle and executor synchronization. A thin forwarding wrapper would not preserve those guarantees.

Alice's current Ladybug proxy supports database/connection open and close, query execution with materialized rows, and JSON extension loading. It does not yet implement the graph interface or its lifecycle semantics. It must not be registered as a Cognee graph adapter.

### Graph deletion and provenance boundary

Memory deletion is allowed to be autonomous, but it must remain data-scoped. A graph adapter may implement record/node/edge deletion and membership/provenance reconciliation only when the target identities are resolved from the active owner and dataset context. It must not map a user request to clear a dataset, clear all graph state, or reset storage onto `delete_graph()`, store-directory removal, or schema recreation.

The graph adapter must preserve the exact semantics of node/edge identity, cascade behavior, source-reference indexes, dataset membership tags, pipeline-run rollback indexes, and any supported temporal metadata. If an operation cannot preserve those invariants through the restricted worker, the adapter must report that capability as unsupported and fail closed; it must not silently fall back to broad graph deletion or lossy rewrites.

## LanceDB vector adapter

The upstream `LanceDBAdapter` implements `VectorDBInterface` plus Cognee-specific behavior for embedding, payload conversion, collection schema synthesis, scoring, retrieval, provenance tags, migrations and compaction.

The contract used by Cognee includes collection inspection, data-point upsert, retrieval, search and deletion, plus optional operations such as raw-vector upsert, id-scoped scoring, payload updates, collection enumeration and membership-tag cleanup. Its result contract is not just raw LanceDB rows: callers expect Cognee `ScoredResult` values, parsed IDs, payload shape, raw distance ordering (lower is better), and optional vector inclusion.

Unsafe or incompatible upstream behavior:

1. `create_data_points()` calls `create_collection()` when a collection is missing.
2. `upsert_raw_vectors()` creates a missing table directly.
3. `create_collection()` creates a table with a schema derived from the embedding engine and payload model.
4. `delete_collection()` drops a table.
5. `prune()` deletes all rows, drops every table, then removes the local store directory.
6. Schema-drift handling can migrate/evolve an existing collection in place.
7. `compact()` and version pruning perform maintenance outside the currently exposed Alice worker operation set.

Alice's current LanceDB proxy exposes restricted existing-store connection/table operations, Arrow IPC reads, query/vector-search builders, and existing-table add/delete/merge-insert. It does not yet implement Cognee's vector interface, model/Arrow conversion, typed missing-collection semantics, embedding integration, or the full concurrency/maintenance contract.

### Vector deletion and provisioning boundary

A collection is a physical table, not automatically the same thing as a user's logical dataset. Cognee may store rows from multiple datasets in the same type/field collection and distinguish membership through payload tags such as `belongs_to_set`. Therefore:

- A logical memory/dataset deletion must resolve the exact affected point IDs and update membership tags consistently; it must not drop a shared collection.
- `delete_data_points` may be exposed only with exact, validated IDs derived from the active owner/dataset scope and with idempotent missing-ID behavior.
- `remove_belongs_to_set_tags` must preserve tags belonging to other datasets and delete a row only when its membership semantics say it is no longer owned.
- `delete_collection`, store-directory removal and `prune()` are not ordinary memory operations and must not be exposed through the normal adapter.
- Missing collections are integrity/not-provisioned errors on write paths. Reads may return the interface-defined empty result only where the caller contract explicitly defines that behavior.
- Existing-table schema drift must be reported as an integrity error. The normal adapter must not silently migrate a live collection.

This distinction preserves Alice's autonomy to forget individual memories or remove a dataset without granting the memory layer authority to destroy or recreate the underlying storage infrastructure.

## Artifact provenance follow-up

See [Cognee 1.6.11 wheel provenance and worker protocol audit](cognee-1.6.11-wheel-provenance-and-worker-protocol.md). PyPI's publish attestation binds the locked wheel hash to the official v1.6.11 source commit, and the release workflow/package configuration confirms that `cognee_db_workers` is included in the build. The archive itself was not available for download in the audit environment, so byte-for-byte wheel extraction and bundled extension hashes remain outstanding.

The attested upstream worker source confirms that its Ladybug execute operation accepts raw query text and its LanceDB worker accepts raw delete predicates plus dynamic builder chains. Alice must keep its own worker dispatch and must not expose those upstream generic surfaces.

## Adapter implementation requirements

1. On a controlled environment, download the exact locked wheel, verify its SHA-256, inspect the archive and bundled Ladybug extension hashes, and compare extracted `cognee_db_workers` files with the PyPI-attested official source commit. The attested source origin is now reconciled; byte-level archive inspection remains outstanding. Keep wheel, tag, and downstream patch-base identities independently recorded.
2. Build an Alice-owned graph adapter against the exact abstract interface, preserving required data conversion and query semantics while making construction strictly read-only with respect to schema.
3. Build an Alice-owned vector adapter against the exact protocol and Cognee call paths, preserving DataPoint serialization, Arrow schemas, embedding behavior, search/retrieve result types and typed missing-store/table errors.
4. Implement only capabilities whose scope and semantics can be enforced by the worker. Publish explicit capability markers; do not advertise optional graph/vector features that are not implemented.
5. Bind each adapter instance to one validated owner root, dataset context, worker session and exact store path. Reject mismatched or missing context rather than falling back to global/default stores.
6. Keep provisioning, whole-store deletion, collection drop, migration, compaction and prune outside ordinary adapters. Any future administrative storage lifecycle must be a separate workflow with its own authorization boundary.
7. Add offline contract tests for every exposed method, owner/dataset isolation, shared membership behavior, missing stores/collections, lifecycle cleanup, and every denied side effect. Then the user validates the complete suite and actual wheels on Debian.
8. Do not alter Gateway registration, factories, runtime guards, database state, permissions or configuration until the adapters and acceptance gates are complete and validated.

## Conclusion

The current proxies are useful transport primitives, not Cognee-compatible adapters. Registering them now would be incomplete; subclassing the upstream adapters would reintroduce schema creation, implicit provisioning, destructive deletion or lifecycle assumptions that Alice intentionally rejects. The next coding increment must be a deliberate Alice-owned adapter implementation, not a factory switch.


## Follow-up: exact release-source comparison and deletion call paths

A direct source-content comparison was performed between the official `v1.6.11` tag (`c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`) and Alice's downstream factory-patch base (`f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`). The Ladybug/LanceDB adapters and dataset handlers, graph/vector interfaces, `get_or_create_dataset_database.py`, and graph/vector factory modules are byte-identical at those two revisions. The patch-base SHA is therefore distinct metadata, but it does not represent a different implementation in these inspected paths. The locked PyPI wheel SHA-256 is recorded in [the lifecycle inspection](cognee-ladybug-lancedb-call-path-inspection.md); its contents have not yet been compared to either source tree.

The source inspection also distinguishes three different lifecycles:

- Cognee's `get_or_create_dataset_database()` automatically invokes graph and vector `create_dataset()` handlers when the metadata row is missing. Ordinary Alice reads/writes must not rely on this implicit first-use provisioning.
- Authorized record deletion and explicit deletion of an empty dataset are valid personal-memory operations. They must stay scoped to the resolved dataset/data IDs and use the dataset handlers only for that exact dataset's physical stores.
- `prune_system()` is explicitly documented upstream as unsuitable for API exposure because it has no permission checks and can delete every dataset's graph/vector stores and optional metadata/cache. `prune_data()` removes the configured data root. Neither is an acceptable Gateway operation.

The full source-level path inventory, including the explicit provisioning requirement for new Ladybug schema and LanceDB collections, is in [the lifecycle inspection](cognee-ladybug-lancedb-call-path-inspection.md).


## Follow-up: Alice Gateway integration gates

The source inspection of Alice's current Gateway found that `_verify_active_memory_store()` requires the exact upstream Ladybug/LanceDB adapter classes and enters Cognee's dataset context while doing so. It must be updated to require Alice-owned adapter markers/capabilities when those adapters are implemented. More importantly, Cognee's `set_database_global_context_variables()` automatically provisions graph/vector stores through the handlers when the DatasetDatabase row is missing. Alice must verify that row before ordinary recall/write context entry, and handler provisioning must require a request-scoped explicit dataset-creation context. The factory-context patch forwards Cognee's per-dataset config but does not carry Alice's `AuthorizedMemoryContext`; a trusted context bridge is still required for owner-root validation and worker construction.

The current Gateway also calls the public `cognee.remember()` and `cognee.recall()` APIs. The recall wrapper's `pipeline_runs` operation record remains active and is covered by the runtime role's DML inventory. Telemetry and search-history paths are explicitly disabled by the current runtime gate (`TELEMETRY_DISABLED=1` and `COGNEE_LOG_SEARCH_HISTORY=false`). A switch to narrower internal calls would be a separate reviewed behavior change. See [the lifecycle inspection](cognee-ladybug-lancedb-call-path-inspection.md) for the exact sequence and required gates.


## Follow-up: provenance and worker operation boundary

Cognee graph-provenance deletion is refcounted by v1 document refs and v2 chunk refs. It deletes vector rows before hard-deleting unowned graph artifacts, detaches refs from shared survivors, and retains refs on unowned artifacts until hard deletion succeeds so a retry can rediscover them. Rollback is scoped by pipeline-run refs and preserves completed durable items. Legacy deletion separately accounts for shared slugs and NodeSet tags. The current Alice Ladybug worker/proxy does not yet expose the required typed graph/provenance contract.

A further worker-boundary issue was identified: Ladybug currently accepts arbitrary query text and forwards it to the database connection; LanceDB accepts arbitrary delete predicates for an opened table. Store and table handles constrain location, but these generic requests do not themselves enforce semantic capability, dataset ownership predicates, or DDL restrictions. They are not currently exposed as model-selected raw strings by the Gateway, but a parent adapter bug or compromise could exceed the intended operation set. Replace them with typed worker operations or a reviewed policy before relying on the worker as a semantic security boundary.

Finally, Cognee's dataset deletion removes the graph store and then the LanceDB store using separate filesystem handlers before committing relational metadata. This is not atomic: a failure between the two removals can leave metadata referring to a partially deleted dataset. Alice needs a resumable, exact-dataset deletion intent/reconciliation mechanism. See [the lifecycle inspection](cognee-ladybug-lancedb-call-path-inspection.md).
