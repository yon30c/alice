# Cognee bootstrap execution design

**Status:** design refinement; no provisioning implementation or host/database mutation is authorized.  
**Target:** Cognee 1.6.11, PostgreSQL relational metadata, embedded Ladybug graph and embedded LanceDB vectors.  
**Related:** [identity and bootstrap contract](cognee-bootstrap-contract.md), [read-only preflight](cognee-bootstrap-preflight.md), [Cognee call-path review](cognee-1.6.11-call-path-review.md).

## 1. Current verified starting point

The operator ran the read-only preflight against the live `alice` PostgreSQL database using the dedicated SELECT-only role. The result was `EMPTY` (exit code 2):

- all applicable static configuration, PostgreSQL endpoint, read-only role, schema, constraints, unique-index, RLS, trigger and Cognee-version checks passed;
- every inspected bootstrap table count was zero;
- no human, tenant, service-user or dataset selector was supplied;
- consequently, adapting this live `EMPTY` report with the current example configuration must fail closed with `CONFLICT` and zero proposed operations until all four stable UUID selectors are explicitly configured;
- `write_operations` was empty and `mutations_performed` was false.

This is evidence that the inspected relational state is empty and structurally compatible with the reviewed Cognee pin. It is not evidence that Ladybug/LanceDB can be initialized, that graph/vector ingestion works, or that the bootstrap is authorized to write.

## 2. Execution boundary

The bootstrap must be a separate operator-only command. It must not be reachable from chat, model tools, MCP tools, HTTP routes or ordinary MemoryGateway calls.

The command has two explicit modes:

- `plan` is the default and read-only. It repeats the preflight, resolves every configured selector, computes the exact proposed transitions, and emits a redacted plan. It must not import or call mutation helpers. A plan is descriptive only: it never authorizes or executes writes, and every non-empty proposal requires separate explicit operator approval.
- `apply` is a distinct operator action. It requires a fresh successful plan, explicit confirmation bound to that plan (for example, a displayed short digest typed by the operator), and a writable application database role. A stale plan, changed database state, changed config or changed Cognee version invalidates confirmation.

The read-only preflight role must never be reused for `apply`. The writable role must not be a PostgreSQL superuser or database owner and must have only the privileges required by the reviewed Cognee model writes. The runtime role is distinct from both read-only logins: ALICE_PREFLIGHT_DATABASE_URL is used only by operator preflight, ALICE_MEMORY_DATABASE_URL is used only for per-request SELECT-only owner/tenant/dataset authorization, and Cognee's own engine uses ALICE_MEMORY_RUNTIME_DB_ROLE. The runtime verifier enforces a separate non-owner login with no memberships, database/schema CREATE, TEMP, sequence access, large-object access, user-defined SECURITY DEFINER execution, or table access outside the explicit DML matrix in alice.memory_cognee._RUNTIME_TABLE_PRIVILEGES. The verifier performs no provisioning or grant changes; the operator remains responsible for role creation and exact grants.

## 2.1 Planner state-evidence matrix

The pure planner adapter accepts only a read-only report bound to the exact configuration and target. Top-level state is not trusted on its own; it must agree with all five selected phases (human, tenant, service identity, dataset and ACL) and the aggregate table counts.

| Preflight state | Required evidence before planning | Planner outcome |
|---|---|---|
| EMPTY | Every aggregate count is present and zero; all four selected entities and ACL are absent; all critical checks pass | ABSENT proposal only, and only when all four UUID selectors are explicitly configured |
| PARTIAL | Every aggregate count is present; at least one selected identity/tenant/service/dataset phase is verified; counts meet the minimum rows implied by every verified phase; dependencies are coherent | PARTIAL proposal only; partial identity/ownership phases, unknown observations, and unsafe ACL states are blocked |
| CONSISTENT | All five phases are verified consistent; aggregate counts support the selected identities, memberships, dataset metadata and ACL | CONSISTENT with no operations |
| BLOCKED / REVIEW_REQUIRED | Any failed critical check, selector mismatch, stale fingerprint, non-read-only evidence, or unresolvable observation | CONFLICT with zero operations |

