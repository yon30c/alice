# Cognee 1.6.11 Gateway call-site inventory

**Status:** source-derived inventory of Alice's current Gateway paths. This document narrows implementation scope; it does not claim that typed workers, adapters, or runtime integration are complete.

**Reviewed Alice sources:** `alice/memory_gateway.py`, `alice/memory_recovery.py`, and `alice/memory_cognee.py` on the current memory/Gateway branch.

## 1. The actual memory operations Alice exposes

| Alice operation | Current Cognee entrypoint or path | Purpose |
|---|---|---|
| Create dataset | `get_or_create_dataset_database()` after Alice creates/verifies the private Dataset and ACL rows | Explicitly provision one owner-scoped dataset and its graph/vector stores |
| Remember | `api.v1.remember.remember()` with a literal-text `DataItem` | Ingest one text item synchronously into the selected dataset |
| Recall | `api.v1.recall.recall()` with `SearchType.GRAPH_COMPLETION`, `scope=["graph"]`, explicit dataset IDs and bounded top-k | Retrieve graph-backed memories; no automatic routing or tool connections |
| Forget one item | `datasets.delete_data()` with exact dataset ID and data ID | Delete one source item and its Cognee-managed derived artifacts |
| Clear derived memory | `_forget_dataset_memory()` for one verified dataset | Rebuild/clear derived graph and vector memory while preserving source records/files |
| Delete dataset | `modules.data.methods.delete_dataset()` after Alice's exact-dataset cleanup journal and preflight | Delete one dataset and its exact graph/vector stores; this is a lifecycle operation, not an ordinary adapter call |
| Rebuild/repair | `cognify()` through `rebuild_dataset_from_sources()` after scoped store recovery | Reconstruct derived memory from the dataset's surviving source records |
| Replace/merge items | `remember()` followed by exact `datasets.delete_data()` calls | Add replacement content, verify its ownership, then remove only selected source items |
| Recover interrupted work | Alice's cleanup-intent journal plus the corresponding exact-item or exact-dataset Cognee operation | Resume only the recorded owner/tenant/dataset operation |

The Gateway also performs relational ownership/ACL checks, source-file snapshots, search-history/evidence cleanup, routing cleanup, and lifecycle journaling. Those are not graph/vector worker operations and should not be duplicated inside the embedded workers.

## 2. What this implies for the worker/adapters

The current public Gateway surface does **not** justify implementing every optional method in Cognee's broad graph and vector interfaces.

The first adapter milestone needs only the Cognee methods exercised by the pinned entrypoints above, plus the narrow lifecycle hooks required for explicit dataset provisioning, derived-memory reset/rebuild, and exact deletion. The exact graph/vector method list must be confirmed by tracing the pinned Cognee 1.6.11 implementation behind these entrypoints and its adapter calls. The existing operation matrix is a candidate mapping, not a mandate to implement every row.

In particular:

- Remember and recall must work end-to-end through Alice's Ladybug and LanceDB adapters.
- Forget-item and replace/merge must preserve Cognee's source-provenance and shared-artifact semantics.
- Clear/rebuild and dataset deletion remain separate, exact-dataset lifecycle workflows.
- Dataset provisioning is autonomous Alice memory management. It must not require human approval, but must not happen implicitly during an ordinary open, recall, or write.
- Optional graph views, temporal search, feedback, metrics, and other interface features stay unsupported unless an actual Alice caller needs them.

## 3. Minimal security boundary

Use one trusted context per worker session: owner/service-user UUID, tenant UUID, dataset UUID, canonical owner root, exact store identity, protocol version, and session identity.

- The trusted parent resolves and authorizes the owner/dataset and supplies the context once.
- The worker checks its bound context, native handle, and typed operation arguments.
- An operation cannot override identity, storage paths, table names, or capabilities.
- Ladybug receives named operations with fixed query templates; raw Cypher is not part of the adapter-facing API.
- LanceDB receives named operations with internally constructed predicates; raw `where()` strings and generic builder chains are not part of the adapter-facing API.
- Exact-item deletion and exact-dataset lifecycle operations remain available to Alice autonomously.
- No worker exposes cross-dataset access, store-wide pruning, or automatic replay of writes with uncertain outcomes.

This is a boundary around model-controlled arguments and accidental scope mistakes, not a second authorization framework and not protection against a fully compromised Alice process or host.

## 4. Explicit non-goals for the first adapter milestone

Do not implement speculatively:

- every abstract or optional Cognee graph/vector method;
- a generic operation-builder, policy language, plugin registry, or runtime schema engine;
- model-selectable database/table names, query fragments, predicates, or paths;
- generic graph deletion, whole-store pruning, compaction, or version cleanup;
- server-administration permissions inside the memory protocol.

Do not weaken the existing Gateway owner/tenant/ACL checks or enable runtime subprocess/shared-lock mode until the minimal adapters and their lifecycle paths are complete and accepted on Debian.

## 5. Next implementation order

1. Trace the exact graph/vector calls made by the pinned Cognee 1.6.11 remember, recall, delete-data, forget-dataset, and cognify paths.
2. Mark only those methods as required in the operation matrix; leave all unrelated methods explicitly unsupported.
3. Implement the small versioned typed worker contract and bound session context.
4. Replace the raw Ladybug query and LanceDB predicate/builder escape hatches with the required named operations.
5. Implement adapters/factories and explicit memory lifecycle integration.
6. Keep Gateway runtime guards unchanged until the user validates the complete suite and disposable-store acceptance on Debian.

No tests were run and no runtime, package, server, or database state was changed for this inventory.
