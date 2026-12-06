# Cognee 1.6.11 call-path review

 > **Historical source review — not an active implementation gate.** The Neo4j/PGVector material below records earlier candidate analysis only. Alice's selected and validated profile is PostgreSQL 17 for relational metadata, embedded LadybugDB 0.22.3 for graph storage, and embedded LanceDB 0.39.0 for vectors. The custom worker/adapter plan in this review was retired; Alice uses Cognee's native adapters. The disposable and guarded production memory checks subsequently passed. Do not use earlier Neo4j deployment targets, credential requirements, worker requirements or pending-validation statements as current configuration guidance. See [memory phase closure](memory-phase-closure.md).

**Historical status:** source inspection only when this review was authored; no runtime validation or database writes were performed as part of that source review. Subsequent runtime validation is recorded in [memory phase closure](memory-phase-closure.md).  
**Package version:** Cognee 1.6.11, as declared by the inspected source snapshot. **Source identity:** the call-path inventory below was originally inspected at commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`; this is not the official `v1.6.11` tag commit. The official tag resolves to `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`. The `f63e43e` commit message is a change to the MCP release workflow, not a database-worker or adapter release. Treat the call-path findings as evidence from that source snapshot until each relevant path is reconciled against the official tag and the actual installed PyPI wheel.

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

**Superseded historical target:** graph provider/handler `neo4j` / `neo4j_community`; vector provider/handler `pgvector` / `pgvector_shared`. This is not the current Alice target. The active source-level target is embedded Ladybug/LanceDB, as selected later in this review and enforced by the current memory identity resolver and preflight.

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

All paths below were read at source snapshot `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, whose `pyproject.toml` declares version `1.6.11`. This snapshot is the downstream patch base, not the official release tag. The source-level adapter interface audit separately inspected the official `v1.6.11` tag at `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`.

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

## Follow-up: effective database and external-side-effect inventory

This section extends the source review at the same downstream patch-base snapshot. It remains source inspection only; differences against the official release tag and the installed wheel remain to be reconciled.

### Graph-only recall is not read-only in PostgreSQL

The approved graph-only recall() call still has relational side effects:

1. cognee.api.v1.recall.recall() wraps its local execution in record_operation("recall", ...).
2. On scope exit, record_operation writes one PipelineRun row to pipeline_runs through Cognee's relational engine. The persistence error is logged and swallowed by Cognee, but the attempted write remains part of the call path.
3. The graph lane calls authorized_search(), which checks the explicit dataset's read ACL and enters the dataset context.
4. GraphCompletionRetriever uses the unified graph/vector engine. Its triplet search reads vector index collections and graph records; it is not a graph-only-storage operation.
5. The graph lane also calls log_search_history(). Unless COGNEE_LOG_SEARCH_HISTORY is explicitly disabled, Cognee inserts question and answer rows into queries and results.

Consequences:
- A fully read-only Cognee relational credential cannot complete the normal public recall() call without a failed pipeline_runs insert (even when search history is disabled).
- Set and verify COGNEE_LOG_SEARCH_HISTORY=false to prevent plaintext question/answer persistence. This does not suppress the pipeline_runs operation record.
- If the requirement is no relational writes during recall, the public recall() wrapper needs a reviewed no-operation-record path or a narrower internal invocation. Do not silently grant broad relational writes just to make the current wrapper succeed.
- If the operation record is retained, the runtime database role needs a deliberately scoped insert capability for pipeline_runs (and any related rows proven necessary); this is not a read-only role.

### External telemetry gate

Cognee's send_telemetry() sends telemetry to its hosted proxy unless TELEMETRY_DISABLED is set. The recall path and search path both emit telemetry. For Alice's local-only requirement, the explicitly selected Cognee environment file must set TELEMETRY_DISABLED=1. Alice verifies the effective value immediately after Cognee loads that file and before any Cognee operation, and fails closed if this gate is absent. Cognee documents that this also disables dltHub telemetry on dlt ingestion paths.

The adapter must not attempt to change process environment variables at request time; it only verifies the operator-provided setting.

### PostgreSQL operation matrix (source-confirmed subset)

| Path | PostgreSQL objects / operations | Notes |
|---|---|---|
| Alice identity/scope precheck | SELECT on the closed identity/tenant/dataset/ACL table allowlist | Uses Alice's separate read-only connection |
| Cognee user/dataset/ACL resolution | SELECT on Cognee identity, tenant, dataset and ACL metadata | Performed through Cognee's configured relational engine |
| GraphCompletion vector retrieval | SELECT on existing per-dataset PGVector collection tables and extension/catalog metadata | No collection DDL is needed when all collections already exist |
| Recall operation record | INSERT into pipeline_runs | Attempted by record_operation("recall") on success or failure |
| Optional search history | INSERT into queries and results | Suppressed only when COGNEE_LOG_SEARCH_HISTORY=false |
| Permanent remember | INSERT/UPDATE and other pipeline DML across Cognee data, chunk, run and metadata records | Exact write-table inventory remains in progress; do not infer a minimal grant list yet |
| PGVector ingestion | SELECT for row classification, then INSERT/UPSERT/UPDATE in collection tables | create_data_points() creates a missing collection; that fallback runs extension/table/partition/index DDL |
| PGVector first-use | CREATE EXTENSION, CREATE TABLE, CREATE TABLE PARTITION, CREATE INDEX | Must be blocked by pre-provisioned collections and a role without DDL |
| Cognee relational startup | Creates the relational schema only if it is absent | Existing schema avoids the empty-database creation path; this does not suppress other DDL |

The initial GraphCompletion retriever obtains vector-index collections from indexed DataPoint subclasses, embeds the query with the configured embedding provider, searches those vector collections, and projects relevant triplets from Neo4j. Thus a graph-only source scope still needs vector-store read access. The Alice runtime adapter now checks that the base and configured stage LLM providers use Ollama, the embedding provider uses Ollama, configured endpoints are loopback-only, and no alternate LLM fallback is configured. These checks are implemented but have not been runtime-validated.

### Graph permission and initialization findings

- Read retrieval uses Neo4j graph reads (MATCH/TRAVERSE/READ behavior) to inspect nodes and relationships.
- Permanent ingestion uses graph writes including MERGE/SET, node labels and relationships; the adapter uses APOC label creation in its write path.
- Every newly resolved Neo4j engine passes through _ensure_initialized(); Neo4jAdapter.initialize() executes CREATE CONSTRAINT IF NOT EXISTS. The normal read path therefore still reaches schema DDL before its first graph query.
- A runtime principal with schema-management privilege would permit that DDL but would violate the no-DDL runtime contract. The acceptable solution remains a reviewed no-DDL initialization/adapter path, not a wider Neo4j grant.
- Neo4j Community handler resolution can start an existing stopped per-dataset container. This lifecycle effect remains separate from graph query privileges and must be accepted or removed explicitly.

### Credential separation with the selected shared PGVector handler

The selected pgvector_shared handler documents that the shared database is Cognee's relational database and that its host, port and credentials come from the relational configuration. Its resolve_dataset_connection_info() repopulates vector connection credentials from that same relational configuration. Therefore this deployment mode does not provide an independent relational-metadata role and vector-store role merely by setting separate vector credential variables.

The PGVector adapter can use a dedicated engine for a schema-pinned store, but the selected shared handler still supplies the relational credentials to that store. A separate privilege boundary requires a reviewed handler/adapter change or a different storage topology; do not assume the current configuration supports independent credentials.

### Revised permission decisions

1. Keep Alice's identity-validation connection SELECT-only.
2. Do not call the Cognee public recall() until the team chooses between (a) a reviewed no-operation-record path and (b) a narrow, explicitly approved pipeline_runs insert.
3. Require explicit COGNEE_LOG_SEARCH_HISTORY=false and TELEMETRY_DISABLED=1 in the selected Cognee environment file; the runtime gate verifies both before any Cognee operation.
4. For graph completion, require SELECT on the existing vector collections as well as graph read access; source scope ["graph"] does not mean graph storage only.
5. For permanent remember, inventory the complete relational DML and vector upsert set before defining runtime grants. The current pgvector_shared credential coupling must be addressed in that design.
6. Keep all runtime principals unable to create schemas, extensions, collections, indexes, databases, containers or volumes.
### Permanent remember: relational write inventory (confirmed subset)

The standard plain-text remember() path is an add pipeline followed by cognify(), with automatic improve disabled by Alice's approved call shape. The source confirms these relational writes:

- add pipeline: INSERT a Data row for new content; UPDATE/merge its pipeline_status after item processing.
- Pipeline lifecycle: INSERT pipeline_runs rows at run start and completion/error; UPDATE the active row for throttled progress. A normal remember() therefore creates a remember operation record plus an add_pipeline run, and cognify creates its own run records (including the indexing run when early chunk indexing is enabled).
- Graph provenance: Neo4jAdapter implements graph metadata and source-ref support. For a fresh empty graph, mark_graph_provenance_if_empty() marks it for in-graph provenance, avoiding the relational nodes/edges rollback ledger. If the graph is non-empty but unmarked, or a backend cannot mark graph provenance, add_data_points() writes relational nodes and edges rows instead. The latter path must not be silently assumed absent on an existing or manually populated graph.
- Edge evidence: EDGE_EVIDENCE_ENABLED defaults to true. The standard chunk-to-edge evidence capture flushes rows into provenance_edge_evidence at data-item completion (or when its buffer reaches the threshold). This is a normal relational INSERT on the standard cognify path.
- The separate hash-chained provenance ledger is controlled by PROVENANCE_TRACKING and defaults off; it must remain explicitly off unless its own table/permission model is reviewed.
- Session linkage rows in pipeline_run_sessions are added only when session IDs are present; the approved permanent remember call has no session ID, so that association path is excluded.

Accordingly, the standard remember write role needs at least carefully scoped INSERT/UPDATE on Data and pipeline_runs, INSERT on provenance_edge_evidence, and the vector collection upsert permissions. If the graph does not have the expected graph-provenance marker, relational nodes/edges ledger privileges are also reached. This is still not a complete grant list: migration state, exact pipeline task behavior, and any optional configuration must be inventoried before a runtime role is designed.

### Refined read/write matrix