For EMPTY, even one row in any inspected count prevents the EMPTY classification. For PARTIAL and CONSISTENT, all count fields must be available. The dedicated Alice database must have exact aggregate counts for the selected human, tenant, service identity, memberships and dataset phases; unselected principals, tenants, datasets, roles, capability grants, duplicate ACL tuples, or excess permission/ACL rows block planning. These aggregate checks complement, and do not replace, selector-bound row inspection and ACL allowlist checks.

A PARTIAL report with no verified selected phase, incomplete aggregate counts, counts below the selected-phase minimums, or a child phase present while its prerequisite is absent is rejected. No missing or contradictory evidence is interpreted as permission to create or repair records. A non-empty plan remains descriptive only and requires separate explicit operator approval; it cannot authorize or execute writes.

## 2.2 Per-operation contract (design only)

The planner's five operation identifiers are proposals, not executable commands. Each future implementation must satisfy the preconditions and postconditions below, use the configured UUIDs verbatim, and stop on any mismatch. A phase is complete only after a fresh read on a new transaction proves every postcondition.

| Proposed operation | Preconditions | Required postconditions | Safe recovery after ambiguous commit |
|---|---|---|---|
| CREATE_HUMAN_IDENTITY | Fresh read confirms the configured human UUID is absent; identity selector and target are unchanged; credential policy has separate approval | Exactly one Principal/User at the configured UUID; normal active user; is_superuser=false; no unexpected parent or administrative relationship | Re-read the configured UUID and principal/user discriminator. Continue only if exactly one row exists and every postcondition matches; otherwise stop |
| CREATE_PERSONAL_TENANT_AND_HUMAN_MEMBERSHIP | Human identity is freshly verified; configured tenant UUID is absent; no conflicting tenant or membership rows | Exactly one Tenant at configured UUID; owner_id=human UUID; explicit human user_tenants membership; human users.tenant_id=tenant UUID | Re-read tenant, membership and active-tenant selection independently. If any are missing or contradictory, stop for manual review; never call multi-commit create_tenant() to retry |
| CREATE_SERVICE_IDENTITY_AND_MEMBERSHIP | Human and tenant postconditions freshly verified; configured service UUID absent; non-login credential policy approved | Exactly one Principal/User at configured UUID; active, non-superuser, parent_user_id=NULL; not tenant owner; explicit membership; users.tenant_id=tenant UUID; no admin role or tenant-admin capabilities | Re-read principal, user, membership, active tenant and effective capabilities. Continue only if all postconditions match exactly; otherwise stop |
| CREATE_PERSONAL_DATASET_ROW | Human/tenant/service invariants freshly verified; configured dataset UUID absent; dataset owner and tenant selectors unchanged | Exactly one relational Dataset row at configured UUID with owner_id=service UUID and tenant_id=tenant UUID; no implicit graph/vector handler invocation | Re-read Dataset by configured UUID and verify owner/tenant. Do not retry if outcome remains ambiguous |

GRANT_SERVICE_READ_WRITE_ACL is a separate final relational phase, not a generic permission reconciler:

- Preconditions: the configured Dataset row, service identity and tenant are freshly verified; no duplicate ACL tuples or unexpected principals exist; the only permitted grants are read and write; the reviewed transaction/serialization strategy is active.
- Postconditions: exactly one read and one write ACL for the service principal on the configured dataset; no delete, share, other permission, or other principal grant; permission-name rows are the expected read and write entries only.
- Recovery: re-read permission rows and ACL tuples. If the exact allowlist is present, classify the phase as complete. If it is a proven strict subset with no duplicates or unexpected principals, it may be re-planned as a safe ACL-only proposal. Any excess, duplicate, or unattributed row is a hard stop. Never blindly repeat a check-then-insert grant.

### Dataset storage is a separate, currently unsupported transition

CREATE_PERSONAL_DATASET_ROW creates only the relational Dataset row. It must not implicitly invoke a graph/vector handler or create local stores as a side effect. Ladybug and LanceDB use owner-scoped local files under Alice's configured system root; their exact paths, root containment, creation, recovery and deletion require a separate verified storage transition.

