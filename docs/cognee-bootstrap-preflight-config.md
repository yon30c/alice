# Cognee bootstrap preflight: configuration and report contract

**Status:** the original graph-only preflight contract was validated by the user on 2026-12-02: 60 offline tests passed, and both JSON Schemas plus the example config and saved report validated. A follow-up hardening now pins both halves of Cognee 1.6.11 `DatasetDatabase`: graph `ladybug` / `ladybug` and vector `lancedb` / `lancedb`. The configuration and report schemas are now both 1.2; the live record inspector requires all four persisted provider/handler fields. The user validated the Ladybug/LanceDB preflight alignment with the full 75-test unittest suite. The exact read/write/delete ACL expansion passed the user's full 78-test unittest suite. A subsequent correction separates permission-catalog definitions from actual dataset ACL grants and adds four regression tests; that latest correction is committed and awaits local validation. Graph persistence, memory ingestion/retrieval and provisioning remain unverified.

## 1. Scope

This document freezes the first executable preflight's input and output boundary. It does not authorize database writes, Cognee bootstrap, Docker operations or host changes.

The preflight accepts one validated configuration object, performs read-only checks, and emits one report conforming to the report schema. The configuration is operator-controlled. It is never accepted from chat, an agent, an API request or a tool call.

## 2. Typed configuration model

The implementation should use immutable typed models (for example Pydantic BaseModel with frozen=true, strict validation and extra=forbid). Do not use a mutable global Cognee configuration object as the source of truth.

| Model | Fields | Invariant |
|---|---|---|
| PreflightConfig | schema version, expected Cognee version, PostgreSQL target, graph and vector targets, local model identifiers, security flags, selectors | Reject unknown fields and unsupported versions |
| PostgresTarget | non-secret database label, schema, read_only_role_required | Schema is explicitly public; read-only role is mandatory |
| GraphTarget | provider and dataset handler | Exact reviewed pair ladybug / ladybug |
| VectorTarget | provider and dataset handler | Exact reviewed pair lancedb / lancedb |
| ModelTarget | LLM provider/model and embedding provider/model | Both providers must be explicitly ollama |
| SecurityTarget | backend ACL flag, HTTP API exposure/authentication state, API-key topology flag | Backend ACL must be true; exposed HTTP API requires auth; initial in-process topology does not use API keys |
| IdentitySelectors | optional human user UUID, optional tenant UUID, optional service user UUID, optional dataset UUID | UUID selectors only; null selectors are allowed only for not-yet-created phases; never infer from first row, email, default user or Cognee state |

The JSON Schema is the language-neutral validation contract. The pure Python models and helpers in [scripts/cognee_bootstrap_preflight_contracts.py](../scripts/cognee_bootstrap_preflight_contracts.py) enforce typed selectors, strict fields, immutable models, fixed deployment pins, the HTTP-authentication cross-field invariant, static configuration checks, deterministic state classification and exit-code mapping. The contract module deliberately performs no I/O. The CLI and PostgreSQL inspection modules are separate. The operator has executed the CLI against the host; this single read-only run does not replace repeated-run or broader runtime validation.

### Selector semantics

- human_user_id and tenant_id may both be null for a genuinely empty Cognee identity store. This permits an EMPTY report without inventing UUIDs. If any user or tenant records already exist, the preflight requires explicit selectors and blocks ambiguous attribution.
- human_user_id may be set while tenant_id is null to inspect a human-only partial bootstrap. A tenant selector requires a human selector.
- service_user_id may be null while the human/tenant phase is incomplete. A service selector requires a tenant selector and, if present, must resolve to exactly one user.
- personal_dataset_id may be null until the service identity exists. A dataset selector requires an explicit service-user selector.
- Null selectors are not permission to create anything; they classify a not-yet-created phase only.
- The preflight must not use email/name selectors, get_default_user(), get_authenticated_user() fallback, create_user(), create_tenant(), dataset resolvers or any helper with implicit creation.

## 3. Secret handling and configuration source

The config contains identifiers and non-secret labels, not secret material. No Neo4j encryption key is part of the approved Ladybug/LanceDB profile. The preflight checks that SYSTEM_ROOT_DIRECTORY and DATA_ROOT_DIRECTORY are absolute and lexically non-overlapping; canonical filesystem and symlink validation remains the responsibility of the runtime identity resolver.

The implementation must:
- require both storage-root environment variables; reject missing, relative, identical or nested paths;
- do not read or require NEO4J_ENCRYPTION_KEY;
- never include environment dumps in diagnostics;
- avoid logging database URLs, usernames, passwords, API keys, Fernet keys or raw Cognee connection metadata;
- avoid including email addresses, names or arbitrary operator-supplied selector labels in output;
- map database connection exceptions to a stable error code and sanitized message.

The operator must explicitly declare whether the Cognee HTTP API is exposed. If exposed, authentication-required must be true or the target is BLOCKED. If not exposed, authentication-required must be null and the check is NOT_APPLICABLE. Reject inconsistent combinations; do not infer exposure from an unverified default.

## 4. Report model

