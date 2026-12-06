# MemoryGateway contract

**Status:** active implementation contract; production Cognee identity is provisioned and verified; FastAPI startup validation is integrated, while service deployment and production memory operations remain inactive.
**Pinned stack:** Cognee 1.6.11, PostgreSQL relational metadata, LadybugDB 0.22.3 graph, LanceDB 0.39.0 vectors.

## Ownership and trust boundary

Cognee is Alice's memory engine. Alice does not implement a parallel graph, vector store, dataset registry, authorization database, recovery journal or worker transport.

Alice has one dedicated Cognee User for its personal memory. The identity UUID is trusted server configuration in ALICE_MEMORY_USER_ID; it is never accepted from the model, HTTP request, retrieved memory or dataset arguments. Alice's HTTP Bearer authentication remains a separate boundary.

Every Cognee memory call receives the exact User loaded by UUID. Alice never passes user=None and never calls get_default_user(). The loader rejects a missing, inactive, unverified, superuser, parented or admin-role user, and requires both the configured UUID and the reserved non-deliverable ALICE_COGNEE_USER_EMAIL to match the loaded Cognee user.

The production identity was created through Cognee's public user API and subsequently passed the read-only provisioning `--check`. Its UUID remains only in the private environment file, not in repository documentation. No production dataset has been created or exercised.

The memory authority boundary is deliberately different from server administration:

- Alice may autonomously remember, recall, organize, correct and forget its own memory items and datasets.
- Alice may not autonomously alter PostgreSQL schema/migrations, credentials, host directories, operating-system permissions, services, Docker resources or infrastructure.
- Identity provisioning is an explicit operator-only command, never a model tool or request-time side effect.

## Native Cognee configuration

The Gateway configures Cognee through its public configuration API and verifies:

- graph provider and dataset handler are both LadybugDB;
- vector provider and dataset handler are both LanceDB;
- system and data roots already exist, are absolute, safe and separate;
- embedded LadybugDB has no remote URL;
- graph/vector subprocess modes and the shared Ladybug lock are disabled.

The private Cognee environment must select PostgreSQL relational metadata, enable backend access control, disable automatic migrations, and use local Ollama endpoints. Schema migrations remain an explicit operator action. The Gateway does not create or migrate the relational schema. It must also explicitly set `TELEMETRY_DISABLED=1` and `COGNEE_LOG_SEARCH_HISTORY=false`; the native configuration gate rejects missing or enabled settings so memory operations cannot send Cognee telemetry or persist plaintext query/answer history.

## Operations exposed by MemoryGateway

| Operation | Cognee API / behavior | Alice-side boundary |
|---|---|---|
| list_datasets | Native authorized-dataset listing | Keep only datasets owned by Alice's exact Cognee user |
| remember | Public cognee.remember() | Plain text, 1–8000 characters; foreground completion; self_improvement=False; explicit user |
| recall | Public cognee.recall() | Graph completion; graph scope; explicit authorized dataset IDs; no session/cache source; top_k 1–10 |
| list_memory_items | Read source-item metadata through Cognee's relational engine | Exact authorized dataset and Alice owner ID; limit 1–100 |
| get_memory_item | Read Cognee-managed local source file | Exact owner/dataset/item; plain text only; safe path under data root; maximum 64 KiB |
| update_memory_item | Public cognee.update() | Existing owned text item only; exact data/dataset IDs; preserve Cognee status and errors |
| forget_item | Public cognee.forget(data_id=...) | Exact authorized dataset and item ID |
| delete_dataset | Public cognee.forget(dataset_id=...) | Exact Alice-owned dataset selected by UUID or unambiguous name |

The Gateway uses Cognee's native get_authorized_existing_datasets() for read, write and delete permissions. It does not duplicate Cognee's tenant/ACL schema or open a second authorization database connection. It filters returned datasets to Alice's exact owner ID.

Dataset names are validated as bounded text. UUID selectors are resolved against datasets authorized for Alice; an arbitrary UUID is never passed to Cognee as a dataset selector without first resolving it. Dataset deletion is an ordinary personal-memory operation and does not require human approval.

## Cognee lifecycle details

