# MemoryGateway contract

**Status:** historical design record; superseded on 2026-12-05 by the single-Cognee-user and personal-memory-autonomy decisions.  
**Current target:** Cognee 1.6.11, PostgreSQL relational metadata, embedded LadybugDB graph and LanceDB vectors.

> Current contract summary: Alice is the sole Cognee user for its personal memory. Alice's HTTP Bearer authentication remains independent. Every Cognee memory call must receive Alice's explicitly loaded Cognee User object; never pass `None` or rely on Cognee's implicit default-user fallback. Cognee's native dataset authorization and public memory APIs own dataset permissions and lifecycle. Alice retains only the thin integration safeguards it actually needs: bounded tool inputs/results, fixed local LadybugDB/LanceDB configuration and storage roots, safe reads of local source files, and server-side binding to Alice's one Cognee identity. Memory and dataset changes are autonomous; host, service, credential, permission, and infrastructure administration remain separately protected.

> The sections below preserve the earlier dual-principal, tenant-isolation, read-only SQL authorization, and operator-bootstrap design for provenance only. They are not active implementation requirements and must not override the current target above.

## Purpose and trust boundary

`MemoryGateway` is the only Alice-owned boundary allowed to call Cognee for application memory. Agent code, prompts, model-facing tools and retrieved content must not receive a Cognee client, database session, Docker client, or Cognee administration API.

The gateway is an application service, not an authorization authority. It enforces Alice's own tenant/dataset scope before calling Cognee, while Cognee's ACL checks remain an additional defense.

## Identity context

Every operation receives a server-created `MemoryIdentityContext` containing the authenticated human user's UUID, expected tenant UUID, dedicated Cognee service user's UUID, allowlisted dataset UUID, and request/correlation UUID. The initial immutable contract lives in `alice/memory.py`.

The context is constructed by trusted Alice authentication code. In the current single-owner API, `require_memory_authorization()` validates the Bearer token and only then resolves the server-configured context. It must never be accepted from model-generated arguments, retrieved memory, user-editable metadata, or arbitrary HTTP fields.

Required invariants:

1. Missing, malformed, inactive, or unresolved service identity: fail closed before calling Cognee.
2. Never pass `user=None`; never invoke an API path that can fall back to Cognee's implicit default superuser.
3. Verify the service user is active, is a member of the expected tenant, and has the expected active tenant selected. Do not infer membership from `tenant_id` alone.
4. Verify the dataset exists, belongs to the expected tenant, and its persisted database handler/provider matches the configured deployment.
5. Resolve the dataset by trusted ID/reference, not by a model-supplied arbitrary dataset name.
6. Do not mutate the user's selected tenant as a side effect of an ordinary memory request. If Cognee APIs require tenant selection, isolate and serialize that state or use a reviewed explicit-tenant API; never rely on ambient mutable global state.
7. Any failed check prevents the Cognee call and produces a redacted denial audit event.

## Read-only scope validator

`alice.memory.validate_memory_scope()` is the first implemented gateway boundary. It accepts a trusted `MemoryIdentityContext`, reviewed storage target identifiers, and a caller-supplied SQLAlchemy `Connection`. It performs SELECT-only checks for active human/service users, distinct principals, tenant ownership and membership, the service user's selected tenant, absence of service administrative roles/capabilities, dataset ownership and tenant, exact service-only `read`/`write`/`delete` ACL grants, duplicate ACL rows, exact graph/vector provider-handler metadata, expected dataset filenames, and canonical embedded-store paths under separate dedicated system/data roots.

The validator does not create a connection, commit, mutate tenant selection, resolve a Cognee handler, provision storage, or call `remember()`/`recall()`. It returns only the validated opaque identifiers. The caller must supply a connection opened with a read-only database role and transaction; the validator does not create or configure database connections. Any missing or mismatched evidence raises `MemoryAuthorizationError`; no partial authorization is returned. The validator enforces the exact `read`/`write`/`delete` ACL and approved embedded Ladybug/LanceDB target. The preflight and bootstrap planner must enforce the same ACL allowlist before provisioning is considered consistent. The validator is called by `authorize_memory_scope()`, which is used by MemoryGateway's owner/dataset authorization path before Cognee operations. It is not yet wired to the HTTP chat route, and no runtime/database validation has been performed. Its SQL identifiers and selected fields have been aligned with existing read-only preflight inspection queries, but this is source-level alignment only.

`alice.memory_identity.resolve_memory_identity()` provides the server-side single-owner binding: after API authentication, it reads the UUID selectors and `ALICE_MEMORY_DATABASE_URL` from protected process environment, pins the reviewed Ladybug/LanceDB provider-handler pairs, and requires absolute, separate `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` settings. It constructs a fresh immutable context with a request UUID. `authorize_memory_scope()` opens the separate read-only connection and validates the owner, tenant, dataset, ACL and canonical storage metadata; MemoryGateway calls this path before Cognee operations. The resolver itself remains side-effect free. These checks are source-level only and have not been runtime-validated.

`alice.memory_identity.authorize_memory_scope()` now resolves the server-side identity once and combines it with the read-only scope validator, using a fresh `read_only_memory_connection()` transaction. After successful validation it returns an immutable `AuthorizedMemoryContext` containing the exact context checked, the pinned storage target and a matching authorization proof; it does not expose the database URL or connection. `alice.main.require_memory_authorization()` is the FastAPI dependency that validates the Bearer credential before calling it; it is not attached to chat and is not yet used by a memory endpoint. The helper performs no Cognee operation or provisioning.

Connection ordering is enforced at the gateway boundary: before `_memory_operation_guard()` imports Cognee's relational adapter or opens the deployment-wide advisory-lock session, it performs an owner-scope preflight through `authorize_memory_scope()` and the dedicated `ALICE_MEMORY_DATABASE_URL` read-only connection, then verifies that `ALICE_MEMORY_RUNTIME_DB_ROLE` is configured and differs from the authorization login. If either check fails, the Cognee runtime engine is never touched. After the lock is acquired, each public lifecycle operation repeats owner authorization through `_authorize_owner()`; dataset operations additionally resolve and revalidate the exact dataset scope. This second authorization is intentional because the first check is only a gate against unauthorised access to the runtime connection and may become stale while waiting for the lock.

The read-only authorization connection is never passed to Cognee. `authorize_memory_scope()` returns an `AuthorizedMemoryContext` containing the immutable identity, storage target, proof and database identity, but no URL or SQLAlchemy connection; its connection is rolled back and closed before Cognee is called. `_authorize_owner()` then invokes `load_cognee_service_user()`, which verifies the Cognee engine's database endpoint and dedicated runtime login against the authorization database identity before loading the service user through Cognee's own engine. All subsequent ORM, Cognee pipeline and advisory-lock work uses Cognee's separately configured runtime engine. The two connection roles must remain distinct.

`alice.memory_db.read_only_memory_connection()` now provides the separate connection boundary. It accepts a database URL supplied by trusted server-side configuration (it does not read environment variables), creates a fresh `NullPool` connection only when its context manager is entered, starts a server-enforced read-only transaction, applies bounded statement/lock timeouts and a fixed validated schema search path, and rejects PostgreSQL roles with elevated or effective write privileges. It also requires effective schema `USAGE` and column-level `SELECT` on the exact 11-table allowlist queried by `validate_memory_owner_scope()` and `validate_memory_scope()` (`users`, `principals`, `tenants`, `user_tenants`, `user_roles`, `roles`, `principal_capabilities`, `datasets`, `dataset_database`, `acls`, and `permissions`). Table-wide `SELECT`, unreviewed column grants and grants on other user-schema relations are rejected; the unused `data` table is not granted. The role audit rejects database `CREATE`/`TEMP`, schema `CREATE` in any user schema, table- or column-level write privileges across user schemas, sequence advancement, role memberships, database/schema/object ownership, large-object access, foreign-server/FDW use, tablespace creation, extension/language/type ownership, parameter `SET`/`ALTER SYSTEM` grants, sensitive system functions and executable user-defined routines. It requires PostgreSQL 15+ and uses the same privilege boundary as the bootstrap preflight. Missing relations, non-table relations, or missing privileges fail closed before the connection is yielded. It always rolls back and closes the connection. It does not print or log connection details. MemoryGateway invokes `authorize_memory_scope()` directly for each memory operation; the generic authenticated HTTP dependency remains reserved for a future dedicated endpoint and is not relied on as the memory tool's authorization boundary. No credentials, configuration, database, or Cognee state have been changed. This is a source-level implementation only; syntax and runtime validation remain pending.

## Initial operation surface

Only implement the smallest useful surface:

| Gateway operation | Intent | Initial policy |
|---|---|---|
| `remember` | Add bounded literal text to the one configured personal dataset | Explicit identity + tenant/dataset/path checks + bounded input |
| `recall` | Retrieve from that same dataset | Explicit identity + tenant/dataset/path checks + bounded query/results |
| `forget_item` | Forget one memory item by trusted Cognee data UUID | Alice may execute autonomously; exact dataset scope, no confirmation |
| `forget_dataset` | Forget one Alice-owned personal dataset by trusted dataset UUID | Alice may execute autonomously; exact owner/dataset scope, no confirmation |

Do not implement yet:

- dataset/user/tenant provisioning or identity/ACL administration;
- sharing, cross-tenant access or arbitrary dataset selection;
- Cognee self-improvement, background tasks or autonomous dataset creation;
- generic pass-through access to Cognee APIs.

MemoryGateway may expose the narrowly scoped public `forget()` operations after the complete deletion and rollback paths are validated. It must always pass the server-allowlisted dataset UUID and explicit service User. It must not expose `everything=True`, `prune_system()`, vector `prune()`, arbitrary paths or any unscoped global cleanup. Alice's ordinary management of her own memories and datasets does not require human confirmation.

## PostgreSQL runtime-role boundary

**Related:** [PostgreSQL role security matrix](postgres-role-security-matrix.md) — shared deny policy, extension/module-loading boundary and role-specific access scope.

Alice uses three distinct PostgreSQL login identities and must never conflate them:

- ALICE_PREFLIGHT_DATABASE_URL is the dedicated SELECT-only operator preflight connection; it is not used by runtime memory requests.
- ALICE_MEMORY_DATABASE_URL is the dedicated SELECT-only authorization connection. It validates the owner, tenant, dataset and ACL before Cognee is called.
- Cognee's own relational engine uses the separately configured ALICE_MEMORY_RUNTIME_DB_ROLE. The runtime login must be distinct from both read-only logins and must be a non-admin, non-owner login with no direct or transitive role memberships (including every predefined `pg_*` capability role) and no implicit membership in `pg_database_owner`, database/schema CREATE, TEMP, any sequence access, large-object ownership/access, extension/language/type ownership, foreign-data-wrapper USAGE, tablespace CREATE, ALTER SYSTEM or explicit SET parameter grants, or SET privileges on session_preload_libraries, shared_preload_libraries and dynamic_library_path. The ordinary-user SET capability for local_preload_libraries is intentionally not rejected: PostgreSQL confines those loads to its installation plugins directory, which the database administrator must keep trusted and non-writable by the runtime role. The runtime audit requires PostgreSQL 15+ because it uses pg_parameter_acl and has_parameter_privilege; older versions fail closed before the audit proceeds.
- Runtime SELECT and DML are checked against the closed _RUNTIME_TABLE_PRIVILEGES matrix in alice.memory_cognee; no reads or writes outside its listed Cognee tables are accepted. The `queries` and `results` tables are an exception to table-wide SELECT: the role may read only the `dataset_id` and `user_id` columns needed to verify ownership before Cognee's dataset-scoped history DELETE, and may not read the question/answer columns. The verifier rejects table-wide SELECT and any additional column-level SELECT there. Column-level write grants, TRUNCATE, REFERENCES and TRIGGER are rejected. Large-object ACLs are inspected through PostgreSQL's large-object metadata and ACL expansion, avoiding reliance on newer large-object privilege inquiry functions. The verifier also rejects executable pg_catalog large-object API functions, since those functions can create or manipulate large objects independently of ordinary table DML. It rejects USAGE on every foreign server and EXECUTE on every user-defined function or procedure outside system schemas, including SECURITY INVOKER routines. It also rejects effective EXECUTE on a narrow denylist of sensitive pg_catalog file-access, server-configuration, backend-signaling, WAL/replication and backup functions. This explicit system-function denylist supplements (rather than replaces) PostgreSQL's predefined-role membership denial; ordinary pg_catalog functions remain available. Effective privilege inquiry functions account for PUBLIC grants as well as direct grants.
- The role check is observational only. It does not create roles, grant/revoke privileges, migrate schema, or change server configuration. It rejects ownership of installed extensions, user-defined languages and user-defined types; those ownership rights carry object alteration or removal capabilities. It rejects effective ALTER SYSTEM grants and every explicit SET grant recorded in pg_parameter_acl, with a specific check for library-loading parameters including local_preload_libraries. The latter is user-settable by design, but PostgreSQL restricts it to the installation's plugins directory; non-superuser LOAD is similarly confined to that directory. The database administrator must ensure that directory contains only safe libraries. It also rejects USAGE on foreign-data wrappers and CREATE on tablespaces as unnecessary capabilities. Provisioning and grants remain operator-controlled.
- The exact table matrix is a source-reviewed minimum for the currently implemented memory lifecycle, not proof that every Cognee 1.6.11 path has been exercised. Revisit it before adding gateway operations or upgrading Cognee.

## Cognee 1.6.11 integration constraints

- Use a dedicated service user with `is_superuser=False`, no `parent_user_id`, no role named `admin`, and no tenant capabilities (`manage_users`, `grant_capabilities`, `revoke_capabilities`).
- The human owner and Alice service user are separate principals. The human owns the personal tenant; Alice is a member, not the owner.
- The approved ACL on Alice’s own dataset is exactly `read`, `write` and `delete`; do not grant `share` or any other permission.
- Do not use `create_authorized_dataset` without explicitly reviewing its parent-user auto-sharing behavior. The approved runtime ACL on Alice's own dataset is exactly `read`, `write` and `delete`; do not grant `share`.
- Do not expose Cognee's low-level ACL grant/revoke methods. Before any future sharing operation, Alice must independently verify that the recipient belongs to the dataset tenant.
- Never rely on `NEO4J_ENCRYPTION_KEY=test_key` or an implicit fallback. Validate a non-default secret before creating or resolving Neo4j credentials. Treat Docker daemon access as host-administrative privilege.
- The installed Neo4j Community handler stores credentials in encrypted dataset metadata but also passes the initial password through Docker environment configuration. Do not claim that Fernet encryption protects Docker inspection metadata.
- Dataset forgetting is part of Alice's own memory lifecycle and is allowed without human confirmation once the selected embedded handlers and exact paths are validated. The old Neo4j Community warning about container/volume teardown is obsolete for the selected Ladybug/LanceDB design.

## Authentication posture

The initial topology is an in-process Python integration: Alice loads the dedicated Cognee service `User` explicitly and passes it to each Cognee call. A Cognee HTTP API key is therefore not required.

- Keep `ENABLE_BACKEND_ACCESS_CONTROL=true`.
- Never rely on `get_authenticated_user()` optional-auth behavior or its fallback to `get_default_user()`.
- Do not expose Cognee registration, password-reset, verification, user-management or API-key-management routes as public Alice functionality.
- If a future split-process topology requires API-key authentication, `HASH_API_KEY=true` is mandatory. Cognee defaults this setting to false, which stores raw API keys and returns them from the key-list endpoint.
- API keys authenticate a principal; they do not grant dataset permissions. Tenant, dataset and ACL checks remain mandatory.
- Keep keys out of model prompts, logs, source control and ordinary configuration. Any future key provisioning needs a secret-storage, one-time-delivery, recovery and rotation design.

## Failure and concurrency behavior

