# Cognee bootstrap preflight: read-only specification

**Status:** the graph-only preflight revision was validated by the user on 2026-12-02 (60 offline tests and both JSON Schemas, including the example config and saved report). A subsequent hardening adds explicit vector target validation and requires both graph and vector provider/handler metadata in `DatasetDatabase`. The updated config/report schema versions are 1.2/1.2. The storage profile is Ladybug/LanceDB and static checks require absolute, non-overlapping system/data roots. This revision is not yet user-validated. The database remains empty; no dataset, graph container, volume or other provisioning has been authorized or performed.
**Target:** the pinned Cognee 1.6.11 deployment and its configured PostgreSQL + Ladybug/LanceDB storage.  
**Related:** [PostgreSQL role security matrix](postgres-role-security-matrix.md) — shared deny policy and distinctions between preflight, authorization and Cognee runtime logins.

**Related:** [Bootstrap contract](cognee-bootstrap-contract.md), [MemoryGateway contract](memory-gateway-contract.md), [Cognee call-path review](cognee-1.6.11-call-path-review.md), [typed configuration and report contract](cognee-bootstrap-preflight-config.md), [configuration schema](schemas/cognee-bootstrap-preflight-config.schema.json), [report schema](schemas/cognee-bootstrap-preflight-report.schema.json).

## 1. Purpose and guarantee

The preflight is the first implementation step for Cognee bootstrap. Its sole purpose is to inspect configuration and persisted state, compare them with Alice's approved invariants, and produce a redacted report.

**It must not create, update, delete, provision, migrate, repair, restart, stop or otherwise mutate anything.** A successful report means only that the inspected state is internally consistent with the selected preflight profile. It does not authorize the next provisioning phase and does not prove that graph ingestion/retrieval works.

The preflight must be safe to run repeatedly and must not depend on Cognee helpers whose behavior can create a default user, select a tenant, create a dataset or provision a graph database.

## 2. Execution boundary

- Operator-invoked administrative command only; never a chat tool, agent tool, MCP tool or API route callable by the model.
- Run with the least-privileged database account that can read the required Cognee metadata. Do not use a database owner/superuser if a read-only role is available.
- Open a database transaction explicitly marked read-only where supported, and roll it back/close it on exit.
- No schema migration, create_all, Cognee startup bootstrap, default-user helper, tenant helper, dataset resolver that creates missing datasets, graph handler initialization, Docker lifecycle manager or API-key helper may be called.
- Do not change environment variables, active tenant state, process-global Cognee configuration, filesystem permissions or Docker state.
- Never print environment values, passwords, API keys, Fernet keys, connection strings, raw credential metadata, user email addresses or memory content.
- The command must not run shell commands that mutate state. The first implementation should not call Docker at all; physical-storage inventory belongs to a separately approved read-only infrastructure audit.
- A connection attempt may create ordinary connection/audit logs outside Alice's control; the command must still perform no application-level writes.

The implementation should make accidental writes difficult: use read-only database credentials and a read-only transaction, not merely a convention that developers promise to follow.

## 3. Inputs

All identity selectors must be supplied by protected operator configuration, not inferred from Cognee defaults or model input.

Required deployment inputs:

- expected Cognee package version (exactly 1.6.11 for this review);
- expected PostgreSQL database/schema identity;
- expected graph provider/handler and vector provider/handler pairs;
- required local LLM and embedding provider identifiers;
- whether backend access control is enabled;
- absolute, non-overlapping system/data roots;
- a stable human principal selector;
- a stable tenant selector owned by Alice;
- a reserved Alice service-principal selector;
- a stable personal-dataset selector.

The exact typed input contract and selector nullability rules are defined in [configuration and report contract](cognee-bootstrap-preflight-config.md). A starter configuration is provided at [config/cognee-bootstrap-preflight.example.json](../config/cognee-bootstrap-preflight.example.json); its null selectors are appropriate only while the Cognee identity store is genuinely empty. The JSON schemas are normative for serialized input and output. If any required selector is missing or ambiguous, report BLOCKED_CONFIGURATION. Do not guess an email, choose the first user, adopt the Cognee default user, or create a random identity.

Selectors should be stable, explicit and unique. Human-readable email/name values are lookup selectors only; reports should use opaque IDs and redacted labels.

## 4. Read-only inspection plan

### 4.1 Runtime and configuration

Check and report:

- installed Cognee version matches the reviewed version;
- Cognee environment variables explicitly match PostgreSQL, Ladybug, LanceDB, backend ACL and the pinned local Ollama models;
- the configured PostgreSQL database label matches the database actually connected to;
- the connected role has no superuser/role-management/database-creation privileges, inherited or transitive role memberships, or effective table-level/column-level write grants on protected schema objects;
- expected graph and vector provider/handler configuration is explicitly present and matches the approved deployment;
- backend access control is enabled;
- any exposed Cognee HTTP API is configured to require authentication;
- local LLM and embedding providers are explicitly configured (no implicit cloud default);
- system and data roots are absolute and do not overlap;
- no required secret is emitted in output or logs.

