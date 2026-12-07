# Database bootstrap and first-run provisioning

## Status

**Accepted design direction; not implemented.** This document records a future installation workflow. It does not authorize or perform changes to the Debian host, PostgreSQL cluster, existing databases, roles, credentials, or systemd service.

The goal is for an operator to prepare Alice's required databases with one explicit first-run command, rather than manually creating every database, role, extension, schema, index, and grant. Normal Alice startup must remain separate from privileged provisioning.

## Goals

- Detect and prepare every database required by the selected Alice features.
- Support a clean installation and a partially provisioned installation.
- Be safe to run more than once: existing valid resources are verified and left intact.
- Keep database provisioning and schema migrations explicit, auditable, and recoverable.
- Preserve least privilege for runtime services.
- Never silently destroy, reset, rename, or take ownership of existing data.
- Reuse the existing PostgreSQL instance; do not deploy a second server.

## Proposed operator experience

Provide a dedicated administrative command, conceptually:

```bash
sudo alice-bootstrap install
```

The command is a future interface, not an implemented executable or a committed CLI contract.

It should support at least:

- `check` or `status`: read-only inspection of PostgreSQL availability, databases, roles, extensions, migration versions, ownership, and grants.
- `plan` or `--dry-run`: show exactly what would be created or changed without applying it.
- `install`: perform only the missing, explicitly approved provisioning steps.
- `migrate`: apply pending versioned schema migrations after displaying the plan.
- `verify`: test runtime-role connectivity and required operations without modifying existing user data.

The installer should explain each privileged action and stop for confirmation before creating or changing cluster-level resources. A non-interactive mode may be added later, but it must require an explicit opt-in and a clearly supplied approval policy.

## Database inventory

The initial PostgreSQL layout is:

| Database | Runtime role | Purpose |
|---|---|---|
| `alice_memory` | `alice_app` | Mem0 personal memory and pgvector storage |
| `alice_conversations` | `alice_chat_app` | Canonical conversation transcripts, idempotency records, summaries, and summary jobs |

Both databases use the existing PostgreSQL service. They remain separate to isolate data, credentials, grants, migrations, and backup/restore operations.

The bootstrap must derive the required inventory from enabled Alice features or a declarative manifest, rather than assuming every optional feature is always enabled. The two databases above are the current target configuration.

## Privilege model

Use separate identities for provisioning, migrations, and runtime:

1. **Bootstrap/operator identity:** obtains administrative PostgreSQL access only for the duration of the provisioning operation, through an operator-controlled mechanism such as local peer authentication or a secure interactive prompt.
2. **Migration owner:** owns the relevant schema objects and applies reviewed, versioned migrations. It is not the normal Alice application identity.
3. **Runtime roles:** `alice_app` and `alice_chat_app` receive only the privileges required by their respective application components.

Runtime roles must not receive SUPERUSER, CREATEDB, CREATEROLE, ownership of the PostgreSQL cluster, or permission to modify unrelated databases. The Gateway must never use bootstrap credentials.

Where practical, migration ownership should be separated per database/schema. Grants must be explicit and reviewed, including schema usage, table privileges, sequence privileges if any, extension requirements, and function execution. Do not assume that table grants automatically cover every object type.

## Provisioning workflow

The future bootstrap should execute the following stages in order:

1. **Preflight**
   - Detect PostgreSQL installation, service state, server version, and connection availability.
   - Verify that the configured PostgreSQL version is supported.
   - Check disk space and identify the existing data directory and target database names.
   - Inspect existing databases, roles, extensions, schemas, migration records, owners, and grants.
   - Refuse to proceed if a target name exists but its identity or contents do not match the expected Alice resource. Never repurpose an unknown database or role automatically.

2. **Plan**
   - Produce a deterministic plan listing every missing resource and required change.
   - Distinguish creation from modification and verification.
   - Detect conflicting owners, unexpected grants, incompatible schemas, and partially applied migrations.
   - Require operator approval before applying cluster-level or schema-level changes.

3. **Create missing cluster resources**
   - Create only missing dedicated runtime roles and databases.
   - Set database ownership to a dedicated migration/administrative owner, not the runtime role.
   - Revoke unintended PUBLIC access and grant only the required CONNECT and schema privileges.
   - Generate or set role credentials through a secure mechanism. Never put passwords in command-line arguments, shell history, logs, process listings, or repository files.