- Fail closed on identity, tenant, dataset, provider, ACL, or policy uncertainty.
- Do not silently retry non-idempotent ingestion after an ambiguous timeout. Add an idempotency strategy before automatic retries.
- Bound input size, retrieval count, result size, and operation timeout.
- Redact credentials, raw connection information, and sensitive memory text from logs.
- Do not report a write as successful until Cognee confirms completion.
- A Cognee outage may degrade long-term memory, but must not fabricate a successful write or block unrelated safe chat behavior.
- If tenant selection or Cognee context is process-global/mutable, serialize access or avoid that API path. Concurrency safety must be demonstrated before enabling concurrent requests.

## Persistence and dataset metadata

Cognee's relational `DatasetDatabase` record is expected to carry graph connection metadata, including provider, URL, handler identifier and encrypted connection information. The gateway must treat that record as sensitive infrastructure state, not as model context.

Source inspection is recorded in [Cognee 1.6.11 call-path review](cognee-1.6.11-call-path-review.md). Confirmed: `DatasetDatabase` is one row per dataset; its lookup is by dataset UUID alone and is not itself tenant authorization. A missing row can provision graph/vector stores. The authorized dataset resolution must therefore precede any database-context call that can provision stores. The review also confirms that ordinary `remember()` defaults to automatic `improve()` and that `recall()` can read session-cache sources outside the ordinary graph ACL path.

## Provisioning boundary

Identity, tenant, membership, dataset and ACL provisioning is a separate operator-controlled workflow. It is not part of MemoryGateway requests, ordinary chat or any model-facing tool. It must inspect before writing, be idempotent and serialized, recover partial state, and stop rather than silently repair conflicting identities or datasets.

See [Cognee identity and bootstrap contract](cognee-bootstrap-contract.md) for the full state machine, transaction boundaries, recovery requirements and acceptance criteria. No bootstrap command may mutate PostgreSQL identity/tenant/ACL records, install or upgrade software, change server services, or alter Docker/host infrastructure without explicit operator authorization. This does not restrict Alice's autonomous DML over her own memory records or deletion of her own allowlisted dataset and local stores.

Still requiring host/runtime verification:
- whether `graph_database_connection_info` survives process restart in the actual configured database;
- which installed handler resolves/decrypts the password and whether its metadata matches the expected deployment;
- behavior under concurrent tenant-scoped requests and container recovery;
- what happens when a container exists but its database row is missing, or vice versa;
- whether deleting a dataset invokes the handler's volume-removal path.

No database row, user, tenant, ACL, Docker container or volume should be created merely to answer these questions.

## Implementation sequence

1. Inspect Cognee 1.6.11 dataset and `DatasetDatabase` persistence call paths. (Complete; source review only.)
2. Map remember/recall to the exact internal functions and effective ACL checks. (Complete; source review only.)
3. Define typed gateway contracts and an immutable trusted identity context. (Initial contract added in `alice/memory.py`; not yet connected to authentication or Cognee.)
4. Implement read-only identity/tenant/dataset validation first. (Initial SELECT-only validator added in `alice/memory.py`; runtime integration and user validation remain pending.)
5. Keep bootstrap preflight and planning operator-only; provisioning remains a separate approval-gated workflow.
6. Add remember/recall only after ACL requirements, persistence and concurrency behavior are proven.
7. Add a host-run, explicit-identity integration check with a dedicated disposable dataset only after the user approves provisioning.
8. Verify persistence across a controlled restart before marking A1/A3 memory integration complete.

## Validation status

This is a design contract, not an implementation or test result. No tests have been run and no server state has been changed by writing this document.


## Pinned Cognee 1.6.11 invocation profile

The exact public function signatures and the explicit-user lookup helper were re-inspected at upstream commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. This is source inspection only; no Cognee call was executed.

### Resolve the service principal

Use Cognee's `cognee.modules.users.methods.get_user.get_user(user_id)` with the server-resolved `service_user_id`. In the reviewed source it performs a direct UUID lookup and eagerly loads roles and tenant relationships. It does not call `get_default_user()`. Treat a missing/inactive/mismatched user as a hard failure. The gateway must still use Alice's preceding read-only scope validation; loading a Cognee User object is not authorization by itself.

### Permanent text write

The only approved first-version call shape is (with `DataItem` imported from `cognee.tasks.ingestion.data_item`):

```python
await cognee.remember(
    DataItem(data=bounded_text, literal_text=True),
    dataset_id=trusted_dataset_uuid,
    user=service_user,
    self_improvement=False,
    run_in_background=False,
)
```

The user object is supplied through the documented `RememberKwargs.user`. The gateway must not pass a session ID, dataset name selector, typed `MemoryEntry`, `MemorySource`, presort report, file path, URL, code/skills content type, or arbitrary kwargs. The dataset UUID must come only from the server-side identity resolver. Require the call to finish synchronously and inspect the returned `RememberResult`; do not report success for a non-completed or errored result.

The source confirms that ordinary `remember()` defaults to `self_improvement=True`; the gateway must explicitly set it to false. `run_in_background=False` is also explicit. This does not make ingestion side-effect-free: it stores data, chunks it, extracts graph data and creates embeddings. The prior authorization check must prove the existing dataset and its persisted storage metadata before this call, so a missing `DatasetDatabase` row cannot be treated as an ordinary first-use request.

### Permanent graph-only read

The only approved first-version call shape is:

```python
await cognee.recall(
    bounded_query,
    query_type=SearchType.GRAPH_COMPLETION,
    dataset_ids=[trusted_dataset_uuid],
    top_k=bounded_top_k,
    auto_route=False,
    scope=["graph"],
    session_id=None,
    user=service_user,
)
```

Pinning `query_type` and `auto_route=False` prevents router-selected search modes. `scope=["graph"]` explicitly excludes session, session-context, trace, tools and code sources. `session_id=None` prevents session-cache lookup. The one-element `dataset_ids` list is server-created, never model-selected. The gateway must cap `top_k` and query length independently of Cognee defaults.

The reviewed `recall()` implementation resolves its default source scope from the presence of session and dataset parameters; explicit `scope=["graph"]` is retained as the narrowest source allowlist. Its graph lane ultimately uses `authorized_search()`, which performs Cognee's read ACL check. Alice's own read-only tenant/dataset/ACL validation remains mandatory before calling it.

### Runtime gates still open

- Cognee's `get_user()` and memory operations use Cognee's configured relational engine, not Alice's separate read-only authorization connection. A strict read-only runtime comparison of database name, TCP server address and port is implemented before the service-user lookup; it has not yet been executed on the host.
- `remember()` and `recall()` can enter dataset database context. Existing metadata avoids the missing-row provisioning path, but the Neo4j handler may start a stopped container while resolving it. Physical-storage lifecycle and restart behavior still require a separate operator-approved integration check.
- The pinned Cognee source uses `ContextVar` for the acting session user and current dataset, and `async with set_database_global_context_variables(...)` scopes dataset-specific search configuration. Its context manager restores the dataset/LLM/embedding tokens and releases a per-dataset queue slot on exit. This is evidence of task-local context isolation, not proof of end-to-end concurrency safety: nested ingestion/retrieval paths, handler lifecycle, and cancellation/recovery still require an approved runtime integration check. Keep gateway operations serialized until those paths are validated.
- No MemoryGateway code or HTTP endpoint is enabled by this contract. No user, tenant, dataset, ACL, permission, graph store, vector schema, container or volume has been provisioned.


### Additional source-level identity and context findings

A follow-up inspection of the pinned Cognee source confirms that `get_user(user_id)` performs a UUID lookup and eagerly loads role and tenant relationships, but it does not filter for `is_active`, validate the selected `tenant_id`, or independently enforce Alice's intended service-user policy. Alice must inspect the returned object and reject an inactive user, a mismatched selected tenant, or any unexpected privilege before passing it to Cognee. The explicit lookup avoids the default-user fallback; it is not an authorization check.

The narrow adapter `alice.memory_cognee.load_cognee_service_user()` now performs this explicit lookup only when called with an `AuthorizedMemoryContext`. Before loading the principal, it requires `ENABLE_AUTO_MIGRATIONS=false` (Cognee otherwise runs startup migration checks on write paths) and requires Cognee per-dataset backend access control to be enabled. This matters because `remember()` and `add()` both call `setup()`; that setup creates the relational schema if it is empty and, with backend access control disabled, may create the shared PGVector extension. Alice's preceding read-only scope check proves the relational schema and target dataset metadata already exist, while the runtime gate prevents the known automatic migration/shared-backend paths. The adapter also verifies that Cognee's effective graph provider/handler and vector provider/handler exactly match the authorized storage tuple. It then compares the database name, TCP server address and TCP port observed through Alice's read-only connection with the same values observed through Cognee's configured async engine in a separate transaction explicitly set to read-only. A mismatch, non-PostgreSQL relational engine, enabled automatic migrations, disabled per-dataset access control or unverifiable TCP identity fails closed. These checks run only when the adapter is explicitly called; they have not yet been run on the host. The adapter then verifies the returned principal UUID and type, active/non-superuser state, null parent, selected tenant, loaded tenant membership, and absence of an `admin` role. It returns the Cognee User object only after these checks. Direct and role-derived tenant capabilities remain covered by Alice's preceding read-only SQL validator because Cognee's `get_user()` eagerly loads roles and tenants but not the user's capability relationship. The adapter does not call remember/recall or provision anything, and it is not wired to an endpoint.

The reviewed graph-only `recall()` path still calls Cognee's user-context setter before executing the graph search. The explicit `scope=["graph"]` excludes the session search lanes, but does not prove that Cognee's user/context handling is safe under concurrent calls. A process-local async lock would serialize only calls made through this one Alice process; it would not coordinate other processes or direct Cognee callers. Keep the gateway unavailable until the deployment is confirmed to have a single controlled Cognee caller and the context behavior is verified in an approved integration test.

The Alice FastAPI dependency now returns an immutable `AuthorizedMemoryContext` containing the exact `MemoryIdentityContext` that was validated, its pinned `MemoryStorageTarget`, and the matching redacted `MemoryAuthorization` proof. The bundle is created after the read-only transaction succeeds and checks that every authorization identifier, including the request UUID, matches the resolved context. It deliberately excludes the database URL and connection. A future gateway can consume this dependency result without resolving selectors a second time or reconstructing identity state; it must still explicitly load and validate the Cognee service principal before any Cognee call. Never pass a client-provided Cognee user object or selector.

The upstream findings are source inspection only. The database-equivalence probe is implemented but has not been executed on the host; tenant-context isolation and safe concurrent operation also remain unverified.


### Dataset-store lifecycle and residual provisioning paths (pinned source review)

A further review of Cognee 1.6.11 at `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` narrows the lifecycle behavior but also identifies write paths that the current runtime gates do not prevent. This remains source inspection only; no Cognee operation, Docker command, PostgreSQL DDL or Neo4j query was executed by this review.

1. **Existing relational metadata prevents handler-level first-use provisioning.** `get_or_create_dataset_database(dataset_id, owner)` first calls `get_unique_dataset_id`, then looks up `DatasetDatabase` by dataset UUID. If the row exists, it returns immediately and does not call either handler's `create_dataset()`. If the row is absent, it calls the graph and vector handlers' `create_dataset()` methods before inserting metadata. Alice's read-only authorization check requires that row to exist before the Cognee call, so the normal authorized path should not enter that missing-row branch. This is not a guarantee that the physical stores are healthy or complete.
2. **Neo4j Community resolution can change container runtime state.** `Neo4jCommunityDatasetDatabaseHandler.resolve_dataset_connection_info()` decrypts the stored password and calls `ensure_running()`. An existing stopped container is started and awaited; the container manager can stop other managed containers to enforce its running-container ceiling. If the named container is absent, resolution raises an error and explicitly does not recreate it. Container creation (Docker `run`, named volume creation and image use) occurs in `create_dataset()`, which the existing-row path skips. Therefore a recall can start an existing stopped container, but should fail rather than silently provision a missing one. This lifecycle side effect is still outside Alice's present authorization proof.
3. **Neo4j engine initialization can perform schema DDL.** The Neo4j adapter's `initialize()` executes `CREATE CONSTRAINT IF NOT EXISTS` for the base node label. Thus acquiring a graph engine is not guaranteed to be read-only even when the dataset row and container already exist. Existing constraints make the statement effectively idempotent, but a missing constraint can be created. The current adapter does not verify that constraint ahead of time or offer a no-DDL read-only initialization mode.
4. **PGVector can create missing collection structures during ingestion.** `PGVectorSharedDatasetDatabaseHandler.resolve_dataset_connection_info()` only fills credentials; it does not recreate a missing schema. However, `PGVectorAdapter.create_data_points()` calls `create_collection()` when a collection is absent. That method executes `CREATE EXTENSION IF NOT EXISTS vector`, creates the collection table, optional partitions and HNSW index. This path remains active with backend access control enabled; `ENABLE_AUTO_MIGRATIONS=false` does not disable it. For the shared handler, the initial schema/extension creation normally happens in handler `create_dataset()`, but the existing-row fast path skips that handler. A missing schema may therefore cause collection DDL to fail; a missing extension or collection may still trigger DDL if the configured database role has sufficient privileges. The current runtime gate does not preflight all expected collection tables/indexes or prevent this DDL.
5. **The current Cognee relational read-only identity probe is not an operation-wide read-only boundary.** It opens a separate transaction to compare database identity. It does not change the permissions of Cognee's own relational engine, Neo4j driver or PGVector adapter. The SELECT-only Alice role used by `read_only_memory_connection()` authorizes the metadata check only; it is not automatically the role used for Cognee writes.

**Decision: MemoryGateway remains blocked.** The existing `ENABLE_AUTO_MIGRATIONS=false`, backend ACL, provider/handler and database-fingerprint checks are necessary but insufficient to claim no unexpected provisioning or schema mutation. Do not enable `remember()` or `recall()` yet. Before implementation/activation, choose and verify an explicit operator-approved policy for: (a) Neo4j container start/stop behavior; (b) pre-existing Neo4j constraints and a way to avoid DDL during ordinary reads; (c) exact PGVector collection/schema/extension/index readiness; and (d) database privileges that prevent Cognee from creating missing infrastructure during ordinary requests. Missing prerequisites must fail closed rather than be auto-repaired. Any required bootstrap or schema creation remains a separate, explicitly approved operator action.

The source paths reviewed include `get_or_create_dataset_database.py`, `resolve_dataset_database_connection_info.py`, `Neo4jCommunityDatasetDatabaseHandler.py`, `neo4j_community_containers.py`, `neo4j_community_adapter.py`, `PGVectorSharedDatasetDatabaseHandler.py`, and `PGVectorAdapter.py`. The findings describe Cognee 1.6.11 at the pinned commit, not proof of the host's currently installed state.


### Schema initialization and least-privilege feasibility

A targeted follow-up inspected the graph-engine handle and the exact adapter initialization path at the same pinned Cognee commit.