| Path | Confirmed PostgreSQL objects / operations |
|---|---|
| Standard remember add phase | Data: INSERT; pipeline_runs: INSERT; Data.pipeline_status: UPDATE |
| Standard remember/cognify lifecycle | pipeline_runs: INSERT at start/complete/error and UPDATE for progress; remember operation record also inserts pipeline_runs |
| Standard cognify edge evidence | provenance_edge_evidence: INSERT; enabled by default |
| Graph provenance fallback | nodes and edges: INSERT/ON CONFLICT DO NOTHING when graph metadata marker is absent or unsupported |
| Optional audit ledger | provenance ledger tables: DML only when PROVENANCE_TRACKING=true; default off |
| Optional search history | queries/results: INSERT when COGNEE_LOG_SEARCH_HISTORY is truthy; default on |
| Recall operation record | pipeline_runs: INSERT regardless of search-history setting |

Do not grant schema CREATE, extension CREATE, collection/table/index DDL, migration privileges, or broad delete privileges to make these paths work. Missing required objects must fail rather than be repaired by a request.
### Recall access timestamp write gate

The sequential retrieval path calls update_node_access_timestamps() after a non-empty retrieval. In the pinned release this is a no-op by default, but ENABLE_LAST_ACCESSED=true causes a graph projection read followed by UPDATEs of the originating Data rows' last_accessed timestamps in PostgreSQL. The Alice runtime adapter therefore requires ENABLE_LAST_ACCESSED to remain explicitly false. This keeps recall from adding another Data UPDATE requirement and prevents access patterns from being recorded as a side effect.
### Failure rollback permissions

The normal remember write contract must include the failure path, not just successful ingestion. cognify_rollback_handler() removes artifacts created by a failed pipeline run:

- On a graph-provenance-marked Neo4j graph, it calls unified.rollback_by_pipeline_run_id(), which removes unowned graph nodes/edges and corresponding vector rows for the failed run. Therefore the Neo4j runtime identity needs the required graph delete capability and the PGVector role needs DELETE on the existing collection tables, in addition to successful-ingestion upserts.
- The same graph-provenance path reads Data rows, resets Data.pipeline_status, and updates provenance_edge_evidence.pipeline_run_id for completed items retained from a partially failed run.
- On an unmarked/legacy graph, rollback reads and deletes relational nodes/edges ownership rows and then removes corresponding graph/vector artifacts. That fallback needs SELECT/INSERT/DELETE on nodes and edges and must be rejected or separately authorized if the deployment intends to avoid those legacy tables.
- Edge evidence cleanup during explicit document deletion also deletes provenance_edge_evidence rows; that is a separate user-delete lifecycle and is not part of the current remember/recall invocation.

### Candidate least-privilege PostgreSQL permissions for the standard plain-text path

This is a source-derived candidate, not an approved GRANT script. It assumes an existing authorized dataset, existing DatasetDatabase metadata, a fresh graph marked for graph provenance, search history off, last-access tracking off, PROVENANCE_TRACKING off, and the default edge-evidence feature on.

| Object | Candidate runtime privileges | Reason / boundary |
|---|---|---|
| users, principals, tenants, user_tenants, user_roles, roles, principal_capabilities, datasets, dataset_database, acls, permissions | SELECT | Resolve the fixed service identity, tenant, dataset and ACL; no provisioning or ACL changes |
| data | SELECT, INSERT, UPDATE | Ingest a new Data row, look up existing rows, and update pipeline_status; last_accessed remains disabled |
| pipeline_runs | SELECT, INSERT, UPDATE | Start/complete/error records, operation record and progress snapshots |
| provenance_edge_evidence | SELECT, INSERT, UPDATE | Default edge-evidence capture and rollback detachment of completed items |
| existing per-dataset PGVector collection tables | SELECT, INSERT, UPDATE, DELETE | Retrieval reads; ingestion upserts; failure rollback removes artifacts |
| nodes, edges | Not granted on the marked-graph path | Neo4j graph provenance avoids the legacy relational ownership ledger; fail closed if marker is absent |
| queries, results | Not granted | Search-history persistence is disabled and verified |
| optional provenance audit-ledger tables | Not granted | PROVENANCE_TRACKING is required to remain disabled |
| pipeline_run_sessions | Not granted for the approved sessionless call | No session ID is supplied; re-evaluate if session support is added |

Additional PostgreSQL requirements: USAGE on the existing dataset schema and SELECT on any extension/catalog metadata Cognee reads. No CREATE on database/schema, no CREATE EXTENSION, no table/index/partition DDL, no migration privileges, and no broad DELETE outside the existing vector collections. The runtime role must not own the schema or tables. Alice's separate identity precheck remains a distinct SELECT-only role.

This candidate still needs a final pass over every default pipeline task and the exact rollback/vector adapter SQL before any role is provisioned. The current shared PGVector handler means the same Cognee relational credential carries these metadata and vector privileges; a separate role boundary is not available in this topology without a code/topology change.
### Session and automatic-feedback isolation

Passing session_id=None to recall() is not sufficient to guarantee a sessionless read. Cognee's SessionManager resolves a missing session id to its default session. The sequential retrieval path calls prepare_session_turn_for_retrieval(); when CACHING and AUTO_FEEDBACK are enabled (both default true), this can read the default session history and run automatic feedback/query analysis before memory retrieval. A no-answer turn can also be stored in the session cache.

Alice's runtime adapter now requires both CACHING=false and AUTO_FEEDBACK=false. This disables Cognee's session-history layer and its per-turn analysis for Alice's long-term memory operations. It does not disable Cognee's graph/vector memory stores.
### Preferred recall entry point candidate: pinned authorized_search()

The pinned source exposes cognee.modules.search.methods.search.authorized_search(), which performs the explicit dataset read-ACL check and executes search_in_datasets_context() without the outer search() wrapper. Calling this internal function directly bypasses three side effects of the public recall()/search() path:

- record_operation("recall") and its pipeline_runs INSERT;
- send_telemetry() calls in search();
- log_search_history() and its queries/results INSERTs.

authorized_search() itself is not decorated with record_operation, does not send telemetry, and does not call log_search_history. It still performs the explicit read permission check through get_authorized_existing_datasets() and binds each dataset's graph/vector context. Its docstring says it must only be used while backend access control is active, which Alice already requires.

Recommended source-pinned adapter shape for recall is therefore a narrow direct call to authorized_search() with exactly one server-resolved dataset UUID, the verified Cognee service user, SearchType.GRAPH_COMPLETION, a bounded query/top_k, session_id=None, include_references=False, and no arbitrary kwargs. Alice must own all input validation and result normalization because this internal function bypasses the public recall() argument-validation layer. Pin and re-check the function signature/contract on Cognee upgrades; if the contract differs, fail closed.

This avoids the public recall() pipeline_runs write and makes the read call itself relationally read-only, subject to the no-DDL Neo4j adapter requirement and the explicit no-session/no-history/no-last-access gates. It does not make the shared Cognee process's database role read-only overall: the same process's remember path still requires DML. A truly separate read-only database principal would require a separate Cognee process/engine or another reviewed connection-isolation design.
### Viable Cognee extension points for a no-DDL / no-Docker runtime

The pinned Cognee source exposes two runtime registration hooks that can avoid forking Cognee:

1. use_graph_adapter(provider_name, AdapterClass) mutates the graph adapter registry. _create_graph_engine() checks that registry before its built-in Neo4j branch. Alice can register a subclass for provider neo4j before the first graph-engine lookup. The adapter can inherit Neo4jAdapter's graph/provenance implementation, accept the registry constructor's graph_database_port/graph_database_key/database_name kwargs, and override initialize() to run a read-only SHOW CONSTRAINTS check for the unique constraint on :__Node__(id). Missing or ambiguous constraint => fail closed. It must never call the parent initialize(), which issues CREATE CONSTRAINT.

2. use_dataset_database_handler(handler_name, HandlerClass, provider) mutates the dataset-handler registry. Alice can override the existing neo4j_community handler name with a strict resolver that decrypts the already-stored connection password but does not call ensure_running(), start/stop containers, create volumes, or delete containers. Its create_dataset() and delete_dataset() should reject requests; only an already-authorized DatasetDatabase row is accepted. If the Neo4j server is unavailable, connection/constraint verification fails rather than starting it.

Registration must happen before any Cognee dataset context or graph engine is resolved. Because the graph adapter registry is checked before the built-in provider branch, the custom adapter constructor must account for the exact registry kwargs and preserve the selected graph provider/handler identity. This is source-confirmed as an extension point, but the proposed Alice classes have not been implemented or runtime-validated.

The current neo4j_community handler is not acceptable as Alice's runtime resolver: it invokes Docker CLI/daemon operations, starts stopped containers, stops least-recently-used managed containers when the running-container ceiling is reached, creates containers/volumes during provisioning, and removes them on dataset deletion. Access to the Docker daemon is effectively host-administrative and must not be granted to Alice. A static/external Neo4j service managed outside Alice, plus the strict resolver above, is the preferred boundary.

The no-DDL adapter still needs a Neo4j principal with ordinary graph read/write/delete permissions for the remember and rollback paths, plus the narrowly required SHOW CONSTRAINTS capability. It must not receive schema-management privileges. The exact Neo4j privilege syntax and SHOW CONSTRAINTS behavior must be validated against the actual Neo4j 5 Community runtime before deployment.
The runtime adapter now also requires NEO4J_ENCRYPTION_KEY to be present and rejects the handler's insecure literal test_key fallback. This protects decryption of the per-dataset Neo4j password stored in DatasetDatabase metadata. The actual key value is never read into logs or returned in errors.
### Hard blocker: Neo4j Community cannot enforce least privilege

The configured graph handler is neo4j_community, which provisions the neo4j:5-community image and connects as the built-in neo4j user. Neo4j's official edition documentation states that Community Edition supports multi-user management but all users have full access rights; fine-grained RBAC is an Enterprise feature. Therefore Community cannot enforce the proposed split between graph read/write and schema-management privileges.

The no-DDL custom adapter and no-Docker handler described above would reduce accidental application-side DDL and Docker side effects, but they do not create a database-enforced privilege boundary on Community. The runtime adapter now rejects graph_handler=neo4j_community before importing Cognee or opening connections.

To re-enable MemoryGateway, select a graph backend/edition that supports enforceable least-privilege roles and verify its runtime identity/privileges, or keep long-term memory disabled. Do not treat the Community neo4j password as a restricted service credential.
### Local graph backend decision candidates

**Preferred security-enforced candidate: self-hosted Neo4j Enterprise.** Enterprise supports custom roles and database-scoped privileges. A candidate Alice runtime role would be limited to the one memory database and have graph MATCH/WRITE, NAME MANAGEMENT (needed because Cognee creates new labels/property names/relationship types during ingestion), and SHOW CONSTRAINT. It would not receive CREATE/DROP CONSTRAINT, INDEX MANAGEMENT, database/user/role management or DBMS privileges. The no-DDL adapter would verify the pre-created uniqueness constraint. Exact Cypher grants and the edition/runtime must be validated before provisioning. This remains local/self-hosted; it does not require Neo4j Aura or another cloud service.

