# Conversation database migrations

## Database and role provisioning

Conversation persistence uses the existing PostgreSQL server and a separate
`alice_conversations` database. Mem0 remains isolated in `alice_memory`.
Provision the database and both logins before starting Alice:

- `alice_chat_app`: runtime login, least privilege; no schema ownership or DDL.
- `alice_migrator`: used only by the startup migration runner; owns or has the
  DDL rights required by the pending migrations.

For example, from `sudo -u postgres psql` (review existing roles/databases
before creating them):

```sql
CREATE ROLE alice_chat_app LOGIN;
CREATE ROLE alice_migrator LOGIN;
CREATE DATABASE alice_conversations OWNER postgres;
REVOKE ALL ON DATABASE alice_conversations FROM PUBLIC;
GRANT CONNECT ON DATABASE alice_conversations TO alice_chat_app, alice_migrator;
GRANT CREATE ON DATABASE alice_conversations TO alice_migrator;
GRANT USAGE, CREATE ON SCHEMA public TO alice_migrator;
```

Set passwords interactively with `\\password alice_chat_app` and
`\\password alice_migrator`; do not place credentials in shell history or
repository files.

For a fresh database, the migration connection creates `alice_chat` and its
objects, so those objects are owned by `alice_migrator`. For an existing
database whose schema was created by another role, grant the migration login
the required schema/table ownership or use the existing schema-owner login.
For an existing database with 001–003 already applied, migration 004 additionally
requires USAGE and CREATE on `alice_chat` plus REFERENCES on
`alice_chat.conversation_work`. Do not grant these privileges to
`alice_chat_app`.

## Application configuration

Keep these settings in Alice's private service environment file:

```dotenv
ALICE_CONVERSATIONS_AUTO_MIGRATE=true
ALICE_CONVERSATIONS_DATABASE_URL=postgresql://alice_chat_app:...@127.0.0.1:5432/alice_conversations
ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL=postgresql://alice_migrator:...@127.0.0.1:5432/alice_conversations
```

Automatic migrations are enabled by default whenever persistent conversation
storage is configured. If the migration URL is missing or cannot apply the
schema, Alice logs the error and leaves persistent conversation storage
unavailable rather than starting against an incompatible schema. Set
`ALICE_CONVERSATIONS_AUTO_MIGRATE=false` only for deliberate maintenance or
manual migration operation.

## Startup migration behavior

Alice applies these files in order:

1. `001_initial_schema.sql` — conversation identity, requests, transcript,
   summaries and summary jobs.
2. `002_telegram_state.sql` — durable Telegram polling offset.
3. `003_work_manager.sql` — waiting requests, semantic message types and
   persisted Work Manager state.
4. `004_telegram_work_outbox.sql` — durable delivery of completed Telegram
   background work.

The runner takes a PostgreSQL advisory lock so two Alice processes cannot apply
the same migration concurrently. Each migration and its SHA-256 checksum record
in `public.alice_schema_migrations` are committed in one transaction. An
already-recorded migration whose checksum changes stops startup. The runner
never edits or reruns a recorded migration.

For databases migrated before the history table existed, the runner checks
complete schema signatures and records already-present migrations as baselined.
It applies only missing later migrations. A partially present schema stops
automatic migration without attempting to repair it by guessing. Back up
`alice_conversations` before the first automatic migration on an existing
installation.

## Operational and safety requirements

- Do not point either connection string at `alice_memory`.
- Do not commit passwords or connection strings.
- Keep `alice_chat_app` as a non-superuser runtime login without CREATE,
  ALTER, DROP, ownership, or DELETE privileges.
- Back up and restore `alice_conversations` independently of Mem0.
- Verify the migration login can access the intended database and the runtime
  login can read/write the resulting schema.
- Repository migration files and startup logs are not proof that a server
  backup exists or that a deployment was successful.
- No migration is applied by editing this repository alone; it runs only when
  Alice starts with persistent storage and automatic migration enabled.

## Work recovery

The same startup lifecycle starts a recovery loop after migrations and schema
verification succeed. It reclaims only Work Manager requests in `processing`
whose lease has expired, rotates the lease token atomically, and resumes them
through the existing Work Manager. Completed phase checkpoints remain in
`conversation_work.work_state`; requests waiting for user clarification are
not reclaimed. Multiple Alice instances coordinate through PostgreSQL row locks
and `SKIP LOCKED`.