- `get_graph_engine()` obtains a `_GraphEngineHandle` and calls `_ensure_initialized()`. The handle calls `engine.initialize()` whenever the underlying cached engine instance changes. The Neo4j `Neo4jAdapter.initialize()` implementation unconditionally sends `CREATE CONSTRAINT IF NOT EXISTS FOR (n:__Node__) REQUIRE n.id IS UNIQUE`. This happens before the graph operation, including graph reads. Therefore a runtime Neo4j principal without schema-management permission may fail even when the constraint already exists; granting that permission would allow runtime schema changes. The current upstream adapter has no read-only initialization switch or preflight-only branch. The safe design requires either a reviewed upstream/custom adapter change that verifies the expected constraint without DDL, or a separately controlled initialization phase plus a runtime adapter that skips DDL. Merely pre-creating the constraint is not enough while the unconditional statement remains in the runtime path.
- The Community handler's existing-dataset resolution can start a stopped per-dataset container, and the graph-engine cache may close/stop containers on eviction. A strict no-lifecycle-side-effects policy therefore also requires replacing or configuring this handler lifecycle, or explicitly accepting and operator-approving start/stop as a bounded operational side effect. It must never be treated as a harmless read.
- The shared PGVector handler creates its per-dataset schema and ensures the extension during `create_dataset()`. Its existing metadata lookup skips that method when the row exists. But the adapter's `create_data_points()` still creates a missing collection, and `create_collection()` runs extension/table/partition/index DDL. A PostgreSQL runtime role with no database/schema CREATE, no extension-install privileges and no schema ownership should make missing structures fail rather than be repaired. This is a necessary guard, not sufficient proof: the exact Cognee relational metadata writes and vector DML required by the approved `remember()` path must be inventoried before granting runtime privileges. The current Cognee configuration uses the same relational credentials as the shared PGVector handler, so role separation cannot be assumed without reviewing the connection configuration and adapter construction.
- A useful split for a future deployment is an operator-only provisioning identity for schema, extension, collection, index, Neo4j container and constraint setup; and a runtime identity with only the already-provisioned DML/graph privileges. The runtime identity must not be able to create/drop schemas, tables, indexes, extensions, databases, Neo4j constraints or containers. If Cognee's unconditional Neo4j initialization requires a privilege that violates this boundary, the runtime adapter must be changed; do not grant broad schema privileges just to make startup pass.

**Implementation decision:** do not add the MemoryGateway yet. The next safe implementation milestone is a source-level adapter/role contract, not an enabled remember/recall method: (1) determine how Alice can supply a read-only/no-DDL Neo4j adapter initialization path; (2) inventory all PostgreSQL tables and DML needed by the exact bounded remember and recall call graphs; (3) establish whether Cognee can use distinct relational and vector DB credentials; and (4) specify a runtime role whose missing-object behavior is fail-closed. Do not alter the host roles, grants, Neo4j users, containers or database schemas during this design work.

These conclusions are source-level only. No DDL, role grant, container lifecycle action, or runtime Cognee operation has been attempted.

## Additional pinned-source gates: recall writes and local-only operation

A further review of Cognee 1.6.11 found that the approved graph-only recall() call is not a strictly read-only PostgreSQL operation. Cognee wraps it in record_operation("recall"), which attempts to insert a pipeline_runs row through the relational engine. It also calls log_search_history(); by default that persists plaintext question/answer rows in queries and results. The history writes are disabled only when COGNEE_LOG_SEARCH_HISTORY=false; this does not disable the operation record.

The GraphCompletion retriever also searches PGVector index collections before projecting graph triplets. Therefore scope=["graph"] restricts Cognee's source scope, not its physical storage to Neo4j: the read path needs existing vector-collection SELECT privileges too.

Cognee's send_telemetry() sends events to a hosted endpoint unless TELEMETRY_DISABLED is set. Alice's local-only boundary must require TELEMETRY_DISABLED=1 and explicitly disabled search history before any Cognee identity or memory operation. These settings are verification gates only; Alice must not mutate process environment at request time.

The current pgvector_shared handler obtains vector-store connection credentials from Cognee's relational configuration. In this selected topology, setting separate vector credential variables does not create an independent least-privilege vector identity. Any future role split needs a reviewed handler/adapter change or a different topology.

The public Cognee recall() path remains blocked because its wrapper writes pipeline_runs. Source review found a narrower pinned internal entry point, cognee.modules.search.methods.search.authorized_search(), which enforces the dataset read ACL but bypasses the operation-record, telemetry and search-history wrappers. The preferred candidate is a version-pinned Alice adapter around this internal function, with Alice-owned input validation and result normalization. It can make the recall call itself relationally read-only; it does not make the shared Cognee process role read-only overall because remember still requires DML.
### Remember write-side relational effects

Source review now confirms a standard plain-text remember() path also writes relational state beyond its operation record: it inserts a Data row, updates Data.pipeline_status, inserts/updates pipeline_runs for the add and cognify pipeline lifecycle, and writes provenance_edge_evidence rows. The edge-evidence feature is enabled by default. Neo4j supports in-graph provenance markers/source refs, so a fresh empty marked graph avoids the relational nodes/edges rollback ledger; an old or unmarked graph can still fall back to those tables. PROVENANCE_TRACKING is a separate opt-in ledger and defaults off.

This is a confirmed subset, not yet a complete least-privilege grant specification. The exact DML table inventory and configuration-dependent paths must be finished before assigning Cognee runtime permissions.
### Local model provider enforcement

The lazy runtime verification now also requires Cognee's base and configured stage LLM providers to be Ollama, its embedding provider to be Ollama, every explicitly configured model endpoint to resolve to loopback, and no alternate LLM fallback to be configured. BAML mode is accepted only when its provider is also Ollama. These are source-level gates only; no host environment values have been inspected or changed and runtime behavior has not been validated.
Cognee's retrieval flow also calls update_node_access_timestamps(). It is disabled by default, but ENABLE_LAST_ACCESSED=true updates Data.last_accessed after retrieval. Alice's runtime gate now requires this option to remain disabled, so recall does not persist access timestamps.
### Failure rollback is part of the write permission contract

Cognee's standard remember() pipeline rolls back failed work. On a graph-provenance-marked graph, rollback removes graph artifacts and corresponding PGVector rows, resets Data.pipeline_status, and updates provenance_edge_evidence for completed items retained from a partially failed run. Therefore the runtime needs DELETE on existing vector collections and graph delete capability, plus the stated relational UPDATE permissions. An unmarked legacy graph falls back to relational nodes/edges ownership rows and their SELECT/INSERT/DELETE path; Alice should fail closed on that path rather than silently widening grants.

A candidate least-privilege matrix for the standard plain-text path is recorded in docs/cognee-1.6.11-call-path-review.md. It is not yet an approved grant specification; the default pipeline task and adapter SQL inventory must be completed before provisioning any runtime role.
Cognee resolves a missing session_id to its default session. With its default CACHING=true and AUTO_FEEDBACK=true, recall may read session history and analyze/rewrite the query before long-term memory retrieval. Alice's runtime gate now requires both settings to be false so conversation/session memory stays outside the long-term MemoryGateway.
### Neo4j runtime must not own Docker lifecycle

Cognee exposes use_graph_adapter() and use_dataset_database_handler() runtime registries. A future Alice adapter can override Neo4j initialize() with a read-only constraint verification, while a strict dataset handler can resolve only an existing connection and reject provisioning/deletion. This is preferable to the built-in neo4j_community handler, which starts/stops containers and can stop other managed containers to enforce its ceiling; it requires Docker daemon access and is not acceptable inside Alice. The custom registrations must be installed before the first Cognee graph/dataset lookup. They are design findings only and have not been implemented.
### Hard gate: Neo4j Community is not an acceptable runtime

The selected neo4j_community handler provisions neo4j:5-community and authenticates as the built-in neo4j user. Neo4j documents that Community Edition gives all users full access rights; fine-grained RBAC is Enterprise-only. A custom no-DDL adapter cannot make that privilege boundary enforceable. The runtime adapter now fails closed when the authorized graph handler is neo4j_community. MemoryGateway remains disabled until an edition/backend with enforceable least-privilege graph roles is selected and verified.
### Graph backend decision

Self-hosted Neo4j Enterprise is the current candidate when database-enforced least privilege is mandatory: a database-scoped custom runtime role can be limited to MATCH/WRITE/NAME MANAGEMENT/SHOW CONSTRAINT while withholding constraint/index and DBMS administration. The no-DDL adapter must still replace Cognee's CREATE CONSTRAINT initialization.

Embedded Ladybug/Kuzu is a local alternative that removes Docker and remote graph-server lifecycle, but has no database-user RBAC; its security boundary is the Alice OS account and filesystem permissions. Its adapter creates graph tables on open and may fall back to remote JSON-extension installation if the matching bundled binary is absent. Accept only if process/file isolation is explicitly approved and the extension is verified local.

Cognee's PostgresDemo graph backend is explicitly marked demo/not production-ready and is not selected as a shortcut to PostgreSQL grants. Memory remains disabled until the graph backend and its trust boundary are explicitly chosen.
Until a custom Enterprise-aware handler and no-DDL adapter exist, Alice's runtime adapter rejects the Neo4j provider regardless of handler name. This prevents a configuration-only switch from neo4j_community to the built-in neo4j handler from being mistaken for proof that the server is Enterprise or that the adapter avoids DDL.

## Policy correction: Alice owns and autonomously manages her memory

This section supersedes the earlier "Initial operation surface" restrictions on forgetting, dataset deletion and memory lifecycle. Alice is a single-owner personal assistant. Cognee is Alice's own memory store, not an external system whose ordinary data operations require human approval.

Alice may autonomously:
- read and retrieve all memory in her configured personal scope;
- add, ingest, chunk, embed, relate, summarize and reorganize memory;
- correct, replace, merge and delete individual memories;
- empty, rebuild, create or delete datasets that belong exclusively to Alice;
- perform the ordinary Cognee graph/vector/file operations required for those memory tasks.

No confirmation is required for these memory-content and Alice-owned memory-lifecycle operations. Cognee's dataset ACL for Alice's service principal must include exactly the memory capabilities actually needed, including `read`, `write` and `delete`; do not grant `share` or administrative user/tenant capabilities. The Alice-side scope validator enforces this exact ACL set and rejects missing, duplicate, elevated or unexpected grants.

This autonomy does not grant server administration. The following remain outside MemoryGateway and require explicit owner approval through a separate operator-controlled path:
- installing/upgrading/removing host software or Python packages;
- starting/stopping/reconfiguring system services or unrelated containers;
- Docker daemon access, container/image/network/volume administration outside Alice's dedicated memory storage;
- PostgreSQL role, user, database, extension, global schema, privilege or server configuration changes;
- OS users/groups, sudo, filesystem permissions outside Alice's dedicated data root, firewall, routing and network changes;
- Cognee/Alice deployment configuration, credentials, migrations and infrastructure bootstrap.

A Cognee dataset deletion is allowed only when its graph/vector handlers are confined to Alice's dedicated memory data root and remove only that dataset's own files/data. It must not invoke Docker daemon operations, drop an unrelated PostgreSQL database/schema, or reach outside the dedicated memory scope. The global `prune_system()` operation is never exposed to Alice because it can remove stores and metadata across datasets without the required per-dataset authorization.

The authorization boundary is therefore: **Alice has autonomous CRUD and lifecycle control over her own Cognee memory; the operating-system service boundary and separate operator identity protect the host.** The model prompt is not the enforcement mechanism. MemoryGateway exposes only typed, scoped memory operations and never passes a shell, Docker client, PostgreSQL administration connection, or arbitrary Cognee API object to the model.

## Free, local storage direction (source review candidate)

The current preferred candidate for the single-owner local deployment is Cognee's embedded Ladybug graph handler plus embedded LanceDB vector handler, with the already provisioned local PostgreSQL instance retained for Cognee relational metadata and Ollama for LLM/embeddings. These are local storage/runtime components; this avoids requiring paid Neo4j Enterprise, a Docker socket in Alice, or the shared PGVector handler's coupled relational/vector credentials.

Pinned Cognee 1.6.11 source confirms:
- Ladybug stores one graph database file per dataset below `system_root_directory/databases/<owner_id>`; its dataset handler deletes only that dataset file and companion files after evicting the cached engine.
- LanceDB stores one local vector database file per dataset below the same owner-scoped database directory; its dataset handler evicts the cached engine and removes that dataset's local store.
- Neither embedded dataset handler needs Docker or a remote graph/vector server for its ordinary lifecycle.
- Ladybug's JSON extension loader can still fall back to a remote download when no compatible bundled extension is present. Alice must verify the exact compatible extension is bundled/installed locally or fail closed; runtime memory operations must not trigger an extension download.
- The relational PostgreSQL schema/tables must be created and migrated by an operator-controlled bootstrap. Alice's runtime DB identity may perform only the Cognee metadata DML required by its memory operations; it must not create databases/roles, alter global privileges, or run migrations.

This is a candidate architecture, not yet selected/implemented/host-validated. Do not change the current provider/handler selectors or host configuration until the remaining call-path, ACL, deletion and runtime requirements are documented and explicitly approved.


## Authoritative autonomy boundary — supersedes earlier operation restrictions

The owner has explicitly defined Cognee as Alice's own personal memory. Alice may autonomously create, ingest, retrieve, correct, reorganize, merge, replace and delete individual memory items. She may also empty, rebuild, create or delete datasets that belong exclusively to her configured personal memory scope. None of these memory-content or Alice-owned memory-lifecycle operations requires prior human approval.

This supersedes the earlier "Initial operation surface" restrictions in this document that deferred correction/forgetting or prohibited dataset deletion. The required dataset ACL for Alice's dedicated service principal is `read`, `write`, and `delete` on her own dataset(s). Do not grant `share`, tenant administration, user/role/permission management, or host-administration privileges. **Historical follow-up:** the sentence in the original decision record about the validator still expecting only `read` and `write` was resolved by the current `memory_identity.py` implementation; the live validator now requires exactly `read`, `write`, and `delete`.

The boundary is about *what is being administered*, not whether an operation writes or deletes:
- MemoryGateway may call the pinned Cognee memory APIs for Alice-owned data and may remove only files/stores under Alice's dedicated Cognee data root.
- It must never expose a shell, arbitrary filesystem path, Docker client/socket, Cognee global maintenance API, PostgreSQL administrative connection, or arbitrary provider/handler configuration to the model.
- Host packages, Python environment, systemd services, unrelated containers, Docker daemon, PostgreSQL server/database/roles/extensions/global schema/privileges, OS accounts, sudo, firewall/network, credentials, deployment configuration and software upgrades remain operator-controlled and require explicit owner approval.
- Never expose `prune_system()`, global `delete_all()` across arbitrary users, or any unscoped destructive API. Scope every memory deletion to server-resolved Alice dataset IDs and Cognee's `delete` ACL.

Cognee's public `forget()` is the pinned 1.6.11 unified deletion API. It calls `setup()` and `record_operation()`, sends telemetry through Cognee's telemetry helper, and then uses the dataset-scoped deletion paths. Require `TELEMETRY_DISABLED=1` (or another nonempty value) in the Alice Cognee process; the source helper returns before enqueueing telemetry when set. Keep `ENABLE_AUTO_MIGRATIONS=false`; verify that the migration gate is honored and provision/migrate relational schema only through the operator path. Pass the explicit service `User` and trusted dataset UUID; never use `user=None`, `everything=True`, or a model-selected dataset name.

### Forget semantics and erasure guarantees

- Individual forgetting uses the scoped dataset/data-item deletion path and requires Cognee's `delete` ACL.
- Dataset forgetting/emptying removes that Alice-owned dataset's relational records and invokes the configured graph/vector dataset handlers.
- `memory_only=True` preserves raw data records/files for later reprocessing; it is not equivalent to complete forgetting.
- Cognee 1.6.11 documents that logical deletion does not guarantee immediate byte-level erasure. LanceDB deleted rows can remain in append-only fragments until compaction; the embedded graph store has no user-facing compaction API. If Alice promises secure physical erasure, implement and validate a separate operator-controlled storage-vacuum/rebuild procedure. Do not describe ordinary `forget()` as forensic secure erase.
- Cognee's dataset-scoped `forget(dataset_id=...)` is permitted for Alice-owned datasets; global `prune_system()` remains forbidden.

### Embedded backend candidate — source-level, not deployed

Cognee 1.6.11 documents `ladybug` as its default graph provider and `lancedb` as its default vector provider. Their dataset handlers create per-dataset local files beneath the configured Cognee system root and delete only the corresponding dataset stores after evicting cached engines. This is the preferred free/local candidate for Alice, provided the system root is a dedicated directory owned by the unprivileged Alice service account and is not shared with unrelated applications.

