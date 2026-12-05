# PostgreSQL role security matrix

**Status:** source-level policy and audit contract. No PostgreSQL role, grant, password, extension, schema, database or server setting has been created or changed. Runtime verification remains pending.

This document separates three PostgreSQL identities. They are not interchangeable, and the model must never select their connection URLs or role names.

| Identity | Purpose | Transaction and data access | Administrative boundary |
|---|---|---|---|
| `alice_preflight_ro` | Operator-invoked bootstrap inspection | Read-only transaction; column-level SELECT on the reviewed identity, tenant, dataset, ACL and storage metadata columns | No DML, DDL, object ownership, role memberships, extension ownership, parameter grants, server-control functions or external-object capabilities |
| `alice_memory_ro` | MemoryGateway authorization and owner-scope validation | Read-only transaction; exact column-level SELECT on 11 reviewed tables; no table-wide or extra-column SELECT | Same no-administration/no-write boundary as preflight; cannot own objects, load arbitrary modules, alter parameters, install extensions or access foreign/large objects |
| Cognee runtime login (configured separately) | Approved personal-memory operations | Explicit, table/column-scoped DML allowlist, checked against `_RUNTIME_TABLE_PRIVILEGES`; no generic table-wide write permission outside that allowlist | No database/role/schema administration, ownership, extension installation, parameter grants, sensitive system functions, foreign-server/FDW access, large-object access or unreviewed routine execution |

## Shared deny policy

All three roles must be dedicated login identities. The audit requires `current_user = session_user` and classifies the original login role (`session_user`), so a privileged login cannot mask itself by entering a less-privileged `SET ROLE` context. The original-login identity check is a required identity invariant, not a forbidden privilege: `current_user = session_user` must evaluate to true, and a connection operating after `SET ROLE` is rejected. The audit classifies the original login role (`session_user`) so a privileged login cannot mask itself by entering a less-privileged role context. They must have no direct or transitive role memberships (including predefined `pg_*` roles), no superuser/CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS, no implicit `pg_database_owner` membership, and no database ownership.

They must not own user schemas, relations, routines, extensions, languages or user-defined types. They must not have database `CREATE` or `TEMP`, schema `CREATE`, sequence access, large-object access, foreign-server or foreign-data-wrapper `USAGE`, tablespace `CREATE`, explicit parameter `SET`/ `ALTER SYSTEM` grants, or executable user-defined routines. Sensitive PostgreSQL file, configuration, backend-control and replication functions are denied. Read-only identities additionally have no effective table/column write privileges. The Cognee runtime identity is the sole exception to ordinary DML, and only the exact reviewed table/column tuples are permitted.

The `is_original_login_role` observation must be true for all three identities; it is not itself an elevation flag. Treating a true value as forbidden would reject every correctly authenticated direct-login session and contradict the identity invariant above.

The audits use PostgreSQL 15+ because the parameter privilege catalog and `has_parameter_privilege()` are required. Older servers fail closed; do not weaken the checks to preserve compatibility.

## Exact MemoryGateway authorization columns

The `alice_memory_ro` role is limited to these 37 columns. The allowlist follows the actual SQL in `validate_memory_owner_scope()` and `validate_memory_scope()`; the `data` table is intentionally excluded because those validators do not query it.

| Table | Permitted columns |
|---|---|
| `users` | `id, tenant_id, is_active, is_superuser, parent_user_id` |
| `principals` | `id, type` |
| `tenants` | `id, owner_id` |
| `user_tenants` | `user_id, tenant_id` |
| `user_roles` | `user_id, role_id` |
| `roles` | `id, tenant_id, name` |
| `principal_capabilities` | `principal_id, tenant_id, capability` |
| `datasets` | `id, owner_id, tenant_id` |
| `dataset_database` | `dataset_id, owner_id, graph_database_provider, graph_database_name, graph_database_url, graph_dataset_database_handler, vector_database_provider, vector_database_name, vector_database_url, vector_dataset_database_handler` |
| `acls` | `dataset_id, principal_id, permission_id` |
| `permissions` | `id, name` |

The runtime audit checks every required column with `has_column_privilege()`, rejects table-level SELECT on every non-system relation, and rejects column-level SELECT on any column outside this exact list across user schemas. A table-level grant is not accepted as a substitute for column grants. PUBLIC grants and effective grants through any other role are included in PostgreSQL's privilege checks; role memberships are independently forbidden.

