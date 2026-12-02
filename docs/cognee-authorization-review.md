# Cognee 1.6.11 authorization review

**Reviewed source:** `topoteretes/cognee`, tag `v1.6.11`  
**Review date:** 2026-12-02  
**Purpose:** define the security contract for Alice's MemoryGateway. This is a source-code review, not a runtime penetration test or proof that every Cognee API path enforces the same checks.

## Findings

### 1. Tenant capabilities and dataset ACLs are separate layers

Cognee's tenant capability catalog contains only:

- `manage_users`
- `grant_capabilities`
- `revoke_capabilities`

These capabilities govern tenant administration. Dataset ACL permissions are a separate catalog:

- `read`
- `write`
- `delete`
- `share`

The effective tenant capability resolver unions grants to the tenant, the user's roles and the user, but only after confirming tenant membership. The tenant owner implicitly holds every capability. The legacy role-name fallback in `has_grant_permission` treats a role named exactly `admin` as holding the entire capability catalog. Alice must never be assigned such a role.

Source:
- [get_effective_capabilities.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/get_effective_capabilities.py)
- [has_grant_permission.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/has_grant_permission.py)
- [permission_types.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/permission_types.py)

### 2. Effective dataset access is tenant-filtered

`get_all_user_permission_datasets` collects ACLs granted directly to the user, to the user's Cognee agents, to tenants the user belongs to, and to the user's roles. It deduplicates the results and filters them to datasets whose `tenant_id` equals the user's currently selected `tenant_id`.

`get_specific_user_permission_datasets` uses that resolver and raises if a requested dataset is not in the resulting set. This is the important effective-access path for checks such as `read`, `write` and `share`.

Sources:
- [get_all_user_permission_datasets.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/get_all_user_permission_datasets.py)
- [get_specific_user_permission_datasets.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/get_specific_user_permission_datasets.py)

### 3. Dataset sharing does not enforce same-tenant recipient membership

`authorized_give_permission_on_datasets` verifies that the requester has `share` on every requested dataset, then writes ACLs for the target principal. The source explicitly leaves same-tenant recipient enforcement as a TODO.

The lower-level `give_permission_on_dataset` validates the permission name and writes an ACL, but does not authorize the caller. The revoke pair follows the same separation: the authorized wrapper checks `share`, while the lower-level revoke function performs the mutation.

Implications:
- Never expose the low-level grant/revoke functions to the model or general tool registry.
- Keep ACL provisioning behind a trusted Alice-owned service boundary.
- Before sharing, explicitly verify that the target principal belongs to the dataset's tenant, even though Cognee 1.6.11 does not enforce that invariant in the sharing wrapper.
- Do not grant Alice `share` unless a separately reviewed use case requires it.

Sources:
- [authorized_give_permission_on_datasets.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/authorized_give_permission_on_datasets.py)
- [give_permission_on_dataset.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/give_permission_on_dataset.py)
- [authorized_revoke_permission_on_datasets.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/authorized_revoke_permission_on_datasets.py)
- [revoke_permission_on_dataset.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/revoke_permission_on_dataset.py)

### 4. Cognee's implicit default-user fallback must be avoided

`check_permission_on_dataset` calls `get_default_user()` when its `user` argument is `None`. `get_default_user` looks up the configured default email and creates a default user if one is absent. The default-user creation path can create a superuser.

Every Alice memory operation must therefore carry an explicit authenticated Cognee user. A missing identity is an error and must fail closed; it must never be converted to Cognee's default user.

Sources:
- [check_permission_on_dataset.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/permissions/methods/check_permission_on_dataset.py)
- [get_default_user.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/methods/get_default_user.py)
- [create_default_user.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/users/methods/create_default_user.py)

### 5. Dataset creation grants broad ACLs by default

`create_authorized_dataset` grants the supplied user all four dataset permissions: `read`, `write`, `delete` and `share`. If `user.parent_user_id` is set, it also grants all four permissions to that parent user.

This is broader than Alice's desired default authority. Do not use this helper blindly for provisioning the service identity. In particular, do not set `parent_user_id` merely to associate Alice with the human owner: it triggers automatic full-ACL sharing on every dataset Alice creates.

Source:
- [create_authorized_dataset.py](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/data/methods/create_authorized_dataset.py)

## Alice security contract

The initial service identity should follow these rules:

1. Human account owns the personal tenant; it is not necessary to make that account a global Cognee superuser.
2. Alice has a separate Cognee user with `is_superuser=False`.
3. Alice is a member of the intended tenant, but is not its owner.
4. Alice has no role named `admin` and receives no tenant capabilities (`manage_users`, `grant_capabilities`, `revoke_capabilities`).
5. Alice has no `parent_user_id` unless a future design explicitly accepts Cognee's automatic full-ACL parent sharing.
6. Alice receives only the dataset permissions needed by reviewed memory operations. Start from least privilege; do not grant `share` or `delete` by default.
7. Every MemoryGateway call supplies Alice's explicit Cognee user and verifies the expected tenant and dataset scope.
8. The model cannot call Cognee user, tenant, capability, ACL grant or ACL revoke APIs directly.
9. Human-controlled provisioning is separate from model-driven memory operations. ACL changes are audited by Alice.

## Provisioning design still to implement

The safe provisioning path needs to be designed against the actual Alice memory operations before any user, tenant, dataset or ACL is created. In particular, determine which Cognee calls require `read` and `write`, and whether any operation requires `delete`. Avoid `create_authorized_dataset` until its all-permissions behavior is intentionally handled.

No database records or server configuration were changed as part of this review.
