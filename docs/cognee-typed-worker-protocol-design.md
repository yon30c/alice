# Typed Cognee worker protocol design

**Status:** design baseline only. This document does not change worker dispatch, proxies, adapters, factories, Gateway guards, database schema, or runtime configuration. The operation inventory is a contract target; exact Cognee 1.6.11 wheel and engine behavior still require source/artifact reconciliation and Debian acceptance.

## 0. Verified upstream protocol baseline

The locked Cognee wheel's PyPI publish attestation identifies the official source commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`; the release workflow checks out that source, fetches the bundled Ladybug JSON extension, runs `uv build`, and verifies the extension is present in the wheel. The wheel archive was not downloaded/unpacked in this environment, so this is verified source provenance and packaging configuration, not a byte-level archive comparison. Full details are in [the wheel provenance and worker protocol audit](cognee-1.6.11-wheel-provenance-and-worker-protocol.md).

The upstream worker protocol at that commit is not suitable as Alice's semantic security boundary:

- Ladybug's `OP_CONN_EXECUTE_FETCH_ALL` accepts raw query text and passes it to `conn.execute()`.
- LanceDB's delete operation accepts a raw predicate string.
- LanceDB query, vector-search and merge-insert accept arbitrary builder chains and dynamically invoke named methods through `getattr`.
- The upstream dispatch also includes create/drop, optimize, compaction, version pruning and schema evolution.

This confirms that Alice must maintain its own worker dispatch and typed operation layer. It must not treat the upstream worker allowlist as an Alice authorization policy.

## 1. Security objective

A worker must not turn a valid native handle into unrestricted database authority. A handle proves which already-open local store/table is addressed; it does not prove that an arbitrary query, predicate, record batch, or builder chain is safe.

The current generic Ladybug query operation and LanceDB predicate/query-builder operations are therefore transitional and must not be exposed to MemoryGateway or model-facing tools.

The worker boundary will enforce two independent controls:

1. **Physical scope:** exact owner root, exact dataset store, no symlink traversal, pinned file/directory identity, and existing-store-only open behavior.
2. **Semantic scope:** a finite operation vocabulary with validated typed arguments, fixed query templates, enforced dataset/owner constraints, and no caller-supplied raw query language.

Neither control substitutes for the other.

## 2. Bound authorization context

Opening a worker binds one immutable context for its lifetime:

- owner/user UUID;
- tenant UUID;
- dataset UUID;
- canonical owner storage root;
- expected graph/vector store identity;
- protocol version and capability profile.

The context is supplied by the trusted Alice adapter/factory bridge from the active, already-authorized request context. It must never be derived from model arguments, a caller-selected path, or an arbitrary dataset identifier supplied to an operation.

The worker validates that the dataset UUID matches the store name and that the store is the exact direct child of the canonical owner root. The context cannot be changed after open. Every operation uses this bound context; operation arguments cannot override owner, tenant, dataset, store path, or capability profile.

The parent process and adapter bridge remain trusted components. This protocol is intended to contain model-controlled arguments and adapter mistakes, not a fully compromised Alice process or host. The local worker IPC channel must remain private to the owning session.

## 3. Request envelope

The target request is a versioned discriminated operation, not an integer opcode plus arbitrary engine arguments:

```text
WorkerRequest {
  protocol_version: integer
  request_id: opaque correlation id
  operation: allowlisted operation name
  arguments: operation-specific object
}
```

The worker session binds the authorization context at open. Per-operation envelopes do not repeat mutable identity fields. Unknown protocol versions, operation names, fields, enum values, excessive sizes, malformed IDs, and unexpected fields fail closed.

Responses use a typed result or a stable error envelope. Native engine exceptions must be mapped without leaking filesystem paths, credentials, or unbounded engine internals.

No operation accepts:
- Cypher/SQL/Lance filter expression strings;
- arbitrary query fragments or function names;
- arbitrary table/database names after context binding;
- caller-supplied owner/tenant/dataset overrides;
- arbitrary filesystem paths;
- arbitrary engine builder method chains.