Ladybug's JSON extension loader can fall back to a remote extension download. The pinned package source includes a version/platform-specific bundled-extension mechanism, but binaries are not committed to the upstream Git repository; they are included in built release artifacts only when the release process fetches them. Before Alice runs offline, verify the installed Cognee wheel contains the exact compatible extension binary and patch/replace the fallback so a missing binary fails closed instead of attempting a network install. Do not guess or substitute extension versions.

PostgreSQL remains Cognee's relational metadata store candidate. The runtime role will need the DML required for normal Cognee memory lifecycle, including the operation ledger and memory metadata, but must not have database/role administration or broad DDL. The exact table/column-level DML matrix is still incomplete; do not alter PostgreSQL grants until every remember/cognify/forget/authorized-search path and rollback path has been inventoried.

**Status:** policy decision accepted; embedded Ladybug/LanceDB is the preferred source-level architecture. No provider selectors, service config, database roles, Cognee data, or host files have been changed. No tests or runtime validation have been performed.


## PostgreSQL runtime permission inventory — source-level, partial

This is an operation-to-model inventory from Cognee 1.6.11 at upstream commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. It is deliberately **not** a ready-to-apply GRANT script. The exact statement set still depends on the selected pipeline stages, enabled provenance features, dataset lifecycle calls and rollback behavior. Do not change host PostgreSQL privileges from this table alone.

### Tables and operations found in the pinned models/call paths

| Table | Read path | Normal memory writes | Scope / status |
|---|---|---|---|
| `data` | lookup, deduplication, dataset listing, status | INSERT, UPDATE (pipeline status/metadata), DELETE on forget | Core ingestion and forgetting |
| `datasets` | dataset and ownership lookup | INSERT/UPDATE; DELETE for Alice-owned dataset removal | Required only if Alice can create/delete datasets |
| `dataset_database` | provider/handler and dataset-store metadata lookup | INSERT/UPDATE; DELETE on dataset removal | Required for Cognee dataset store lifecycle; values are sensitive infrastructure metadata |
| `acls` | dataset permission checks | INSERT/DELETE for Alice-owned dataset ACL lifecycle | Must never permit sharing or changes to unrelated principals/datasets |
| `permissions` | permission-name lookup | No runtime writes intended | Seeded by operator/bootstrap; SELECT only |
| `principals`, `users`, `tenants`, `user_tenants`, `user_roles`, `roles`, `principal_capabilities` | service-user, tenant, role and capability validation | No normal memory-path writes intended | SELECT only; identity and privilege provisioning stays operator-controlled |
| `pipeline_runs` | operation history/status and run lookup | INSERT and UPDATE; DELETE only if an explicit scoped history-retention path is later selected | `record_operation()` and pipeline execution ledger |
| `provenance_edge_evidence` | provenance lookup | INSERT; DELETE/cleanup only in a specifically enabled rollback/cleanup path | Conditional on provenance evidence persistence being enabled |
| `dataset_configurations` | dataset config lookup | INSERT/UPDATE/DELETE only if Alice is allowed to change per-dataset Cognee configuration | Prefer operator-managed immutable configuration in v0.1 |
| `pipeline_run_sessions` | run/session association lookup | INSERT/DELETE when session-bound operations are enabled | Not required by the initial no-session memory contract |
| `pipeline_run_shards`, `pipeline_run_shard_items` | distributed run coordination | INSERT/UPDATE/DELETE for worker/shard execution | Conditional; avoid distributed/background execution in v0.1 |

The Cognee SQLAlchemy models confirm the columns and ownership relationships for `data`, `datasets`, `dataset_configurations`, `dataset_database`, `acls`, `pipeline_runs`, `pipeline_run_sessions`, shard tables and `provenance_edge_evidence`. The pinned ingestion path creates/merges `Data` rows and updates processing status; the operation recorder writes `pipeline_runs`; the provenance persistence helper appends `provenance_edge_evidence` rows. Cognee's user/tenant/role/permission tables are required for identity and ACL reads, not for ordinary memory content mutation.

### Recommended permission shape (not yet validated)

Use a dedicated PostgreSQL database (or at minimum a dedicated schema) containing only Alice's Cognee metadata. The Alice runtime role should:
- have CONNECT to that one database and USAGE on the dedicated schema;
- have SELECT on the identity, tenant, role, permission, dataset, ACL and storage metadata tables needed for authorization;
- receive DML only on the Cognee memory/operation tables needed by the enabled features;
- have no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION, BYPASSRLS, role memberships, schema CREATE, database CREATE, extension installation, ownership, or global privileges;
- never run Alembic or Cognee migrations. Schema creation, extension installation, indexes, constraints and upgrades remain an operator-controlled step.

Because Cognee's current SQLAlchemy paths do not automatically constrain every SQL statement by Alice's dataset UUID at the PostgreSQL privilege layer, a table-level DML grant is not row-level isolation. The dedicated database/schema must contain only Alice's personal Cognee records, and the MemoryGateway must still pass explicit server-resolved user and dataset IDs. Do not place unrelated application data or another person's Cognee datasets in this runtime's writable database/schema.

### Important open items before exact GRANTs

1. Trace the complete default `remember()` pipeline, including chunk storage, graph extraction, embedding, provenance, automatic status bookkeeping and failure rollback.
2. Trace `cognify()` and `improve()` separately; do not assume they share the same table set or are needed in Alice v0.1.
3. Trace `forget()` at both item and dataset scope, including relational cascades, operation ledger and partial-failure recovery.
4. Determine whether provenance evidence is enabled by default in the selected pipeline and whether rollback deletes evidence.
5. Confirm whether normal dataset create/delete calls write `acls` and `dataset_database` through the same runtime engine.
6. Inspect the actual installed Cognee migration head and schema before proposing grants; current server preflight schema may differ from the pinned source model.
7. Decide whether Alice v0.1 needs dataset create/delete or can begin with one operator-provisioned personal dataset while retaining autonomous item-level forgetting. This is a product-scope choice, not a memory-ownership restriction.

No SQL GRANT/REVOKE, schema, migration, role or database change is authorized or implied by this inventory.


### Additional confirmed dependencies from the full memory workflow

The default non-session `remember()` workflow is `add()` → `cognify()` → optional `improve()`. Alice's explicit `self_improvement=False` skips the additional improve stages only; it does **not** skip add/cognify, chunking, graph extraction or embedding. `EDGE_EVIDENCE_ENABLED` defaults to true in the pinned release, so `provenance_edge_evidence` is part of the ordinary ingestion path and needs INSERT plus scoped DELETE for forgetting/rollback.

The unified `forget()` paths have further relational effects:
- Individual data forgetting removes its `data` row, deletes its edge-evidence rows and resets/updates the remaining `Data.pipeline_status` where applicable.
- Dataset forgetting deletes all its data and dataset metadata, removes its edge-evidence rows, and purges search-history rows associated with that dataset before dataset teardown.
- The search-history models are `queries` and `results`; dataset-level forgetting can DELETE their rows even when new history logging is disabled. `COGNEE_LOG_SEARCH_HISTORY=false` prevents normal query/answer history INSERTs, but does not remove the dataset-deletion cleanup path.

Therefore the table inventory must include `queries` and `results` DELETE if Alice is allowed to delete datasets through Cognee's public forget path. If Alice only forgets individual memories, that dataset-history deletion path is not invoked. Search-history INSERT/UPDATE is not required when history logging is disabled; do not grant it by default.

The operation ledger still writes `pipeline_runs` for `remember` and `forget`. Telemetry is external and must remain disabled. Session cache/session-history behavior is avoided by not passing session IDs and by keeping the initial contract sessionless; do not enable the `everything=True` mode, which expands scope to all deletable datasets and session/history cleanup.

### Updated table classification

Add these rows to the table above:
| `queries`, `results` | Normally no reads/writes when search history is disabled | DELETE during dataset-level forget; no INSERT when `COGNEE_LOG_SEARCH_HISTORY=false` | Conditional on exposing dataset deletion through public `forget()`; individual data deletion leaves dataset history intact |

The dataset-level public forget route also has session cleanup behavior. The initial Alice gateway should remain sessionless and must not expose `everything=True`; before enabling dataset deletion, trace and configure the session manager so that Cognee does not attempt external cache access or unbounded session cleanup. This is a separate requirement from PostgreSQL grants.


## Cognify pipeline and rollback: confirmed relational effects

The pinned Cognee source documents `cognify()` as two sequential pipelines per dataset:
1. `indexing_pipeline`: classify Data, extract chunks, write document/chunk nodes to graph and embed chunk text.
2. `cognify_pipeline`: classify/chunk again, reuse indexed chunks, extract entities/relations, summarize, and write graph/vector data points.

After the run it reconciles document-structure edges and compacts the vector store. These graph/vector operations target the selected embedded stores, not PostgreSQL. Ladybug/LanceDB are the preferred local graph/vector candidates; PostgreSQL remains the relational metadata and operation store.

### Confirmed PostgreSQL runtime DML for this path

| Table | Required SQL operations | Why |
|---|---|---|
| `data` | SELECT, INSERT, UPDATE, DELETE | `add()` inserts/merges source records; indexing/cognify stamp or reset per-dataset `pipeline_status`; forget deletes source records |
| `pipeline_runs` | SELECT, INSERT, UPDATE | Two pipeline runs are logged (indexing + cognify); STARTED/COMPLETED/ERRORED rows are inserted; progress updates the STARTED row |
| `provenance_edge_evidence` | SELECT, INSERT, UPDATE, DELETE | Default-enabled edge evidence is inserted; failed-run rollback detaches retained evidence from the failed run by updating `pipeline_run_id` and `created_at`; forgetting deletes scoped evidence |
| `queries`, `results` | DELETE only for dataset-level forget | Public dataset forget purges search history before removing dataset data; normal history logging should be disabled |
| `pipeline_run_sessions` | No DML in the intended sessionless path | `add_run_sessions()` only inserts rows for non-empty current session IDs; Alice must pass no Cognee session ID and ensure no ambient session context |

The `pipeline_runs` table receives separate rows for indexing and cognify, including failure records. Its progress helper updates the current STARTED row. This means INSERT and UPDATE are both needed; SELECT is used to find that row. A run that fails invokes rollback before writing its terminal error row.

### Rollback behavior and backend-specific implications

For Ladybug/LanceDB graph-provenance mode, Cognee reads affected data IDs from graph provenance, removes artifacts owned by the failed pipeline run through the unified graph/vector boundary, resets the corresponding `data.pipeline_status`, and updates retained edge-evidence rows in a relational transaction. The relational `Node`/`Edge` rollback-ledger fallback is for backends without graph-provenance support; do not grant those legacy tables by default for the Ladybug path. Reconfirm this against the exact selected adapter at runtime before issuing grants.

The indexing and cognify pipelines are independent runs. A failed extraction can leave successfully indexed chunks searchable; rollback is scoped by pipeline-run ownership. Do not use broad dataset cleanup as the normal rollback strategy.

### Initial v0.1 configuration constraints

- Keep `early_chunk_indexing` at its reviewed default unless a later decision explicitly disables it; if enabled, expect both pipeline runs and their operation rows.
- Use the fixed standard document route only. Do not accept custom task lists, DLT, code graph, arbitrary extractors, ontology files, chunkers or pipeline options from chat/model input.
- Keep `EDGE_EVIDENCE_ENABLED=true` unless we deliberately choose to disable evidence and validate the effect on recall/citations/conflict review. With the default true, the table needs INSERT/UPDATE/DELETE.
- Keep `PROVENANCE_TRACKING=false` (default) for v0.1 unless we decide to use its separate audit ledger. That feature is not the same as edge evidence and would add another relational write surface.
- Disable search-history logging and telemetry; no session IDs, background workers or distributed execution.
- Keep schema migrations and all DDL outside the runtime role.

This is still a source-derived permission inventory, not a final GRANT plan. The installed schema and exact adapter behavior must be checked before any privilege changes.



## Embedded storage path authorization

Cognee's embedded Ladybug/LanceDB handlers are permitted only inside Alice's dedicated memory root. A Cognee `DatasetDatabase` row is not, by itself, proof that its graph/vector URL is safe.

Before opening, writing, compacting, forgetting or deleting a dataset, MemoryGateway must:
- derive the expected owner directory and dataset filenames from the immutable, server-resolved service-user and dataset UUIDs;
- canonicalize the configured `SYSTEM_ROOT_DIRECTORY` and candidate paths (including symlinks);
- require exact equality with the expected Ladybug and LanceDB paths under `<SYSTEM_ROOT_DIRECTORY>/databases/<service-user UUID>/`;
- reject remote URLs, absolute paths outside the expected location, unexpected filenames, path traversal, symlink escapes and inconsistent metadata;
- fail closed on any mismatch; never let request data, model output or mutable Cognee metadata redirect storage operations.

Ladybug initialization may create its local graph schema, but its upstream initialization also contains WAL deletion/migration recovery and a JSON-extension loader with a remote-install fallback. Alice must verify the exact compatible bundled extension and prevent runtime network fallback. WAL repair and graph-file migration are operations on Alice's own memory, so they may run autonomously when strictly confined to the authorized memory root; log them and include them in backup/recovery planning. Updating Cognee itself remains an operator-controlled software change.

LanceDB normal writes may create a missing collection and evolve a collection schema after recognized drift; cognify also performs bounded local compaction. These are allowed only after the exact store path is authorized and remain confined to Alice's memory store. Cognee's broad vector `prune()` wipes every collection and the local store; it is not a MemoryGateway operation and must never be exposed.

These controls preserve Alice's approved autonomy over her own memories and datasets. They do not introduce human confirmation for normal memory forgetting. They prevent memory operations from crossing the dedicated filesystem boundary.

### Autonomous recovery of damaged derived memory

Inspection remains read-only: it validates the owner, exact dataset ACL, Cognee storage metadata, canonical paths, source-record ownership and filesystem object types without opening LanceDB or a damaged Ladybug database. Native store inspection is not a prerequisite for recovery because recovery replaces only the two derived stores at the exact verified paths.

When every remaining original source file is present and verified, the dataset metadata and ACL match, all graph/vector paths are confined to the dedicated memory root, and no Ladybug checkpoint-recovery artifacts are pending, Alice may autonomously:
- evict the cached graph/vector engines for that dataset;
- remove only that dataset's Ladybug graph file and LanceDB directory through the pinned Cognee handlers, then clean up only the explicitly enumerated graph companion files beneath the same verified owner directory;
- verify that those exact derived stores are gone;
- initialize fresh stores and run a full, non-incremental cognify from the preserved source records.

This is a dataset-scoped replacement operation, not a call to global `prune()`, a system-wide cleanup, or server administration. It does not delete the dataset's relational source records or raw files. If rebuilding fails, the result must be reported as partial; Alice must not claim that the memory is restored, and the preserved sources allow a later retry.

If checkpoint artifacts are present, a path is a symlink or unexpected object type, the metadata/ACL does not match, or source files cannot be verified, recovery must stop without removing those stores. Checkpoint artifacts remain intact for a separately reviewed native recovery path.

If an individual-item deletion encounters a damaged derived store, Alice may replace the dataset's derived stores, retry deletion of the selected source item, and rebuild the remaining dataset from verified source files. Clearing a dataset's derived memory may use the same scoped store replacement but must retain all source records and files. Deleting a whole dataset uses Cognee's owner-scoped dataset handler lifecycle so a damaged graph/vector store is not opened merely to delete it; it must still verify exact store and source-path ownership, remove dataset search/session/evidence state, and report failure rather than success if cleanup is incomplete. If the selected item can be deleted safely but some other source files are unavailable afterward, Alice must not run cognify or claim a rebuild; it may return a partial result containing the item's deletion receipt, retain the remaining source records/files, and report that derived memory remains unavailable until those sources can be restored.

None of these operations promises forensic or byte-level erasure. Logical forgetting and dataset deletion remain subject to the previously documented storage-engine deletion and compaction semantics.