- remember() is used for adding new facts. It runs synchronously and disables Cognee's optional self-improvement stage. The Gateway returns `status="stored"` only after Cognee completes and Alice resolves the resulting owned dataset; the agent treats that status as confirmed success. An error is not a successful write.
- update() is used to replace an existing source item. It preserves the data ID and may report incremental, unchanged, full_rebuild or failed. A failed result is never reported as success.
- recall() currently uses Cognee's GRAPH_COMPLETION search type with graph scope and no session memory. This intentionally prioritizes graph relationships and facts.
- Cognee 1.6.11 also provides HYBRID_COMPLETION. A controlled disposable trial with Gemma 4 returned all six answers correctly across three factual and relational questions, as did GRAPH_COMPLETION. Both calls used `scope=["graph"]`, so this compared completion strategies within graph scope, not graph-only retrieval against a full vector-plus-graph search. The current Gateway remains on GRAPH_COMPLETION. No further strategy trials are planned now; both strategies remain candidates for a later combined integration if useful.
- forget() handles exact item deletion and dataset deletion. Alice does not manipulate graph or vector records directly.
- The first remember() for a dataset name lets Cognee create the dataset through its native path. Cognee 1.6.11's default new-dataset helper grants read, write, delete and share to the creator. Alice exposes no sharing or ACL mutation tools; do not add custom ACL management unless a concrete requirement or observed issue justifies it.

## Input, output and local-file safeguards

- Memory text and queries have explicit character limits.
- Retrieval counts and item-list limits are bounded. The agent distinguishes an empty successful recall from an unavailable/error result: an empty result means no relevant item was found for that query, not that all memory is empty.
- Only plain-text source items can be read or updated by the corresponding Gateway operations.
- File reads require a local file URL, a canonical path under Alice's dedicated data root, no symlink/traversal, valid UTF-8, and a 64 KiB maximum.
- Cognee exceptions are converted to bounded user-facing errors. Credentials, connection strings and raw exception text are not returned. The agent tool boundary logs the operation and exception class without logging raw backend details; a failed memory call does not fail the chat request.
- A mutation is reported successful only when Cognee returns a recognized success result. Ambiguous failures are reported; Alice does not blindly replay non-idempotent writes.

## What Alice deliberately does not implement

- no custom LadybugDB/LanceDB workers, proxies, RPC protocol or adapter factories;
- no downstream Cognee patch or runtime monkey patch;
- no parallel tenant, role, capability or ACL authorization framework;
- no custom dataset bootstrap/reconciliation planner;
- no memory journal, custom rollback/recovery engine or direct graph/vector cleanup;
- no Cognee default-user fallback;
- no Cognee user, tenant, role, capability, API-key or ACL administration through model tools;
- no server or infrastructure administration through memory tools.

## Validation status

The user completed disposable runtime checks for native Cognee remember, recall and dataset deletion; the reduced Gateway flow; item listing/reading/deletion; native incremental update; full rebuild; and controlled failure/retry boundaries. The user also ran the updated targeted unit suite after identity hardening: 24 tests passed. The final disposable Gateway runner passed on the user's Debian host with the CPU-compatible LanceDB/Pylance wheels.

These checks validate the native API integration and Gateway behavior against disposable data. The production Cognee identity has since been created and verified with the provisioning script's read-only `--check`. FastAPI lifespan now performs a read-only configuration and identity check at startup; this does not create memory data or migrations. The startup check and disposable trials do not prove production memory operations, actual service-process filesystem ownership or persistence across a production process restart.

The final disposable Gateway procedure is documented in [the guarded MemoryGateway smoke check](cognee-memory-gateway-smoke.md). Production identity provisioning is documented in [Cognee identity provisioning](cognee-identity-provisioning.md). The Gateway runtime remains inactive until the user explicitly approves production validation and activation.

## Production validation gates

Before production memory use, separately approve and perform:

1. A read-only check of the actual process identity and effective access to the configured storage roots.
2. A small, explicitly approved production-dataset write/read/update/delete check, using a dedicated disposable production dataset and removing it afterward.
3. A controlled process restart and persistence check.
4. Confirm the service process has the intended non-root identity and effective access to both configured storage roots before enabling production memory operations.

No production memory operation or Gateway activation is authorized by the identity-provisioning approval alone.