## 4. Ladybug semantic operation families

The final operation list must cover the actual Cognee graph interface and the provenance/deletion call paths without forwarding query text. Each operation maps to a fixed reviewed query template and validates every parameter.

| Family | Required typed intents | Enforcement |
|---|---|---|
| Graph reads | node by stable ID; nodes by bounded ID set; edges by bounded endpoint/ID set; neighbors; bounded neighborhood/subgraph; graph metrics; existence checks | Bind dataset and owner scope in the fixed template; cap IDs, depth, rows and serialized bytes |
| Graph writes | create/update node; create/update edge; delete exact node; delete exact edge | Validate labels, property names/types and stable IDs; reject schema/DDL operations; require exact dataset membership |
| Provenance | list source refs for artifact; attach source ref; detach exact source ref; inspect source-run attachment | Exact dataset/document/run UUIDs; no caller-provided query; preserve other owners' refs |
| Shared artifacts | check remaining source refs; check whether relationship text is still used; reconcile NodeSet membership/tags | Deletion only after ownership checks; shared artifacts survive while any valid owner remains |
| Rollback | enumerate refs attached by one pipeline run; detach only those refs; identify completed data IDs | Exact pipeline-run UUID and dataset bound to worker; never broad dataset/run scans |
| Schema | read-only schema/catalog verification | Fixed probes only; no create/alter/drop/migration through ordinary worker |

A typed graph operation is not automatically safe merely because its name is allowlisted. Each operation needs a reviewed argument schema, explicit query template, scope predicate, maximum result bound, mutation semantics, and idempotency classification.

Graph schema creation and any required Ladybug initialization belong to an explicit dataset-provisioning capability, separate from ordinary open/recall/write. Ordinary open must continue to reject a missing or incomplete store.

## 5. LanceDB semantic operation families

The LanceDB worker will address only a collection/table provisioned for the bound dataset. Table names must come from a fixed schema manifest or an internal adapter mapping, not from model input.

| Family | Required typed intents | Enforcement |
|---|---|---|
| Reads | schema; bounded count; bounded record fetch; vector search; filtered retrieval | Worker injects dataset/tenant/owner predicates; caller supplies only typed filter values on reviewed metadata fields |
| Writes | insert/upsert a bounded batch; merge by the fixed primary key | Validate every record, vector dimension, field allowlist, stable ID and bound dataset identity; do not accept arbitrary merge keys |
| Deletes | delete exact record IDs; delete exact document/chunk IDs within the bound dataset | No raw predicate; worker constructs the predicate from validated IDs and bound scope |
| Provisioning | create the fixed collection set for one explicitly provisioned dataset | Separate capability and lifecycle; never reachable through normal recall/write |
| Schema inspection | read-only schema and table catalog | Exact expected collection names and schema fingerprint |

The current `where(predicate)` methods in both ordinary and vector search builders must be removed from the adapter-facing API. Replace them with typed filters, for example equality/inclusion filters over an explicit field enum. The worker always combines these filters with its own immutable dataset scope. No caller can express OR conditions that bypass the mandatory scope.

The current generic `delete(predicate)` must be removed. Delete-by-ID operations accept bounded UUID lists and construct the engine predicate internally. `add` and `merge_insert` must validate every row against the bound dataset and fixed primary key; a table handle alone is not sufficient.

No ordinary operation exposes table creation/drop, schema evolution, migrations, compaction, optimize, version pruning, store deletion, or `prune()`.

## 6. Provenance and shared ownership rules

- A document's v1 source key and all its v2 chunk source keys are treated as one document ownership set for deletion.
- Rollback removes only source refs newly attached by the exact pipeline run.
- If another source ref still owns a graph artifact, detach only the requested ref and preserve the artifact and corresponding vector row.
- Delete vector rows before hard-deleting the graph artifact when no source ref remains, following the reviewed Cognee order.
- Shared relationship vectors/nodes remain while any surviving edge uses the relationship text.
- NodeSet tags are reconciled after artifact deletion; deferred cleanup must be reported explicitly.
- A retry must be idempotent and must not consume refs belonging to another document, run, dataset, tenant, or owner.