## Literal-text ingestion requirement

MemoryGateway must wrap every bounded memory string in Cognee's `DataItem(data=text, literal_text=True)` before calling `remember()`. Do not pass raw strings directly: Cognee's normal ingestion path can interpret URL- or path-shaped strings as sources, and local SDK calls may accept local file paths by default. The literal-text flag ensures memory content is stored verbatim rather than fetched from the network or read from the filesystem.

The gateway call must use the trusted existing dataset UUID and explicit service User, with no session ID, `run_in_background=False`, `self_improvement=False`, and no caller/model-controlled `RememberKwargs`, loaders, content types or pipeline options.

Configure `DATA_ROOT_DIRECTORY` separately from `SYSTEM_ROOT_DIRECTORY`. In pinned Cognee 1.6.11, literal text is stored content-addressed as `text_<md5>.txt` directly below the configured data root; non-text stored payloads use a `<content-hash>/<filename>` key. This is a deployment-wide shared file namespace, not a per-owner or per-tenant directory tree. Cognee's stored-file claim/refcount cleanup protects files still referenced by any Data row. Require a dedicated Alice-owned root, canonical path containment, symlink rejection, disk quota/backup coverage and global reference-count-aware deletion semantics.



### Validate storage metadata before entering Cognee dataset context

Cognee's `set_database_global_context_variables()` resolves the dataset owner from the dataset row, loads its `DatasetDatabase` metadata, and then binds graph, vector and file-storage ContextVars. It constructs the Ladybug graph file path under `SYSTEM_ROOT_DIRECTORY/databases/<owner UUID>/<graph_database_name>`, but takes the LanceDB URL directly from `DatasetDatabase.vector_database_url`. Therefore path authorization must happen in Alice's own pre-context authorization phase, before entering Cognee's dataset context or calling any operation that may resolve/open an engine.

For the selected local providers, validate exact metadata values:
- owner UUID equals the immutable configured Alice service-user UUID;
- graph provider/handler are the approved Ladybug values and graph database name is exactly `<dataset UUID>.lbug`;
- vector provider/handler are the approved LanceDB values, vector database name is exactly `<dataset UUID>.lance.db`, and vector URL is exactly the canonical path `<SYSTEM_ROOT_DIRECTORY>/databases/<owner UUID>/<dataset UUID>.lance.db`;
- graph path, vector path and configured root all resolve beneath the canonical dedicated system root, with no symlink escape;
- the dataset UUID is the already-authorized server-side UUID, never a request or model selector.

Cognee's file-storage adapter receives the configured `DATA_ROOT_DIRECTORY` directly; it does not append an owner or tenant UUID. Alice therefore validates every selected `raw_data_location` and non-null `original_data_location` against that one canonical root, checks every existing path component with `lstat()`, rejects symlinks (including links that point back inside the root), and requires regular files. Dataset graph/vector paths remain separate and deterministic beneath `SYSTEM_ROOT_DIRECTORY/databases/<service-user UUID>/`. Only after the relational metadata and these paths are validated may Alice enter the Cognee dataset context.


### Session/cache isolation for scoped forgetting

Cognee's item- and dataset-scoped forget paths invoke session invalidation helpers. In Cognee 1.6.11 those helpers return without cache I/O only when the SessionManager has no cache engine. get_cache_engine() returns None only if both CACHING=false and USAGE_LOGGING=false; either flag being enabled constructs the selected cache backend.

The Alice Cognee process must set and verify both flags as false. Keep Cognee session IDs absent. Under that configuration, scoped item/dataset forgetting does not connect to Redis, SQLite/Turso/PostgreSQL cache or Tapes. Never expose forget(everything=True) regardless; it has global cross-dataset semantics and is outside the MemoryGateway contract.

## Replacement and merge failure semantics

Replacement and merge are owner- and dataset-scoped memory operations. Alice does not need human confirmation to correct, consolidate, or forget her own memories. The implementation must preserve recoverable source data and report partial outcomes honestly; it must not turn a storage failure into a permission prompt.

The required sequence is:

1. Resolve the dataset and source item UUIDs from the authenticated Alice service-user/tenant scope. Reject missing, duplicate, cross-dataset, or foreign source IDs.
2. Before ingestion or deletion, verify the dataset ACL, exact graph/vector metadata and paths, and every current source file. If any source path is unsafe or any source file is unavailable, stop before changing the selected memories.
3. Ingest the replacement/merged text as literal text into that same dataset, with no session, background execution, caller-supplied loaders, or pipeline options. Keep every selected source record until Cognee reports completion, identifies exactly one replacement item, and the relational row proves that item belongs to the same owner and dataset.
4. Serialize the full operation with the dataset lock. Delete only the selected source IDs other than the replacement ID (Cognee may deduplicate an identical replacement to an existing selected item).
5. Treat exceptions, malformed receipts, and ambiguous deletion receipts as partial operations, not as success. Reconcile actual surviving source IDs from the owner/dataset-scoped relational records; do not infer deletion from an exception boundary or from an unverified receipt.
6. If a delete may have left graph/vector state inconsistent, inspect the exact dataset recovery boundary. When ACL, metadata, paths, checkpoint state and all remaining source files permit recovery, Alice may autonomously replace only that dataset's derived stores, retry deletion only for selected source IDs still present, and rebuild from all remaining verified source records.
7. If verification or rebuilding cannot complete, return a partial result with the replacement ID, confirmed removed IDs, remaining source IDs, and recovery status. Never claim a successful merge/replacement or a restored index when either is unconfirmed. Preserve all source records/files that have not been confirmed deleted.

A failed replacement ingestion leaves the selected source memories untouched. Because Cognee may fail after partially persisting an additional item, the failure must not be described as proof that no additional record exists; subsequent inspection/recovery remains owner- and dataset-scoped. A successful replacement with incomplete source deletion may temporarily leave both the replacement and one or more original memories. That is a truthful partial state, not a reason to delete more broadly or request human authorization.

These operations never invoke global vector pruning, alter another dataset, change server permissions/configuration, or grant Alice server-administration capabilities. Recovery is autonomous only within the already-authorized personal-memory boundary.

### PostgreSQL source reconciliation and derived-store consistency

PostgreSQL's owner/tenant-scoped `data` rows are the authoritative inventory of source memories. A graph/vector database is derived state: its contents are not treated as proof that a source memory exists, nor as a reason to reject a valid PostgreSQL source record.

The read-only recovery inspection must validate both `raw_data_location` and every non-null `original_data_location` for each source row. Each managed location must be a local `file://` URI whose normalized path remains below Alice's canonical `DATA_ROOT_DIRECTORY`; every path component must be free of symlinks, intermediate components must be directories, and the final component must be a regular file. A missing, unsupported, inaccessible, outside-root, symlinked or wrong-type location makes source verification incomplete and blocks destructive derived-store replacement. A null original location is permitted for literal-text memories.

The inspection reports a reconciliation summary: authoritative PostgreSQL source-record count, verified/unverified item counts, IDs of items with an unverified source dependency, and the number of distinct referenced file locations. It deliberately does not claim to inspect graph/vector contents. Those embedded stores may be damaged or internally inconsistent, and opening them merely to diagnose corruption can itself fail or mutate them.

When the exact owner, tenant, ACL, storage metadata, canonical paths, checkpoint state and every source dependency are verified, Alice may autonomously discard and rebuild only the selected dataset's graph/vector stores from the remaining PostgreSQL source records. If any prerequisite fails, preserve the derived stores and all surviving source records/files and report the incomplete reconciliation. Inspection itself remains read-only; it never deletes orphan-looking files or records, never guesses that an index entry is safe to prune, and never performs global cleanup.

A successful rebuild means Cognee completed the selected dataset's rebuild from the verified PostgreSQL source inventory. It does not mean forensic erasure of prior database pages, backups or storage snapshots. No user confirmation is required for this own-memory recovery; server administration and cross-dataset operations remain outside the gateway.

### Interrupted rebuilds and deterministic restart

The recovery implementation does not infer an exact crash phase from the presence of graph/vector files. Its read-only report exposes the observed derived-store state (`both_present`, `both_missing`, `graph_missing_vector_present`, `graph_present_vector_missing`, or `one_or_both_unverified`) and separately reports pending Ladybug checkpoint artifacts. These are observations, not a claim that a particular pipeline stage completed.

For a dataset with verified source inventory, ACL, metadata and paths and no pending checkpoint artifacts, every recovery attempt is a deterministic full restart:

1. Acquire the dataset lock and repeat all source/path/ACL checks under that lock.
2. Evict and remove only the exact dataset's graph and vector stores.
3. Run the pinned full `cognify(... incremental_loading=False, run_in_background=False, raise_on_error=True)` against the existing PostgreSQL Data records. Recovery does not call `remember()`, `add()`, or insert source Data rows.
4. Verify the active embedded adapters and graph provenance marker.
5. Re-read the owner/tenant-scoped PostgreSQL source inventory and source files. Compare the exact source item ID set with the pre-rebuild snapshot. If the set or any source dependency changed or cannot be verified, report `partial`; never claim the rebuild is complete.

This makes retry safe after interruption before store removal, between graph/vector removal, during either Cognify stage, or after Cognify completes but before Alice returns its result: the next attempt discards only the same dataset's derived stores and rebuilds again from the unchanged originals. It does not resume a half-written graph/vector pipeline in place and does not re-ingest or duplicate original Data records. A crash may leave derived stores empty or partially populated; those stores are disposable and are recreated from the authoritative sources on the next attempt.

A pending Ladybug checkpoint/WAL-recovery artifact is a separate state. The automatic path preserves it and returns `native_checkpoint_pending`; it does not delete, rename, or attempt speculative native repair. That state requires a separately reviewed, dataset-scoped native recovery procedure. A process lock file alone is reported as an observed path artifact, not proof that a live process still owns it; the dataset lock and native engine checks remain required before any replacement.

The success result is intentionally bounded: it confirms Cognee's full cognify call returned, the active graph/vector adapters and provenance marker were verified, and the authoritative PostgreSQL source ID set and source files still match the pre-rebuild snapshot. It does not claim a row-by-row forensic audit of graph nodes or vector embeddings; that requires a separately reviewed provenance-to-vector coverage audit. No new journal table, global cleanup, source-row reinsertion, or human approval gate is introduced.

### Graph provenance and vector-point reconciliation

Alice exposes a separate read-only dataset audit that compares three inventories without changing them:

1. The authoritative PostgreSQL `data` IDs for the selected owner, tenant and dataset.
2. Ladybug's per-dataset node/edge source-reference maps, checked against each artifact's delete-data snapshot and parsed source-ref dataset/data UUIDs.
3. LanceDB point IDs in the exact collections implied by each graph node's persisted `node_type` and `indexed_fields`.

The audit requires the exact reviewed Ladybug/LanceDB adapters, the persisted graph provenance marker, a stable dataset lock, verified ACL/storage metadata and verified original source files. It does not call Cognee `forget()`, the unified deletion planner, vector `delete_data_points()`, graph delete/update methods, `prune()`, or compaction.

For each graph node index collection (`<node_type>_<indexed_field>`), the audit compares expected graph node IDs with actual LanceDB row IDs and reports missing or orphaned point IDs. It also checks edge source-ref snapshots. The legacy `Triplet_text` collection is treated specially: Cognee 1.6.11 no longer writes it on the normal path, so present rows are checked against deterministic IDs of existing graph edges, but absent rows are not reported as missing. Other collections unknown to the graph inventory are explicitly reported as unclassified; Alice does not guess their ownership or scan them as if their schema were known.

Source records without any graph source-ref artifacts are reported separately because an empty/unsupported source may legitimately produce no graph nodes; this condition prevents an overall `consistent` result but does not by itself label the source record corrupt. Malformed or cross-dataset source refs, missing graph snapshots, graph/vector ID mismatches, duplicate vector IDs and unclassified collections remain visible as distinct findings.

The audit is diagnostic only. It never deletes orphan-looking points, recreates missing vectors, changes source records, or repairs provenance. A native database open may still execute the pinned adapter's documented initialization/recovery behavior; the audit itself issues no explicit graph/vector writes. Its result is `consistent` only when all known graph/vector mappings reconcile and no source remains unrepresented; unknown collections or unrepresented sources produce `incomplete`, while concrete mapping discrepancies produce `inconsistent`. An unavailable or damaged store produces `unavailable` without a cleanup attempt.

Any later repair must be a separate, dataset-scoped operation driven by these verified identities and Cognee's provenance ownership rules. Shared nodes/edges must retain every other source ref, and vector points must only be removed when the pinned planner proves the corresponding graph artifact is unowned. Unknown collections and ambiguous ownership must be preserved.


### Autonomous repair after provenance reconciliation

The read-only graph/vector audit is now the mandatory gate for the dedicated automatic repair operation. The repair runs under the same gateway operation lock and Cognee dataset lock as the destructive store replacement, then repeats the ordinary owner, tenant, ACL, metadata, canonical-path, checkpoint and complete-source-file preflight immediately before replacement.

Automatic repair proceeds only when the audit reports a concrete `inconsistent` state, every existing vector collection is classified by the pinned node-index mapping or the explicitly supported legacy `Triplet_text` mapping, and all node index metadata is valid. It then replaces only this dataset's exact Ladybug and LanceDB stores and performs the existing full non-incremental rebuild from the unchanged PostgreSQL source records. Unknown collections, invalid index metadata, an incomplete/unavailable/consistent audit, missing stores, or any failed source/path/checkpoint preflight block the destructive step without asking for human approval and without changing source records or files.

After rebuilding, Alice runs the provenance/vector audit again while still holding the operation and dataset locks. The operation is reported as repaired only if the ordinary source-inventory verification succeeds and the post-rebuild audit reports `consistent`. Any other result is `partial`, not success; original source records and files remain authoritative and the audit findings are returned. The general manual rebuild operation remains separate and does not bypass its existing safety preflight.

This repair intentionally does not attempt selective node/edge/vector deletion. Full replacement is safer here because it reconstructs the dataset's derived stores from verified originals and avoids guessing about shared graph artifact ownership. It never invokes global `prune()`, touches another dataset, or treats unclassified collections as disposable.


Dataset lifecycle DML is deliberately bounded: runtime may INSERT/DELETE Alice-owned `datasets`, INSERT `dataset_database` metadata, and INSERT/DELETE only the three approved ACL entries. It may not rename datasets, mutate dataset configuration, or write the global `permissions` catalogue. Dataset deletion relies on the verified `dataset_database.dataset_id ON DELETE CASCADE` and the ORM's ACL/configuration delete-orphan cascades. Do not call Cognee 1.6.11's public `create_authorized_dataset()`: it grants the extra `share` permission and its helper can try to create missing permission catalogue entries. Dataset creation must use an Alice-owned atomic adapter that resolves only pre-existing `read`, `write`, and `delete` permission rows. The history tables `queries` and `results` allow only `dataset_id` and `user_id` column SELECT plus scoped DELETE; their question/answer columns are not readable by the runtime role.


### Dataset lifecycle partial-failure contract

The pinned Cognee 1.6.11 lifecycle is not atomic across relational rows, route state, embedded files, and source-file reference counts.

Dataset creation must be one Alice-owned PostgreSQL transaction: resolve the already-existing `read`, `write`, and `delete` Permission rows before inserting anything, then insert the Dataset and exactly three ACL rows together. If a required Permission row is absent, fail without creating the Dataset. Do not use Cognee's public `create_authorized_dataset()` or `give_permission_on_dataset()`: they commit dataset/ACL operations separately, include `share`, and may create Permission catalogue rows.