The report schema defines:
- schema_version: version of the JSON report contract;
- preflight_version: Alice implementation version;
- observed_at: UTC RFC 3339 timestamp;
- target: safe, non-secret deployment labels;
- mode: always read_only;
- overall_state: exactly one state from the preflight specification;
- checks: stable check IDs, bounded safe evidence and an optional remediation pointer;
- entities: existence/selector-match and opaque UUID only;
- counts: bounded aggregate counts, not row dumps;
- write_operations: always empty;
- mutations_performed: always false.

Do not add free-form exception text, SQL, query parameters, principal names, credential data or memory content to the report. Check evidence must be authored from enumerated safe facts, not interpolated from arbitrary database values.

## 5. Stable check identifiers

Use stable IDs so reports can be compared across runs. Initial catalogue:

| ID | What it verifies | Failure classification |
|---|---|---|
| runtime.cognee_version | Exact installed Cognee version | BLOCKED |
| db.target.database | Connected database matches the configured database label | BLOCKED |
| db.target.endpoint | Preflight URL host/port match Cognee's DB_HOST/DB_PORT | BLOCKED / REVIEW_REQUIRED |
| db.role.read_only | Dedicated role has no admin, inherited-role, schema/table/sequence write privileges | BLOCKED |
| config.postgres_target | Explicit expected DB/schema target | BLOCKED |
| config.graph_provider | Reviewed graph provider/handler | BLOCKED |
| config.vector_provider | Reviewed vector provider/handler | BLOCKED |
| config.local_models | Explicit local LLM and embedding providers | BLOCKED |
| config.backend_acl | Backend access control enabled | BLOCKED |
| config.http_auth | Exposed Cognee API requires auth | BLOCKED / NOT_APPLICABLE |
| config.local_storage_roots | Absolute, non-overlapping system/data roots | BLOCKED |
| db.schema.tables | Required Cognee tables exist | BLOCKED |
| db.schema.columns | Required reviewed columns exist | BLOCKED |
| db.schema.constraints | Expected constraint kinds, ordered columns, same-schema foreign-key targets and validation state match the reviewed contract | BLOCKED |
| db.schema.permissions_name_unique | A valid, ready, live, non-partial unique index covers the complete `permissions.name` column | BLOCKED |
| db.schema.parent_user | `users.parent_user_id` is nullable and uses `ON DELETE SET NULL` | BLOCKED |
| db.schema.triggers | No unexpected triggers on protected tables | REVIEW_REQUIRED |
| db.schema.rls | No row-level security policies can filter inspected records | REVIEW_REQUIRED |
| identity.human | Human selector resolves uniquely and safely | BLOCKED / PARTIAL |
| identity.tenant | Tenant owner and human membership match | BLOCKED / PARTIAL |
| identity.service_user | Service user absent or unique and least-privileged | BLOCKED / PARTIAL |
| identity.memberships | Explicit membership and active tenant agree | BLOCKED |
| identity.capabilities | No service admin capability granted directly or through an assigned role | BLOCKED |
| dataset.personal | Dataset owner/tenant/provider match | BLOCKED / PARTIAL |
| dataset.database_metadata | DatasetDatabase owner, graph provider/handler and vector provider/handler all match the approved target | REVIEW_REQUIRED / PARTIAL |
| acl.allowlist | Service has exactly read/write/delete ACLs | BLOCKED |
| acl.duplicates | No duplicate ACL tuples | BLOCKED |

The implementation may add checks, but must not silently rename or repurpose an existing ID. A semantic change requires a report schema/version decision.

## 6. Classification precedence

Classification must be deterministic and independent of row order:

1. BLOCKED wins if any hard security/config/schema/identity invariant fails or configuration is ambiguous.
2. REVIEW_REQUIRED wins over PARTIAL when an unresolved condition prevents proving storage or identity correspondence.
3. EMPTY is allowed only when no configured bootstrap records exist and all prerequisite config/schema checks pass.
4. PARTIAL means some expected bootstrap records exist and the remaining phases are absent, with no conflict or uncertainty.
5. CONSISTENT means every required invariant is proven for the selected profile.

A check failure is not automatically equivalent to an overall state without applying the classification rules. Connection failures and unhandled inspection errors are execution failures (exit 5), not EMPTY.

### Planner adapter consistency gate

Before passing observations to the pure planner, the adapter cross-checks the report's overall state against the selected phase observations. `EMPTY` requires every selected phase absent and every aggregate count equal to zero; `CONSISTENT` requires every selected phase consistent; `PARTIAL` requires at least one established selected identity/dataset phase. A PARTIAL report containing only orphaned or unattributed rows therefore cannot trigger fresh provisioning. Contradictory reports fail closed.

## 7. Exit codes

| Code | State |
|---:|---|
| 0 | CONSISTENT |
| 2 | EMPTY or PARTIAL |
| 3 | BLOCKED |
| 4 | REVIEW_REQUIRED |
| 5 | Inspection/runtime failure |

## 8. Determinism and redaction rules

