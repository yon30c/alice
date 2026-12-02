# Cognee 1.6.11 call-path review

**Status:** source inspection completed; no runtime validation or database writes performed.  
**Upstream version:** Cognee 1.6.11, verified from `pyproject.toml` at upstream commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`.

## Findings

### Permanent memory write

The public `cognee.remember()` path for ordinary text/document inputs performs:

1. `add()`: resolves or creates the dataset and checks `write` permission; stores source data.
2. `cognify()`: chunks, extracts graph data and creates embeddings.
3. `improve()`: runs automatically by default when `self_improvement=True`.

The API accepts both `user` and `dataset_id`. The internal dataset resolver calls `get_default_user()` if user is absent. It then resolves the supplied dataset and checks write access. Thus the gateway must pass a concrete Cognee User object and the pre-approved dataset UUID on every permanent write.

**Initial policy:** call `remember(data, dataset_id=trusted_uuid, user=service_user, self_improvement=False, run_in_background=False)`. Do not accept `dataset_name`, `dataset_id`, `self_improvement`, `content_type`, `session_id`, or arbitrary kwargs from the model. The trusted gateway may supply the stable dataset name only as a consistency check, not as a selector.

Typed `MemoryEntry` inputs take a separate session/skill-run path and do not follow the ordinary add+cognify path. They are outside the initial gateway contract.

### Permanent memory read

`recall()` accepts `user`, `dataset_ids`, and `datasets`. Its graph-search path eventually calls `search()`; when backend access control is enabled, `authorized_search()` resolves the requested dataset IDs and requires `read` permission before entering per-dataset database context.

The public `search()` function also falls back to `get_default_user()` when `user` is absent. A missing identity therefore remains unsafe even on the read path.

`recall()` also has session-cache and optional additional-source behavior. Session results are not the same as dataset graph ACL reads. The gateway must not expose arbitrary `scope`, `session_id`, `tool_connections`, `code_query`, or other recall options.

**Initial policy:** use graph-only recall with an explicit single-element `dataset_ids=[trusted_uuid]`, explicit `user=service_user`, and bounded `top_k`. Do not pass a session ID. Keep session cache and external tool scopes out of the first implementation.

### Effective dataset ACL requirements

The ordinary permanent-memory call paths establish the minimum required ACLs. The source confirms that `cognify()` independently resolves its datasets through `resolve_authorized_user_datasets()`, which checks `write` access before running the indexing and graph-extraction pipelines:

| Operation | Cognee call path | Required dataset ACL |
|---|---|---|
| Store ordinary memory | `remember → add → resolve_authorized_user_datasets` | `write` |
| Process stored data | `remember → cognify` on the authorized dataset | Same write-authorized dataset context; verify runtime path before enabling |
| Retrieve graph memory | `recall → search → authorized_search` | `read` |

Do not infer that these are the only internal effects of every optional Cognee feature. In particular, automatic `improve()`, session memory, skill/code ingestion and sharing are excluded from the initial contract. Provision only `read` and `write` for the dedicated service principal after the dataset is created under a controlled provisioning path; do not grant `delete` or `share`.

### DatasetDatabase persistence and scope

The Cognee 1.6.11 `DatasetDatabase` ORM model has `dataset_id` as its primary key and stores separate graph and vector provider, handler, URL, key and JSON connection-info fields: `graph_database_provider`, `graph_dataset_database_handler`, `vector_database_provider` and `vector_dataset_database_handler` are all persisted independently. The row is one per dataset and is shared by the owner and ACL-granted users. The preflight must compare all four fields; checking only the graph pair is insufficient.

`get_or_create_dataset_database(dataset_id, owner)`:
- looks up the row by `dataset_id` alone, not by owner;
- provisions graph and vector stores if the row is missing;
- stores both handler/provider metadata and connection information in the relational row;
- handles a concurrent insert by re-reading the winning row.

This lookup is intentionally not tenant- or owner-scoped itself. The security boundary is expected to have resolved and authorized the dataset before entering database context. Alice must therefore validate dataset ownership/tenant and ACL before calling any path that can trigger database-context provisioning; never treat the DatasetDatabase row lookup as authorization.

The selected graph handler `neo4j_community` provisions one Docker container and named volume per dataset, encrypts the generated per-dataset password, auto-starts a stopped container when resolving connection information, and removes the container and volume on dataset deletion. It requires Docker access from Cognee. The selected vector handler `pgvector_shared` creates a `ds_<dataset UUID>` schema in the shared relational database and ensures the pgvector extension exists; it avoids `CREATE DATABASE` but requires schema-creation privilege. A missing DatasetDatabase row can therefore trigger both Docker/container/volume provisioning and PostgreSQL schema creation. Neither operation belongs in the read-only preflight or request-time MemoryGateway surface.

**Approved deployment target for the initial host:** graph provider/handler `neo4j` / `neo4j_community`; vector provider/handler `pgvector` / `pgvector_shared`. The read-only preflight must verify these exact pairs in environment configuration and in every selected DatasetDatabase row. No row currently exists in the empty host, so live persisted metadata cannot yet be compared.

## Gateway decisions

1. Require a trusted, loaded Cognee User object and immutable tenant/dataset context; never pass `None`.
2. Bind permanent writes to one server-configured dataset UUID. Pass `dataset_id`, not a model-selected name.
3. Explicitly disable automatic self-improvement for the initial write path.
4. Use only ordinary text/document inputs; reject typed entries, imports, skills, code, presort and session modes.
5. Require only `write` for ingestion and `read` for graph retrieval. Do not grant `delete` or `share`.
6. Force graph-only recall, one explicit dataset UUID, no session ID and no external tool scope.
7. Perform Alice-side tenant and dataset checks before Cognee calls. Cognee's DatasetDatabase lookup by UUID alone is not an authorization check.
8. Treat first-use database provisioning as an infrastructure operation requiring separate approval and controlled startup/provisioning—not as a side effect of ordinary chat requests.

## Upstream source paths

All paths below were read at commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, whose `pyproject.toml` declares version `1.6.11`.

- `cognee/api/v1/remember/remember.py`
- `cognee/api/v1/add/add.py`
- `cognee/api/v1/cognify/cognify.py`
- `cognee/api/v1/recall/recall.py`
- `cognee/api/v1/search/search.py`
- `cognee/modules/pipelines/layers/resolve_authorized_user_datasets.py`
- `cognee/modules/data/methods/get_authorized_existing_datasets.py`
- `cognee/modules/data/methods/get_dataset_ids.py`
- `cognee/modules/users/models/DatasetDatabase.py`
- `cognee/infrastructure/databases/utils/get_or_create_dataset_database.py`
- `cognee/context_global_variables.py`
- `cognee/modules/cognify/memory_pipelines.py`

## Remaining verification

Source inspection does not prove the installed host's runtime configuration, actual ACL rows, database context behavior under concurrent requests, or persistence after restart. Those require a read-only host inspection and, later, a user-approved disposable-dataset integration run. No Cognee operation, migration, test, Docker command or host change was performed for this review.