**Alternative if Enterprise is not acceptable: embedded Ladybug/Kuzu.** Cognee's Ladybug handler stores a per-dataset local database file and avoids the Docker daemon and network graph server. However it has no database-user RBAC; the trust boundary becomes the Alice OS service account and file permissions. Its adapter creates Node, EDGE and GraphMetadata tables during connection initialization, and its JSON extension helper can fall back to downloading an extension if the matching bundled binary is unavailable. A local-only deployment would need to verify the exact extension binary is bundled and accept that the Alice process itself has full file/database access. This is not equivalent to server-enforced least privilege.

**Not selected yet: PostgresDemo graph adapter.** Cognee's source labels PostgreSQL-as-graph as a demo/not production-ready backend. It should not be adopted merely to reuse PostgreSQL roles without a separate correctness/performance/security review.

Decision rule: keep memory disabled unless either (a) a self-hosted graph backend enforces the required runtime role privileges, or (b) the owner explicitly accepts OS-process/file isolation as the security boundary for a single-owner embedded graph store. Do not silently downgrade from database-enforced least privilege to process-level trust.
The current code gate rejects graph_provider=neo4j for every handler until an Alice-specific Enterprise edition check, no-DDL adapter and non-Docker dataset resolver are implemented and registered. This avoids bypass by changing only the handler string.

## Follow-up: deletion is part of autonomous personal-memory management

Pinned-source review at `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` confirms the deletion surface and distinguishes memory deletion from host administration.

### Individual memory deletion

`cognee.api.v1.datasets.datasets.delete_data(dataset_id, data_id, user=...)`:
- resolves the dataset with Cognee's `delete` ACL;
- serializes deletion with the per-dataset lock;
- removes graph nodes/edges or graph-provenance ownership for that data item;
- removes vector/index/routing artifacts and the relational Data record;
- invalidates related session entries and retires forgotten decisions;
- returns a deletion receipt and verifies that the Data row is gone.

This is a normal Alice memory operation. It must be exposed through a typed MemoryGateway method with the server-selected dataset UUID and a data ID resolved inside that dataset. No human confirmation is required.

### Emptying or deleting an Alice-owned dataset

`empty_dataset()` requires Cognee's `delete` ACL, deletes the dataset's content and associated graph state, then invokes `delete_dataset()`. `delete_dataset()` invokes the selected graph/vector dataset handlers and removes the relational dataset metadata.

Whether this remains a memory-only operation depends on the handlers:
- Neo4j Community's handler calls the Docker container manager and removes the dataset's container and named volume. This crosses into Docker daemon administration and is not acceptable inside Alice.
- PGVector shared handler drops the dataset schema with `DROP SCHEMA ... CASCADE`; the selected shared handler also uses Cognee's relational credentials. This mixes dataset lifecycle with database schema administration and broadens the runtime database credential.
- Embedded Ladybug's handler evicts the dataset graph engine and removes only the dataset's graph file and companion files under the Cognee owner-scoped database directory.
- Embedded LanceDB's handler evicts the dataset vector engine and removes only the dataset's local vector store under the same owner-scoped directory.

The embedded handlers therefore provide the clearest boundary for Alice's autonomous dataset lifecycle, provided `system_root_directory` is a dedicated Alice memory directory owned by the unprivileged Alice service account. Dataset file deletion is allowed within that directory; access outside it is not.

### Global destructive operation

`cognee.modules.data.deletion.prune_system()` explicitly documents that it has no permission checks and can delete all graph, vector, metadata and cache stores. It must never be exposed through Alice's MemoryGateway or model-facing tools. Alice's autonomy is scoped to her own authorized memory datasets, not Cognee's global maintenance surface.

### Updated ACL requirement

The previous read/write-only ACL proposal is incomplete for autonomous forgetting. The dedicated Alice service principal needs the exact `read`, `write` and `delete` dataset permissions for the memory operations above. It must not receive `share`, tenant administration or user/role/permission management capabilities. Alice's own read-only identity validator must verify that exact set before each authorized operation (or use a validated proof with a clearly bounded lifetime).

### Current free/local backend candidate

For the personal single-owner deployment, Cognee's embedded Ladybug graph handler plus embedded LanceDB vector handler are preferred candidates over Neo4j Community plus shared PGVector:
- no Neo4j Enterprise license;
- no Docker daemon/socket required by Alice;
- no graph server or vector server lifecycle;
- graph and vector dataset deletion removes only local per-dataset files;
- the local data root can be isolated by the Alice Linux service account and filesystem permissions.

Ladybug's JSON extension helper has a remote-install fallback. A local-only implementation must ensure the matching extension binary is already bundled/installed and block or replace that fallback so no memory request downloads code. The Ladybug adapter also initializes its local graph schema on opening a dataset; that is acceptable as memory-store initialization inside Alice's dedicated data directory, not PostgreSQL/host administration.

PostgreSQL remains the Cognee relational metadata store candidate. Its schema and Cognee migrations are operator-provisioned. The runtime role may perform only the table DML needed for Alice's own memory/identity/dataset/ACL records and must not have database/role administration or global DDL. The exact DML grant matrix remains to be completed against all default Cognee paths before role changes.

**Decision status:** confirmed: Alice will not use Neo4j or PGVector. The selected source-level target is embedded Ladybug/LanceDB with PostgreSQL relational metadata. This is a design/configuration decision, not a host provisioning or runtime-validation result. No host state, credentials, roles, datasets or files were modified.


## Follow-up: current 1.6.11 memory lifecycle API and operational effects

The owner has clarified that Cognee is Alice's own memory. Alice is allowed to create, read, update, organize and delete her own memories and Alice-owned datasets without asking for approval. Approval is reserved for host/server administration. This supersedes earlier recommendations in this review to require approval for dataset deletion or to avoid autonomous forgetting.

### Public API and deletion semantics

The pinned source contains `cognee.api.v1.forget.forget()`, the unified deletion API replacing older separate delete/prune/empty-dataset patterns:
- `forget(data_id=..., dataset_id=..., user=service_user)` removes one item from the selected dataset.
- `forget(dataset_id=..., user=service_user)` removes the selected dataset and its graph/vector stores.
- `forget(dataset_id=..., memory_only=True, user=service_user)` removes graph/vector memory while preserving raw data and Data records for reprocessing; this is not full forgetting.
- `forget(everything=True)` spans every dataset the Cognee user may delete and has a much broader scope. Do not expose it in Alice's gateway; enumerate and target only server-allowlisted Alice dataset UUIDs instead.

The function calls `setup()`, enters `record_operation("forget")`, and emits telemetry through `send_telemetry()`. Cognee's `send_telemetry()` returns immediately when `TELEMETRY_DISABLED` is set. Alice's local process must set this explicitly. `record_operation()` is a relational write and must be included in the runtime PostgreSQL DML inventory.

Cognee's own forget documentation explicitly warns that deletion is logical, not guaranteed byte-level erasure: LanceDB's append-only fragments may retain deleted rows until compaction, and the embedded graph file has no user-facing compaction/vacuum. Alice can autonomously forget information from her active memory, but must not claim forensic physical erasure. A separate storage-rebuild/secure-erasure workflow can be designed later if needed; it is not a normal memory operation.

### Dataset ACL

The deletion paths require Cognee's `delete` dataset permission. The earlier exact `read`/`write` ACL design is insufficient. The Alice service principal's ACL should be exactly `read`, `write`, `delete` on its own personal dataset(s), with no `share` permission or tenant/user/role administration. Current Alice validator and bootstrap contract still encode the earlier ACL and must be revised before implementation. The Cognee user is always passed explicitly; never rely on default-user resolution.

### Embedded graph/vector handlers

At the pinned commit, `LadybugDatasetDatabaseHandler.create_dataset()` records a per-dataset `.lbug` file and `delete_dataset()` evicts cached graph engines then removes that dataset file and its `.lock`/`.wal` companions. `LanceDBDatasetDatabaseHandler.create_dataset()` records a per-dataset `.lance.db` path below `system_root_directory/databases/<owner_id>`; deletion evicts cached vector engines then removes that dataset store.

These are ordinary per-dataset local-file operations and do not call Docker or a remote graph/vector server. They are compatible with Alice's autonomous memory lifecycle when the root is dedicated to Alice and the process runs as a non-root service account with no access outside that root. File deletion within this boundary is memory management, not host administration.

### Local-only extension and migration gates

Ladybug initialization calls the shared JSON extension loader. The pinned Cognee source has a by-name/bundled-binary/remote-install fallback ladder. The upstream README states Linux wheels dynamically load JSON and that bundled binaries are not committed to Git; they are fetched during the release build. Alice must verify the exact compatible binary is present in the installed wheel and replace/disable the network fallback. If absent, initialization must fail closed. Never guess a binary version because an ABI mismatch can crash the process.

The Cognee migration orchestrator documents that `ENABLE_AUTO_MIGRATIONS=false` disables automatic relational Alembic and graph/vector script migrations. `remember()` and `cognify()` invoke the migration gate; the operator must provision the compatible schema and storage version first. This flag is not a substitute for inspecting other setup/DDL paths.

### Current source-level direction

For a free, local, single-owner Alice, the preferred candidate is:
- Cognee 1.6.11;
- Ladybug embedded graph store;
- LanceDB embedded vector store;
- PostgreSQL for Cognee relational metadata/identity/ACL/operation records;
- Ollama for LLM and embeddings.

This replaces the earlier Enterprise Neo4j candidate. The Ladybug/LanceDB target is selected in source configuration but is not yet host-validated. The process/file boundary replaces database-user RBAC for graph/vector stores: the Alice service account owns its dedicated memory root, has no Docker socket or sudo, and cannot access unrelated host files. PostgreSQL remains separately protected with a restricted runtime identity.

The exact relational table DML matrix is still open. It must include all ordinary ingestion, cognify, provenance, operation-ledger, forget and rollback paths, and exclude global DDL, migrations, role/tenant administration and unrelated schemas. No PostgreSQL grant changes should be made until that inventory is complete.


## PostgreSQL table-level DML inventory (partial, source review only)

At pinned commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, the ORM model definitions and call-site searches identify the following likely runtime table surface. This is not yet a complete permission proof and must not be converted directly into GRANT statements.