4. **Prepare database prerequisites**
   - Verify required extensions and versions, including pgvector for Mem0's database.
   - Install or enable an extension only after checking that the installed PostgreSQL packages provide a compatible version.
   - Do not add pgvector to the conversation database unless a future design explicitly requires it.

5. **Apply versioned migrations**
   - Apply each database's migrations in a deterministic order.
   - Maintain a migration ledger recording migration identifier, checksum, applied timestamp, and tool/version.
   - Treat a checksum mismatch for an already-applied migration as an error; never silently replay modified historical SQL.
   - Use transactions where PostgreSQL supports them and define explicit recovery behavior for non-transactional operations.
   - Do not run migrations implicitly from Alice's normal application startup.

6. **Grant runtime access**
   - Apply the reviewed least-privilege grants for each runtime role.
   - Verify effective permissions, not just the success of GRANT statements.
   - Confirm the runtime role cannot create databases, roles, schemas, or modify objects outside its intended scope.

7. **Configure Alice**
   - Populate the relevant database connection settings in the private service environment, for example `MEM0_DATABASE_URL` and `ALICE_CONVERSATIONS_DATABASE_URL`.
   - Keep credentials out of Git, logs, diagnostics, and command output.
   - Do not overwrite an existing secret or unrelated environment setting without explicit approval.
   - Ensure service account permissions allow reading the environment file without exposing it to other users.

8. **Verify**
   - Connect using each runtime identity.
   - Run read-only schema/version checks and narrowly scoped permission probes.
   - Verify Mem0's pgvector storage and Alice's conversation repository independently.
   - Report which features are ready, unavailable, or require operator action.
   - Do not claim runtime readiness until the Alice service has been restarted and its health/API behavior has been checked separately.

## Normal application startup

Alice's regular service startup must not:

- connect as a PostgreSQL superuser or bootstrap identity;
- create databases or roles;
- install PostgreSQL packages or extensions;
- change database ownership or grants;
- apply schema migrations automatically;
- reset, truncate, or delete existing data to repair a mismatch.

Instead, startup should perform bounded, non-destructive readiness checks using the configured runtime credentials. If a required database is missing, unreachable, or at an incompatible schema version, Alice should log a clear actionable error and mark only the dependent feature unavailable. Existing legacy/stateless chat behavior may remain available where the current API contract permits it.

This keeps a restart safe and prevents a compromised or misconfigured application process from acquiring cluster-administration capabilities.

## Failure handling and safety

- Every operation must be idempotent or detect that it cannot safely be repeated.
- Never infer that an existing database is disposable because it has no migration ledger.
- Never automatically drop/recreate a database, role, schema, table, extension, or volume.
- On unexpected state, stop and provide a diagnostic and manual recovery path.
- Do not log connection strings, passwords, tokens, or secret-bearing environment values.
- Preserve PostgreSQL logs and a structured bootstrap report without sensitive data.
- Before schema migrations on a populated database, require a verified backup or an explicit operator override with a clear warning.
- Document restore procedures and test backup/restore independently of bootstrap.
- Do not automatically install or upgrade PostgreSQL itself as part of the initial database bootstrap. OS package management and major-version upgrades remain separate operator-controlled maintenance tasks.

## Implementation plan

When this work is scheduled:

1. Inspect the current Mem0 and conversation schemas, migration ownership, extensions, and actual PostgreSQL grants on Debian.
2. Define a declarative database manifest for enabled Alice features.
3. Implement a read-only inspector and deterministic dry-run planner first.
4. Implement secure operator authentication and creation of missing roles/databases.
5. Add per-database migration ledgers and checksum validation.
6. Add explicit runtime grant verification and connection tests.
7. Add private environment configuration without exposing or overwriting secrets.
8. Test fresh install, repeat install, partial install, conflicting pre-existing resources, failed migration, and restore scenarios on a disposable test database.
9. Only then use the bootstrap against the real Debian installation, after reviewing the generated plan and backup state.

## Current host boundary

At the time this design was recorded, `alice_memory` and the `alice_app` role already existed on the Debian host. The separate `alice_conversations` database and `alice_chat_app` role had not yet been provisioned. The conversation migration had not been applied, and `ALICE_CONVERSATIONS_DATABASE_URL` was not configured.

Do not treat this document as evidence that bootstrap exists or that any host-side provisioning has occurred.