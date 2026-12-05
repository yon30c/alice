# Cognee 1.6.11 adapter compatibility audit

**Status:** source-level compatibility audit only. No adapters or factories were registered, no runtime guards were changed, and no tests or Debian runtime checks were performed.

## Exact source baseline

- The repository lockfile resolves `cognee==1.6.11` from the PyPI registry; it does not pin Cognee as a Git dependency.
- The upstream Git tag `v1.6.11` resolves to commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`.
- The Ladybug adapter source reviewed is `cognee/infrastructure/databases/graph/ladybug/adapter.py`.
- The LanceDB adapter source reviewed is `cognee/infrastructure/databases/vector/lancedb/LanceDBAdapter.py`.
- The installed lock resolves Ladybug `0.22.3` and LanceDB `0.39.0`.

The older worker-contract note refers to source commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. That SHA is not the `v1.6.11` Cognee tag commit above, and the current `uv.lock` does not encode a Cognee Git source. Before implementation is treated as source-pinned, identify which upstream component that SHA belongs to and align the documentation with the actual installed artifacts. Do not silently treat the two SHAs as interchangeable.

## Ladybug graph adapter

The upstream `LadybugAdapter` is a large implementation (over 4,000 lines) of `GraphDBInterface`, not a thin database wrapper. Its required abstract API includes:

- `is_empty`, `query`
- `add_node`, `add_nodes`, `delete_node`, `delete_nodes`
- `get_node`, `get_nodes`, `add_edge`, `add_edges`, `delete_graph`
- `get_graph_data`, `get_graph_metrics`
- `has_edge`, `has_edges`, `get_edges`, `get_neighbors`
- `get_nodeset_subgraph`, `get_connections`, `get_neighborhood`, `get_filtered_graph_data`

It also implements provenance, graph metadata, feedback/truth state, temporal queries, subgraph extraction, and other methods used by current Cognee flows.

Unsafe or incompatible upstream behavior:

1. Its constructor calls `_ensure_schema()` in subprocess mode. That issues `CREATE ... IF NOT EXISTS` for `Node`, `EDGE`, and `GraphMetadata`.
2. Its ordinary initialization path creates parent directories, opens the database and installs the JSON extension.
3. Its shared-lock mode uses a Redis lock and deliberately opens/closes native handles per query. Alice's current proxy keeps one connection open and has no shared-lock lifecycle implementation.
4. `delete_graph()` removes the graph store and then permits lazy reinitialization. Alice's worker deliberately does not expose store deletion or implicit recreation.
5. The adapter has detailed cross-loop query draining, connection lifecycle and executor synchronization. A thin forwarding wrapper would not preserve those guarantees.

Alice's current Ladybug proxy supports database/connection open and close, query execution with materialized rows, and JSON extension loading. It does not yet implement the graph interface or its lifecycle semantics. It must not be registered as a Cognee graph adapter.

## LanceDB vector adapter

The upstream `LanceDBAdapter` implements `VectorDBInterface` plus Cognee-specific behavior for embedding, payload conversion, collection schema synthesis, scoring, retrieval, provenance tags, migrations and compaction.

Unsafe or incompatible upstream behavior:

1. `create_data_points()` calls `create_collection()` when a collection is missing.
2. `upsert_raw_vectors()` creates a missing table directly.
3. `create_collection()` creates a table with a schema derived from the embedding engine and payload model.
4. `delete_collection()` drops a table.
5. `prune()` deletes all rows, drops every table, then removes the local store directory.
6. Schema-drift handling can migrate/evolve an existing collection in place.
7. `compact()` and version pruning perform maintenance outside the currently exposed Alice worker operation set.

Alice's current LanceDB proxy exposes restricted existing-store connection/table operations, Arrow IPC reads, query/vector-search builders, and table add/delete/merge-insert. It does not yet implement Cognee's vector interface, model/Arrow conversion, typed missing-collection semantics, embedding integration, or the full concurrency/maintenance contract.

The adapter must override ordinary write paths so missing collections produce a typed not-provisioned/integrity error. No implicit create, schema evolution, drop, compaction or prune may be reachable through the ordinary memory adapter. Explicit provisioning must remain a separate, authorized workflow.

## Required next implementation work

1. Reconcile the Cognee source SHA with the actual PyPI wheel and the separate worker/protocol source pin; record each dependency's identity independently.
2. Build an Alice-owned graph adapter against the exact abstract interface, preserving required data conversion and query semantics while making construction strictly read-only with respect to schema.
3. Build an Alice-owned vector adapter against the exact protocol and Cognee call paths, preserving DataPoint serialization, Arrow schemas, embedding behavior, search/retrieve result types and typed missing-store/table errors.
4. Keep destructive and provisioning capabilities out of the ordinary adapters; add explicit capability markers and session-ownership checks.
5. Add offline contract tests for every exposed method and every denied side effect. Then the user validates the complete suite and actual wheels on Debian.
6. Do not alter Gateway registration, factories, runtime guards, database state, permissions or configuration until the adapters and acceptance gates are complete and validated.

## Conclusion

The current proxies are useful transport primitives, not Cognee-compatible adapters. Registering them now would be incomplete; subclassing the upstream adapters would reintroduce schema creation, implicit provisioning, destructive deletion or lifecycle assumptions that Alice intentionally rejects. The next coding increment must be a deliberate Alice-owned adapter implementation, not a factory switch.