- Sort checks by stable check ID and use fixed ordering for entity keys.
- Use UTC timestamps; exclude timestamps from semantic report comparisons.
- Use only fixed enumerated evidence strings and bounded aggregate counts.
- Never expose full connection strings, SQL, environment values, secrets, emails, names, document text or raw exception messages.
- Do not persist reports to PostgreSQL, Cognee, SQLite, a state file or Docker labels.
- write_operations must be an empty array and mutations_performed must be false in every emitted report.
- If report construction or redaction fails, emit a minimal sanitized runtime error to stderr and exit 5; do not emit a partially redacted report.

## 9. Operator execution contract

The CLI reads its protected JSON config from `--config` and the PostgreSQL URL from `ALICE_PREFLIGHT_DATABASE_URL`. Start from [the example config](../config/cognee-bootstrap-preflight.example.json), and follow the [dedicated read-only role procedure](cognee-bootstrap-preflight-readonly-role.md) rather than connecting as `alice_app`. It does not load a dotenv file, so the operator must explicitly export the required variables in the shell. The database URL must use a PostgreSQL SQLAlchemy driver supported by the installed environment. It is never printed or included in the report. The role procedure uses column-level SELECT grants so the inspector does not need access to email addresses, password hashes, API keys, or graph connection JSON.

Example invocation from the repository root (after creating the dedicated role and password file):

```bash
set -a
. ./.env
set +a
export ALICE_PREFLIGHT_DATABASE_URL='postgresql+psycopg://alice_preflight_ro@127.0.0.1:5432/alice'
python -m scripts.cognee_bootstrap_preflight --config config/cognee-bootstrap-preflight.example.json
```

Use the example config with all selectors null only while the Cognee identity store is empty. Once a human or tenant exists, replace the corresponding selectors with their exact UUIDs. Never put credentials in the JSON file or command arguments.

The environment checks require `DB_PROVIDER=postgres`, `DB_NAME` equal to the configured database label, and explicit `DB_HOST` / `DB_PORT` matching the preflight URL; `GRAPH_DATABASE_PROVIDER=ladybug` and `GRAPH_DATASET_DATABASE_HANDLER=ladybug`; `VECTOR_DB_PROVIDER=lancedb` and `VECTOR_DATASET_DATABASE_HANDLER=lancedb`; absolute, non-overlapping `SYSTEM_ROOT_DIRECTORY` and `DATA_ROOT_DIRECTORY`; `ENABLE_BACKEND_ACCESS_CONTROL=true`; and the exact local Ollama model/provider identifiers. The database name in the URL must match `postgres.database_label`.

The PostgreSQL role check inspects effective privileges in the selected schema and rejects superuser, role/database administration, role memberships, schema creation, table-level and column-level write privileges (including effective grants), and sequence advancement privileges. The transaction is independently marked READ ONLY and verified server-side. Schema inspection runs only if the role and database target checks pass; scoped record inspection runs only if required tables, columns and constraints pass.

## 10. Offline contract tests

The pure configuration/report/classification tests can be run without PostgreSQL, Cognee startup, Docker or network access:

```bash
python -m unittest discover -s tests -p 'test_cognee_bootstrap_preflight_contracts.py'
```

The PostgreSQL catalog helper regression tests are also offline: they exercise the deterministic constraint/index classification helpers without opening a database connection:

```bash
python -m unittest tests.test_cognee_bootstrap_preflight_db_catalog -v
```

These tests do not exercise the generated catalog SQL against PostgreSQL or the CLI's real connection behavior. The user runs all tests locally; repository maintenance does not execute them.

## 11. Implementation and validation status

1. Add immutable config/report types and schema validation. **Implemented; both schemas and the example config/live report were validated successfully by the user on 2026-12-02.**
2. Add pure tests for valid/invalid config, unknown fields, selector nullability, report invariants, unknown inspection values, and empty-state classification across every bootstrap table. **Implemented; the complete offline suite passed (60 tests) on 2026-12-02.**
3. Add pure configuration inspection without connecting to PostgreSQL or Cognee. **Implemented; not executed.**
4. Add a dedicated read-only PostgreSQL connection and verify server-side read-only transaction state. **Implemented; not executed.**
5. Add catalog and narrowly scoped state SELECTs. **Implemented; host schema assumptions still need review.**
6. Add classification and exit-code mapping. **Implemented; not executed.**
7. Have the operator run the command on Debian and review the redacted report before any provisioning design is considered. **Completed for the current empty database state.**
8. Bind each report to its exact validated configuration and map it into the pure phase planner. **Implemented; the 19-test adapter suite passed, and the contract plus planner-adapter suites passed again (36 tests) after the Pydantic alias change on 2026-12-02.**

**Validation status:** the user validated the previous preflight revision with 60 offline tests, both JSON Schemas, the example config and the saved report on 2026-12-02. The current revision extends the strict schema contract and read-only DatasetDatabase inspection to include `vector_database_provider` and `vector_dataset_database_handler`, adds an explicit `config.vector_provider` check, and increments the serialized config/report schema versions to 1.2/1.2 and removes the obsolete Neo4j key requirement. The user must rerun the offline suite and validate the updated example config and a newly generated report before this revision is considered validated. No role, grant, migration, dataset, graph container, volume or infrastructure mutation has been performed.