### Core content and lifecycle
- `data`: ingestion creates/merges rows; pipeline processing updates status/metadata; forgetting deletes the scoped item.
- `datasets`: lookup/ownership checks; INSERT/UPDATE for dataset creation/rename/config lifecycle; DELETE for Alice-owned dataset deletion.
- `dataset_database`: SELECT existing provider/handler metadata; INSERT on store metadata creation; DELETE with dataset teardown. Treat URLs, keys and connection metadata as sensitive.
- `acls`: SELECT for authorization; INSERT/DELETE when granting/removing the service user's permissions on an Alice-owned dataset. No share grants or unrelated principal/dataset changes.
- `permissions`: SELECT permission names/IDs; no runtime mutation. Seed through operator bootstrap.
- `principals`, `users`, `tenants`, `user_tenants`, `user_roles`, `roles`, `principal_capabilities`: SELECT for service identity and privilege checks; no ordinary memory-path writes.

### Execution and provenance
- `pipeline_runs`: operation ledger writes through `record_operation()` and pipeline run lifecycle; INSERT/UPDATE are required for enabled operations. Keep this table scoped to Alice's Cognee database.
- `provenance_edge_evidence`: append persistence uses INSERT; cleanup/rollback behavior still needs exact call-path tracing.
- `dataset_configurations`: only needed for per-dataset graph schema/custom prompt mutations; prefer immutable operator-managed configuration in v0.1.
- `pipeline_run_sessions`: session association writes only if session-bound operation APIs are enabled; initial gateway calls should not supply a session.
- `pipeline_run_shards` and `pipeline_run_shard_items`: distributed/background worker coordination; avoid this path for initial synchronous v0.1 memory operations unless explicitly required.

The model source confirms these table names and fields. The ingestion source shows Data-row merge/insert and status bookkeeping; `run_sessions.py` writes PipelineRun and optional PipelineRunSession rows; `record_operation()` stores operation ledger entries in PipelineRun; provenance persistence appends ProvenanceEdgeEvidence rows.

### Permission boundary

The intended runtime account is a dedicated non-admin role connected only to a dedicated Alice Cognee metadata database/schema. It must have no database/schema creation, role administration, extension installation, ownership, superuser, replication, bypass-RLS, role memberships or migration privileges. Operator bootstrap owns schema/extension/migration changes.

Identity and permission reference tables should be SELECT-only. Memory content and operation tables receive only the DML actually needed by enabled code paths. Dataset and ACL lifecycle DML may be required if Alice is to autonomously create/delete her own datasets; if enabled, that runtime database must contain only Alice's Cognee scope. Table-level DML grants alone do not provide row-level dataset isolation.

### Why exact GRANTs remain blocked

- The complete remember/cognify/improve task graph and all rollback paths have not yet been traced.
- Provenance evidence enablement and cleanup requirements are not fully settled.
- Dataset creation/deletion call sites and ACL writes need end-to-end confirmation.
- Session and distributed shard paths must be either disabled by contract or included in the DML inventory.
- The installed Cognee schema/migration head must be compared to the pinned model before any privilege plan is finalized.

No grant changes or database actions have been performed.


## Follow-up: remember/forget workflow refinements and missing relational tables

Pinned documentation and source references clarify that the default non-session `remember()` workflow is `add()` → `cognify()` → optional `improve()`. Setting `self_improvement=False` skips only the final improve orchestrator; it does not skip ingestion, chunking, graph extraction or vector embedding. Thus Alice's normal memory creation still exercises both the relational Data lifecycle and embedded graph/vector stores.

The pinned Cognee docs state `EDGE_EVIDENCE_ENABLED=true` by default. The ordinary extraction path therefore persists edge-to-chunk evidence in `provenance_edge_evidence`. Its cleanup helper deletes evidence by dataset and optional data ID. Include INSERT and scoped DELETE in the normal runtime matrix; do not classify it as an optional write unless Alice explicitly disables the feature and verifies that setting at startup.

The unified `forget()` path adds a further dependency:
- Item-level forget deletes the selected Data row, removes graph/vector/routing state, deletes its evidence rows, and resets processing status where applicable.
- Dataset-level forget purges search-history rows for that dataset before removing the dataset and its stores.
- Search-history ORM tables are `queries` and `results`. When `COGNEE_LOG_SEARCH_HISTORY=false`, normal recall/search history INSERTs are disabled, but dataset deletion can still DELETE existing history rows.

Add `queries` and `results` to the potential dataset-delete DML inventory. They do not need INSERT/UPDATE grants for the initial configuration if search history remains disabled. Item-level forgetting does not purge dataset history.

Dataset-level forgetting also attempts session cleanup. Keep the initial API sessionless, never pass session IDs, and never expose `forget(everything=True)`. Before enabling dataset deletion, verify the session manager configuration and confirm that cleanup cannot require a remote cache or touch unrelated sessions.

This closes another gap in the earlier partial matrix; the full exact GRANT plan remains blocked on tracing the complete task graph, rollback and installed schema.


## Cognify default pipeline and rollback — source trace

At the pinned release, `cognify()` is not a single graph write. The default per-dataset flow is:

1. `indexing_pipeline`: classify source Data rows, chunk documents, write document/chunk graph nodes and embed chunk text.
2. `cognify_pipeline`: classify/chunk again, identify already-indexed chunks, extract entities and relationships, summarize chunks, then write graph/vector data points and edge evidence.
3. Reconcile document-structure relationships and compact the vector store after the dataset chain.

The indexing and cognify stages are separate pipeline runs, each with its own operation rows and rollback boundary. The final graph write reuses chunk embeddings produced by indexing where available. Graph/vector mutations are performed against the selected graph/vector stores; for the intended Ladybug/LanceDB route they are local embedded-store operations, not PostgreSQL tables.

### Relational writes

- `data`: add/merge inserts or updates source rows; the pipeline executor stamps `pipeline_status` on successful item completion and resets it on rollback; forget deletes the scoped Data row or all rows in a dataset.
- `pipeline_runs`: each run inserts a STARTED row and a separate COMPLETED or ERRORED terminal row. Progress reads and updates the STARTED row. Both indexing and cognify therefore require SELECT, INSERT and UPDATE.
- `provenance_edge_evidence`: default-enabled capture inserts rows. On rollback, evidence belonging to successfully completed items is retained by clearing its failed `pipeline_run_id` and refreshing `created_at` (UPDATE); forget removes evidence for deleted items/datasets (DELETE).
- `pipeline_run_sessions`: `add_run_sessions()` only inserts association rows for non-empty session IDs. With Alice's no-session contract and no ambient Cognee session context, this table should see no writes.
- `queries` and `results`: dataset-level forget deletes history rows for the deleted dataset. Keep search history logging disabled, so there should be no normal INSERTs; DELETE remains part of the public dataset-forget cleanup path.

### Rollback backend distinction

The pinned rollback handler has a graph-provenance branch and a legacy relational Node/Edge ledger branch. With a graph adapter that supports provenance deletion and stores provenance in the graph (the intended Ladybug path), Cognee reads source refs from the graph, deletes only artifacts owned by the failed run through the unified graph/vector boundary, resets `Data.pipeline_status`, and updates retained edge-evidence rows in PostgreSQL. The relational `nodes`/`edges` fallback is not the default grant surface for this selected path; verify the exact installed Ladybug adapter advertises and uses graph-provenance deletion before excluding it from runtime permissions.

The indexing run has its own rollback. A failure in entity extraction can leave the successfully indexed chunks searchable; rollback removes only artifacts owned by the failed run. This is important for recovery and argues against granting the runtime a broad dataset-reset mechanism.

### Configuration consequences