Do not attempt to repair configuration or decrypt credentials by starting a graph handler. If existing encrypted metadata is present, a future pure cryptographic validation may be added only if it cannot initialize containers, contact a database, or disclose plaintext. Report an unverified key/metadata relationship as REVIEW_REQUIRED, not as success.

### 4.2 PostgreSQL schema

Using catalog/metadata SELECTs only, verify that the expected Cognee tables and columns exist for:

- principals and users;
- tenants and user_tenants;
- roles and user_roles;
- principal_capabilities;
- datasets;
- permissions and acls;
- dataset_database.

Verify the reviewed structural facts that affect safety:

- users.tenant_id and user_tenants are separate relationships;
- users.parent_user_id is nullable and has the expected foreign key with `ON DELETE SET NULL`;
- every reviewed primary key, unique constraint and foreign key matches its expected type, ordered source columns, referenced table/columns in the configured `public` schema, and validation state; the reviewed parent-user FK must retain `ON DELETE SET NULL`;
- the `permissions.name` index is unique, valid, ready, live, non-partial, non-expression-based and has exactly one key column (`name`);
- datasets.owner_id and datasets.tenant_id are not assumed to be protected by foreign keys;
- acls has no uniqueness guarantee on (principal_id, dataset_id, permission_id) unless a future reviewed migration explicitly adds one;
- dataset_database.dataset_id is unique/primary-key scoped as expected;
- no unexpected triggers or schema changes have appeared on the relevant tables.

Do not run migrations or create missing tables. Missing or changed schema is a hard stop.

### 4.3 Principal and tenant state

Read only the minimum columns required to classify the configured human and service principals:

- principal/user IDs and discriminator type;
- active, superuser and verification flags;
- tenant_id and parent_user_id;
- tenant ID and owner ID;
- explicit user_tenants membership rows;
- roles and effective capability grants relevant to the service principal.

Do not select password hashes, API key material or unrelated profile fields.

Check that:
- the configured human resolves to exactly one active, non-superuser user;
- the configured tenant resolves to exactly one tenant;
- the tenant owner is the configured human;
- the human has explicit membership and its active tenant selection is consistent;
- the Alice service identity is either absent or resolves to exactly one user;
- if present, Alice is active, non-superuser, has parent_user_id=NULL, is not tenant owner, and has explicit membership plus matching active tenant selection;
- Alice has no admin role and no capability grants of any kind, whether assigned directly or through assigned roles;
- there are no duplicate or conflicting membership/capability/role associations.

A missing service identity or tenant can be a valid EMPTY/PARTIAL setup state. It is not permission to create it. Conflicting existing identities or unexpected privilege state are blockers.

### 4.4 Dataset and ACL state

Read only the configured personal dataset and its related metadata:

- dataset ID, owner ID and tenant ID;
- dataset database metadata identifiers for both graph and vector provider/handler pairs;
- ACL rows for the configured dataset and service principal;
- permission names, dataset-scoped ACL rows and duplicate tuple counts. Permission catalog rows define reusable permission types; they are not grants unless referenced by an ACL row.

Check that:
- the dataset is absent or resolves uniquely;
- if present, its owner and tenant match the approved service identity and tenant configuration;
- graph provider/handler and vector provider/handler each match the exact approved deployment;
- read, write and delete are the exact expected service-principal ACLs for the initial gateway;
- share and all other permissions are absent;
- there are no duplicate ACL tuples;
- there are no unexpected principals with access that would violate the approved personal-dataset policy.

Do not call dataset lookup helpers if they can create a dataset. Do not resolve a missing DatasetDatabase row through a handler that provisions graph/vector storage. A missing metadata row is reported as REVIEW_REQUIRED. The catalog contract requires the four provider/handler columns to exist; missing columns block inspection. A row with missing or mismatched graph/vector values is REVIEW_REQUIRED. The preflight never reads connection-info JSON, encrypted credentials, container names, ports or volume identifiers.

## 5. State classification

The report must classify the observed installation into exactly one top-level state:

| State | Meaning | Permitted next action |
|---|---|---|
| EMPTY | No configured human/tenant/service/dataset records exist; schema/config are valid | Operator may review a separate provisioning plan |
| PARTIAL | Some expected records exist, but one or more expected phases are incomplete and no conflict is detected | Operator review; do not auto-resume or write |
| CONSISTENT | All configured identity, tenant, membership, dataset, provider and ACL invariants pass | Operator may authorize a separate runtime-validation step |
| BLOCKED | Missing/ambiguous configuration, conflicting records, privilege mismatch, schema drift, duplicate ACLs or uncertain storage state | No provisioning; resolve manually under a separate reviewed procedure |
| REVIEW_REQUIRED | Read-only checks cannot establish an invariant, e.g. encrypted metadata/key relationship or physical-store correspondence | No provisioning until the uncertainty is resolved |