Consequently, a dataset row without matching graph/vector DatasetDatabase metadata is not a completed usable dataset. Under the current preflight contract it becomes REVIEW_REQUIRED, and the planner must remain blocked rather than pretending that the five relational operations complete storage provisioning. No storage-provisioning operation is currently defined or authorized. Before any apply implementation, decide whether storage provisioning is a separate operator-controlled workflow or whether the bootstrap's completion criteria are intentionally limited to relational identity state.

### Transaction and retry rules common to every operation

1. Re-run read-only preflight and selector-bound inspection immediately before the phase; bind the plan to the exact config fingerprint, target and observed state.
2. Acquire and retain the process guard and database advisory lock for the entire relational reconciliation.
3. Use one explicit transaction for one phase; do not call Cognee convenience helpers with hidden commits.
4. Commit once, then verify postconditions in a fresh transaction.
5. On connection loss or timeout during commit, classify the result as ambiguous. Reconnect and inspect only the configured IDs and their required relationships; do not retry until the committed outcome is proven.
6. Never repair a partial identity, tenant, ownership or dataset phase automatically. Ambiguous or incomplete state requires operator review.
7. Release the lock on every exit path. Lock loss invalidates the in-flight plan and requires a new preflight.

These rules describe acceptance criteria only. They do not authorize writes, define SQL statements, or establish that the required Cognee ORM unit-of-work implementation is feasible.

## 3. Stable identity and recovery selectors

All IDs required for a phase are explicit UUIDs in protected operator configuration. The command must never invent a replacement selector after a failed or ambiguous operation, and must never adopt the first matching row.

The human, tenant and service identities are separate:

- human: normal Cognee user, `is_superuser=false`, owner of the personal tenant;
- tenant: stable configured tenant UUID, with `owner_id=human.id`;
- service: a distinct normal Cognee user, `is_superuser=false`, `parent_user_id=NULL`, not tenant owner, and an explicit member of the same tenant;
- dataset: stable configured dataset UUID, owned by the service user and associated with the configured tenant.

A selector that already exists with conflicting fields is a hard stop. Bootstrap must not demote users, reassign tenant ownership, detach parent relationships, remove roles, revoke capabilities or rewrite dataset ownership as an automatic repair.

The human's Alice application authentication and the Cognee user's required `hashed_password` are separate concerns. Before implementation, decide whether Cognee credentials are intentionally unusable random credentials (hashed and discarded) or whether a separately designed credential lifecycle is required. Never reuse the human's Alice password, print a password, or place plaintext credentials in the bootstrap report/configuration.

## 4. Serialization and transaction strategy

Use both a process-local single-run guard and a PostgreSQL advisory lock scoped to the Alice bootstrap namespace. Hold the database advisory lock for the complete relational reconciliation so two bootstrap processes cannot interleave phases.

Do not call Cognee's `create_tenant()` convenience helper unchanged: in Cognee 1.6.11 it commits tenant/active-tenant changes and user membership separately. A crash between commits leaves partial state.

Initial source inspection on the installed Cognee 1.6.11 package confirmed the following:

- `create_tenant()` creates the tenant, may update the active tenant and commits, then inserts `UserTenant` and commits separately. Do not call it unchanged.
- `add_user_to_tenant()` resolves user/tenant and checks management permission, then can commit the active-tenant update separately from the membership insert. Do not use it as an atomic bootstrap primitive.
- `create_authorized_dataset()` calls `create_dataset()` and then grants every `_DATASET_PERMISSIONS` entry; it also grants the same permissions to `parent_user_id` when present. It is unsuitable for Alice's restricted dataset policy.
- `create_user(password=None)` writes `NO_PASSWORD_SENTINEL = "!"` through `user_db.create()`; the sentinel is intentionally not a valid password hash. Direct inspection of the installed `fastapi_users.db.SQLAlchemyUserDatabase.create()` confirms it calls `session.add(user)`, `await session.commit()`, then `await session.refresh(user)`. The user row is therefore committed independently inside `create_user()`; it cannot be grouped atomically with tenant or membership creation through that public helper. This remains a candidate for a non-login Cognee identity, not an approved implementation.
- `get_unique_dataset_id()` returns a supplied UUID unchanged. For names, it derives a modern UUIDv5 from `dataset_name + user.id + user.tenant_id`, but first checks whether the legacy UUIDv5 from `dataset_name + user.id` already exists and preserves that legacy ID. `create_dataset()` then scopes its lookup by name, owner and active tenant and commits internally. Alice must not let the model choose the name or UUID used for authorization.
- `give_permission_on_dataset()` checks for an existing ACL tuple, creates a `Permission` row if missing, then adds an ACL and commits. The `ACL` ORM relationship cascades from `Dataset` with `all, delete-orphan`; however, the database has no unique constraint on `(principal_id, dataset_id, permission_id)`. The helper's check-then-insert is therefore race-prone across concurrent writers.
- `create_authorized_dataset()` grants the full `_DATASET_PERMISSIONS = ("read", "write", "delete", "share")` set. It is incompatible with Alice's least-privilege policy.
- The selected Ladybug/LanceDB handlers create embedded local stores rather than Docker containers or PostgreSQL vector schemas. A failure between local-store creation and persistence of the `dataset_database` row can still leave orphaned files. Store creation must therefore be a separate, path-verified and recoverable phase, not an incidental part of relational identity bootstrap.

