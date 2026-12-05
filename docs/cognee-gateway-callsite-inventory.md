# Alice Memory Gateway: native Cognee call-site inventory

**Status:** updated 2026-12-05 after disposable Cognee 1.6.11 validation and the single-user Gateway refactor.

## 1. Active Alice memory tools

| Alice tool | Gateway operation | Cognee path |
|---|---|---|
| List datasets | `list_datasets()` | Cognee native authorized-dataset helper, scoped to Alice's one user |
| Remember | `remember(text, dataset_name)` | Public `cognee.remember()`; creates the named dataset on first use |
| Recall | `recall(query, dataset_ref, top_k)` | Cognee recall API with explicit dataset scope and bounded results |
| List items | `list_memory_items(dataset_ref, limit)` | Cognee-authorized dataset plus bounded Data metadata lookup |
| Read item | `get_memory_item(dataset_ref, data_id)` | Cognee-authorized dataset plus validated local managed-file read |
| Forget item | `forget_item(dataset_ref, data_id)` | Public `cognee.forget(data_id=..., dataset_id=..., user=...)` |
| Delete dataset | `delete_dataset(dataset_ref)` | Public `cognee.forget(dataset_id=..., user=...)` |

The model-facing memory surface is intentionally small. Alice has one personal service identity; datasets remain available as organizational scopes within that identity.

## 2. Delegation rules

- Cognee owns ingestion, graph extraction, embeddings, retrieval, source deletion, and dataset deletion.
- LadybugDB remains the graph backend; LanceDB remains the vector backend.
- Alice does not implement a second graph/vector lifecycle.
- Alice does not directly delete graph nodes, vector points, provenance evidence, search-history rows, or storage-engine files.
- Alice does not rebuild or repair derived stores as part of ordinary memory operations.
- Cognee errors are surfaced as sanitized Gateway errors. An uncertain mutation is not replayed automatically.

## 3. Correction and update semantics

The tested `remember()` path adds permanent memory. That test does not establish an upsert contract or automatic replacement of an older fact.

Until Cognee's native update semantics are independently established, Alice must treat a correction as two distinct operations:

1. Store the corrected fact with `remember()`.
2. Only after the first operation reports success, forget the obsolete source item by its exact ID.

This is not an atomic transaction. If either result is uncertain, Alice stops and reports the uncertainty rather than guessing or replaying a mutation.

## 4. Current single-user Gateway boundary

The active Gateway now resolves one trusted Cognee user from `ALICE_MEMORY_USER_ID`. It configures the local LadybugDB/LanceDB adapters and loads that exact user. Missing, inactive, mismatched, and superuser identities fail closed; Cognee's implicit default-user fallback is never used.

Dataset listing and selection use Cognee's native authorized-dataset helper with the operation's permission (`read` or `delete`). Alice no longer maintains a separate human principal, service principal, tenant selector, read-only SQL authorization connection, or parallel dataset ACL validator in the active Gateway.

Alice-specific safeguards remain limited to bounded arguments/results, fixed local storage roots and backends, exact dataset/item selectors, and safe reads of bounded local text files. The HTTP Bearer key remains an independent API authentication boundary.

Retired the former `memory_identity.py`, `memory_db.py`, and `memory_cognee.py` modules, the old SQL authorization model in `memory.py`, and their obsolete PostgreSQL privilege tests. `MemoryStorageTarget` now lives in `memory_storage.py`.

## 5. Removed from the active Gateway surface

The following custom workflows were removed from `MemoryGateway` and from the model-facing tools:

- pending-cleanup journal and automatic replay;
- custom dataset recovery/rebuild/repair;
- derived-memory clearing and manual graph/vector resets;
- replacement and merge transactions implemented as bespoke multi-step workflows;
- direct graph provenance introspection and manual edge-evidence cleanup;
- custom source-file snapshots and post-delete reconciliation;
- private Ladybug helper monkey patching.

The obsolete `memory_recovery.py`, `memory_reconciliation.py`, `memory_journal.py`, and cleanup-intent migration have been removed. Older session/recovery documents remain historical references and are not active runtime requirements.

## 6. Validation status

User-run disposable checks completed:

- native Cognee 1.6.11 import and native Ladybug/LanceDB adapter creation;
- native `remember()` and `recall()` round trip;
- native dataset `forget()`, followed by verification that the dataset row was gone and the test identity remained active;
- local bundled Ladybug JSON extension loading.

Validated by the user in the disposable environment:

- Alice's configured Cognee identity loads by exact UUID and is active/non-superuser;
- the new `remember()` path creates a dataset and stores one item under that identity;
- `recall()` retrieves the expected graph-backed fact from the scoped dataset;
- item listing and bounded local plain-text read return the stored source item;
- exact-item `forget(data_id=..., dataset_id=...)` succeeds and reports `data_remaining: false`;
- dataset deletion succeeds, and a subsequent listing confirms that the dataset is absent;
- targeted unit suite: 20 tests passed.

Observed non-fatal Cognee/Ladybug warnings during exact-item deletion: the adapter's missing `find_edge_texts_in_use` implementation causes a whole-graph read when removing edges (O(graph) memory); cleanup also reported that the source file was already gone. The deletion returned success and the subsequent dataset deletion/absence check passed.

Still not validated:

- native upsert/replacement semantics;
- interruption and partial-failure behavior, including uncertain mutation outcomes;
- physical secure erasure of deleted vector/graph storage fragments.

No tests were run by the assistant. The user runs tests locally.