- Default edge evidence is enabled (`EDGE_EVIDENCE_ENABLED=true)); it requires relational INSERT, UPDATE and DELETE.
- The separate audit provenance ledger is opt-in (`PROVENANCE_TRACKING=false` by default). Keep it disabled in v0.1 to avoid an additional write surface unless explicitly needed.
- Keep search-history logging disabled. Dataset deletion still performs cleanup DELETEs.
- Do not pass session IDs or rely on ambient session context; this removes pipeline-session association writes from the intended path.
- Do not expose arbitrary custom pipelines, DLT, code graph, arbitrary extractor/ontology/chunker options, distributed execution or background processing.
- Keep Cognee/Alembic migrations and schema/extension/index/constraint DDL operator-controlled.

No database privileges were changed. The exact runtime grant plan remains blocked until we compare the installed schema and verify the selected Ladybug/LanceDB adapter's capabilities and initialization path.



## Embedded Ladybug/LanceDB adapter and filesystem boundary — source trace

This section is based on Cognee 1.6.11 at pinned upstream commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. It is a source review, not a runtime validation.

### Ladybug graph adapter

- `LadybugAdapter` implements graph-provenance metadata and lookup methods: it creates/uses a dedicated `GraphMetadata` table, stores the delete-mode/provenance-version markers, and exposes source-ref lookups plus node/edge delete evidence. The unified engine supports graph-provenance deletion when both graph and vector engines are present. The marker must be present and match; an unmarked/older graph follows the legacy path. Keep the runtime startup/preflight check strict and fail closed if marker/capability checks fail.
- Opening a local database creates/ensures `Node`, `EDGE` and `GraphMetadata` tables. These are local graph-file schema operations, not PostgreSQL DDL. Ladybug also runs an initialization path for its JSON extension.
- The JSON extension loader tries (1) load by name, (2) the exact engine-requested binary bundled in `cognee_db_workers/ladybug_extensions`, and (3) remote `INSTALL JSON`. Cognee's own README says binaries are not committed to git and are fetched during packaging. Therefore a normal Linux install may still attempt network access at runtime if the matching bundled binary is absent or cannot load. Alice must verify the exact extension binary is present and compatible before startup, and must replace/disable the remote fallback so missing/incompatible artifacts fail closed. Never guess or hand-place a binary version.
- Initialization can perform recovery mutations: on a WAL-related open error it removes the `.wal` file and retries; other runtime errors can invoke Ladybug migration into a replacement database and retry. These are operations on Alice's own memory files, not server administration, so they may run autonomously inside the dedicated, canonical memory root without asking the user. They must be observable in logs and covered by backups/recovery planning; path authorization remains mandatory. A Cognee package upgrade itself remains operator-controlled. If recovery cannot complete safely, fail closed and report the memory backend unavailable rather than reaching outside the memory root.
- Dataset deletion evicts cached graph engines before removing the dataset file through Cognee's file-storage abstraction. The graph handler builds its storage root from `SYSTEM_ROOT_DIRECTORY/databases/<owner UUID>`; the file abstraction canonicalizes paths and blocks traversal/symlink escapes relative to that root.

### LanceDB vector adapter

- `LanceDBDatasetDatabaseHandler` derives the local store as `SYSTEM_ROOT_DIRECTORY/databases/<owner UUID>/<dataset UUID>.lance.db`. Dataset deletion evicts cached vector engines and removes that store through the file-storage abstraction.
- `create_data_points()` automatically creates a missing collection. On recognized schema-drift errors it invokes an in-place schema evolution routine and retries the write. These mutations are confined to the connected LanceDB store when its URL has been validated; they do not require PostgreSQL schema/role administration.
- The normal cognify completion path invokes bounded vector compaction. It rewrites fragments and prunes old versions in the local LanceDB store; no background compactor is started by this method. This is an expected local-storage maintenance operation, but must be included in disk-space and interruption/recovery planning.
- The adapter's broad `prune()` method deletes all rows, drops every collection and removes the local store. It is not a normal per-memory operation and must never be exposed through MemoryGateway or model-callable tools.
- Dataset deletion uses `dirname(dataset_database.vector_database_url)` as the file-storage root, then removes `vector_database_name`. The file-storage helper blocks traversal only relative to the root it is given; it does not prove that this root is Alice's configured memory directory. Consequently Alice must independently validate the stored vector URL and name against the exact canonical expected path under its dedicated system root (owner UUID and dataset UUID), reject absolute/remote/unexpected URLs and symlink escapes, and only then call Cognee deletion. The same canonical-path check is required before opening a graph/vector store.

### Filesystem and process boundary

- Set explicit absolute `SYSTEM_ROOT_DIRECTORY` (and review `DATA_ROOT_DIRECTORY`, cache, logs and repos roots separately). Do not rely on Cognee's defaults under the process home directory.
- The Alice service account should own only its dedicated memory root and have no sudo, Docker socket, or write access to unrelated service/configuration directories. PostgreSQL remains a separate least-privilege boundary.
- Canonicalize every server-resolved dataset path and require exact expected owner/dataset-derived paths before open, delete, migration or compaction. Validate both the configured root and the final path; do not trust a database URL/name merely because it came from Cognee metadata.
- Keep Cognee's global `prune()`, global cleanup, arbitrary path APIs, remote storage URLs, code/repository ingestion and user-selected storage/provider configuration out of the gateway.
- Alice may freely manage her own memory data and dataset lifecycle under the previously approved personal-memory policy. The restriction here is not human confirmation for ordinary memory deletion; it is preventing a malformed or tampered storage target from redirecting those operations outside Alice's dedicated memory boundary.

### Remaining gates

1. Verify the installed wheel contains the exact Ladybug JSON extension binary requested by its native engine, and ensure runtime cannot fall back to remote installation.
2. Ensure Ladybug WAL repair and graph-file migration remain confined to the authorized Alice memory path, are logged and recoverable; do not add human confirmation for these own-memory operations.
3. Validate graph-provenance marker/capability on the actual opened Ladybug database and verify rollback routes through graph provenance.
4. Validate canonical graph/vector URLs against the dedicated root before any Cognee open/delete call.
5. Confirm the actual LanceDB schema-evolution and compaction behavior on the installed versions, including interruption/recovery and storage growth.
6. Only after these gates, complete the PostgreSQL DML matrix and runtime identity/ACL implementation. No database grants, provider settings, filesystem paths or server services are changed by this source review.



### Text ingestion must be explicitly literal

The pinned `remember()` signature accepts Cognee's `DataItem`. Its `literal_text=True` flag is specifically documented to prevent a string from being interpreted as an HTTP(S) URL, S3 path or local filesystem path. Plain strings can pass through source/path screening and, in a local SDK call, Cognee may admit local paths by default.

Therefore MemoryGateway must wrap every model/user-authored memory string as `DataItem(data=bounded_text, literal_text=True)` before calling `remember()`. Do not pass raw text strings directly. This prevents content that happens to resemble a URL or existing filename from triggering network fetches or local file reads. The initial call remains pinned to the trusted dataset UUID and service User, with `session_id=None`, `run_in_background=False`, and `self_improvement=False`; do not pass caller-controlled `RememberKwargs`, custom loaders, content types or pipeline options.

The content-file copy is stored below Cognee's separate `DATA_ROOT_DIRECTORY`, but the pinned 1.6.11 storage adapter does not append an owner or tenant directory. Literal text uses a deterministic `text_<md5>.txt` key directly below that root; non-text payloads use a content-hash subdirectory. This is a deployment-wide shared file namespace, so Alice must validate each Data row's locations and use Cognee's global reference-count/claim cleanup rather than assume per-tenant physical partitioning. The root must be explicitly configured as a dedicated Alice-owned directory and included in backup, quota and deletion planning.



### Dataset/item forget and session-cache cleanup — narrowed

The scoped `forget(dataset_id=...)` and item-level deletion paths call session invalidation helpers. Those helpers obtain `SessionManager` and immediately return without cache I/O when `session_manager.is_available` is false. In the pinned source, `get_cache_engine()` returns `None` only when **both** `CACHING=false` and `USAGE_LOGGING=false`; either flag being true constructs the configured cache backend (Redis, SQLite/Turso/PostgreSQL or Tapes).

Therefore the v0.1 process must explicitly set and verify both `CACHING=false` and `USAGE_LOGGING=false`. With both off, dataset/item session invalidation is a no-op and does not connect to an external cache. Keep all Cognee session IDs absent and never expose `forget(everything=True)`; that global operation has broader dataset/session semantics even though the disabled cache currently yields no sessions. The scoped dataset/item forget calls remain allowed under Alice's own-memory policy.

### Adapter revalidation: provenance capability and extension side effects

A focused re-read of the pinned adapter implementations sharpens the earlier filesystem review:

- `UnifiedStoreEngine.supports_graph_provenance_delete()` is a structural check: it returns true when graph and vector capabilities/instances exist. It does **not** independently prove that the opened graph contains Cognee's graph-provenance marker or that the graph is using the expected provenance layout.
- The rollback and scoped deletion routes separately check `stores_provenance_in_graph(graph)`. Alice must verify both the actual opened adapter type/capability and the persisted marker/version before enabling item deletion or rollback. A structural `True` alone is insufficient; any mismatch or unsupported-provenance exception must fail closed rather than silently granting the legacy relational Node/Edge path.
- The Ladybug handler derives the graph file name as `<dataset UUID>.lbug` and the owner-scoped directory as `SYSTEM_ROOT_DIRECTORY/databases/<owner UUID>`. The LanceDB handler derives `<dataset UUID>.lance.db` in the same owner-scoped directory. Both handlers return metadata; the existing `DatasetDatabase` row is the mapping used later to open those stores.
- Ladybug initialization calls `install_json_extension_local()` before opening the real database. That helper may create a temporary database under the operating-system temporary directory and attempt `INSTALL JSON`; its failure is best-effort. On the live connection, `load_json_extension()` tries the by-name load, then the exact matching bundled binary, and finally `INSTALL JSON` from the remote repository. Thus disabling network fallback must cover **both** helper paths, not just the final live-connection load. The matching bundled binary must be validated at image/package build time; if absent or incompatible, initialization should stop without a remote install attempt.
- The Ladybug adapter's normal initialization creates local `Node`, `EDGE` and `GraphMetadata` tables. It can also remove a WAL after a WAL-specific open failure, or invoke its Ladybug migration path for other open failures before retrying. These are own-memory file operations, but they are not read-only. They must remain restricted to the canonical Alice memory root and be logged; a failure to prove path containment must stop initialization.
- LanceDB's `create_data_points()` creates a missing collection and can invoke payload-schema evolution after recognized schema-drift errors. These are local store writes, not PostgreSQL administration. They are acceptable only inside the dedicated Alice store, with version compatibility and recovery behavior verified. Dataset deletion first evicts cached engines and then removes the store directory; its metadata-derived path must be checked against the expected owner/dataset path before calling the handler.
- The LanceDB adapter also has a broad `prune()` operation that empties all collections and removes the store. It is not equivalent to a scoped Cognee `forget()` and must remain inaccessible to MemoryGateway.

**Implementation gate:** provide Alice with a narrowly scoped embedded-store adapter boundary that accepts only server-resolved owner/dataset UUIDs and canonical paths. It may perform normal create/upsert, scoped point deletion, rollback, compaction, and dataset deletion inside that root. It must not expose raw paths, arbitrary collection names, remote URLs, broad `prune()`, extension installation, or provider reconfiguration to the model. The Cognee JSON-extension loader must be patched or wrapped so missing bundled artifacts cause a clear fail-closed error and never invoke remote installation.

No host files, provider configuration, PostgreSQL privileges, memory stores, or runtime settings were changed. No tests or runtime validation were performed.

### Raw-file storage and scoped cleanup — source trace

The raw and derived text files form a separate storage boundary from the Ladybug/LanceDB database files:

- Cognee writes ingested payloads under `DATA_ROOT_DIRECTORY`; `SYSTEM_ROOT_DIRECTORY` is not sufficient. The default root is under Cognee's process home, so Alice must set an explicit absolute, dedicated data root just as it does for the system root.
- The standard item-level and dataset-level deletion paths eventually call `SqlAlchemyAdapter.delete_data_entity(data_id, dataset_id)`. It first resolves the exact `Data.id + dataset_id` pair, captures `raw_data_location` and `original_data_location`, deletes the relational Data row, then removes edge-evidence rows and performs reference-counted file cleanup.
- Cognee removes a managed raw/original file only when no remaining `Data` row in any dataset references that location and no in-flight stored-file claim protects it. Identical content-addressed uploads can therefore share one physical file safely. A local path or external S3 URL outside the configured Cognee data root is treated as user-owned and is not deleted.
- `LocalFileStorage` resolves the configured root and candidate path with `realpath()`, follows symlinks for containment checking, and rejects a resolved child outside the storage root. Its `remove()` and `remove_all()` use that resolver. This is a useful traversal/symlink boundary, but it is not a substitute for Alice's own canonical-root validation, filesystem ownership, and protection against concurrent path replacement (TOCTOU).
- The relational adapter's preliminary `is_managed_data_file()` test is a string containment check against the configured data-root text, not a canonical-path proof. The subsequent storage resolver blocks an escaping deletion in local mode, but Alice should still validate stored file URIs against the exact canonical data root before passing them into Cognee cleanup.
- `forget(memory_only=True)` deliberately preserves the Data row and raw files. Normal item/dataset forget deletes the Data records and attempts reference-counted cleanup. Neither mode promises forensic byte erasure; filesystem snapshots, backups, SSD remapping, and storage-engine remnants are outside Cognee's logical deletion guarantee.

**Gateway requirements:** use only `DataItem(data=bounded_text, literal_text=True)` for user/model text; keep local-path, `file://`, `s3://`, HTTP fetch, repository/code ingestion and arbitrary loader paths disabled. Set dedicated canonical `DATA_ROOT_DIRECTORY` and `SYSTEM_ROOT_DIRECTORY` beneath Alice-owned storage. Permit Cognee's scoped reference-counted cleanup only after validating both roots and the stored locations; never expose `prune_data()`, `prune_system()`, arbitrary file paths, or global storage cleanup to the model.

No runtime, host filesystem, provider, database privilege, or service configuration was changed. This remains source inspection only; no tests or runtime validation were performed.

### Final scoped-forget relational effects: ORM and foreign-key cascades

A focused re-read of the pinned ORM models and deletion implementation confirms the dataset-level teardown details:

- Item forget resolves the exact owner/tenant/dataset-scoped `Data.id`, snapshots both `raw_data_location` and `original_data_location` before deletion, and validates each path without following symlinks. Cognee commits the Data row before best-effort edge-evidence and reference-counted file cleanup. Alice verifies evidence removal for the exact item and rechecks file references across all Data rows; a zero-reference file that remains is preserved and reported as cleanup-pending rather than unlinked again. The raw-file unlink is a filesystem operation under `DATA_ROOT_DIRECTORY`, not a PostgreSQL DML grant.
- Dataset forget first removes routing/history state and the graph/vector memory. Dataset teardown then reads the dataset's `DatasetDatabase` row and its Data IDs, removes the local graph and vector stores through the selected handlers, and deletes each Data entity through the same reference-counted cleanup path.
- The `Dataset` ORM model declares `acls` and `DatasetConfiguration` relationships with `cascade="all, delete-orphan"`. Deleting the Dataset ORM object therefore deletes its ACL and configuration children through SQLAlchemy's ORM cascade.
- `DatasetDatabase.dataset_id` is a foreign key to `datasets.id` with `ondelete="CASCADE"`; deleting the Dataset row removes the corresponding storage-metadata row through the database foreign-key cascade. It is not separately deleted in the handler call.
- `Dataset.data` is explicitly a read-only/view-only relationship with no ORM delete cascade. Cognee deletes Data rows explicitly via `delete_data_entity()` before deleting the Dataset.
- The public `forget()` wrapper also writes a `pipeline_runs` operation record. Session association rows are avoided only when the call remains sessionless and both `CACHING=false` and `USAGE_LOGGING=false` are enforced.

The scoped runtime DML surface for the public forget operations therefore includes:
- Item forget: SELECT/DELETE on `data`; SELECT/DELETE on `provenance_edge_evidence`; SELECT on `data` references for file refcount; INSERT on `pipeline_runs` for the operation record (no session row when no session IDs); plus the existing pipeline/status and graph/vector cleanup effects where applicable.
- Dataset forget: the item cleanup above for each Data row; DELETE on `queries` and `results` for dataset history cleanup; DELETE on `datasets` (with ORM ACL/configuration cascades and FK cascade of `dataset_database`); and the graph/vector handler's scoped local-store deletion. Any PostgreSQL privilege plan must be checked against the installed schema's actual FK constraints and ORM migrations before use.

This closes the model/cascade portion of the source inventory, not the final GRANT design. No SQL privileges or host database state were changed.

### Shared dataset-routing store: additional local-storage boundary

The pinned Cognee source and retrieval-internals documentation show a second LanceDB store when backend access control is enabled:

- Per-dataset graph/vector engines are opened from each dataset's DatasetDatabase metadata under SYSTEM_ROOT_DIRECTORY/databases/<owner UUID>/.
- Dataset routing is deliberately different: cognee.modules.search.dataset_routing.store constructs an engine from the deployment-global vector configuration, outside the per-dataset ContextVar. With the pinned LanceDB defaults, the global URL resolves to SYSTEM_ROOT_DIRECTORY/databases/cognee.lancedb, containing the DatasetRoute_text collection.
- The route collection mirrors dataset global-context summaries. Cognee consults it only for an unscoped search with dataset_ids=None, multiple read-authorized datasets, and backend access control enabled. Alice's required explicit dataset_ids=[trusted_dataset_uuid] recall bypasses this routing lookup entirely; auto_route=False separately disables query-type routing. Alice still uses the global collection for routing writes and scoped deletion.
- Dataset/item deletion still calls remove_dataset_routes() under backend access control. That helper opens the global default store and deletes deterministic route IDs. With LanceDB, ensure_default_store() does not provision a remote database; the configured local default store is opened/created by its vector engine as needed. Thus even a single-dataset Alice deployment may touch this shared local store during forget.
- This route store is not the per-dataset <dataset UUID>.lance.db and must not be mistaken for it. It is a separate, expected path under the same system root. Alice must pin the global VECTOR_DB_URL to the exact canonical <SYSTEM_ROOT_DIRECTORY>/databases/cognee.lancedb path, validate it before every open/delete, and include its collection in backup, quota and recovery planning. Do not allow the model to select or change the global URL.
- Alice must continue passing an explicit dataset UUID to recall so retrieval never depends on global routing or reads route rows for other datasets. If the global route store cannot be validated, forget must fail closed before any destructive operation; do not silently skip routing cleanup and claim the dataset was completely forgotten.

### PostgreSQL DML matrix — refined source-level inventory

The following is the minimum operation-level matrix for the deliberately narrow v0.1 calls (remember/index+cognify, explicit-scope recall, item/dataset forget and Alice-owned dataset create/delete), at Cognee 1.6.11 pinned source. It is not a GRANT script; actual migration version, FK definitions, schema ownership and every imported task path still need final review against the installed database.

| Table | Minimum runtime privileges | Reason / boundary |
|---|---|---|
| data | SELECT, INSERT, UPDATE, DELETE | Add/dedup, source metadata, pipeline status, scoped item/dataset forget and reference counting |
| datasets | SELECT, INSERT, DELETE | Create and remove Alice-owned datasets; runtime rename/UPDATE is not exposed |
| dataset_database | SELECT, INSERT | Resolve existing metadata and insert embedded graph/vector metadata on first use; dataset FK ON DELETE CASCADE removes the row |
| acls | SELECT, INSERT, DELETE | Validate and maintain only Alice's exact read/write/delete ACL rows |
| permissions | SELECT | Resolve pre-seeded permission IDs; no runtime catalogue mutation |
| users, principals, tenants, user_tenants, user_roles, roles, principal_capabilities | SELECT | Resolve owner/service/tenant/membership and deny administrative capabilities |
| pipeline_runs | SELECT, INSERT, UPDATE | Operation recorder and pipeline start/terminal rows INSERT; progress updates the active STARTED row |
| provenance_edge_evidence | SELECT, INSERT, UPDATE, DELETE | Edge evidence write/merge, failed-run rollback detachment, and scoped data cleanup |
| queries, results | DELETE plus SELECT on dataset_id and user_id columns only | Alice verifies history-row ownership before dataset cleanup; question/answer content remains unreadable |
| dataset_configurations | SELECT, DELETE | Read immutable configuration if required; dataset deletion uses ORM delete-orphan |
| pipeline_run_sessions | None for intended path | Calls use no session IDs; both CACHING=false and USAGE_LOGGING=false remain mandatory |
| pipeline_run_shards, pipeline_run_shard_items | None | Distributed execution is excluded |
| nodes, edges | None for selected Ladybug provenance path, subject to runtime marker proof | Do not grant legacy relational graph fallback without proving it is used by the selected adapter |

Dataset creation must not call Cognee's public create_authorized_dataset(): its pinned helper grants read, write, delete **and share**, and its permission helper can attempt to insert missing permission catalogue rows. Alice must use a dedicated atomic adapter that creates the dataset and only the pre-existing read/write/delete ACL rows. The runtime role must not receive INSERT on permissions. Dataset rename and per-dataset configuration editing are not part of the initial operation surface.

PostgreSQL requires SELECT on columns whose existing values are referenced by UPDATE or DELETE. Cognee's history cleanup filters by dataset_id, and Alice additionally checks user_id attribution before allowing its broad dataset-scoped DELETE. The runtime role therefore receives only column-level SELECT on dataset_id and user_id, not table-wide SELECT or access to question/answer columns. The verifier checks those required grants and rejects every other column-level SELECT grant on the two tables.

Additional DML observations:

- record_operation() inserts one pipeline_runs row in its own transaction and swallows persistence errors. Pipeline start and terminal writers each insert rows; progress updates the newest STARTED row. Therefore pipeline UPDATE is required even though start/complete/error are append-style.
- pipeline_run_sessions is populated by the common row writer only when its normalized session-id list is non-empty. Alice's calls must explicitly remain sessionless; do not rely only on cache flags to avoid those writes.
- Item forget deletes Data and its evidence; dataset forget additionally deletes dataset history and the Dataset ORM object. ACL/configuration cleanup is via ORM cascades, and dataset_database via its FK cascade. Confirm those exact constraints in the deployed schema before applying any grants.
- DatasetRoute_text is a local LanceDB collection, not a PostgreSQL table. Its global default store must be included in Alice's filesystem authorization, but it adds no PostgreSQL DML grant.
- Table-level DML grants do not provide row isolation. The Cognee relational database/schema must be dedicated to Alice's Cognee data, or the runtime role needs independently verified row-level isolation. Trusted UUIDs and the gateway do not make broad table grants safe in a shared schema.
- Keep setup(), schema migrations, extensions, indexes, constraints, role/database management and provider reconfiguration outside the request path. ENABLE_AUTO_MIGRATIONS=false alone is not proof that every DDL path is disabled.

No grants, schema objects, database roles, providers, memory paths, or host services were changed. This is source-level analysis only; the matrix remains provisional until compared with the installed schema and full selected call graph.

### Alice-side enforcement for the shared route store

The Cognee runtime configuration verifier now checks the deployment-global vector configuration in addition to the per-dataset provider/handler tuple:

- The global vector provider must be LanceDB.
- The global vector URL must canonicalize to exactly SYSTEM_ROOT_DIRECTORY/databases/cognee.lancedb.
- A non-local URL, alternate filename, alternate directory or symlink-resolved path mismatch fails closed before any Cognee memory API is called.

This matches the pinned VectorConfig default for LanceDB and keeps the route collection under Alice's dedicated system root. Explicit dataset-scoped recall still bypasses the route collection, but scoped forget invokes its cleanup, so the path remains part of the authorized storage boundary.

The verifier change is source-only and has not been runtime-tested. The global route collection's actual existence, ownership, permissions and content have not been inspected on the host.


The exact Cognee history purge issues DELETE statements against Query.dataset_id and Result.dataset_id and commits them; it does not itself read history rows. Alice's gateway performs a separate owner-attribution check using only dataset_id and user_id before allowing that DELETE. The narrow runtime matrix therefore grants DELETE plus those two column-level SELECT privileges, never table-wide SELECT or question/answer access. Search-history logging remains disabled.

### Provenance-to-vector reconciliation source trace

The pinned Ladybug adapter exposes `find_node_source_refs_by_dataset()` and `find_edge_source_refs_by_dataset()` to return each graph artifact's source-ref keys for one dataset. Its `get_node_delete_data()` snapshots node type, indexed fields and all source-ref ownership; `get_edge_delete_data()` snapshots edge identity and provenance. Alice uses these read paths only and checks the snapshots against the source-ref maps before interpreting vector IDs.

The pinned LanceDB adapter exposes `get_collection_names()` and `get_data_point_ids()`. Its `create_data_points()` stores each point under its stringified DataPoint ID. Cognee's provenance deletion planner confirms the normal node mapping: each graph node with indexed fields is represented by its node ID in every `<node_type>_<field>` collection. The planner also documents the legacy `Triplet_text` edge ID as `generate_node_id(source_id + relationship_name + target_id)`; the current normal pipeline no longer writes that collection, so Alice treats it as optional legacy state.

The reconciliation audit is based on these exact pinned adapter contracts. It does not infer ownership from vector payload text, and it does not delete or repair any row. Unknown collections, malformed index metadata, or incomplete graph snapshots prevent a fully consistent result. Upgrading Cognee requires rechecking these source methods and ID conventions before retaining the audit as authoritative.



### Dataset lifecycle ordering and partial-failure boundaries

The pinned source at `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` was traced through `create_dataset()`, `create_authorized_dataset()`, `get_or_create_dataset_database()`, the Ladybug/LanceDB dataset handlers, and `delete_dataset()`.

**Creation findings**

- `create_dataset()` commits the Dataset row before returning. `create_authorized_dataset()` then calls `give_permission_on_dataset()` separately for each permission; each ACL helper call uses its own session and commit. The public helper therefore does not provide atomic dataset-plus-ACL creation.
- The public helper's permission tuple is `read`, `write`, `delete`, `share`. Its permission helper creates a missing Permission catalogue row, so it is incompatible with Alice's closed ACL and runtime DML contract.
- `get_or_create_dataset_database()` calls the graph handler, then the vector handler, and only afterward inserts and commits the DatasetDatabase row. In the selected handlers, Ladybug's `create_dataset()` returns deterministic metadata only; it does not create the graph database file. LanceDB's `create_dataset()` ensures the owner-level databases directory exists and returns the deterministic per-dataset URL; it does not create the vector database file. The DatasetDatabase row is therefore the durable registration of the pair, not proof that both physical stores already exist.
- If the metadata-row insert fails, the expected residue from these two handlers is at most the already-created shared owner directory. Alice must not remove that directory because it is shared by other datasets. Do not classify it as an orphan database or perform filesystem cleanup based only on the absence of one DatasetDatabase row.
- Concurrent first-use provisioning may run both handlers, but both derive the same names from the trusted dataset UUID and owner. The primary-key conflict path re-reads and returns the winning DatasetDatabase row. Alice must still serialize its own dataset lifecycle and verify the returned row's exact owner/provider/handler/names/URLs before entering Cognee context.
- The Alice creation adapter must resolve the existing `read`, `write`, and `delete` Permission rows first, fail before creating a Dataset if any are missing, and insert the Dataset and exactly those three ACL rows in one PostgreSQL transaction. It must not call `create_authorized_dataset()`, `give_permission_on_dataset()`, or create Permission rows. A uniqueness race may be reconciled only by re-reading the exact owner/tenant/name identity and verifying all three ACL rows; never broaden the lookup.

**Deletion findings**

The pinned `delete_dataset()` is a multi-phase workflow, not one atomic transaction across PostgreSQL and embedded files:

1. In its first relational session it resolves DatasetDatabase and the dataset's Data IDs.
2. It removes the dataset's route entries from Cognee's deployment-global routing store.
3. If DatasetDatabase exists, it invokes the graph handler's physical deletion, then the vector handler's physical deletion.
4. It commits the first relational session. The DatasetDatabase row itself is not explicitly deleted here.
5. It deletes each Data entity in separate calls, including the associated evidence/source-file reference-count behavior.
6. In a final relational session it deletes the Dataset ORM object. The DatasetDatabase row is removed by its dataset foreign-key cascade; ACL and dataset-configuration rows rely on ORM relationship cascades.

Consequences and required Alice behavior:

- Route cleanup failure occurs before either per-dataset store is deleted and must abort the operation. Do not skip it and report complete forgetting.
- A graph deletion followed by a vector deletion failure can leave the graph store absent, vector store present, route entries already removed, and PostgreSQL source rows plus Dataset row still present. Report a partial deletion, retain the relational source inventory, and allow a later exact-dataset retry after repeating owner/tenant/ACL/metadata/path checks.
- A failure after the first relational commit but during Data-entity deletion can leave some source rows/files removed and others present while the Dataset row remains. Reconcile the actual remaining source IDs and file references; never infer completion from the first commit or from a handler return.
- A failure during the final Dataset delete can leave the Dataset row and its ACL/configuration relations even though stores and some/all source rows have already been removed. Treat this as partial and reconcile before retrying.
- The graph and vector handlers derive filesystem targets from DatasetDatabase metadata. Alice must validate exact owner-derived canonical paths, no symlink traversal, expected per-dataset filenames, and the approved handler tuple before invoking either deletion handler. Never let untrusted metadata redirect these handlers.
- The deployment-global route store is separate from each per-dataset LanceDB file. Its exact canonical path and dataset-scoped route IDs must be validated before deletion; a failure to validate it blocks the operation before physical store removal.
- Retry is permitted only against the same already-authorized dataset and its current remaining source IDs. Re-read Dataset, DatasetDatabase, ACLs, data IDs, source paths and route prerequisites under the lifecycle lock. Never use global `prune()`, broad directory deletion, owner-root removal, or cross-dataset cleanup.
- If DatasetDatabase is absent, do not guess physical store names and do not scan/delete similarly named files. Report the missing metadata and require the separately reviewed orphan-reconciliation path; no destructive filesystem inference is permitted.
- The source-level ordering does not establish deployed FK/ORM cascade behavior. Confirm the installed schema's DatasetDatabase FK and Dataset relationships before applying grants or treating final cascades as proven.

This trace corrects an earlier risk assumption: first-use handler execution for the selected Ladybug/LanceDB pair does not eagerly create both physical databases. It does not make the workflow atomic; the deletion sequence remains explicitly partial-failure-prone and must be represented as such by MemoryGateway.


**Additional deletion boundary: Data row, evidence and source-file cleanup are separate commits.** The pinned `SQLAlchemyAdapter.delete_data_entity()` selects the exact `(Data.id, Data.dataset_id)` row, deletes and commits that Data row first, then deletes edge-evidence rows, then removes `raw_data_location` and `original_data_location` only when no remaining Data row anywhere references each managed location and no concurrent stored-file claim protects it. These later steps are not part of the Data-row transaction. Therefore:
- If edge-evidence cleanup fails after the Data commit, the source row is already absent; the dataset's original pre-delete Data-ID snapshot is needed to reconcile that exact evidence cleanup. A later pass may remove only evidence for those verified deleted IDs and the same dataset. Do not interpret absence of a Data row as proof that evidence cleanup succeeded.
- If managed-file cleanup fails after the Data commit, the location may no longer be recoverable from the Data row. The gateway must capture both location values before invoking deletion and retain them in its operation result/recovery context. It may retry removal only after rechecking all-dataset references and active stored-file claims under the approved data root. If the exact location or its ownership cannot be re-established after interruption, preserve the file and report partial; never sweep the data root for apparent orphans.
- Cognee's managed-file test is a string containment check against the configured data root, while Alice's own path validator requires canonical containment and rejects symlinks. Alice must apply its stricter validation before invoking deletion and must not rely on Cognee's weaker helper as a security boundary.
- Data IDs and both locations must be snapshotted before the first destructive call. Because the reviewed DML matrix does not include a lifecycle journal table, a process crash can lose that in-memory snapshot. In that case, use only independently reconstructable dataset-scoped evidence and current Data references; any file location that cannot be proven safe remains untouched and the result stays partial.

This means deletion success requires more than a missing Data row or missing graph/vector files: routing rows, graph/vector stores, every snapshotted Data row, associated edge evidence, managed source-file reference cleanup, and final Dataset/ACL/configuration cascades must each reach their verified terminal state.


## Pinned Ladybug/LanceDB runtime provisioning audit

Source inspected at Cognee commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` (the repository's pinned 1.6.11 source):

### Ladybug graph adapter

`cognee/infrastructure/databases/graph/ladybug/adapter.py` does not have a read-only/no-DDL initialization mode in the reviewed implementation.

- `_ensure_schema()` issues `CREATE NODE TABLE IF NOT EXISTS` for `Node`, `CREATE REL TABLE IF NOT EXISTS` for `EDGE`, and `CREATE NODE TABLE IF NOT EXISTS` for `GraphMetadata`.
- `_initialize_connection()` calls `ensure_directory_exists()` for the graph parent path.
- A WAL-related open error can cause the adapter to remove the WAL file and retry. A different open error can trigger `needs_migration()` and `ladybug_migration(... overwrite=True)` before retrying.
- The adapter calls `install_json_extension_local()` before opening the real database. In `cognee_db_workers/_kuzu_helpers.py`, if no bundled extension is present, that helper opens a temporary database and attempts `INSTALL JSON`.
- The live `load_json_extension()` helper tries `LOAD EXTENSION JSON`, then a version/platform-matched bundled extension, then remote `INSTALL JSON`. Its bundled-load failure path also falls through to remote installation.
- `get_graph_engine()` resolves a handle and invokes `_ensure_initialized()`; a newly resolved engine with `initialize()` runs initialization before the requested graph operation.

Consequently the current graph adapter can perform schema DDL, filesystem creation, WAL deletion, database migration and network-dependent extension installation as part of normal engine resolution. The separate Cognee auto-migration flag does not guard these adapter-local paths.

### LanceDB vector adapter

`cognee/infrastructure/databases/vector/lancedb/LanceDBAdapter.py` lazily calls `lancedb.connect_async(self.url, api_key=...)` when it has no connection. The ordinary `create_data_points()` path explicitly checks whether the target collection exists and calls `create_collection()` when absent; `create_collection()` invokes LanceDB's `connection.create_table(..., exist_ok=True)`.

Thus normal ingestion may create a missing collection. The local database open/create behavior of the exact pinned LanceDB library still needs a direct version-pinned test; do not assume that opening a path is non-creating. The `LanceDBDatasetDatabaseHandler.create_dataset()` also creates the owner database directory, but that belongs to dataset provisioning and must not be confused with ordinary access to an existing dataset.

### Required Alice adapter contract

Do not patch upstream behavior by setting more environment variables: the reviewed code paths are internal adapter methods and helper calls. The next implementation should introduce an Alice-owned adapter boundary with:

- A separate, explicitly invoked provisioning path for graph schema, extension and vector collections.
- Runtime graph initialization that verifies the exact `Node`, `EDGE`, and `GraphMetadata` schema and never issues CREATE statements.
- Runtime WAL and version handling that reports damaged/old stores without deleting recovery artifacts or migrating them automatically.
- A local extension preflight that resolves the exact binary requested by the installed Ladybug engine, verifies the bundled file is present and compatible, loads only that local file, and has no remote-install fallback.
- Runtime LanceDB writes that fail with an explicit missing-collection error instead of calling `create_collection()`; the provisioner alone creates approved collections.
- Canonical path, owner, dataset, lock and source-provenance checks preserved from MemoryGateway.
- Tests proving that runtime open/recall/remember cannot call schema creation, migration, WAL deletion, remote extension installation, directory creation or vector table creation when a prerequisite is absent.

A custom graph adapter may reuse reviewed upstream query and mutation methods, but it must override initialization and error recovery rather than call upstream `_initialize_connection()` or `_ensure_schema()`. A custom vector adapter must override the missing-collection write path and validate the existing database path before connecting. Exact integration points and registry lifecycle must be verified before code is written.

No host command, Cognee operation, network request from Alice, schema change, extension installation, migration or test execution was performed by this source review. The adapter design remains unimplemented and the MemoryGateway remains blocked from activation.


## Adapter registry and injection-point trace

The pinned source provides first-class registries that are checked before the built-in provider branches:

| Layer | Registry / registration function | Runtime effect |
|---|---|---|
| Graph adapter | `graph.supported_databases.supported_databases` / `use_graph_adapter(name, adapter)` | `_create_graph_engine()` selects a registered adapter before the built-in Ladybug branch |
| Vector adapter | `vector.supported_databases.supported_databases` / `use_vector_adapter(name, adapter)` | `_create_vector_engine()` selects a registered adapter before the built-in LanceDB branch |
| Dataset handler | `supported_dataset_database_handlers` / `use_dataset_database_handler(name, handler, provider)` | Dataset metadata routes graph and vector through independently registered handler keys |

Registering Alice adapters under the existing `ladybug` and `lancedb` keys should preserve persisted provider and handler names. This avoids changing the database configuration contract and avoids a fork of Cognee's engine factories. The dataset handler registry is separate from the engine registries; all three registrations must be installed before the first dataset handler lookup or graph/vector engine resolution.

The registries are mutable process-global dictionaries. The installer therefore needs strict idempotence and conflict detection: accept only the expected Alice adapter or the exact stock adapter being replaced, reject an unknown pre-existing override, and never silently overwrite another extension. The installer must run after Cognee's registry modules are loaded but before any engine/handler cache can resolve an instance. Tests must prove both startup order and that all relevant factory routes select the Alice adapters.

The current Alice gateway's `_verify_active_memory_store()` requires exact upstream type names and modules for `LadybugAdapter` and `LanceDBAdapter`. That guard must evolve with the adapter implementation: require inheritance from the exact pinned upstream base class, a versioned Alice runtime marker, and the existing explicit provenance/deletion capability set. Class-name checks alone or arbitrary duck typing are insufficient.

A registry-based subclass is the preferred integration route, but it is only an injection mechanism. It does not itself neutralize upstream side effects. The graph subclass must avoid the upstream initialization, schema creation, WAL deletion, migration and directory-creation paths; the vector subclass must reject missing collections and prove that opening a pre-existing local store cannot create a new one. Alice dataset handlers must preserve per-dataset metadata and naming while enforcing canonical paths and preventing ordinary access from creating owner directories.

No code, registry, Cognee installation, database, or runtime state was changed during this audit. No tests were executed.


## Registered factory argument audit and dataset-handler lifecycle

The adapter registries are not a drop-in interception point for the local embedded engines.

In the pinned graph factory, the registry branch receives only `graph_database_url`, database credentials, port/key, and `graph_database_name`. It omits the local `graph_file_path`, subprocess-enabled flag, and Ladybug thread/buffer/database-size settings that the built-in Ladybug branch forwards. The vector registry branch receives `url`, `api_key`, `embedding_engine`, `database_name`, and generic host/port credentials, but omits `vector_db_subprocess_enabled`; only the built-in LanceDB branch selects `LanceDBAdapter.create_subprocess()`.

Therefore a direct class registration would silently switch away from the configured subprocess mode. For graph it would also have no explicit local database path or resource limits. The handler could potentially place a canonical full path in `graph_database_url`, and a registered callable could return a subclass created by a controlled subprocess constructor, but this changes the stored connection-info contract and still needs strict path derivation, startup and worker tests. It must not be implemented by assuming the field already contains such a path.

The dataset-handler registry has a distinct lifecycle. `get_or_create_dataset_database()` invokes graph and vector `create_dataset()` when no routing row exists. The stock LanceDB handler creates the owner directory there. Its graph/vector `delete_dataset()` handlers evict cached engines and remove physical files; both include broad `remove_all()` behavior for missing primary files. The default `resolve_dataset_connection_info()` does not validate the stored paths. These are unsuitable as Alice's runtime handlers without replacement.

Alice-specific handlers must enforce all of the following:
- no owner-root or store directory creation during normal memory operations;
- exact owner/dataset path derivation and canonical containment validation on both creation metadata and every resolution;
- no path selection from an untrusted persisted filename or URL;
- deletion only through the gateway's already-authorized journaled paths, with no recursive/broad removal;
- explicit bootstrap as a separate operator-only lifecycle, not an implicit side effect of first remember/create-dataset;
- preservation of Cognee's engine cache eviction/close ordering without reusing its broad file-removal implementation.

**Integration decision:** do not install the adapters through the registries yet. Implement and test a version-pinned Alice engine factory contract that preserves subprocess isolation and supplies exact local paths and Ladybug limits. If Cognee's registry signatures cannot support that contract without repurposing untrusted metadata or changing runtime isolation, use a narrowly scoped, version-pinned integration patch at the factory boundary. The registry remains useful for handler dispatch, but it is not independently sufficient for safe graph/vector adapter injection.

No code, Cognee registry, dataset handler, database, or runtime state was changed. No tests were executed.


## Downstream engine-factory and worker design

### Chosen integration shape

The official adapter registries remain the entrypoint, but Alice registers factory callables rather than upstream classes. The pinned registry call signatures omit the local path and subprocess settings, so a narrowly scoped downstream patch is required at the graph and vector registry branches. It forwards existing Cognee arguments; it does not change database semantics or provider names.

The patch must target only Cognee commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, be applied at dependency build/deployment time, and fail closed if its expected source context differs. Runtime monkey-patching and reinterpretation of `graph_database_url` as a local file path are rejected.

### Why stock subprocess workers cannot be reused unchanged

- `cognee_db_workers.kuzu_worker._open_database()` deletes the WAL after some open errors and invokes Ladybug migration with `overwrite=True` for other errors. That is incompatible with Alice's no-implicit-repair/no-data-loss startup rule.
- The stock Kuzu worker's JSON extension loader can execute `INSTALL JSON` remotely. Its warm-up operation may create a temporary database and install JSON. Alice must load only a locally verified bundled/static extension and otherwise fail closed.
- The stock LanceDB worker's connect operation calls `lancedb.connect_async()` without a prior existing-store check. The adapter's ingestion path can create a missing collection. Alice must preflight the path in the worker and override missing-collection behavior.
- The upstream graph `create_subprocess()` creates parent directories and sends the JSON warm-up operation; it is not a safe Alice factory entrypoint.

Alice should own the worker entrypoints and the smallest required session/factory glue, while reusing the pinned protocol/proxy code only where it does not reintroduce unsafe initialization. Child workers must remain minimal and must not import the Alice application or its authorization/Gateway layers.

### Dataset provisioning boundary

Cognee's `get_or_create_dataset_database()` provisions graph/vector backing resources when a `DatasetDatabase` row is absent. This is not acceptable as an implicit side effect of model-facing recall/remember. Alice's explicit operator bootstrap creates directories, stores, schema, collections and routing rows; runtime resolution only verifies existing metadata and storage. Missing row/store is a typed fail-closed condition.

Delete remains coordinated through cache eviction/close and the MemoryGateway journal, using exact authorized paths only. Stock broad `remove_all()` deletion is not reused.

### Acceptance criteria

The implementation must test registration conflict/idempotence, factory argument forwarding, exact path validation, worker import hygiene, no directory/database/collection creation on missing resources, no WAL deletion/migration/remote extension install, normal existing-store operation, cache-close ordering, and preservation of all Gateway ownership/tenant/dataset/journal/source-attribution guards.

This is a design decision only. No adapter, worker, registry, Cognee installation, database or runtime state was changed.


## Embedded worker transition audit

The exact pinned source inspection confirms that stock subprocess mode is not safe enough to enable unchanged. The Ladybug worker can remove WAL files or invoke overwrite migrations after database-open errors; it also exposes extension installation and remote JSON extension fallback. The upstream Ladybug adapter creates parent directories and initializes graph schema even when subprocess mode is selected. LanceDB's normal ingestion path creates missing collections. These behaviors conflict with Alice's rule that ordinary memory operations must not provision or migrate storage.

A second discrepancy is present in Alice's current implementation: `verify_cognee_runtime_configuration()` rejects graph/vector subprocess mode, while the target adapter contract requires subprocess isolation. The Gateway still verifies exact upstream adapter module/type names. This is a transitional implementation state, not a reason to change the target contract or enable stock workers.

The staged worker implementation gate referenced by this historical review was not pursued. The final native Cognee implementation and its validation are recorded in [the MemoryGateway contract](memory-gateway-contract.md) and [memory phase closure](memory-phase-closure.md).