Operator grant statements (run only after confirming the target schema and role; this document does not apply them):

```sql
GRANT SELECT (id, tenant_id, is_active, is_superuser, parent_user_id) ON TABLE public.users TO alice_memory_ro;
GRANT SELECT (id, type) ON TABLE public.principals TO alice_memory_ro;
GRANT SELECT (id, owner_id) ON TABLE public.tenants TO alice_memory_ro;
GRANT SELECT (user_id, tenant_id) ON TABLE public.user_tenants TO alice_memory_ro;
GRANT SELECT (user_id, role_id) ON TABLE public.user_roles TO alice_memory_ro;
GRANT SELECT (id, tenant_id, name) ON TABLE public.roles TO alice_memory_ro;
GRANT SELECT (principal_id, tenant_id, capability) ON TABLE public.principal_capabilities TO alice_memory_ro;
GRANT SELECT (id, owner_id, tenant_id) ON TABLE public.datasets TO alice_memory_ro;
GRANT SELECT (dataset_id, owner_id, graph_database_provider, graph_database_name, graph_database_url, graph_dataset_database_handler, vector_database_provider, vector_database_name, vector_database_url, vector_dataset_database_handler) ON TABLE public.dataset_database TO alice_memory_ro;
GRANT SELECT (dataset_id, principal_id, permission_id) ON TABLE public.acls TO alice_memory_ro;
GRANT SELECT (id, name) ON TABLE public.permissions TO alice_memory_ro;
```

If this role previously received table-level SELECT, the operator must remove that grant at its actual source and verify that no PUBLIC or inherited grant still provides table-level SELECT. Do not issue a blanket REVOKE from PUBLIC without reviewing its impact on other applications. The audit deliberately fails until only the exact column grants remain.

## Extension and module-loading boundary

- `CREATE EXTENSION` is not a runtime capability. The runtime role has no database/schema `CREATE`, no extension ownership and no superuser status. Extension installation and upgrades are operator-controlled.
- The runtime role cannot set `session_preload_libraries`, `shared_preload_libraries` or `dynamic_library_path`, nor obtain explicit parameter `SET` or `ALTER SYSTEM` grants.
- PostgreSQL's ordinary-user `local_preload_libraries` behavior is intentionally treated separately: its default user-settable capability is not by itself a role escalation because PostgreSQL confines it to the installation plugins directory. The operator must keep that directory administrator-owned and non-writable by Alice. Any explicit parameter ACL grant is rejected.
- Non-superuser `LOAD` is confined by PostgreSQL to the permitted installation library directory. That directory and all libraries within it remain trusted host assets, not Alice-managed memory data.
- The Ladybug JSON extension is unrelated to PostgreSQL extensions. Its local binary and offline-only loader are checked by Alice's Cognee adapter and filesystem boundary; PostgreSQL extension grants do not validate that binary.

## Read/write scope

The two read-only roles are intentionally distinct from Cognee's runtime login. `alice_preflight_ro` uses a narrow column list documented in [the preflight role procedure](cognee-bootstrap-preflight-readonly-role.md). `alice_memory_ro` validates the owner/tenant/dataset/ACL boundary using the exact column-level allowlist in `alice/memory_db.py`. The Cognee login uses the exact DML matrix and journal column grants documented in [the MemoryGateway contract](memory-gateway-contract.md).

The runtime matrix is not a grant script. It must be reconciled with the installed Cognee schema, exact deployed role, extension inventory, and observed SQL call paths before an operator applies any grants. No broad `GRANT ALL`, schema ownership, default privileges or migration execution is permitted.

## Verification status

- Runtime Cognee role: source audit covers role memberships, database ownership, object ownership, extension/language/type ownership, parameter ACLs, sensitive library parameters, external/large-object access, tablespace creation, sensitive system functions and exact table/column DML. It has not been run against the deployed PostgreSQL role.
- Preflight role: source audit now enforces the shared no-administration boundary plus the read-only transaction and column-level SELECT allowlist. It has not been run against the deployed role.
- Memory authorization role: source audit now enforces the same shared no-administration boundary plus the read-only transaction and exact column-level SELECT allowlist; table-wide and extra-column SELECT are rejected. It has not been run against the deployed role.
- No migration, GRANT/REVOKE, password rotation, extension change or server setting change was performed.
