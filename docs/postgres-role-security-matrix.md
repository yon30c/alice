# PostgreSQL role security matrix

**Status:** source-level policy and audit contract. No PostgreSQL role, grant, password, extension, schema, database or server setting has been created or changed. Runtime verification remains pending.

This document separates three PostgreSQL identities. They are not interchangeable, and the model must never select their connection URLs or role names.

| Identity | Purpose | Transaction and data access | Administrative boundary |
|---|---|---|---|
| `alice_preflight_ro` | Operator-invoked bootstrap inspection | Read-only transaction; column-level SELECT on the reviewed identity, tenant, dataset, ACL and storage metadata columns | No DML, DDL, object ownership, role memberships, extension ownership, parameter grants, server-control functions or external-object capabilities |
| `alice_memory_ro` | MemoryGateway authorization and owner-scope validation | Read-only transaction; SELECT on the closed 12-table authorization allowlist | Same no-administration/no-write boundary as preflight; cannot own objects, load arbitrary modules, alter parameters, install extensions or access foreign/large objects |
| Cognee runtime login (configured separately) | Approved personal-memory operations | Explicit, table/column-scoped DML allowlist, checked against `_RUNTIME_TABLE_PRIVILEGES`; no generic table-wide write permission outside that allowlist | No database/role/schema administration, ownership, extension installation, parameter grants, sensitive system functions, foreign-server/FDW access, large-object access or unreviewed routine execution |

## Shared deny policy

All three roles must be dedicated login identities. The audit requires `current_user = session_user` and classifies the original login role (`session_user`), so a privileged login cannot mask itself by entering a less-privileged `SET ROLE` context. They must have no direct or transitive role memberships (including predefined `pg_*` roles), no superuser/CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS, no implicit `pg_database_owner` membership, and no database ownership.

They must not own user schemas, relations, routines, extensions, languages or user-defined types. They must not have database `CREATE` or `TEMP`, schema `CREATE`, sequence access, large-object access, foreign-server or foreign-data-wrapper `USAGE`, tablespace `CREATE`, explicit parameter `SET`/ `ALTER SYSTEM` grants, or executable user-defined routines. Sensitive PostgreSQL file, configuration, backend-control and replication functions are denied. Read-only identities additionally have no effective table/column write privileges. The Cognee runtime identity is the sole exception to ordinary DML, and only the exact reviewed table/column tuples are permitted.

The audits use PostgreSQL 15+ because the parameter privilege catalog and `has_parameter_privilege()` are required. Older servers fail closed; do not weaken the checks to preserve compatibility.

## Extension and module-loading boundary

- `CREATE EXTENSION` is not a runtime capability. The runtime role has no database/schema `CREATE`, no extension ownership and no superuser status. Extension installation and upgrades are operator-controlled.
- The runtime role cannot set `session_preload_libraries`, `shared_preload_libraries` or `dynamic_library_path`, nor obtain explicit parameter `SET` or `ALTER SYSTEM` grants.
- PostgreSQL's ordinary-user `local_preload_libraries` behavior is intentionally treated separately: its default user-settable capability is not by itself a role escalation because PostgreSQL confines it to the installation plugins directory. The operator must keep that directory administrator-owned and non-writable by Alice. Any explicit parameter ACL grant is rejected.
- Non-superuser `LOAD` is confined by PostgreSQL to the permitted installation library directory. That directory and all libraries within it remain trusted host assets, not Alice-managed memory data.
- The Ladybug JSON extension is unrelated to PostgreSQL extensions. Its local binary and offline-only loader are checked by Alice's Cognee adapter and filesystem boundary; PostgreSQL extension grants do not validate that binary.

## Read/write scope

The two read-only roles are intentionally distinct from Cognee's runtime login. `alice_preflight_ro` uses a narrow column list documented in [the preflight role procedure](cognee-bootstrap-preflight-readonly-role.md). `alice_memory_ro` validates the owner/tenant/dataset/ACL boundary using the closed table allowlist in `alice/memory_db.py`. The Cognee login uses the exact DML matrix and journal column grants documented in [the MemoryGateway contract](memory-gateway-contract.md).

The runtime matrix is not a grant script. It must be reconciled with the installed Cognee schema, exact deployed role, extension inventory, and observed SQL call paths before an operator applies any grants. No broad `GRANT ALL`, schema ownership, default privileges or migration execution is permitted.

## Verification status

- Runtime Cognee role: source audit covers role memberships, database ownership, object ownership, extension/language/type ownership, parameter ACLs, sensitive library parameters, external/large-object access, tablespace creation, sensitive system functions and exact table/column DML. It has not been run against the deployed PostgreSQL role.
- Preflight role: source audit now enforces the shared no-administration boundary plus the read-only transaction and column-level SELECT allowlist. It has not been run against the deployed role.
- Memory authorization role: source audit now enforces the same shared no-administration boundary plus the read-only transaction and closed table SELECT allowlist. It has not been run against the deployed role.
- No migration, GRANT/REVOKE, password rotation, extension change or server setting change was performed.
