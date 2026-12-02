# Cognee bootstrap preflight: read-only specification

**Status:** the user ran the 19-test preflight-to-planner adapter suite and the 14-test PostgreSQL catalog helper suite successfully on 2026-12-02. The hardened catalog inspector was then executed against the live PostgreSQL database using the dedicated SELECT-only role. The report classified the installation as `EMPTY` (exit code 2); all applicable checks passed, all inspected bootstrap counts were zero, the reviewed constraint definitions and `permissions.name` index passed, and `mutations_performed=false`. The internal Pydantic attributes were subsequently renamed to `schema_name` with validation/serialization aliases preserving the public `schema` key. The user reran the contract and planner-adapter suites (36 tests passed) and reran the live CLI without the previous warnings. Full offline-suite and JSON Schema validation remain pending. No provisioning has been authorized or performed.
**Target:** the pinned Cognee 1.6.11 deployment and its configured PostgreSQL/PGVector + Neo4j Community storage.  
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
- expected graph provider and dataset database handler;
- required local LLM and embedding provider identifiers;
- whether backend access control is enabled;
- expected Neo4j encryption-key source/presence (never its value);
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
- Cognee environment variables explicitly match PostgreSQL, Neo4j Community, backend ACL and the pinned local Ollama models;
- the configured PostgreSQL database label matches the database actually connected to;
- the connected role has no superuser/role-management/database-creation privileges, inherited or transitive role memberships, or effective table-level/column-level write grants on protected schema objects;
- expected storage provider/handler configuration is present;
- backend access control is enabled;
- any exposed Cognee HTTP API is configured to require authentication;
- local LLM and embedding providers are explicitly configured (no implicit cloud default);
- Neo4j encryption key is present, at least 32 characters, and not a known placeholder such as test_key;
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
- Alice has no admin role and no tenant-administration capabilities, whether granted directly or through assigned roles;
- there are no duplicate or conflicting membership/capability/role associations.

A missing service identity or tenant can be a valid EMPTY/PARTIAL setup state. It is not permission to create it. Conflicting existing identities or unexpected privilege state are blockers.

### 4.4 Dataset and ACL state

Read only the configured personal dataset and its related metadata:

- dataset ID, owner ID and tenant ID;
- dataset database metadata identifiers (provider/handler and non-secret status only);
- ACL rows for the configured dataset and service principal;
- permission names and duplicate tuple counts.

Check that:
- the dataset is absent or resolves uniquely;
- if present, its owner and tenant match the approved service identity and tenant configuration;
- provider and handler match the expected deployment;
- read and write are the only expected service-principal ACLs for the initial gateway;
- delete and share are absent;
- there are no duplicate ACL tuples;
- there are no unexpected principals with access that would violate the approved personal-dataset policy.

Do not call dataset lookup helpers if they can create a dataset. Do not resolve a missing DatasetDatabase row through a handler that provisions graph/vector storage. A missing metadata row or metadata schema that does not expose the expected graph provider and handler as separately inspectable fields is reported as REVIEW_REQUIRED. The preflight never reads the connection-info JSON or encrypted credentials.

## 5. State classification

The report must classify the observed installation into exactly one top-level state:

| State | Meaning | Permitted next action |
|---|---|---|
| EMPTY | No configured human/tenant/service/dataset records exist; schema/config are valid | Operator may review a separate provisioning plan |
| PARTIAL | Some expected records exist, but one or more expected phases are incomplete and no conflict is detected | Operator review; do not auto-resume or write |
| CONSISTENT | All configured identity, tenant, membership, dataset, provider and ACL invariants pass | Operator may authorize a separate runtime-validation step |
| BLOCKED | Missing/ambiguous configuration, conflicting records, privilege mismatch, schema drift, duplicate ACLs or uncertain storage state | No provisioning; resolve manually under a separate reviewed procedure |
| REVIEW_REQUIRED | Read-only checks cannot establish an invariant, e.g. encrypted metadata/key relationship or physical-store correspondence | No provisioning until the uncertainty is resolved |

EMPTY is permitted only when every inspected bootstrap table has zero rows, including memberships, roles, capability grants, permission rows, DatasetDatabase rows and ACLs. Any row in any of these tables prevents EMPTY, even if it is orphaned or cannot be attributed to the configured selectors. EMPTY is not an error and CONSISTENT is not a grant of authority. The report must not claim that provisioning is complete when the state is partial.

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
2. Database credentials cannot write, and the transaction is read-only.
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
2. Implement pure configuration checks and redaction tests. **Implemented. The user has rerun the contract and planner-adapter suites after the Pydantic alias change: 36 tests passed on 2026-12-02. The complete offline suite and both JSON Schemas still require validation.**
3. **Implemented, not runtime-validated:** add a SQLAlchemy PostgreSQL connection, server-side read-only transaction, effective role privilege check and catalog inspection.
4. **Implemented, not runtime-validated:** add scoped SELECT queries for identity, tenant, dataset, DatasetDatabase metadata and ACL state.
5. **Implemented, not runtime-validated:** add deterministic classification, redacted JSON report and exit codes.
6. Verify the command's database role cannot write and the transaction is read-only.
7. Have the user run it on Debian and review the redacted report.
8. Only after that review, design a separate provisioning plan requiring explicit operator authorization.

## Validation status

Read-only CLI, PostgreSQL connection/catalog inspection, scoped identity/dataset/ACL inspection, JSON Schemas and pure typed models have been added to GitHub. The live read-only CLI was rerun by the operator after Pydantic warning cleanup and reported `EMPTY` without mutations or the previous warnings. The user ran `python -m unittest tests.test_cognee_bootstrap_preflight_planner_adapter -v`: all 19 adapter tests passed on 2026-12-02. PostgreSQL catalog hardening and its 14-test offline regression suite passed in the user's environment; the hardened catalog checks also passed against the live PostgreSQL schema. These adapter results do not validate PostgreSQL inspection, live schema assumptions, provisioning, graph storage, or memory ingestion/retrieval. Repository maintenance did not run tests or access the host.
