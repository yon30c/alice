# Cognee identity and bootstrap contract

**Status:** design contract; provisioning code is not implemented.  
**Target:** Cognee 1.6.11, PostgreSQL relational metadata, embedded Ladybug graph and embedded LanceDB vectors.  
**Related:** [Bootstrap execution design](cognee-bootstrap-execution-design.md), [MemoryGateway contract](memory-gateway-contract.md), [Cognee 1.6.11 call-path review](cognee-1.6.11-call-path-review.md), [read-only preflight specification](cognee-bootstrap-preflight.md).

## Purpose

Define a safe, repeatable way to establish Alice's Cognee identities, personal tenant, service membership, personal dataset and minimum dataset ACLs. This document authorizes no provisioning by itself. It does not authorize changes to the user's host, database, Docker resources or existing Cognee records.

The bootstrap is infrastructure administration, not a model tool and not part of an ordinary chat or memory request. It must run only through an explicit operator-controlled command or reviewed administrative workflow.

## Trust and identity model

There are two distinct Cognee principals:

| Principal | Tenant relationship | Privileges |
|---|---|---|
| Human owner | Owns the personal tenant and is an explicit member | Ordinary user; not a Cognee superuser |
| Alice service user | Explicit member of the human's tenant; not its owner | Non-superuser; no parent user; no admin role or tenant capabilities |

Required invariants:

- Both identities have is_superuser=false.
- Alice's parent_user_id is NULL; do not use parent-child inheritance to associate Alice with the human.
- Alice has no role named admin.
- Alice has no direct or role-inherited capability grants. This includes the tenant-administration capabilities manage_users, grant_capabilities and revoke_capabilities; the bootstrap planner currently rejects all role and capability-grant rows, not only these named capabilities.
- Alice is not the tenant owner.
- Alice has an explicit user_tenants membership row for the intended tenant.
- Alice's active users.tenant_id equals that same tenant ID. Membership and active tenant selection are separate state.
- The tenant's owner_id equals the intended human user ID.
- Never infer tenant ownership or membership solely from matching UUIDs or users.tenant_id.

Cognee's tenant owner receives broad effective capabilities even without is_superuser=true; therefore Alice must never own the human's tenant. Never assign the legacy admin role.

## Dataset and ACL policy

The personal dataset is created in the intended tenant and bound to Alice's service identity.

Before any Cognee database context or operation that can provision graph/vector storage, Alice validates:

1. the service user exists and is active;
2. the expected tenant exists and has the expected human owner;
3. both human and service user have explicit membership;
4. the service user's active tenant_id is the expected tenant;
5. the dataset exists, has the expected owner_id and tenant_id, and its persisted database handler/provider matches the configured deployment;
6. the service principal has only the ACLs required for enabled operations.

Initial ACL allowlist:

| Permission | Initial policy | Reason |
|---|---|---|
| read | Grant | Graph recall |
| write | Grant | Ordinary permanent memory ingestion |
| delete | Grant | Alice may forget and correct her own memories autonomously |
| share | Do not grant | No sharing in the initial gateway |

Do not use Cognee's create_authorized_dataset() unchanged: it grants read, write, delete and share, and may also grant those permissions to parent_user_id. Use a reviewed controlled dataset-creation path and explicitly reconcile ACLs.

Cognee's authorized_give_permission_on_datasets() currently leaves same-tenant recipient enforcement as a TODO. Its low-level grant function does not authorize the caller. Alice must not expose either function to the model or enable sharing until Alice independently validates recipient membership and the full grant flow is reviewed.

Cognee's ACL table does not enforce uniqueness for (principal_id, dataset_id, permission_id). Bootstrap must detect duplicates and avoid concurrent check-then-insert races. Do not assume Cognee's read-before-insert check is a database uniqueness guarantee.

## Authentication posture

For the in-process Python integration, Alice should load the dedicated service User explicitly and pass it to every Cognee memory call. No Cognee HTTP API key is needed for this topology.

Hard requirements:

- ENABLE_BACKEND_ACCESS_CONTROL=true.
- Authentication must remain required for any exposed Cognee HTTP API.
- Never rely on get_authenticated_user()'s optional-auth fallback to get_default_user().
- Never pass user=None to Cognee.
- Do not expose Cognee registration, password reset, verification, user administration or API-key management routes as public Alice functionality.
- Cognee API-key storage must use HASH_API_KEY=true if API-key authentication is ever introduced. Its default is false, which stores raw keys and makes the GET key-management endpoint return them.
- Keep any API key out of prompts, logs, source control and ordinary configuration. If a future split-process topology requires a key, provision it as a secret with an explicit recovery/rotation design.

API keys authenticate a principal; they do not grant dataset authorization. The MemoryGateway must still enforce tenant, dataset and ACL policy.

## Bootstrap state machine

Bootstrap is a controlled reconciliation process. It must inspect persisted state before creating anything and must not equate a successful function return with a complete installation.

Suggested states:

1. PREFLIGHT_PASSED
2. HUMAN_IDENTITY_VERIFIED
3. TENANT_VERIFIED
4. SERVICE_IDENTITY_VERIFIED
5. MEMBERSHIP_VERIFIED
6. DATASET_VERIFIED
7. ACL_VERIFIED
8. BOOTSTRAP_COMPLETE

Each transition is persisted or can be reconstructed unambiguously from database state. A rerun resumes by reconciling the first incomplete invariant. It must not create duplicate users, tenants, memberships, datasets, ACLs or credentials.

### Phase 0 — read-only preflight

Before any write:

- verify expected Cognee version and database/provider configuration;
- verify backend access control and required authentication posture;
- verify the exact Ladybug/LanceDB provider-handler pairs and distinct absolute `SYSTEM_ROOT_DIRECTORY` / `DATA_ROOT_DIRECTORY` paths;
- verify expected PostgreSQL database/schema and migration state;
- verify target identity identifiers/configuration are explicit and unambiguous;
- inspect existing users, tenants, memberships, capabilities, roles, datasets and ACLs;
- check whether any relevant row already exists with conflicting owner, tenant, parent, role or privilege state;
- produce a redacted plan of intended changes.

If an existing record conflicts with the desired invariants, stop and report. Do not silently demote, reassign, delete or repair an existing principal, tenant or dataset.

### Phase 1 — human identity

Find the configured human user by a stable, operator-provided identity. If absent, create only through an explicitly approved setup path. Verify normal-user status and ensure no unexpected parent relationship or administrative role.

Never infer the human account from Cognee's default-user helper.

### Phase 2 — personal tenant

Find the expected tenant by a stable Alice-owned identifier, not by a display name alone. If absent, create it through a reviewed transaction strategy.

Verify all three facts independently:
- tenant owner_id is the human user ID;
- a user_tenants row links the human to the tenant;
- human users.tenant_id selects that tenant.

Cognee 1.6.11 create_tenant() commits tenant/active-tenant changes and user membership in separate commits. An interruption can therefore leave partial state. Bootstrap must reconcile this explicitly and must not blindly call create_tenant() again.

### Phase 3 — Alice service identity and membership

Find or create a dedicated service user using a stable, reserved identity. Verify:

- active, non-superuser account;
- parent_user_id IS NULL;
- no admin role;
- no tenant capabilities;
- explicit user_tenants membership;
- users.tenant_id set to the personal tenant;
- not tenant owner.

Membership insertion and active-tenant assignment must be treated as separate invariants. Do not assume that adding a user_tenants row updates users.tenant_id.

If a service identity exists with conflicting privileges or parent linkage, stop for operator intervention. Do not silently mutate it.

### Phase 4 — personal dataset

Find or create exactly one configured personal dataset using the service identity and expected tenant. Verify the persisted dataset owner_id and tenant_id explicitly; these dataset columns are not protected by database foreign keys in the inspected schema.

Do not allow model-supplied dataset names or IDs to select a dataset. The trusted dataset UUID is recorded in Alice's protected configuration/database and supplied by the server-side identity context.

Dataset creation and graph/vector DatasetDatabase provisioning are distinct operations. Do not trigger physical storage provisioning as an incidental side effect of a normal chat request.