The operator ran the expanded offline preflight contract suite after the latest GitHub update: all 17 tests passed. Pydantic emitted two non-fatal `schema` field-shadowing warnings.

Then implement the smallest reviewed unit-of-work path that can create the Cognee ORM records with configured IDs and one explicit SQLAlchemy transaction per relational phase. Do not bypass model invariants or fabricate discriminator values. If the supported Cognee APIs cannot honor caller-supplied IDs and the required transaction boundaries, stop and document the limitation rather than falling back to raw SQL or convenience methods with hidden commits.

For each phase:

1. acquire/retain the bootstrap lock;
2. read the exact configured IDs and all relevant relationships;
3. classify the phase as absent, already correct, partial or conflicting;
4. if absent and explicitly approved, perform only that phase's writes in one transaction;
5. commit once;
6. open a fresh read and independently verify every postcondition;
7. report the phase as complete only after verification.

A connection loss during commit is an ambiguous outcome. Do not blindly retry. Release/re-establish the lock, inspect the configured IDs and relationships, and continue only if the persisted state proves whether the phase committed. If the state cannot be determined, stop.

## 4.1 Additional source findings from the installed package

The operator inspected the relevant Cognee 1.6.11 source and ORM declarations:

- Principal is the polymorphic base with discriminator column type; User inherits from SQLAlchemyBaseUserTableUUID and Principal, while Tenant inherits from Principal. Any lower-level construction must preserve the ORM polymorphic identity and the principal row.
- User.tenant_id and the UserTenant association are distinct invariants. User.parent_user_id has ON DELETE SET NULL; the user ACL relationship cascades deletes. Never use parent-user inheritance as a substitute for explicit tenant membership.
- Tenant.owner_id is an indexed UUID column, not a foreign key. Dataset.owner_id and Dataset.tenant_id are also plain indexed UUID columns. Alice must verify referenced principals and tenant membership itself.
- Dataset.acls has ORM cascade all, delete-orphan, and ACL.dataset_id has database ON DELETE CASCADE. Dataset deletion is therefore destructive to ACL records and must remain outside automatic reconciliation.
- get_unique_dataset_id() preserves a legacy ID if a dataset with that legacy UUID exists; otherwise it uses the modern UUIDv5 including tenant ID. A supplied UUID is returned unchanged. This is a deterministic naming helper, not an authorization check.
- Ladybug/LanceDB handler creation produces owner-scoped local stores before their metadata is committed. A later relational failure can leave orphaned files; exact canonical paths and scoped cleanup/retry must be verified before provisioning is approved.

Direct inspection of the installed `SQLAlchemyUserDatabase.create()` and `.update()` establishes that both methods explicitly commit and refresh their ORM objects. The relational `SQLAlchemyAdapter.get_async_session()` context manager yields a session and closes it on normal exit; its comments state that the sessionmaker context rolls back any still-open transaction. The generic `get_async_session(auto_commit=False)` wrapper commits only when explicitly called with `auto_commit=True`. Consequently, Cognee's `create_user()` commits the user independently because its adapter method commits, not because the surrounding context auto-commits. The installed `get_user_db_context` is an `asynccontextmanager` wrapper around the `get_user_db` async generator; it constructs `SQLAlchemyUserDatabase(session, User)` around the supplied session and adds no independent commit. `SQLAlchemyAdapter.get_async_session()` yields an `AsyncSession`; on normal exit its sessionmaker context closes the session and rolls back any still-open transaction. The generic relational `get_async_session(auto_commit=False)` commits only when explicitly requested with `auto_commit=True`. This confirms the session boundary, but not the complete ORM unit-of-work behavior for Alice's proposed multi-table writes.

