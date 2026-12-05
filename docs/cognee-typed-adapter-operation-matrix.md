# Cognee 1.6.11 typed adapter operation matrix

**Status:** historical source-derived matrix, superseded by the direct native Cognee adapter decision.

> No Alice-owned adapter implementation or worker protocol is active. This document is retained only as design provenance.

**Source baseline:** official Cognee v1.6.11 commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`, especially `GraphDBInterface`, `VectorDBInterface`, `LadybugAdapter`, and `LanceDBAdapter`. This matrix records the public interface obligations and the safe Alice mapping. Exact wheel archive verification remains a separate gate.

## 1. Adapter construction and capability profile

Alice adapters must be independent implementations, not subclasses that inherit upstream provisioning, raw query, migration, or destructive maintenance behavior.

| Contract | Alice behavior |
|---|---|
| Graph adapter marker | Alice-owned marker + protocol version + explicit capability set; exact upstream class-name checks are not sufficient |
| Vector adapter marker | Same; bind to the same immutable owner/tenant/dataset context as graph |
| Context | Immutable user/owner UUID, tenant UUID, dataset UUID, canonical owner root, exact graph/vector store identities, worker-session identity |
| Construction | Open existing, previously provisioned stores only; no directory creation, schema creation, implicit collection creation, migration, or repair |
| Unsupported optional capability | Advertise false / raise Cognee's documented unsupported-capability exception; never silently emulate with a broader operation |
| Failure | Map worker errors to stable typed exceptions; do not convert ownership/integrity/unknown-outcome failures into empty results |

Cognee's interfaces are broad because they serve several backends and optional product features. Alice must implement the required Python surface, but it need not advertise every optional feature. Abstract methods that would violate Alice's policy are implemented as explicit fail-closed methods (for example, `query()`, `delete_graph()`, and `prune()`), not omitted or given dangerous semantics.

## 2. Ladybug graph interface

### 2.1 Required graph operations

| Cognee method | Typed worker intent | Contract and limits |
|---|---|---|
| `is_empty` | `graph.is_empty` | Bounded existence probe; no full graph materialization |
| `add_node`, `add_nodes` | `graph.upsert_nodes` | Idempotent merge by stable node ID; validate node/property schema; batch bounds; source-ref stamping must be atomic with the write when provenance is enabled |
| `add_edge`, `add_edges` | `graph.upsert_edges` | Idempotent merge by (source ID, target ID, relationship); skip missing endpoints as Cognee specifies; preserve edge properties and provenance |
| `delete_node`, `delete_nodes` | `graph.delete_nodes_by_id` | Exact IDs only; missing IDs are no-ops; detach incident edges; no caller query |
| `get_node`, `get_nodes` | `graph.get_nodes_by_id` | Exact IDs, bounded count/serialized bytes; return plain property dictionaries |
| `has_edge`, `has_edges` | `graph.check_edges` | Exact edge identities; return only existing edge tuples in Cognee's expected shape |
| `get_edges`, `get_neighbors` | `graph.get_incident_edges`, `graph.get_neighbors` | Seed by exact node ID; bounded rows; never scan the entire store |
| `get_graph_data` | `graph.export_bounded` | Interface is unbounded; Alice imposes a hard node/edge/byte ceiling and returns RESOURCE_LIMIT above it |
| `get_graph_metrics`, `get_graph_counts` | `graph.metrics`, `graph.counts` | Aggregate queries only; no graph-wide object materialization |
| `get_nodeset_subgraph`, `get_connections`, `get_neighborhood` | `graph.read_subgraph` | Typed node-type/name/seed/depth inputs; validate enum/operator; cap depth, seeds, nodes, edges and bytes |
| `get_filtered_graph_data` | `graph.read_filtered_subgraph` | Typed field/operator/value filters only; no arbitrary query or filter expression |
| `get_node_ids_by_property` | `graph.find_node_ids_by_property` | Allowlisted node labels/property names and scalar string/integer values only; bounded results |
| `get_outgoing_edge_keys` | `graph.get_outgoing_edge_keys` | Exact bounded source IDs; returns edge identities only |
| `get_top_degree_node_ids` | `graph.top_degree_node_ids` | Approximate bounded result as interface allows; not a security or ranking decision |
| `iter_bounded_neighborhood` | `graph.iter_bounded_neighborhood` | Enforce Cognee's bounded-neighborhood argument validator and hard worker caps |
| `get_entity_type_names` | `graph.get_entity_type_names` | Exact entity IDs; return only resolved EntityType names |
| `get_timestamps_in_range`, `get_temporal_anchors` | `graph.temporal_anchors` | Half-open millisecond range semantics; exact chunk/entity IDs; bounded result sets |
| `get_triplets_batch` | `graph.get_triplets_batch` | Exact bounded node IDs; fixed projection and result shape |

### 2.2 Provenance and shared-artifact operations

| Cognee method | Typed worker intent | Required semantics |
|---|---|---|
| `set_graph_metadata`, `get_graph_metadata` | `graph.read_metadata` / explicit provisioning-only `graph.write_metadata` | Read is allowed; provenance marker/schema metadata is written only during explicit dataset provisioning, never ordinary adapter construction |
| `attach_node_source_refs`, `attach_edge_source_refs` | `provenance.attach_refs` | Exact artifact identities, source-ref keys derived/validated against bound dataset, optional exact pipeline-run UUID; preserve existing owners |
| `remove_node_source_refs`, `remove_edge_source_refs` | `provenance.detach_refs` | Remove only requested refs and reconcile dataset/run indexes; never remove another source's refs |
| `find_nodes_by_source_ref`, `find_edges_by_source_ref` | `provenance.find_artifacts_by_ref` | Exact source-ref key belonging to bound dataset |
| `find_node_source_refs_by_dataset`, `find_edge_source_refs_by_dataset` | `provenance.list_refs_for_dataset` | Dataset is implicit from immutable context; no cross-dataset enumeration |
| `find_node_source_refs_by_data`, `find_edge_source_refs_by_data` | `provenance.list_refs_for_document` | Exact document UUID; include v1 document key and every v2 chunk key |
| `find_node_source_refs_by_pipeline_run`, `find_edge_source_refs_by_pipeline_run` | `provenance.list_refs_for_run` | Exact pipeline-run UUID within bound dataset |
| `get_node_delete_data`, `get_edge_delete_data` | `provenance.snapshot_artifacts` | Return only required identity, properties, edge retrieval text and ownership fields; bounded IDs |
| `delete_edge_triples` | `graph.delete_exact_edges` | Exact source/target/relationship triples; preserve endpoint nodes |
| `find_edge_texts_in_use` | `graph.find_live_edge_texts` | Exact bounded retrieval-text candidates; preserve shared EdgeType vectors while any edge still uses the text |
| `remove_belongs_to_set_tags` | `graph.remove_membership_tags` | Remove only specified tags and optional exact node IDs; preserve all other memberships |

### 2.3 Optional graph features

| Cognee method/capability | Alice decision |
|---|---|
| `supports_cypher_queries` / `query` | Set `supports_cypher_queries = False`; `query()` always raises a typed unsupported-operation error. Never forward raw Cypher. |
| `update_node` | Implement only a typed property patch over an explicit mutable-field allowlist; otherwise advertise unsupported |
| `update_chunk_index` / `supports_incremental_chunk_updates` | Implement only a chunk-index-only patch after proving the exact node type/property contract; do not advertise incremental updates until then |
| `supports_per_row_source_refs` | False initially; use Cognee's scalar-key grouped calls until the per-row map contract is implemented and tested |
| Feedback weights and truth state getters/setters | Optional; advertise unsupported until exact fields, ownership and bounded updates are implemented |
| `delete_graph` | Required Python method but forbidden as an ordinary memory operation; always fail closed. Dataset deletion uses the separate durable deletion-intent workflow. |

## 3. LanceDB vector interface

### 3.1 Read, write and retrieval operations

| Cognee method | Typed worker intent | Contract and limits |
|---|---|---|
| `has_collection`, `existing_collections`, `get_collection_names` | `vector.list_provisioned_collections` | Read-only catalog of fixed expected collection names; no arbitrary caller-selected table names |
| `get_data_point_ids` | `vector.list_point_ids` | IDs only; hard row cap/pagination required; missing collection returns empty only where Cognee's interface explicitly defines it |
| `retrieve` | `vector.retrieve_by_ids` | Exact bounded IDs; typed payload; optional vector inclusion; return Cognee ScoredResult shape |
| `score_by_ids`, `score_by_ids_batch` | `vector.score_exact_ids` | Filter by exact IDs before scoring; bounded ID and vector batches; preserve raw cosine-distance semantics and per-query result ordering |
| `search`, `batch_search` | `vector.search`, `vector.batch_search` | Query text embedded by Alice's configured embedding engine; fixed table and typed metadata filters; worker injects mandatory dataset/tenant/owner scope; cap top-k and result bytes |
| `embed_data` | Parent-side embedding engine | Embedding is not a database-worker operation; no remote provider fallback, and dimensions must match the provisioned collection |
| `create_data_points` | `vector.upsert_data_points` | Convert DataPoint through Cognee's pinned schema helpers; merge membership tags; reject missing collection rather than invoking upstream implicit creation |
| `upsert_raw_vectors` | `vector.upsert_raw_vectors` | Validate vector dimension, exact payload schema and IDs; existing provisioned collection only; no arbitrary Arrow schema |
| `update_payload` | `vector.update_payload_fields` | Allowlisted existing payload fields only; preserve stored vector and all unrelated fields |
| `delete_data_points` | `vector.delete_point_ids` | Exact IDs only; worker constructs predicate; idempotent missing IDs/empty input; no raw predicate parameter |
| `remove_belongs_to_set_tags` | `vector.remove_membership_tags` | Reconcile exact tag and optional point IDs; preserve other dataset tags; delete row only when no valid memberships remain |
| `index_data_points` | `vector.upsert_index_points` | Fixed index collection mapping and schema; existing provisioned table only |

### 3.2 Provisioning and maintenance methods

| Cognee method | Alice decision |
|---|---|
| `create_collection`, `create_vector_index` | Explicit dataset-provisioning workflow only; ordinary adapter method rejects unless passed a trusted provisioning capability unavailable to normal requests |
| `create_dataset` | Exact dataset provisioning handler, separate from ordinary context entry; no implicit creation on recall/write |
| `delete_dataset` | Exact dataset deletion-intent workflow with resumable graph/vector/relational stages |
| `delete_collection` | Forbidden to ordinary adapter; never drop a shared collection |
| `prune` | Forbidden; never expose global or whole-store pruning |
| `compact` | No-op/unsupported in the ordinary adapter; no background compaction or version pruning until separately reviewed |
| `run_migrations` | No-op only if Cognee's call contract permits it; otherwise fail readiness. Never migrate a live store during adapter construction |
| `get_connection`, `get_collection` | Internal adapter compatibility only; do not return raw native handles outside the trusted adapter/worker boundary |
| `get_data_point_schema` | Pure local schema conversion; validate exact model and Arrow fingerprint before any write |

## 4. Cross-cutting enforcement

- **Collection/table names:** resolved from Cognee's fixed DataPoint-to-collection mapping and a provisioned manifest; never model supplied.
- **Scope:** every row read/write/delete is bound to owner, tenant and dataset. If a physical collection is shared, the worker enforces the corresponding ownership fields on every operation.
- **Payloads:** validate field names, types, nullability, vector width and stable IDs against a fingerprinted schema. Reject schema drift; no automatic evolution.
- **Batching:** every ID list, node/edge batch, query result, neighborhood and serialized response has a finite cap. Oversized work returns RESOURCE_LIMIT rather than silently truncating a destructive operation.
- **Idempotency:** upserts and exact-ID deletes are idempotent; timeout after a write returns TIMEOUT_UNKNOWN_OUTCOME and is never replayed automatically.
- **Deletion ordering:** detach shared provenance first; for unowned artifacts delete vector rows before hard-deleting graph nodes/edges; retain enough evidence to retry safely after partial failure.
- **Provisioning:** new graph schema and vector collections are created only by explicit memory-dataset provisioning. This is Alice memory lifecycle, not server administration, but remains isolated from ordinary read/write adapters.
- **Physical deletion:** use a durable exact-dataset intent; never map memory forget to `delete_graph`, `delete_collection`, `prune`, `prune_system()`, or `prune_data()`.

## 5. What this matrix does and does not establish

This matrix is derived from the pinned Cognee 1.6.11 interface and adapter source. It is the implementation target, not proof that all methods are called by the current Alice Gateway. Before coding the adapters, the remaining call-site pass must identify the exact methods invoked by the Gateway's remember/recall, provenance deletion, rollback, preference updates, graph views and temporal search. The actual PyPI wheel must also be downloaded, hash-verified and inspected without importing or executing it.

No worker protocol was changed by this document. No tests were run, no package was installed, no Gateway/factory/runtime guard changed, and no server/database state was touched.