On first dataset-context provisioning, the pinned Ladybug handler returns deterministic metadata without creating the graph file. The LanceDB handler ensures the shared owner directory exists and returns the deterministic vector URL without creating the vector database file. Cognee inserts the DatasetDatabase row only after both handlers return. A failed metadata insert may therefore leave an empty shared owner directory, not a fully provisioned graph/vector pair. Never remove the owner directory as cleanup; it may contain other datasets. Concurrent first-use callers use deterministic names and reconcile the DatasetDatabase primary-key winner, but Alice must verify the winning row's exact owner, provider, handler, names and canonical URLs before using it.

Dataset deletion runs in distinct phases: route-entry cleanup; graph-store deletion; vector-store deletion; commit of the initial relational session; per-Data-entity deletion and source-file reference-count handling; then final Dataset ORM deletion and its FK/ORM cascades. A failure between any phases can leave a partial state. In particular, graph deletion may succeed while vector deletion fails, or physical stores may be gone while some source rows and the Dataset row remain. MemoryGateway must report `partial`, reconcile actual remaining source IDs and file references, and retry only after repeating exact owner/tenant/ACL/metadata/path checks under the dataset lifecycle lock.

Before either physical deletion handler runs, validate the DatasetDatabase metadata against the exact approved Ladybug/LanceDB providers and handlers, immutable owner UUID, trusted dataset UUID, canonical per-dataset filenames and canonical roots; reject symlinks and path escapes. Validate the separate global route-store path before route cleanup. If route cleanup or path validation fails, stop before physical store deletion. If DatasetDatabase metadata is missing, do not guess filenames or scan for similarly named files.

No retry may invoke global `prune()`, remove an owner-level directory, inspect/delete another dataset's files, or infer orphan ownership from filenames. These are source-level lifecycle findings; deployed FK/ORM cascade definitions and physical filesystem behavior must still be verified before any runtime provisioning or deletion is enabled.


Cognee's per-item delete has an additional non-atomic boundary: it commits the exact Data-row deletion first, then deletes edge evidence, then attempts reference-counted cleanup of the raw and original managed files. MemoryGateway must snapshot both file locations and the selected Data IDs before deletion. If evidence cleanup fails, reconcile only the evidence for those exact deleted IDs in the same dataset. If file cleanup fails, retry only after rechecking all-dataset references, concurrent file claims, canonical data-root containment and symlink safety. Cognee's own managed-file check is weaker than Alice's canonical-path policy and is not an authorization check.

If a process interruption loses the pre-delete file-location snapshot, Alice must not scan the data root or delete files merely because they appear unreferenced. Preserve any location whose ownership cannot be independently proven and return a partial outcome. Deletion is complete only after routing state, both derived stores, selected source rows, associated evidence, managed-file cleanup, and final Dataset/ACL/configuration cascades are all verified.

## Session 1 review — memory call paths and tenant isolation

**Review baseline:** Alice branch `work/memory-gateway-contract-and-legacy-smoke-guard`; Cognee source pinned to `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` (1.6.11). This is a source-level review. No tests or host operations were run.

### Approved call shapes

- **Permanent remember:** MemoryGateway passes one bounded `DataItem(data=text, literal_text=True)`, an explicit service `User`, the server-resolved dataset UUID/name, `session_id=None`, `run_in_background=False`, `self_improvement=False`, and `data_cache=False`. This keeps the operation on the ordinary text add+cognify path and prevents automatic `improve()/memify`, session writes, background execution, and model-selected loader/content-type paths.
- **Recall:** MemoryGateway passes only server-resolved dataset UUIDs that have passed Alice's owner/tenant/ACL checks. It pins `SearchType.GRAPH_COMPLETION`, `scope=["graph"]`, `auto_route=False`, `session_id=None`, `record_context_usage=False`, `tool_connections=[]`, and a bounded `top_k`. Cognee's internal `authorized_search()` independently checks `read` permission for every supplied dataset.
- **Recall operation records:** The public Cognee `recall()` wrapper records a `pipeline_runs` operation row. The current runtime privilege matrix explicitly allows the required `pipeline_runs` INSERT/UPDATE. This supersedes the earlier proposal to block the public wrapper solely because it records an operation. It does not authorize query/answer history: `COGNEE_LOG_SEARCH_HISTORY=false` remains mandatory, as does `TELEMETRY_DISABLED=1`.
- **Additional recall lane:** Cognee 1.6.11 can launch an additive `SearchType.SKILLS` lookup for procedural-looking queries even when the caller explicitly requests `scope=["graph"]`. The `SKILL_GATE_ENABLED` default is true. Alice now requires `SKILL_GATE_ENABLED=false` in runtime configuration and fails closed otherwise. This prevents the extra skill lookup from silently broadening the approved recall source scope.
- **Cognify:** Alice calls `cognify()` only from the guarded dataset-recovery/rebuild path, with one explicit dataset UUID, the loaded service user, foreground execution, non-incremental processing and error propagation. It rebuilds derived state from existing verified source records; it is not a model-facing general-purpose operation.
- **Memify/update:** Alice does not call Cognee `memify()` or `update()`. Automatic self-improvement is disabled. Corrections and merges use replacement-first literal ingestion followed by deletion of exact selected source IDs after verifying their owner, tenant and dataset.
- **Forget:** Single-item deletion passes the exact dataset UUID, data UUID, explicit service user and `delete_dataset_if_empty=False`. Dataset deletion uses the separately reviewed dataset-scoped lifecycle path; no global `prune()`, `everything=True` or unscoped cleanup is exposed.

### Isolation checks

- Dataset-name and UUID resolution is constrained by both `Dataset.owner_id == service_user_id` and `Dataset.tenant_id == expected_tenant_id`; a model-supplied UUID is only a selector, never authorization.
- Alice's read-only authorization path verifies the authenticated human, service principal, tenant ownership and membership, active tenant, administrative-role/capability exclusions, dataset owner/tenant, storage metadata and the exact service-only `read`/`write`/`delete` ACL.
- Source-item reads and replacement/merge source inventories are constrained by the exact dataset, service owner and tenant. Cognee then independently enforces the corresponding dataset ACL on its public read/write and per-item delete operations. Dataset-level deletion uses Alice's refreshed exact scope plus an owner/tenant row recheck before invoking the pinned low-level lifecycle helper.
- Dataset listing now validates each returned dataset against the same exact Alice authorization scope before exposing its ID/name.
- Destructive forget, clear, delete, replacement and recovery paths repeat dataset authorization after acquiring the Cognee dataset lock before proceeding with their scoped operation or derived-store replacement.
- Merge inputs are bounded to 50 unique source UUIDs; every selected ID must exist in the same authorized owner/tenant/dataset.

### Implementation corrections made

1. Dataset creation now resolves the pre-existing `read`, `write`, and `delete` Permission rows and inserts the Dataset plus exactly three ACL rows in one PostgreSQL transaction. Existing datasets are adopted only if their owner, tenant/name lookup and complete ACL already match; partial or shared ACL state is rejected rather than silently repaired.
2. Dataset authorization is refreshed under the dataset lock before destructive operations and derived-store recovery.
3. Cognee's additive recall skill-search gate is now an explicit fail-closed runtime configuration requirement.

### Remaining boundaries

This session does not close the file/evidence cleanup review. Cognee's per-item delete commits the Data row before edge-evidence and managed-file cleanup; Alice's pre-delete source-location snapshot, reference-count recheck and exact evidence reconciliation remain part of the storage/lifecycle review in Session 2. The actual PostgreSQL schema/cascade behavior and embedded-store filesystem behavior also remain unverified on the host.

No tests were executed. The user will run the test suite in the later validation phase.

## Session 2 review — local storage, shared routing and PostgreSQL schema

**Review baseline:** Alice branch `work/memory-gateway-contract-and-legacy-smoke-guard`; Cognee 1.6.11 source pinned to `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`. This is a source-level review; no database or filesystem on the host was inspected and no tests were executed.

### Local file storage and path validation

- Cognee's pinned `save_data_to_file_detailed()` writes literal text under the configured data root using its deterministic `text_<md5>.txt` name. Non-text payloads are stored using `<content hash>/<filename>`. These paths are shared across datasets and owners; the layout is not partitioned by tenant.
- Shared physical files do not grant shared memory access. Authorization remains tied to the owner/tenant-scoped Data row. Cognee's stored-file claim/refcount mechanism checks references across Data rows before unlinking a shared file and protects concurrent claims. Alice must not remove a data-root directory or unlink a file based only on one dataset's ownership.
- Alice's read-only source inventory validates both `raw_data_location` and non-null `original_data_location` as local file URIs under the canonical data root. Every existing component is inspected without following symlinks; intermediate components must be directories and the final path a regular file. Missing or unsafe source dependencies block rebuilds; unsafe paths also block destructive cleanup.
- Added `alice/memory_paths.py` as a shared lexical-containment and `lstat()` validator. Dataset store paths, the shared routing store, metadata-provided LanceDB URLs and direct memory-item reads now reject symlink components even when a symlink resolves to another location inside Alice's root. Configured `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` are also checked component-by-component before canonical-root comparison; a symlink in the root itself or any parent component is rejected rather than hidden by `Path.resolve()`.
- Dataset creation no longer assumes Cognee creates a tenant-specific data subdirectory. The configured data root is checked as a dedicated root; actual per-item file locations are checked when selected or inventoried.

### Deployment-global dataset routing