EMPTY is permitted only when every inspected identity, membership, role, capability-grant, dataset, DatasetDatabase and ACL table has zero rows, including orphaned or unattributed rows. Rows in the permissions catalog do not by themselves prevent EMPTY: they define reusable permission names and do not grant access without a corresponding dataset ACL row. ACL rows, including orphaned or unexpected-principal rows, do prevent EMPTY. EMPTY is not an error and CONSISTENT is not a grant of authority. The report must not claim that provisioning is complete when the state is partial. For PARTIAL or CONSISTENT, global counts must not exceed the inventory attributable to the configured human, tenant, service user, memberships, personal dataset, its DatasetDatabase row and its ACL rows. A lower count may represent an incomplete phase; any excess is unselected or unattributed state and must classify as BLOCKED. Global role and capability-grant rows remain disallowed by the current planner. The global permissions catalog is excluded from attribution because catalog definitions are not grants.

## 6. Report contract

Emit machine-readable JSON to stdout and a concise human summary to stderr (or one explicitly selected format). The output should be deterministic and redact sensitive values.

The exact report structure, bounded fields, stable check IDs and redaction rules are defined in [configuration and report contract](cognee-bootstrap-preflight-config.md) and [report JSON Schema](schemas/cognee-bootstrap-preflight-report.schema.json), [example configuration](../config/cognee-bootstrap-preflight.example.json), and [read-only PostgreSQL role procedure](cognee-bootstrap-preflight-readonly-role.md).

Never include:
- user email or display name;
- password hashes or API key values;
- environment variable values containing secrets;
- encryption keys, decrypted credentials or database connection strings;
- raw graph/vector connection metadata;
- memory/document content;
- unrestricted SQL query results.

The preflight must not write its own status into PostgreSQL, Cognee, SQLite, a state file or a Docker label. If audit persistence is needed later, it must be an explicitly separate approved subsystem; for the initial preflight, the operator retains the report.

## 7. Exit codes

Use stable exit codes:

| Code | Meaning |
|---:|---|
| 0 | CONSISTENT |
| 2 | EMPTY or PARTIAL (inspection succeeded; operator action required) |
| 3 | BLOCKED |
| 4 | REVIEW_REQUIRED |
| 5 | Inspection/runtime failure; state could not be classified |

The command must not map connection errors, schema errors or parsing failures to success. A nonzero exit is not permission to run a repair automatically.

## 8. Acceptance criteria

The read-only preflight is acceptable only when:

1. Running it twice against unchanged state produces equivalent check results (timestamps may differ).
2. Database credentials cannot write or obtain effective privileges through role membership, other schemas, sequences, temporary objects or callable SECURITY DEFINER routines; the transaction is independently enforced as READ ONLY.
3. No Cognee helper with implicit creation/default-user behavior is called.
4. No schema migration, user/tenant/dataset/ACL/API-key creation or mutation is attempted.
5. No Docker command, container lifecycle operation, graph provisioning or volume operation occurs.
6. No secret, email, credential metadata or memory content appears in stdout/stderr/logs.
7. Empty schema and partial/interrupted setup are classified without trying to complete them.
8. Conflicting or privileged identities produce BLOCKED.
9. Unknown schema/version/configuration produces BLOCKED or REVIEW_REQUIRED, never CONSISTENT.
10. The command reports only observed facts and does not claim that memory ingestion, retrieval, persistence or recovery has been tested.

## 9. Implementation sequence

1. Define typed configuration and report schema without connecting to services. **Complete:** JSON Schemas and pure Python Pydantic contracts exist; no service I/O is performed by the contract module.
2. Implement pure configuration checks and redaction tests. **Implemented; the complete offline suite passed (60 tests), and both JSON Schemas plus the example configuration and saved live report validated successfully on 2026-12-02.**
3. **Implemented, not runtime-validated:** add a SQLAlchemy PostgreSQL connection, server-side read-only transaction, effective role privilege check and catalog inspection.
4. **Implemented, not runtime-validated:** add scoped SELECT queries for identity, tenant, dataset, DatasetDatabase metadata and ACL state.
5. **Implemented, not runtime-validated:** add deterministic classification, redacted JSON report and exit codes.
6. Verify the command's database role cannot write and the transaction is read-only.
7. Have the user run it on Debian and review the redacted report.
8. Only after that review, design a separate provisioning plan requiring explicit operator authorization.

## Validation status

The graph-only revision was validated by the user on 2026-12-02: 60 offline tests passed, both JSON Schemas passed Draft 2020-12 validation, and the example config plus saved live report validated. The current revision adds vector-provider/handler checks to static configuration, the report target, catalog requirements and DatasetDatabase row inspection; it also increments config/report schema versions to 1.2/1.2 and replaces the former Neo4j/PGVector profile with Ladybug/LanceDB plus distinct local storage roots. The Ladybug/LanceDB alignment was validated by the user with 75 passing unittest cases. The exact read/write/delete ACL update passed the user's full 78-test unittest suite. A subsequent correction separates permission-catalog definitions from actual dataset ACL grants and adds four regression tests; that latest correction is committed and awaits local validation. The host remains empty, so no persisted DatasetDatabase metadata or embedded graph/vector stores have been provisioned or verified. Repository maintenance did not run tests or access the host.
