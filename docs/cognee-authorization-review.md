# Cognee authorization review

**Status:** historical source review; its dual-principal provisioning policy is superseded by the single-Cognee-user decision recorded on 2026-12-05.  
**Upstream version reviewed:** Cognee 1.6.11.

> Historical note: the original review assumed a separate human Cognee principal and Alice service principal, with operator-controlled tenant provisioning and restrictive dataset ACLs. That is no longer Alice's target architecture. Alice will use one Cognee user for its personal memory. The Alice HTTP Bearer key remains an independent API access boundary. Cognee's own tenant and dataset authorization behavior still applies internally, but Alice will not reproduce a multi-user identity/tenant/role system around it.

## Current target policy

| Area | Current decision |
|---|---|
| Cognee identity | One fixed, trusted Cognee user belonging to Alice |
| Human/service Cognee principals | No separate pair |
| Alice API authentication | Retained independently |
| Tenant association | Cognee-native internal requirement; no parallel Alice tenant framework |
| Dataset access | Cognee native authorized-dataset APIs and public memory APIs |
| User argument | Always pass the explicitly loaded Alice Cognee user; never pass `None` |
| Default-user fallback | Forbidden in production because it may create/select a privileged default user |
| Memory autonomy | Alice may create, organize, correct, and delete its own memories and datasets |
| Server administration | Remains outside memory autonomy and requires authorization |
| Sharing | Not exposed to the model |
| Recovery | No custom recovery/replay; inspect native state after uncertain mutations |

The remainder of this file records the earlier source findings for historical reference. Do not treat the old human/service split, operator-controlled bootstrap model, read/write-only ACL policy, or confirmation-gated deletion policy as current requirements.

## Scope

This review examines the authorization assumptions that Alice must not inherit blindly from Cognee. It is not a claim that the host has completed an end-to-end memory test.

## Key findings

### 1. Explicit user identity is mandatory

Some Cognee permission and dataset-resolution paths call `get_default_user()` when the supplied user is `None`. The default-user creation path can create a superuser. Alice must therefore pass a concrete Cognee User object on every memory operation and reject missing identity before calling Cognee.

### 2. Tenant membership and active tenant are distinct

Cognee stores tenant membership in `user_tenants` and the selected tenant in `users.tenant_id`. Creating a membership does not, by itself, prove that the user's active tenant is set correctly. Dataset creation uses the active `user.tenant_id`; an incorrectly selected tenant can therefore produce incorrectly scoped data.

### 3. Tenant ownership is privileged

The tenant owner receives broad effective capabilities. Alice's service identity must be a member of the human owner's tenant, not its owner. It must not be granted tenant-administration capabilities or the legacy `admin` role.

### 4. Default dataset helper grants excessive permissions

`create_authorized_dataset` grants `read`, `write`, `delete` and `share` to the supplied user. If `parent_user_id` is set, it also grants all four permissions to that parent. Alice must not use this helper unchanged.

### 5. Sharing authorization is incomplete for Alice's policy

`authorized_give_permission_on_datasets` verifies that the sharer has `share`, but the inspected implementation leaves same-tenant recipient enforcement as a TODO. The low-level `give_permission_on_dataset` does not independently authorize its caller. Alice must not expose either operation to the model. Sharing remains disabled until Alice independently verifies tenant membership and the grant flow is hardened.

### 6. ACL duplicate prevention is not database-enforced

Cognee checks for an existing ACL before inserting, but the inspected schema has no unique constraint on `(principal_id, dataset_id, permission_id)`. A concurrent check-then-insert can create duplicates. Any future provisioning path must serialize the operation or add a reviewed uniqueness guarantee.

### 7. Authentication fallback and API-key storage need explicit posture

Cognee's `get_authenticated_user()` can fall back to `get_default_user()` when authentication is optional. Backend access control currently forces authentication on, but Alice must not rely on optional-auth configuration.

Cognee's API-key hashing setting defaults to false. Without explicitly enabling `HASH_API_KEY=true`, API keys are stored raw and the key-list endpoint returns them. The initial in-process Python integration does not need a Cognee HTTP API key. If a future split-process design requires one, hashing must be enabled and key material handled as a secret. API-key authentication does not replace dataset authorization.

### 8. Tenant creation is not a single atomic operation

Cognee 1.6.11 `create_tenant()` commits tenant/active-tenant changes and user membership in separate commits. An interruption can leave a tenant or active-tenant pointer without the expected membership row. Bootstrap must reconcile those invariants rather than blindly rerun the convenience method.

## Initial Alice authorization policy

| Area | Policy |
|---|---|
| Human principal | Normal user; owner of personal tenant |
| Alice principal | Separate active non-superuser service user |
| Parent relationship | Alice `parent_user_id=NULL` |
| Tenant membership | Explicit membership row for both human and service user |
| Active tenant | Service user's `tenant_id` equals expected tenant |
| Tenant capabilities | No `manage_users`, `grant_capabilities`, `revoke_capabilities` |
| Roles | No `admin` role |
| Dataset ACL | `read` and `write` only |
| Sharing | Disabled |
| Deletion | Not exposed through the initial gateway |
| Identity fallback | Never call Cognee with `user=None` |
| API key | Not needed in the in-process topology; hashing mandatory if later used |

## Source references

The review was performed against the pinned upstream Cognee 1.6.11 source. The relevant implementation paths include:

- `cognee/modules/users/methods/get_authenticated_user.py`
- `cognee/modules/users/methods/get_default_user.py`
- `cognee/modules/users/tenants/methods/create_tenant.py`
- `cognee/modules/users/tenants/methods/add_user_to_tenant.py`
- `cognee/modules/users/models/User.py`
- `cognee/modules/users/models/Tenant.py`
- `cognee/modules/users/permissions/methods/get_all_user_permission_datasets.py`
- `cognee/modules/users/permissions/methods/authorized_give_permission_on_datasets.py`
- `cognee/modules/users/permissions/methods/give_permission_on_dataset.py`
- `cognee/modules/users/api_key/hash_api_key.py`
- `cognee/api/v1/api_keys/routers/get_api_key_management_router.py`

For the complete call-path review and upstream commit pin, see [Cognee 1.6.11 call-path review](cognee-1.6.11-call-path-review.md). For the active single-user provisioning procedure, see [Cognee identity provisioning](cognee-identity-provisioning.md).

## Provisioning and runtime status

No users, tenants, memberships, capabilities, roles, datasets, ACLs, API keys, graph databases or Docker resources were created or modified during this source review. This sentence describes the state at the time of the historical source review only. Subsequent user-run disposable integration checks, production identity verification and guarded production persistence validation all passed. The active single-user policy and final results are documented in [Cognee identity provisioning](cognee-identity-provisioning.md), [MemoryGateway contract](memory-gateway-contract.md) and [memory phase closure](memory-phase-closure.md).