- Cognee's `dataset_routing` module maintains one deployment-global LanceDB collection named `DatasetRoute_text` in the default vector store, not in each dataset's `<dataset UUID>.lance.db`.
- The shared store is configured at exactly `<SYSTEM_ROOT_DIRECTORY>/databases/cognee.lancedb`. Alice's runtime configuration check now validates the exact absolute path and rejects symlinked path components before Cognee operations can open the global store.
- Routing row IDs are deterministic from the dataset UUID and its Data IDs. Cognee consults this collection only for an unscoped search (`dataset_ids=None)) across multiple read-authorized datasets. Alice's recall always supplies explicit server-authorized dataset UUIDs, so this lookup is bypassed; the global collection remains relevant to ingestion, route maintenance and scoped deletion. Alice never exposes an unscoped search path.
- Dataset deletion first removes only that dataset's root and document-bucket route IDs through `remove_dataset_routes()`; Cognee repeats the same scoped removal during its lifecycle helper. This idempotent first removal ensures a routing-store failure occurs before Alice purges history or evidence. `prune_dataset_routes()` / global `prune()` remain outside Alice's gateway. The routing store is nevertheless a shared resource: its exact path, backup/quota coverage, and recovery must be managed as a deployment-level store, never as a per-dataset resource.

### PostgreSQL schema and migration findings

The following describes the pinned Cognee model and migration source, not a claim that the deployed PostgreSQL database has these exact constraints.

| Relation | Source-level structure | Important lifecycle boundary |
|---|---|---|
| `datasets` | UUID primary key; owner/tenant indexed, no FK from owner/tenant in the model/frozen base | Alice enforces owner and tenant in every lookup |
| `data` | UUID primary key; nullable `dataset_id`, owner and tenant columns; lookup and listing indexes; no FK from `dataset_id` to `datasets` | Cognee dataset deletion selects all Data rows by dataset_id only |
| `dataset_database` | dataset_id primary key and FK to datasets with `ON DELETE CASCADE`; owner FK to principals with cascade | Dataset deletion removes the metadata row through FK cascade |
| `acls` | dataset FK with `ON DELETE CASCADE`; principal and permission FKs | Dataset ORM relationship also declares `cascade="all, delete-orphan"` |
| `dataset_configurations` | unique, non-null dataset_id FK with `ON DELETE CASCADE` | Dataset ORM relationship declares delete-orphan cascade |
| `provenance_edge_evidence` | indexes on dataset/edge, dataset/data/chunk, and pipeline_run; no FK to Data or Dataset | Evidence cleanup is a separate commit and must verify row attribution |
| `queries`, `results` | nullable indexed dataset_id; no FK between history rows and their parent dataset/query | Dataset history cleanup deletes every row matching dataset_id, regardless of user |

- Migration `c5d7e9f1a3b5` adds nullable `data.dataset_id` and a non-unique content lookup index. Migration `d6e8f0a2b4c6` backfills/splits legacy rows and drops `dataset_data`, but does not add a Data-to-Dataset foreign key or make `dataset_id` non-null. Rows with null dataset IDs can remain as unassigned legacy/orphan records.
- The Data model's `data_dataset_content_lookup` index is non-unique. It is a dedup lookup, not a database uniqueness or ownership constraint. The listing index `ix_data_dataset_created` supports dataset-scoped listing. Owner/tenant isolation is not enforced by a composite FK or row-level security in these models.
- The edge-evidence migration creates indexes but no foreign keys. The `Query` and `Result` models/migration add dataset_id indexes but no FK constraints; `Result.query_id` is not a database-enforced FK. These relations therefore require application-level attribution checks before broad dataset-scoped cleanup.
- The Dataset ORM declares delete-orphan cascades for ACL and DatasetConfiguration. DatasetDatabase relies on its database FK cascade. The ACL FK also has `ON DELETE CASCADE` in the migration. These are distinct mechanisms and must not be conflated.
- Cognee's `1c22e6cb5aec` reconciliation migration explicitly leaves missing constraints on existing tables out of scope. A database can therefore be stamped/reconciled for columns and indexes without proving that all expected foreign keys exist. The deployed schema's FK definitions, delete actions, nullability, and indexes still require a read-only catalog audit before enabling destructive lifecycle operations.

### Attribution guards added


Cognee's edge-evidence cleanup helper catches database exceptions and returns zero, which makes zero rows ambiguous between "nothing to delete" and "cleanup failed". Alice therefore verifies evidence attribution before cleanup, performs exact dataset/user/tenant-scoped evidence deletion itself, and verifies that no matching rows remain. After item deletion it checks whether the exact Data row is gone and reconciles only residual evidence for that dataset/data UUID. A failed or unverified cleanup is not reported as complete.

- Recovery now counts **all** Data rows with the selected dataset_id and compares that count with the rows attributed to Alice's exact service owner and tenant. Any extra or misattributed row makes `source_scope_consistent=false` and blocks rebuild, clear/reset, replacement recovery, item deletion recovery and dataset deletion.
- Before forgetting a source item, replacing/merging memories, or deleting a dataset, Alice checks that every matching query/result history row belongs to its configured service user and that every edge-evidence row matches the service user and tenant. Evidence rows that point to an existing Data row in another dataset or owner scope also block cleanup.
- Runtime PostgreSQL privileges for `queries` and `results` now permit column SELECT only on `dataset_id` and `user_id`; broad table SELECT remains prohibited. The exact matrix test was updated accordingly.
- Before item forget, replacement/merge deletion, and dataset deletion, Alice snapshots both raw and original source-file locations for the exact owner/tenant-scoped Data IDs. After deletion it rechecks references across all Data rows. A missing file with surviving references is an integrity failure; a zero-reference file that remains is preserved and reported as cleanup-pending (it may still have an active Cognee stored-file claim). Alice never unlinks a leftover file based only on a zero-reference snapshot. For dataset deletion, route rows are removed first; history/evidence cleanup then precedes Cognee's non-atomic physical-store/source-row phases, so a later failure can leave the dataset present but its auxiliary history/evidence already purged. The operation reports failure rather than claiming full deletion.
- Dataset deletion now verifies that Dataset, Data, DatasetDatabase, ACL, DatasetConfiguration, Query, Result and edge-evidence rows for that dataset are absent before reporting success. The postcondition check also exposes missing deployed FK cascades instead of silently accepting leftover metadata.
- Runtime startup now inspects PostgreSQL lifecycle foreign keys read-only and requires the exact pinned Cognee FK targets/delete actions, including DatasetDatabase and ACL/configuration cascades. It rejects unexpected FKs on the reviewed lifecycle relations and rejects a newly introduced Data.dataset_id FK until the lifecycle contract is reviewed. This does not replace the separate deployment catalog/index audit.
- Added focused unit tests for memory-path traversal, symlink rejection, path type and missing-path behavior, plus exact PostgreSQL lifecycle FK contract checks. They were added but not run.

### Remaining deployment-level requirements

- Inspect the actual PostgreSQL catalogs read-only: verify `alembic_version`, table/column inventory, all FK definitions and `ON DELETE` actions, unique constraints, nullability and index validity against the pinned models/migrations. Do not repair or migrate the database during this review.
- Verify that the global `cognee.lancedb` routing store exists at the exact canonical path, is a directory rather than a symlink, and is included in backup/quota/recovery policy. No host filesystem inspection was performed here.
- The content-addressed data root is physically shared across owners by Cognee design. Keep its permissions private to the Alice service account; never expose direct path selection to the model. Per-owner/tenant logical isolation is enforced by Data-row attribution and the gateway, not by separate directory names.
- Cleanup snapshots currently live only for the duration of the gateway operation. Session 3 Part 2 confirmed that crash-resumable deletion requires a separate Alice-owned PostgreSQL journal and operator-controlled migration; no existing Cognee table or unreviewed filesystem journal is safe to repurpose. Until that relation and its exact runtime DML preflight exist, if the process stops after Cognee commits a Data deletion but before post-delete file verification, Alice must preserve any uncertain file, must not scan the data root, and must report the operation as incomplete.
- A path check followed by a later filesystem open is not an OS-level file-descriptor capability boundary. The deployment must prevent untrusted local processes from replacing storage directories between validation and use; the Alice service account/root ownership model is part of that protection.



## Session 3 — Part 2: recovery, retries and durable cleanup intent

### Root-path preflight correction

The identity resolver now validates the original `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY` values with the shared `lstat()`-based root validator **before** any canonicalization. Resolving a path first would hide symlinks in the configured root or its ancestors. Missing, inaccessible, non-directory or symlinked components fail closed. The two roots must still be distinct and non-nested. This is an Alice-side source correction; no host paths were inspected or changed.

### Recovery and rebuild idempotency

The guarded rebuild path has a restartable source-of-truth boundary:

- PostgreSQL `data` rows and their verified managed source files remain authoritative. Rebuild discards only the selected dataset's exact Ladybug and LanceDB stores, then runs foreground, non-incremental `cognify` against that same dataset UUID with caching disabled.
- Recovery re-runs owner/tenant/ACL/storage/source checks after acquiring the dataset lock and compares the post-rebuild source-ID inventory with the pre-rebuild inventory.
- If the process stops after the derived stores are dropped or while `cognify` is rebuilding them, a later recovery can re-inspect the same source inventory, drop only those exact derived stores again, and rebuild from the unchanged source rows. This does not require re-inserting source records and does not use global routing `prune()`.
- A completed `cognify` call is not sufficient for success: the post-rebuild source inventory, source files, ACL and storage metadata must still match. When the stricter repair path is selected, the graph/vector reconciliation must also pass.
- This restartability applies to derived-store reconstruction. It does **not** make source deletion, edge-evidence cleanup or file cleanup durable across process interruption.

### Durable deletion-intent decision

No existing Cognee relation is semantically safe for Alice's cleanup journal:

- `pipeline_runs` records Cognee pipeline executions and is written/updated by Cognee. Reusing it for a multi-phase Alice deletion would mix unrelated lifecycle semantics and could make Cognee's own run-state updates ambiguous.
- `queries`, `results`, `provenance_edge_evidence` and `dataset_configurations` have independent domain meanings and are not journal storage.
- The current runtime DML allowlist contains no Alice-owned journal relation. No migration framework or Alice-owned lifecycle table is present in this repository baseline.
- A JSON file under the Cognee system root would need its own pre-provisioned ownership/mode contract, descriptor-relative no-follow I/O, atomic replacement, directory/file `fsync`, crash-safe enumeration and retention policy. The current path validator performs safe path inspection but is not itself a file-descriptor capability; silently treating a normal path check followed by file writes as a durable journal would introduce a time-of-check/time-of-use gap.

**Decision:** Part 2 does not repurpose Cognee tables or introduce an unreviewed filesystem journal. A durable journal must be an Alice-owned PostgreSQL relation created by a separate operator-controlled migration, with runtime DML granted only on that exact relation. The migration must not add a cascading FK to `datasets` or `data`, because an intent must survive the deletion it records.

The required journal contract is:

| Field | Purpose |
|---|---|
| `operation_id` UUID primary key | Stable identity for one lifecycle attempt |
| `owner_id`, `tenant_id`, `dataset_id` UUID | Immutable authorization scope; never inferred from journal payload |
| `operation_kind` | Closed enum: item forget, replacement/merge, or dataset deletion |
| `phase`, `status` | Monotonic lifecycle state and pending/completed/blocked outcome |
| `source_snapshot` JSONB | Exact Data UUIDs and both raw/original file URIs captured before deletion |
| `storage_snapshot` JSONB | Exact approved provider/handler tuple and canonical per-dataset store metadata needed to reconcile a partial delete |
| `revision` BIGINT | Compare-and-swap version for monotonic state transitions |
| `created_at`, `updated_at`, `last_error` | Durable recovery diagnostics without storing credentials or source content |

The migration and preflight enforce non-null owner/tenant/dataset scope; closed operation/phase/status constraints; JSON object shape; non-negative revision; one active intent per owner/tenant/dataset; no foreign keys; and an exact pending-intent index. Runtime access is column-scoped: SELECT on the table, INSERT only on the initial identity/snapshot fields, and UPDATE only on phase/status/revision/timestamps/error. The runtime role has no DELETE, table-wide INSERT/UPDATE, DDL, ownership, TRUNCATE, REFERENCES or trigger privileges. Both bootstrap preflight and `verify_cognee_runtime_configuration()` verify column types/nullability, constraints, indexes, isolation properties and effective column-level DML grants before destructive gateway operations are enabled. The migration and grants remain separate administrative actions and were not applied here.

Until that contract exists, the gateway's existing conservative behavior remains mandatory: preserve a zero-reference file if its exact cleanup state cannot be re-established, report partial rather than success, and never scan the data root for orphan-looking files. A crash may leave an uncertain file or partial dataset deletion; it must not cause Alice to guess a path or widen cleanup scope.

### Concurrency and pool boundary

The deployment-wide advisory lock is transaction-scoped and currently holds one connection from Cognee's async relational engine while the protected operation runs. Cognee may need another connection from that same pool during the operation. This source change does not establish the deployed pool size or PostgreSQL connection budget. Before enabling concurrent workers, preflight must prove that the runtime pool can supply the lock connection plus the operation's own relational connection (and that database connection limits leave headroom), or the lock must be moved to a separately managed connection pool. A one-connection pool can deadlock while the lock holder waits for a second Cognee connection. No pool configuration or server state was changed in this review.

### Verification boundary

- No tests were run.
- No migration, grant, database schema, host filesystem or service configuration was changed.
- The durable journal is a documented prerequisite, not an implemented feature in this commit.
- The installed PostgreSQL schema, advisory-lock pool behavior, filesystem ownership/modes and Cognee runtime remain unverified.


## Durable cleanup journal — initial implementation

The Alice-owned relation is defined in `migrations/001_alice_memory_cleanup_intents.sql`. It has no foreign keys by design, so the operation record survives Cognee dataset/data deletion. The runtime role receives table SELECT plus column-scoped INSERT/UPDATE only; it cannot DELETE journal history or rewrite owner/tenant/dataset identity and snapshots. Its exact role name must be supplied to the operator's separate GRANT step. The migration is never executed by Alice.

`alice/memory_journal.py` persists an immutable owner/tenant/dataset scope and exact source-location snapshot before a destructive step, then advances phase/status with a revision compare-and-swap. A partial unique index allows only one pending destructive intent per owner/tenant/dataset. A journal insert failure prevents the source deletion from starting.

The runtime Cognee identity check validates the exact journal schema and its column-level DML allowlist. The read-only bootstrap preflight independently validates column types/nullability, all named constraints, absence of foreign keys/triggers/RLS, and both pending-intent indexes; it never applies the migration. The separate authorization database role remains read-only.

The gateway records item-forget, replacement/merge and dataset-deletion intents before their destructive phases. Item-forget records source deletion, evidence reconciliation and file verification. Replacement/merge records the exact replacement item ID alongside its source-deletion phase. After restart, recovery must first prove that replacement row still exists under the same owner, tenant and dataset; missing or malformed replacement identity blocks recovery and preserves the originals. It then revalidates exact source IDs/locations, resumes remaining deletes, reconciles evidence and rebuilds only that dataset's derived stores. Dataset deletion records routing removal, auxiliary cleanup, Cognee deletion reconciliation and file verification, including the verified storage-root/provider tuple and deterministic graph/vector paths. Pending intents are resumed by `recover_pending_cleanup_intents()`, which runs before new memory mutations (creation, ingestion, rebuild, clear, forget, replacement/merge and dataset deletion). Dataset-deletion intents resume the exact remaining steps: if the dataset row still exists, Alice revalidates its ACL, storage metadata, source inventory and paths before retrying scoped deletion; if the row is already absent, Alice verifies all relational children are gone before reconciling routing, tombstone and exact graph-store companions. Any mismatch leaves the intent pending and blocks another destructive operation. There is not yet a background startup scheduler. An intent is completed only after all applicable postconditions pass; uncertain files remain preserved.


### Operator grant (separate from the migration)

After applying the migration with the intended schema on `search_path`, an administrator must grant the Cognee runtime login exactly:

```sql
GRANT SELECT ON TABLE <configured_schema>.alice_memory_cleanup_intents
TO <alice_cognee_runtime_role>;
GRANT INSERT (
    operation_id, owner_id, tenant_id, dataset_id, operation_kind, phase,
    status, source_snapshot, storage_snapshot, revision, created_at, updated_at
) ON TABLE <configured_schema>.alice_memory_cleanup_intents
TO <alice_cognee_runtime_role>;
GRANT UPDATE (phase, status, revision, updated_at, last_error)
ON TABLE <configured_schema>.alice_memory_cleanup_intents
TO <alice_cognee_runtime_role>;
```

Replace both placeholders with the deployment's reviewed schema and exact runtime role identifier. Do not grant DELETE, table-wide INSERT/UPDATE, ownership, DDL, TRUNCATE, REFERENCES, TRIGGER, sequence, or schema CREATE privileges. The runtime identity preflight compares effective privileges against this exact DML tuple and rejects extra access. The separate `ALICE_MEMORY_DATABASE_URL` authorization role remains read-only and is not granted journal writes.


The migration intentionally contains no runtime grant. The operator grant is separate and exact; the preflight will reject an absent table or a runtime role whose effective privileges differ from the reviewed DML allowlist. The authorization connection configured by `ALICE_MEMORY_DATABASE_URL` remains a distinct read-only role.


### Pending-intent behavior and retention

The partial unique index allows at most one pending destructive lifecycle intent per owner/tenant/dataset. New destructive operations on that dataset first try to recover the existing intent; they stop if its state is ambiguous. If the only remaining condition is an exact zero-reference source file that Cognee may still claim, Alice preserves that file and reports partial. Non-destructive memory operations may continue in that narrow case; further destructive operations remain blocked until recovery can verify the file absent or shared. The runtime role cannot delete journal history. Any retention/archival policy for completed intents is an operator-controlled administrative task and must preserve auditability.


### Recovery and reconciliation authorization-order audit

The recovery entry points enter the gateway operation guard before reading the owner-scoped recovery inventory. Dataset rebuild and repair then resolve the Cognee service user and exact dataset scope, acquire Cognee's per-dataset lock, re-inspect the authoritative source inventory, and refresh dataset authorization before replacing derived stores. The recovery inspection itself uses only the dedicated read-only authorization connection; Cognee ORM and pipeline work uses the separate runtime engine.

The derived-store reconciliation module now defers its Cognee source-reference import until after the operation guard, owner authorization, and exact dataset authorization have succeeded. While holding the per-dataset lock it revalidates both the service-user/tenant identity and exact dataset authorization before opening the graph/vector adapters. A changed identity or scope returns a blocked result without inspecting the stores.

The public recovery wrapper imports the reconciliation module only after entering the guarded reconciliation function; importing the module itself no longer imports Cognee. The reconciliation audit remains read-only: unknown collections are classified as unverified and are never pruned or modified.

This is a source-level call-path audit. No tests were run, and no deployed Cognee engine, PostgreSQL connection, or filesystem state was inspected.


The source-reference parser is passed explicitly into the pure inventory helper. This keeps the Cognee import lazy while avoiding accidental dependence on a function-local import being visible as a module global.


## Gateway read-path audit — source attribution

The public remember, recall, list_memory_items and get_memory_item paths now verify that every Cognee Data row in the selected dataset belongs to the configured Alice service user and tenant before reading or adding memory. This is separate from dataset ownership and ACL validation: Cognee's Data.dataset_id does not have a database-enforced owner/tenant composite constraint, so a dataset-level read could otherwise include a misattributed source row. A mismatch blocks the operation rather than silently returning only the rows that happen to match Alice.

The item-detail response also resolves and returns the selected dataset's actual name; it must not rely on an unbound local variable.

These are source-level changes with offline unit coverage for the attribution guard. They do not inspect or modify the deployed database, run Cognee, or change PostgreSQL privileges. The operator runs the test suite locally.


## Recovery tool routing audit

The model-facing recover-memory tool must enter through MemoryGateway.rebuild_dataset_memory, not call the lower-level recovery module directly. The gateway first resumes pending durable cleanup intents and blocks an ambiguous destructive operation before delegating to the guarded rebuild path. Read-only inspection may continue to call the recovery inspection module directly because that entry point independently acquires the operation guard and uses the read-only authorization connection.


### Blocked cleanup intents remain visible

A journal intent with status blocked is unresolved state, not an absent intent. Pending-intent inspection includes both pending and blocked records; recovery reports blocked records as partial without attempting to mutate them. This keeps subsequent destructive operations fail-closed instead of silently proceeding because a blocked journal row was filtered out.


## Model-facing memory tool boundary audit

Every model-facing memory read or mutation tool delegates to the corresponding `MemoryGateway` method. The recovery-inspection tool is the sole exception: it calls the read-only `inspect_dataset_recovery` entry point, which independently acquires the memory operation guard and uses the restricted authorization path. Model-facing tool functions do not import Cognee directly. AST regression tests cover this routing boundary so a future tool cannot accidentally bypass owner, tenant, dataset, journal, or lifecycle checks.

This is source-level wiring coverage only. It does not execute Cognee, prove deployed PostgreSQL grants, or replace the runtime authorization and dataset-attribution checks inside the gateway.

## Destructive-operation journal race guard

Destructive lifecycle methods first attempt pending-intent recovery, then acquire the cross-process memory operation lock. Because another worker could create a new cleanup intent between those two lock acquisitions, each mutating lifecycle entry re-reads the exact owner/tenant/dataset journal scope **after** acquiring the operation lock and before changing memory. Forget, replacement/merge and dataset deletion stop if any pending or blocked intent exists. Memory ingestion also rechecks its exact dataset scope and blocks unresolved intents, except for the same verified preserved-file residue. Clearing, rebuilding and repairing derived stores retain the narrow exception for pending item-forget or replacement/merge intents already at `evidence_reconciled`, and only when a fresh source-file check confirms that the sole remaining condition is a preserved zero-reference file. This closes the recovery-to-operation race without widening any dataset or filesystem scope.


## Embedded storage adapter gate — pinned Cognee 1.6.11

A source review of Cognee commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805` confirms that selecting Ladybug/LanceDB does **not** yet provide a no-provisioning runtime.

The pinned Ladybug adapter performs the following during engine initialization:

- Creates the `Node`, `EDGE` and `GraphMetadata` tables through `CREATE ... IF NOT EXISTS` in `_ensure_schema()`.
- Ensures the graph parent directory exists before opening the database.
- If database open fails, it may remove a WAL after a WAL-related error, or detect and run a Ladybug version migration before retrying.
- Calls `install_json_extension_local()`; when no bundled extension directory is present, that helper creates a temporary database and attempts `INSTALL JSON`.
- The live connection's `load_json_extension()` tries the named extension, then a bundled binary, then falls back to `INSTALL JSON` from the remote repository. A missing/incompatible binary can therefore cause a network attempt.
- Graph-engine resolution calls `initialize()` for a newly resolved engine, so these behaviors are not confined to an explicit bootstrap command.

The pinned LanceDB adapter lazily opens its configured URL through `lancedb.connect_async()`. Its normal `create_data_points()` write path checks for a missing collection and calls `create_collection()`, which creates a LanceDB table. A missing collection is therefore currently treated as a provisioning opportunity rather than an integrity error. The dataset handler also creates the owner database directory during dataset metadata provisioning; that lifecycle action must remain distinct from ordinary access to an already-provisioned dataset.

**Decision:** do not enable the current upstream Ladybug/LanceDB adapters as Alice's runtime adapters. `ENABLE_AUTO_MIGRATIONS=false` does not disable the graph adapter's own schema setup, WAL recovery, version migration, extension installation or LanceDB collection creation.

The next implementation must supply Alice-owned, version-pinned adapters (or a narrowly maintained Cognee patch) with two distinct modes:

1. **Operator/bootstrap mode:** explicitly provisions the exact graph tables, graph metadata table, compatible local JSON extension, per-dataset vector collections and required directories. It is never callable by model-facing memory tools.
2. **Alice runtime mode:** verifies the existing graph schema, graph metadata/provenance marker, extension binary/version, exact graph/vector paths and required LanceDB collections; it opens existing stores without creating missing resources. Missing or incompatible resources fail closed. It must not delete WAL files, run Ladybug migrations, download extensions, create LanceDB collections, or create directories as a side effect of ordinary recall/remember.

This adapter boundary must preserve the existing MemoryGateway owner/tenant/dataset authorization, journal, lock, source-attribution and recovery contracts. Alice's autonomous repair authority applies to her memory data and derived stores only within the reviewed dataset scope; it does not authorize an implicit schema upgrade, package installation, extension download or host-level provisioning.

The exact Ladybug catalog queries and bundled-extension resolution must be tested against the installed pinned Ladybug build before implementation is accepted. LanceDB's local open semantics and the exact collection inventory must likewise be verified against the pinned LanceDB version. Do not infer either from a different Cognee release or its current default branch.

**Status:** source-level blockers confirmed; no adapter patch, provider change, host configuration, database change or runtime operation was performed. This is a design gate, not a claim that the embedded backend is ready.



## Cognee adapter-registry integration audit — pinned 1.6.11

The pinned Cognee source exposes supported extension registries for both embedded engines:

- `cognee.infrastructure.databases.graph.supported_databases.supported_databases`, populated through `use_graph_adapter(name, adapter)`.
- `cognee.infrastructure.databases.vector.supported_databases.supported_databases`, populated through `use_vector_adapter(name, adapter)`.

Both engine factories check these registries **before** their built-in provider branches. A runtime registration under the existing provider keys `ladybug` and `lancedb` can therefore intercept the normal factories without changing persisted provider names, environment configuration, or Cognee source. The factories pass the ordinary connection arguments to the registered adapter classes.

Dataset routing is a separate registry: `supported_dataset_database_handlers`, populated through `use_dataset_database_handler(name, handler, provider)`. Its keys are persisted in each `DatasetDatabase` row and resolved independently for graph and vector. The stock `ladybug` and `lancedb` handlers are registered there. An Alice handler can replace those entries before dataset creation or engine resolution, preserving the existing persisted handler names while enforcing Alice's path and directory policy.

This is a viable upstream extension point, not yet a safe runtime implementation. Registration is process-global and mutable. Alice must install it exactly once, before the first dataset handler or graph/vector engine is resolved; verify that any pre-existing registry entry is either the expected Alice class or the known upstream class; reject unexpected third-party overrides; and ensure no alternate engine path bypasses the registry. Installation must be idempotent and covered by startup-order tests.

The current `_verify_active_memory_store()` deliberately checks the exact upstream adapter type and module. Alice-owned subclasses will not pass that check unchanged. The verifier must be revised to require the expected upstream base class plus an explicit, versioned Alice runtime-adapter marker and the existing method/capability contract. It must not accept an arbitrary duck-typed object or rely on class names alone.

The dataset handler registry also imports its stock handler mapping as a module-level dictionary. Alice registration must occur after that mapping is loaded and before any handler lookup; it must not modify Cognee's installed package files. The custom handlers must preserve the current per-dataset database naming and metadata contract while avoiding implicit owner-directory creation during ordinary access.

**Decision:** prefer Alice-owned subclasses registered through Cognee's official registries over a Cognee fork or monkey-patching engine factory functions. This is the narrowest integration route found in the pinned source. It does not waive the remaining work: graph initialization, extension loading, LanceDB connection semantics, missing-collection behavior, dataset lifecycle, and exact path verification still require implementation and version-pinned tests. No registry was modified and no runtime adapter was installed during this audit.


## Adapter-registry integration caveat — subprocess and local-path contract

The official Cognee registries are real extension points, but the previous section's preferred route is **not sufficient by itself** to preserve Alice's current local-engine contract.

At pinned commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, the graph factory's registered-adapter branch invokes the callable with `graph_database_url`, credentials, and `graph_database_name`. It does **not** pass `graph_file_path`, `graph_database_subprocess_enabled`, `kuzu_num_threads`, `kuzu_buffer_pool_size`, or `kuzu_max_db_size`. Those values are passed only by the built-in Ladybug branch. The vector registered-adapter branch similarly passes URL, key, embedding engine, database name and generic host/port credentials, but omits `vector_db_subprocess_enabled`; the built-in LanceDB branch is the one that calls `LanceDBAdapter.create_subprocess()` when configured.

Consequences:

- Registering an Alice subclass directly under `ladybug` or `lancedb` silently bypasses Cognee's normal subprocess factory path.
- A graph registry adapter cannot obtain the resolved local `graph_file_path` or Ladybug tuning values through the registered-call signature. Reinterpreting `graph_database_url` as a local file path is possible only if Alice's dataset handler deliberately stores that exact canonical path there and validates the persisted metadata; this is not the current stock handler contract and must not be assumed.
- A vector registry factory can receive the dataset's `vector_database_url`, but must explicitly preserve the subprocess setting and must validate the exact pre-existing local store before starting a worker. The generic registry branch itself does not do so.
- Registry callables are factories, not necessarily classes; a factory may return an Alice subclass created through a controlled subprocess constructor. The active-store verifier must validate the returned concrete adapter and its versioned Alice marker.

The dataset-handler registry is more promising for routing, but its lifecycle has separate hazards. `get_or_create_dataset_database()` calls both handlers' `create_dataset()` methods on first use. The stock LanceDB handler creates the owner directory as part of that call. Both stock handlers' `delete_dataset()` methods perform filesystem removal, including broad `remove_all()` fallbacks, and their default `resolve_dataset_connection_info()` simply returns the stored row. Alice handlers must therefore:
1. refuse ordinary runtime provisioning when the pre-provisioned owner directory or store is absent;
2. derive and validate the exact owner/dataset path from the authorized owner and dataset IDs;
3. validate persisted connection metadata again at resolution time;
4. implement deletion using the journaled exact paths and the gateway's canonical-path/symlink checks, never stock `remove_all()`;
5. keep explicit operator bootstrap separate from model-facing dataset creation and recall/remember.

**Updated decision:** keep the Cognee registries as candidate extension points, but do not register adapters yet. First define and prove an Alice factory contract that preserves subprocess isolation, exact path delivery, Ladybug resource limits, and version-pinned worker setup. If the registered factory signatures cannot provide these without repurposing untrusted connection fields or silently changing isolation, use a narrowly maintained, version-pinned integration patch at the engine-factory boundary rather than accepting the registry shortcut. No factory, handler, registry, or runtime state was changed in this audit.


## Alice embedded-engine factory contract (Cognee 1.6.11)

### Decision

Use Cognee's official graph/vector adapter registries, but **not** by directly registering the upstream adapter classes. Register Alice-owned factory callables under the existing `ladybug` and `lancedb` provider keys. Because Cognee's pinned registry branch omits critical local-engine arguments, ship a small, exact-version downstream patch to the two engine-factory registry calls. Do not monkey-patch Python functions at runtime, repurpose URL fields as filesystem paths, change provider names, or fork the full Cognee package.

The patch is limited to forwarding the already-resolved engine context to registered factories:

- Graph: `graph_file_path`, `graph_database_subprocess_enabled`, `kuzu_num_threads`, `kuzu_buffer_pool_size`, `kuzu_max_db_size`, and `graph_dataset_database_handler`, in addition to the existing provider, database name, URL and credential arguments.
- Vector: `vector_db_subprocess_enabled`, `vector_dataset_database_handler`, and the existing `vector_db_name`, URL, key and embedding engine arguments.

The patch must be pinned to Cognee commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`, applied during dependency build/deployment (not dynamically in the Alice process), and fail the build if the expected upstream context does not match. The exact patch and dependency packaging are implementation work, not part of this design-only change.

### Factory contract

Each Alice factory must:

1. Accept only the exact pinned Cognee call signature and validate every required argument.
2. Require subprocess mode to be enabled. No silent fallback to in-process database drivers.
3. Resolve the database path from Alice's authorized owner/dataset context and the handler's canonical metadata; reject relative paths, symlinks, unexpected parents, and path/name mismatches.
4. Require the existing parent directory and physical store to be present. No `mkdir`, database creation, or implicit first-use provisioning in a recall/remember operation.
5. Return an adapter with a versioned marker (e.g. `alice_runtime_adapter_version`) and a concrete upstream base class. The Gateway verifies the marker, exact Cognee version, expected base class, subprocess session ownership, and required capability flags.
6. Fail closed on an unexpected registry occupant. Registration is idempotent only when the current value is the exact Alice factory; replace only the exact known upstream registration state, never an unknown extension.
7. Be installed before any dataset-handler lookup or engine resolution. Registry state is process-global and must be validated after installation.

### Worker boundary: Ladybug

The upstream `KuzuSubprocessSession` starts `cognee_db_workers.kuzu_worker.worker_main`. That worker is not safe as Alice's runtime worker: its open path deletes a WAL after certain errors and invokes Ladybug migration with overwrite for other open errors. Its JSON extension loader can fall back to `INSTALL JSON` from the remote repository. Its optional warm-up path also creates a temporary database and attempts `INSTALL JSON`.

Alice therefore needs a dedicated worker entrypoint/dispatch, using the existing protocol and remote proxy types where compatible, with these rules:

- Opening an existing database is a plain open. Only narrowly classified transient lock contention may be retried; all other errors propagate without touching files or attempting migrations.
- WAL files are never deleted or rewritten by runtime startup.
- `OP_INSTALL_JSON` is disabled and fails closed.
- JSON loading permits only an already-available static extension or the exact locally bundled binary verified against the installed Ladybug version/platform. No remote `INSTALL` fallback.
- Database parent existence and exact path are checked before the worker opens it. The worker never creates directories or a new database.
- Adapter initialization verifies the pre-existing schema and metadata. It must not call upstream `_ensure_schema()` or `_initialize_connection()` where those methods create tables, directories, install extensions, or recover/migrate automatically.

The Alice session must own worker lifecycle, shutdown, replay, and proxy handles. If upstream proxy internals cannot be reused without invoking unsafe setup, Alice should copy only the minimal protocol/proxy boundary needed and pin it to the exact Cognee commit.

### Worker boundary: LanceDB

The upstream LanceDB worker's connect operation calls `lancedb.connect_async(url, api_key=...)` without proving the local store already exists. The upstream adapter also creates a collection when ingestion sees one missing. Alice needs:

- A dedicated worker connect operation that verifies the exact canonical local store exists before connecting and rejects a missing path. The precise behavior of local `connect_async` must be confirmed with version-pinned tests; prechecking is mandatory regardless.
- An adapter write path that treats a missing collection as corruption/incomplete bootstrap and raises a typed error. It must never call `create_table` during normal remember/ingestion.
- No directory creation, collection creation, schema evolution, or implicit store initialization in runtime open/recall/remember unless the specific operation is an authorized memory-data repair within the exact dataset and the repair contract explicitly permits it. Schema and collection provisioning remains operator bootstrap.
- A custom subprocess session/worker with lifecycle parity to the pinned upstream proxy. If the upstream LanceDB proxy cannot be reused safely, copy only its minimal protocol boundary.

### Dataset lifecycle

Cognee's `get_or_create_dataset_database()` provisions physical graph/vector resources on first use, then persists a `DatasetDatabase` row. The model-facing memory runtime must not treat that first-use path as ordinary recall/remember.

Alice's dataset handlers must provide a separate, explicit operator/bootstrap path that creates the directories, empty stores, schema and collections, and writes the routing metadata. Runtime handlers must only validate and resolve existing rows/stores. Their delete path must coordinate engine-cache eviction/close with the MemoryGateway cleanup journal and exact canonical paths; it must not call stock handlers' broad `remove_all()`.

If the Gateway encounters a missing routing row or physical store during ordinary memory work, it returns a typed not-provisioned/integrity error. It does not silently bootstrap. Alice may autonomously repair memory data and derived stores within an existing authorized dataset, but cannot use that authority to install extensions, migrate schemas, create owner roots, or provision infrastructure.

### Required acceptance tests before enabling memory

- Factory registration is idempotent, rejects unknown overrides, and precedes all factory/cache access.
- Patched factory arguments exactly preserve graph path, subprocess flags and resource limits; vector subprocess flag and store URL are preserved.
- Both adapters are Alice-marked, inherit the exact pinned base classes, and own live subprocess sessions.
- Worker import hygiene: child workers do not import the Alice application, Gateway, PostgreSQL auth or Cognee application modules.
- Ladybug: missing parent/store, wrong path, symlink, malformed schema, incompatible local JSON extension, WAL-open error, and migration-required error all fail without creating/removing/modifying files or downloading anything.
- LanceDB: missing path and missing collection fail without creating a directory, database or collection; existing store/table opens normally.
- Dataset: existing row resolution is read-only; absent row/store never triggers implicit provisioning; delete evicts/closes engines before journal-authorized exact-path cleanup.
- Ordinary recall/remember still passes ownership, tenant, dataset, source-attribution, journal, and cleanup-race guards.

No adapters, workers, dependency patches, registries, stores, or runtime configuration were changed as part of this design.


## Implementation transition gate — custom embedded workers

The target architecture requires Alice-owned Ladybug and LanceDB adapters to run through Alice-controlled subprocess workers. This requirement is not yet implemented. The current source has a deliberate transitional mismatch: `verify_cognee_runtime_configuration()` in `alice/memory_cognee.py` rejects either graph or vector subprocess mode, and `_verify_active_memory_store()` in `alice/memory_gateway.py` accepts only the exact upstream adapter classes. Do not weaken either guard or enable subprocess configuration until Alice's custom workers, factories, adapter markers, and worker-ownership checks are implemented and tested.

The stock Ladybug worker is not an acceptable substitute: its open path may delete a WAL file or invoke an overwrite migration, and its dispatch exposes extension installation with a remote JSON-install fallback. The upstream Ladybug adapter also creates parent directories and creates graph schema during initialization, including in subprocess mode. The stock LanceDB adapter creates a missing collection during normal ingestion. Subprocess isolation alone therefore does not establish the no-provisioning contract.

The implementation order and acceptance gates are specified in [Cognee 1.6.11 embedded worker implementation gates](cognee-adapter-worker-contract.md). The first implementation unit is the Ladybug worker boundary; LanceDB worker, Alice adapter factories, Gateway transition, and dataset handler lifecycle follow only after that boundary is proven. The current in-process runtime remains disabled for deployment until the transition is complete.