## 4.2 Verified ORM construction and pure planner boundary

The operator inspected the installed Cognee 1.6.11 model mappings and session helpers:

- `Principal` is the polymorphic base mapped to `principals`, with discriminator column `type` and identity `principal`.
- `User` inherits from `Principal` and the FastAPI Users UUID user model; its polymorphic identity is `user`. Its `id` is also a foreign key to `principals.id`.
- `Tenant` inherits from `Principal`, has polymorphic identity `tenant`, and its `id` is also a foreign key to `principals.id`.
- All three mappings accept an explicitly supplied UUID through their ORM constructor. This makes stable-ID ORM construction plausible, but does not yet prove that the complete principal/user/tenant/membership unit of work satisfies every database constraint and relationship invariant in one transaction.
- `get_user_db_context` wraps the `get_user_db` async generator and constructs `SQLAlchemyUserDatabase(session, User)` around the supplied session. It does not independently commit.
- `SQLAlchemyUserDatabase.create()` and `.update()` explicitly commit. The relational adapter's session context closes the session and rolls back any still-open transaction on normal exit. The generic relational session wrapper commits only when `auto_commit=True` is explicitly supplied.

A first **pure Bootstrap Planner** now exists in `scripts/cognee_bootstrap_planner.py`. It accepts immutable selector/observation records and deterministically classifies the snapshot as `ABSENT`, `PARTIAL`, `CONSISTENT` or `CONFLICT`. It can propose only the fixed, ordered identity/tenant/service/dataset-row/read-write-ACL phase labels. It has no database, Cognee, SQLAlchemy, Docker, filesystem, environment or network imports; it exposes no apply method and cannot perform writes.

The planner fails closed for missing UUID selectors, failed preflight, unknown/conflicting observations, partial identity/ownership phases, ACL partial states without an explicit safe-completion proof, and child records whose prerequisites are absent. An ACL may be completed only when the read-only verifier proves that existing grants are a subset of the exact read/write allowlist with no duplicates or unexpected principals. Its plan carries manual gates for the unresolved credential policy, transaction/recovery review and the exclusion of physical graph/vector provisioning. Offline unit tests were added but have **not** been run; the operator runs tests locally.

This planner is an internal deterministic design primitive, not yet wired to the preflight CLI and not an authorization to apply any operation. The caller that maps real preflight observations into planner states must be implemented and reviewed separately.

## 5. Phase ordering and Cognee-specific hazards

### Phase A — human principal

Resolve the configured human UUID. If absent, create a normal user with the configured UUID and a safe credential policy. Verify the corresponding `principals` discriminator row and `users` row, active state, non-superuser state, null parent, and no unexpected administrative role/capability.

Do not call `get_default_user()`, `get_authenticated_user()` or any optional-auth path.

### Phase B — personal tenant and human membership

Create the tenant, set its owner to the human, set the human's active `users.tenant_id`, and create the explicit `user_tenants` membership as one transaction. These are three separate invariants and must all be re-read. Do not rely on `users.tenant_id` to imply membership.

### Phase C — Alice service principal and membership

Create the service user separately from the human. In one transaction, establish the service user, its active `tenant_id`, and its explicit `user_tenants` membership. Verify `parent_user_id IS NULL`, `is_superuser=false`, no `admin` role, no tenant capabilities, and that the service user is not tenant owner.

Never set `parent_user_id` to the human as a shortcut for tenant membership; Cognee may inherit dataset access through that relationship.

### Phase D — personal dataset row

Use the reviewed Cognee dataset-creation method only after confirming its exact ID-generation contract. The inspected Cognee 1.6.11 path scopes dataset lookup by name, owner and active tenant and derives a deterministic dataset ID. The configured dataset selector must match the ID that this method would produce; otherwise stop rather than inserting an arbitrary row.

