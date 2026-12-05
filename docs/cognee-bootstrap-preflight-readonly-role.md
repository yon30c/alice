# Dedicated PostgreSQL role for the Cognee preflight

**Status:** operator procedure only. It has not been executed.  
**Purpose:** provide the preflight with the minimum read access needed to inspect Cognee authorization metadata. This is a separate, intentional PostgreSQL administration change; it is not performed by the preflight.

## Security boundary

Do not use the `alice_app` application role, a database owner, or a PostgreSQL superuser for the preflight. The CLI independently sets a READ ONLY transaction, but the connection role must also lack write and administration privileges.

The preflight reads only these safe columns. Its schema check also verifies the presence of the columns it actually queries; it does not require unrelated fields such as email addresses, password-verification state, tenant names, dataset names or capability grantor IDs.

| Table | Columns read |
|---|---|
| principals | id, type |
| users | id, tenant_id, parent_user_id, is_active, is_superuser |
| tenants | id, owner_id |
| user_tenants | user_id, tenant_id |
| roles | id, tenant_id, name |
| user_roles | user_id, role_id |
| principal_capabilities | principal_id, tenant_id, capability |
| datasets | id, owner_id, tenant_id |
| permissions | id, name |
| acls | id, principal_id, permission_id, dataset_id |
| dataset_database | dataset_id, owner_id, graph_database_provider, graph_dataset_database_handler |

It does not need `users.email`, password hashes, API-key records, graph connection JSON, encrypted passwords, documents, embeddings, or memory content.

## Operator procedure

First verify the actual PostgreSQL database and schema names. The current target documented by Alice is database `alice`, schema `public`; do not assume this if the host configuration has changed.

Connect as a PostgreSQL administrator to the intended database. Create a dedicated login role without memberships:

```sql
CREATE ROLE alice_preflight_ro
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOINHERIT
    NOREPLICATION
    NOBYPASSRLS;
```

Set its password interactively in `psql` so it is not embedded in shell history or a committed SQL file:

```text
\password alice_preflight_ro
```

Grant database connection and schema usage:

```sql
GRANT CONNECT ON DATABASE alice TO alice_preflight_ro;
GRANT USAGE ON SCHEMA public TO alice_preflight_ro;
```

Grant column-level SELECT only on the columns used by the inspector:

```sql
GRANT SELECT (id, type) ON TABLE public.principals TO alice_preflight_ro;
GRANT SELECT (id, tenant_id, parent_user_id, is_active, is_superuser)
    ON TABLE public.users TO alice_preflight_ro;
GRANT SELECT (id, owner_id) ON TABLE public.tenants TO alice_preflight_ro;
GRANT SELECT (user_id, tenant_id) ON TABLE public.user_tenants TO alice_preflight_ro;
GRANT SELECT (id, tenant_id, name) ON TABLE public.roles TO alice_preflight_ro;
GRANT SELECT (user_id, role_id) ON TABLE public.user_roles TO alice_preflight_ro;
GRANT SELECT (principal_id, tenant_id, capability)
    ON TABLE public.principal_capabilities TO alice_preflight_ro;
GRANT SELECT (id, owner_id, tenant_id) ON TABLE public.datasets TO alice_preflight_ro;
GRANT SELECT (id, name) ON TABLE public.permissions TO alice_preflight_ro;
GRANT SELECT (id, principal_id, permission_id, dataset_id)
    ON TABLE public.acls TO alice_preflight_ro;
GRANT SELECT (dataset_id, owner_id, graph_database_provider, graph_dataset_database_handler)
    ON TABLE public.dataset_database TO alice_preflight_ro;
```

Before granting any additional DatasetDatabase columns, inspect their names without reading their values:

```sql
SELECT column_name
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'dataset_database'
ORDER BY ordinal_position;
```

The verified Cognee schema has both `graph_database_provider` and `graph_dataset_database_handler` as separate columns. Grant SELECT on those exact columns only:

```sql
-- Run only for columns confirmed present by the catalog query above.
GRANT SELECT (graph_database_provider, graph_dataset_database_handler)
    ON TABLE public.dataset_database TO alice_preflight_ro;
```

Do not grant access to either connection-info JSON column, database URLs, or database keys. The handler field is named `graph_dataset_database_handler` in the observed Cognee schema; the preflight compares that exact column to the configured expected handler.

Do not grant SELECT on all tables, do not grant sequence privileges, do not grant role membership, and do not add default privileges for future tables. If Cognee migrations or object ownership change, review and reapply only the required column grants.

## Password file and connection URL

Use a PostgreSQL password file owned by the operator account with mode `0600` (for libpq-compatible drivers, normally `~/.pgpass`). Do not place the password in the repository, preflight JSON, command arguments, or shell history.

The CLI reads its connection string only from `ALICE_PREFLIGHT_DATABASE_URL`. A password-file-backed URL can look like:

```text
postgresql+psycopg://alice_preflight_ro@127.0.0.1:5432/alice
```

Use a SQLAlchemy PostgreSQL driver already installed in the Alice environment. The example uses psycopg 3; if that driver is unavailable, use the installed compatible driver name. The role must connect to the same host and database used by Cognee.

## Verification

The preflight checks that the role:
- is not superuser and cannot create databases or roles;
- has no role memberships (including memberships that could later be activated with SET ROLE);
- cannot create objects in any non-system schema and cannot create temporary objects in the database;
- has no effective table-level or column-level write privileges on tables, partitions, views, materialized views or foreign tables in any non-system schema, including privileges inherited from PUBLIC;
- has no sequence USAGE/UPDATE privileges in any non-system schema;
- cannot execute user-defined functions or procedures in non-system schemas, whether or not they are SECURITY DEFINER;
- does not own the database, a schema, relation, routine, extension, language or user-defined type, and has no implicit `pg_database_owner` membership;
- has no large-object ownership/access, large-object helper execution, foreign-server/FDW usage or tablespace CREATE;
- has no explicit PostgreSQL parameter `SET` or `ALTER SYSTEM` grants and cannot set `session_preload_libraries`, `shared_preload_libraries` or `dynamic_library_path`;
- cannot execute the reviewed sensitive server-file, configuration-reload, backend-control or replication functions;
- is audited only on PostgreSQL 15 or newer, where the parameter ACL catalog and privilege function are available; older versions fail closed.
- uses a transaction-local search_path with pg_catalog first, the explicitly configured Cognee schema second, and pg_temp last, preventing temporary objects from shadowing inspected relations.

The ordinary-user `SET` capability for `local_preload_libraries` is not rejected when it is only the PostgreSQL default. PostgreSQL restricts this parameter to its installation plugins directory, so the database administrator must ensure that directory contains only trusted, administrator-managed libraries and is not writable by Alice. Any explicit parameter ACL grant is rejected. The non-superuser `LOAD` command is likewise constrained by PostgreSQL to its permitted library directory; that directory remains part of the trusted host boundary.

It then independently sets and verifies a PostgreSQL READ ONLY transaction. A role that fails these checks is rejected; do not weaken the checks to accommodate the application role.

**No role, grant, password, database, schema, table, or default privilege was created or changed while preparing this procedure.**