The worker must return structured deletion outcomes that distinguish fully completed, partially completed/deferred, already absent, ownership conflict, and integrity failure. A generic success boolean is insufficient.

## 7. Physical dataset deletion and recovery

Physical deletion is not a normal graph/vector query operation. It is an exact-dataset lifecycle workflow coordinated by the Gateway's durable deletion-intent ledger.

Target state machine:

1. `requested`: authorize exact owner/tenant/dataset and persist intent.
2. `graph_pending`: evict only that dataset's graph engine and remove only its exact graph store and companions.
3. `vector_pending`: evict only that dataset's vector engine and remove only its exact vector store.
4. `relational_commit_pending`: commit routing/metadata removal and a tombstone only after the physical stages are reconciled.
5. `completed`: durable terminal receipt.

Each stage must be idempotent and independently inspectable. If graph removal succeeds but vector removal fails, the intent remains durable and retry resumes at vector removal; it must not silently roll back relational state and pretend the graph store still exists. Missing stores are interpreted against the intent's recorded stage and expected identity, not as permission to delete a sibling or recreate a store.

Recovery is exact-dataset only. No global enumeration/deletion, `prune_system()`, or `prune_data()` is exposed to Gateway or workers. The ledger schema and existing cleanup-intent implementation must be inspected before deciding whether a migration is needed; this design does not prescribe a new migration yet.

## 8. Stable error taxonomy

At minimum, adapters and Gateway need to distinguish:

- `NOT_PROVISIONED`: expected store/table/schema does not exist;
- `OWNERSHIP_MISMATCH`: bound context and requested artifact do not match;
- `INTEGRITY_FAILURE`: catalog, schema fingerprint, record identity, or path identity is invalid;
- `INVALID_OPERATION`: unknown operation, field, filter, or malformed argument;
- `RESOURCE_LIMIT`: query/batch/depth/row/byte cap exceeded;
- `STALE_HANDLE`: worker lifetime ended or native handle is invalid;
- `TIMEOUT_UNKNOWN_OUTCOME`: request may have reached the engine; never replay automatically;
- `PARTIAL_CLEANUP`: durable deletion intent remains resumable;
- `ENGINE_FAILURE`: bounded, sanitized native engine failure.

Errors must not be flattened into "empty result" or "collection missing" when doing so could cause implicit provisioning or unsafe fallback.

## 9. Implementation sequence and gates

1. Inspect the exact locked Cognee wheel contents and hash, plus exact installed dependency artifacts relevant to worker protocol imports. Do not infer wheel contents from the Git tag or downstream patch base.
2. Finish a method-to-operation matrix for every Cognee graph/vector interface method actually invoked by the pinned adapter, ingestion, recall, provenance deletion and rollback paths.
3. Inspect the existing cleanup-intent SQL schema and Gateway state transitions; reconcile the physical deletion state machine without weakening the contract.
4. Implement versioned typed request/response models and worker-side validators. Remove raw Ladybug query and LanceDB predicate/builder escape hatches.
5. Implement parent proxies that expose only those typed operations.
6. Add offline tests for argument rejection, scope injection, cross-dataset attempts, shared ownership, idempotency, partial deletion and timeout uncertainty. Tests are written only; user runs them on Debian.
7. Implement adapters/factories and the trusted context bridge only after the typed protocol is complete.
8. Keep Gateway runtime guards unchanged until full adapter acceptance and explicit user approval.

## 10. Current blockers and non-claims

- The installed Cognee PyPI wheel has not yet been inspected; source-tag equivalence is not proof of wheel contents.
- The exact Ladybug operation templates and LanceDB schema fields must be derived from the PyPI-attested Cognee source, existing Alice contract, and pinned engine behavior; they are not guessed in this design. The wheel archive and bundled extension hashes still need direct verification.
- No typed protocol implementation, adapter registration, factory change, runtime enablement, server/database operation, or test execution is claimed.