Verify `datasets.owner_id` and `datasets.tenant_id` directly. Those columns are not protected by foreign keys in the inspected schema.

Creating the relational dataset row is not permission to create physical graph/vector stores. Do not call `get_or_create_dataset_database()` during identity bootstrap.

### Phase E — permission names and ACLs

The live EMPTY report showed that the `permissions` table also contains zero rows. Before adding ACLs, inspect the pinned Cognee 1.6.11 permission lookup/creation helpers and their transaction behavior. The bootstrap must establish only the exact `read` and `write` permission records needed by the initial MemoryGateway, then grant those permissions to the service principal for the personal dataset.

Do not call `create_authorized_dataset()` unchanged: it grants `read`, `write`, `delete` and `share`. Do not grant `delete` or `share`.

The schema has no unique constraint on the ACL tuple. Serialize all Alice bootstrap writers with the advisory lock, check for duplicate tuples before and after insertion, and do not enable concurrent ACL writers until an approved database-level uniqueness strategy or equivalent cross-writer serialization is in place.

### Phase F — final verification

Run a fresh read-only verification using the same invariant set as preflight. Require:

- exact human/tenant/service/dataset selector matches;
- correct tenant owner, active tenant and explicit memberships;
- service identity is non-superuser, has no parent, admin role or tenant capabilities;
- dataset owner and tenant are correct;
- only service-principal `read` and `write` ACLs exist for the dataset, with no duplicates;
- no unexpected principals or grants violate the personal-dataset policy.

Only then may the relational bootstrap report `CONSISTENT`. Physical graph/vector provisioning and a disposable-dataset integration test remain separate, later operator-approved steps.

## 6. Physical storage boundary

The first identity bootstrap must not start, stop, inspect, remove or create Docker containers or volumes. Cognee's `DatasetDatabase` creation and `get_or_create_dataset_database()` path can create embedded Ladybug/LanceDB files; dataset deletion can remove the corresponding owner-scoped local stores.

After relational bootstrap is independently verified, a separate plan must validate exact Ladybug/LanceDB file derivation, canonical root containment, local extension availability without network fallback, file ownership, resource limits, and interruption/recovery behavior. Alice must not receive Docker socket or host-administration access.

## 7. Implementation gates

Do not implement `apply` until all of the following are source-verified against the exact installed Cognee 1.6.11 package:

1. `Principal`, `User` and `Tenant` ORM constructors, discriminator behavior and explicit ID assignment (source-inspected; full unit-of-work invariants remain to be verified);
2. password hashing API and the intended unusable-credential policy;
3. `create_user()` behavior: `SQLAlchemyUserDatabase.create()` commits independently; caller-supplied ID support and safe lower-level alternatives remain to be verified;
4. `create_tenant()` and `add_user_to_tenant()` multi-commit behavior and safe lower-level alternative;
5. `create_dataset()` deterministic ID algorithm (now inspected), internal commit and session behavior;
6. `create_user()` `NO_PASSWORD_SENTINEL`, independent user DB commit, exact `get_user_db_context` binding and relational session lifecycle (now inspected); user-manager transaction semantics and caller-supplied ID support remain to be verified;
7. permission row lookup/creation, ORM cascade and ACL grant helper transaction/race behavior; the missing ACL tuple uniqueness constraint is confirmed;
8. all ORM foreign-key and cascade behavior involved in the selected unit of work.

Then add offline tests for the phase planner, selector conflict matrix, transaction boundaries, ambiguous-commit recovery decisions, ACL allowlist and idempotent second-run behavior. Do not run tests on GitHub; the operator runs them locally.

## 8. Explicitly not authorized

This document authorizes no database writes, Cognee user/tenant/dataset creation, permission/ACL insertion, migration, Docker operation, graph/vector store provisioning, service restart or host mutation. The read-only preflight-to-planner mapping and per-operation design contracts now exist, but no apply path exists. Before implementation, complete the ORM unit-of-work feasibility review for each operation, resolve the credential policy, and decide whether physical graph/vector storage is a separate operator-controlled workflow. The operator must separately approve any future `apply` execution.
