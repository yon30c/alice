# Alice Memory Gateway: native Cognee call-site inventory

**Status:** updated 2026-12-05 after the disposable Cognee 1.6.11 smoke tests and the first Gateway simplification pass.

## 1. Active Alice memory tools

| Alice tool | Gateway operation | Cognee path |
|---|---|---|
| List datasets | `list_datasets()` | Read-only relational listing, scoped to Alice's Cognee service identity |
| Remember | `remember(text, dataset_name)` | Public `cognee.remember()`; creates the named dataset on first use |
| Recall | `recall(query, dataset_ref, top_k)` | Cognee recall API with explicit dataset scope and bounded results |
| List items | `list_memory_items(dataset_ref, limit)` | Read-only listing of Cognee Data metadata |
| Read item | `get_memory_item(dataset_ref, data_id)` | Read-only Data metadata lookup plus validated local managed-file read |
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

## 4. Alice-specific boundary retained for the next refactor

The final model is one Cognee user: Alice. The current implementation has not yet caught up with that decision.

The current Gateway still resolves separate human, tenant, and service-user identities; opens a second read-only PostgreSQL connection; and requires a distinct runtime database role. The Cognee adapter repeats PostgreSQL privilege/schema audits and service-user tenant/role checks. These are legacy dual-principal controls, not requirements of the selected single-user product model.

The next implementation pass should:

- preserve Alice's HTTP Bearer authentication exactly as it is;
- replace the human/service/tenant selector set with one trusted Cognee user ID;
- load that user explicitly through Cognee and pass it to every native memory call;
- retain Cognee's native dataset permission checks rather than recreating them in Alice;
- retain bounded inputs/results, fixed local storage configuration, and safe path checks for individual source-file reads;
- remove the separate read-only database connection and duplicate PostgreSQL privilege audit only after the new tests cover identity binding, dataset scoping, and refusal to use the default-user fallback.

The Cognee user may still have its own internal tenant association. Alice does not need to maintain a separate human Cognee principal or multi-user isolation framework.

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

Not yet validated:

- exact-item `forget(data_id=..., dataset_id=...)` through the reduced Gateway;
- the new `remember()` automatic dataset-creation path under Alice's configured non-superuser service identity;
- the reduced Gateway end-to-end against the disposable database;
- partial-failure behavior. No automatic recovery is assumed.

No tests were run by the assistant. The user runs tests locally.