### Phase 5 — ACL reconciliation

Verify or grant exactly read, write and delete to the Alice service principal for the approved dataset. Verify that share and all other permissions are absent. Do not infer ACL correctness from dataset ownership alone.

ACL updates need concurrency protection because the inspected Cognee schema has no uniqueness constraint on the principal/dataset/permission tuple. If the operation cannot guarantee no duplicates under concurrency, serialize bootstrap or implement a reviewed database-level constraint/migration before enabling concurrent provisioning.

### Phase 6 — final verification

Bootstrap completes only when every invariant above is independently re-read and verified. Emit a redacted report containing stable IDs and pass/fail statuses, but never passwords, API keys, storage credentials, connection strings or memory content.

The runtime gateway must repeat the relevant read-only identity, tenant, dataset and provider checks before memory operations. A one-time successful bootstrap is not a permanent authorization token.

## Transaction boundaries and recovery

Cognee's convenience methods do not provide one atomic transaction spanning user, tenant, membership, dataset, ACL and physical graph storage. In particular:

- create_tenant() uses multiple commits;
- membership and active tenant are distinct;
- dataset creation and ACL grants are separate operations;
- ACL duplicate checks are not protected by a unique constraint;
- creating a DatasetDatabase row can provision physical stores;
- removing a dataset can remove its owner-scoped Ladybug graph file and LanceDB vector store.

Therefore:

- use explicit per-phase transactions where possible;
- record phase completion only after re-reading and verifying persisted state;
- make every phase idempotent by stable identifiers and conflict detection;
- use a process lock or equivalent serialization for bootstrap;
- do not automatically retry ambiguous non-idempotent writes;
- never use raw SQL deletion of principals/datasets as a recovery mechanism;
- never remove containers or volumes as part of ordinary identity/dataset reconciliation;
- if database and physical-storage state disagree, stop and require an explicit infrastructure recovery procedure.

## Fail-closed conditions

Stop without further writes when any of the following occurs:

- identity is ambiguous, inactive, unexpectedly privileged or has conflicting ownership;
- tenant owner, membership or active tenant does not match the intended configuration;
- dataset tenant/owner/provider/handler is inconsistent;
- unexpected ACLs, capabilities or roles exist;
- duplicate ACL rows are detected;
- system/data roots overlap, storage metadata points outside the dedicated roots, or the embedded-store paths cannot be verified;
- Cognee version or schema is not the reviewed version;
- a database or physical-storage operation has an ambiguous outcome;
- the bootstrap cannot establish whether a prior write committed.

A failure report must identify the failed invariant and safe next inspection step without printing secrets.

The concrete execution boundary, plan/apply separation, advisory-lock strategy, credential decision, permission-row bootstrap requirement and source-verification gates are detailed in [Bootstrap execution design](cognee-bootstrap-execution-design.md).

## Implementation and acceptance sequence

1. Implement the read-only preflight/report command specified in [Cognee bootstrap preflight](cognee-bootstrap-preflight.md).
2. Add typed configuration for human identity, tenant identity, service identity and dataset identity.
3. Implement a serialized, phase-based reconciler with no destructive operations.
4. Add controlled creation of missing identities/tenant/dataset only after explicit operator approval.
5. Add narrowly scoped ACL reconciliation with duplicate/concurrency protection.
6. Add final invariant verification and redacted reporting.
7. Implement MemoryGateway read-only validation against the same invariants.
8. Enable remember/recall only after a user-approved disposable-dataset integration run and restart-persistence verification.

Acceptance requires:
- a second bootstrap run produces no additional records or changes;
- interruption after each phase can be recovered safely;
- conflicting existing state causes a clear stop, not silent repair;
- Alice cannot obtain tenant-admin capabilities or delete/share;
- no default Cognee user fallback is reachable;
- no model-facing tool can invoke bootstrap or Cognee administration;
- no host, Docker or database mutation occurs without explicit operator authorization.

## Validation status

Source-level design only. No bootstrap code, tests, migrations, database writes, Cognee provisioning, Docker operations or host changes are performed by this contract.
