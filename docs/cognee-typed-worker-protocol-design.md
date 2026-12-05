# Typed Cognee worker protocol design

**Status:** superseded historical design; no custom worker protocol is part of Alice's active architecture.

> Historical proposal only. Native Cognee adapters are now used directly and the worker/proxy implementation was removed after successful disposable integration checks.

## 0. Verified upstream protocol baseline

The locked Cognee wheel's PyPI publish attestation identifies the official source commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`; the release workflow checks out that source, fetches the bundled Ladybug JSON extension, runs `uv build`, and verifies the extension is present in the wheel. The wheel archive has not yet been downloaded/unpacked in this environment. The exact expected wheel URL, size and SHA-256 are encoded in [the wheel inspector](../scripts/inspect_cognee_wheel.py), which downloads to ignored `.artifacts/`, verifies the lock-pinned hash, checks ZIP integrity, confirms upstream worker entries and reports bundled extension hashes. It does not import, execute or install the wheel.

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

The exact method-to-operation mapping, interface compatibility requirements, optional capability decisions, and unsupported destructive methods are specified in [the Cognee typed adapter operation matrix](cognee-typed-adapter-operation-matrix.md). Each worker operation maps to a fixed reviewed query template and validates every parameter.

A typed graph operation is not automatically safe merely because its name is allowlisted. Each operation needs a reviewed argument schema, explicit query template, scope predicate, maximum result bound, mutation semantics, and idempotency classification.

Graph schema creation and any required Ladybug initialization belong to an explicit dataset-provisioning capability, separate from ordinary open/recall/write. Ordinary open must continue to reject a missing or incomplete store.

## 5. LanceDB semantic operation families

The LanceDB operation mapping is specified in the same [typed adapter operation matrix](cognee-typed-adapter-operation-matrix.md). Table names must come from a fixed schema manifest or an internal adapter mapping, not from model input.

The current `where(predicate)` methods in ordinary and vector search builders must be removed from the adapter-facing API. Replace them with typed filters over an explicit field enum. The worker always combines these filters with its immutable dataset scope. No caller can express OR conditions that bypass the mandatory scope.

The current generic `delete(predicate)` must be removed. Delete-by-ID operations accept bounded IDs and construct the engine predicate internally. Writes validate every row against the bound dataset and fixed primary key.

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
3. `vector_pending`: evict only that dataset's vector store.
4. `relational_commit_pending`: commit routing/metadata removal and a tombstone only after physical stages are reconciled.
5. `completed`: durable terminal receipt.

Each stage must be idempotent and independently inspectable. Recovery is exact-dataset only. No global enumeration/deletion, `prune_system()`, or `prune_data()` is exposed to Gateway or workers.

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

Errors must not be flattened into empty results or collection-missing errors when doing so could cause implicit provisioning or unsafe fallback.

## 9. Implementation sequence and gates

1. Download the exact locked Cognee wheel with `python scripts/inspect_cognee_wheel.py`; verify its SHA-256 and inspect its archive/extension hashes without importing or executing it.
2. Compare extracted worker files with the PyPI-attested official source commit and reconcile the exact engine artifacts.
3. Complete the call-site inventory for Gateway remember/recall, provenance deletion, rollback, preference updates, graph views and temporal search.
4. Inspect the existing cleanup-intent SQL schema and Gateway state transitions; reconcile the physical deletion state machine without weakening the contract.
5. Implement versioned typed request/response models and worker-side validators. Remove raw Ladybug query and LanceDB predicate/builder escape hatches.
6. Implement parent proxies that expose only those typed operations.
7. Add offline tests for argument rejection, scope injection, cross-dataset attempts, shared ownership, idempotency, partial deletion and timeout uncertainty. Tests are written only; user runs them on Debian.
8. Implement adapters/factories and the trusted context bridge only after the typed protocol is complete.
9. Only after the user validates the complete suite and disposable-store acceptance may Gateway runtime guards be reconsidered.

## 10. Current blockers and non-claims

- The exact wheel archive has not been downloaded or inspected; the new script is a reproducible acquisition/verification mechanism, not a claim that inspection has occurred.
- Exact operation templates and LanceDB schema fields must be derived from the pinned wheel, existing Alice contract, and pinned engine behavior; they are not guessed in this design.
- No typed protocol implementation, adapter registration, factory change, runtime enablement, server/database operation, package installation, or test execution is claimed.

## 11. Complexity budget and autonomy boundary

The typed protocol is a safety boundary, not a second database framework. Implementation must stay proportional to the operations Alice actually invokes.

- Do not implement the entire Cognee graph/vector interface speculatively. First derive the required method set from Alice's current Gateway call paths, then implement that smallest complete set. Optional methods remain explicitly unsupported until a real caller needs them.
- Prefer a small set of named, typed worker methods with fixed query templates over a generic operation-builder framework, plugin registry, policy language, or runtime schema engine.
- Bind the immutable owner/tenant/dataset context once when a worker session is created. Per-operation requests carry only operation-specific arguments; they cannot override the bound identity or storage paths.
- Keep checks at the correct boundary: the trusted parent resolves and authorizes identity; the worker verifies its bound context, handle and typed arguments. Do not duplicate the full authorization workflow in every method.
- Use finite limits that protect the process and storage, but avoid arbitrary low limits that prevent normal personal-memory use. A limit must have a documented resource reason and a test.
- Keep memory lifecycle authority separate from server administration. Alice may autonomously provision, reorganize, repair, and delete her own memory/datasets through exact owner-scoped lifecycle operations. These operations do not require human approval. The worker still rejects cross-owner/dataset access and broad store-wide maintenance.
- Do not introduce a separate approval capability for ordinary memory provisioning or deletion. The trusted Alice memory context is the authorization; explicit lifecycle intent is an internal correctness/recovery mechanism, not a request for user permission.

The acceptance target is therefore not maximum restriction. It is full autonomous memory management with the smallest enforceable boundary that prevents scope escape, accidental broad deletion, implicit provisioning during ordinary access, and unsafe replay after uncertain writes.
