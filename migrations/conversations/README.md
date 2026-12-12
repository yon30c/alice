# Conversation database migrations

## Scope and safety

Conversation persistence uses the existing PostgreSQL server but a separate database, `alice_conversations`, and a dedicated non-superuser login role, `alice_chat_app`. Mem0 remains isolated in its existing `alice_memory` database and `alice_app` role.

Database and login-role provisioning remain operator-managed. Once those exist,
Alice applies SQL migrations 001–004 automatically at startup using a dedicated
schema-owner connection. The runtime `alice_chat_app` role remains least-privilege
and is never granted DDL ownership.

Do not put real passwords or connection strings in this repository. Do not apply these migrations to the Mem0 database.

## Provisioning on Debian

Review the current PostgreSQL databases and roles before provisioning. If `alice_conversations` or `alice_chat_app` already exists, inspect it rather than blindly recreating it.

As a PostgreSQL administrator, provision a login role and a separate database. For example, from `sudo -u postgres psql`:

```sql
CREATE ROLE alice_chat_app LOGIN;
\password alice_chat_app
CREATE DATABASE alice_conversations OWNER postgres;
REVOKE ALL ON DATABASE alice_conversations FROM PUBLIC;
GRANT CONNECT ON DATABASE alice_conversations TO alice_chat_app;
\q
```

The interactive `\password` command avoids placing the role password in shell history or SQL text. Use the existing local PostgreSQL instance; do not install another server.

## Apply migration 001

From the repository root, after confirming the target database and role:

```bash
sudo -u postgres psql \
  --dbname=alice_conversations \
  --set=ON_ERROR_STOP=1 \
  --file=migrations/conversations/001_initial_schema.sql
```

The migration creates schema `alice_chat`, tables, constraints, and indexes. The application role can update conversation/request/job state, but transcript messages and summary versions are append-only for that role: it receives SELECT/INSERT on those tables and no UPDATE/DELETE privileges. Future migrations must grant privileges explicitly for each new table.

The application role is not granted superuser, role creation, database creation, schema ownership, or DELETE privileges.

## Apply migration 002 — Telegram polling state

After migration 001 is already applied, add the Telegram offset table manually:

```bash
sudo -u postgres psql \
  --dbname=alice_conversations \
  --set=ON_ERROR_STOP=1 \
  --file=migrations/conversations/002_telegram_state.sql
```

Migration 002 creates only `alice_chat.telegram_state`, a singleton row holding the next Telegram update offset. It grants the application role SELECT, INSERT, and UPDATE on that table. It does not store the bot token, Telegram messages, or a second conversation transcript. Do not apply it to `alice_memory`.

## Initial schema

Migration 001 creates:

- `alice_chat.conversations`: conversation identity, source, lifecycle state, and sequence counter.
- `alice_chat.conversation_requests`: per-turn idempotency key, payload fingerprint, processing state, and recoverable lease.
- `alice_chat.messages`: immutable user/assistant transcript rows, sequence ordering, and PostgreSQL full-text search vector.
- `alice_chat.conversation_summaries`: immutable, versioned summaries with exact transcript coverage and predecessor linkage.
- `alice_chat.summary_jobs`: durable incremental-summary work with retry and lease state; a partial unique index allows only one pending/running job per conversation.

Messages are retained; no foreign key cascades delete conversation content. Summary rows reference the exact message sequence they cover. Request IDs are unique within a conversation, and each request can have at most one user and one assistant message.

The generated search vector uses PostgreSQL's `simple` text configuration to avoid assuming every message is Spanish-only or English-only. Query construction and ranking remain application responsibilities.

## Connection configuration (future application setting)

The application setting is `ALICE_CONVERSATIONS_DATABASE_URL`, pointing to the existing local PostgreSQL service and the `alice_conversations` database. It is optional: when unset or unavailable, legacy stateless chat remains available and persistent requests return HTTP 503. Store it only in the private server environment file, never commit it. The application opens a bounded async pool at startup and closes it at shutdown; it does not provision the database or run migrations.

## Automatic migration configuration

Set these private environment variables:

```dotenv
ALICE_CONVERSATIONS_AUTO_MIGRATE=true
ALICE_CONVERSATIONS_DATABASE_URL=postgresql://alice_chat_app:...@127.0.0.1:5432/alice_conversations
ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL=postgresql://alice_migrator:...@127.0.0.1:5432/alice_conversations
```

Provision `alice_chat_app` as the runtime login and `alice_migrator` as a
separate login used only by startup migrations. The migration login needs
CREATE on the database and CREATE on the `public` schema for the migration
history table, and ownership/DDL rights over the `alice_chat` objects it
migrates. Do not grant those privileges to `alice_chat_app`. Store both
connection strings only in the private service environment file.

The runner takes a database advisory lock, applies migrations in numeric order,
and writes a SHA-256 checksum record atomically with each migration. Existing
databases without a migration-history table are baselined only when the full
schema signature for that migration is present. A partial signature or a
checksum mismatch stops startup rather than guessing or rerunning destructive
DDL. For a fresh database, 001–004 are applied in order. For an existing
database, already-present 001–003 are baselined and only missing 004 is applied.
Set `ALICE_CONVERSATIONS_AUTO_MIGRATE=false` only for deliberate maintenance
or manual migration operation; in that mode Alice does not attempt schema changes.

## Operational requirements before activation

- Verify the database, role, schema, grants, and connection from the Alice service account.
- Include `alice_conversations` in PostgreSQL backup and restore procedures independently of Mem0.
- Test restore of transcripts, request state, summaries, and pending summary jobs.
- The app uses a bounded async connection pool and closes it at shutdown.
- Sequence allocation and turn claims use a row lock on the conversation record.
- Implement request claiming/retry under a transaction and lease token; do not hold a database transaction open while waiting for Ollama inference.
- The final assistant message and request completion are committed atomically.
- Do not mark a summary job complete until the summary row and job state are committed together.
- The background worker uses `ALICE_SUMMARY_MODEL` (defaulting to `ALICE_AGENT_MODEL`) and never downloads a missing model. Failed generation attempts are retried with bounded backoff; obsolete ranges remain inspectable but are not retried.
- Initial defaults are a 6,000-token trigger and a 5,000-token recent window. Token sizing currently uses a conservative UTF-8 byte heuristic, not the model's exact tokenizer; calibrate it against Ollama metrics before production tuning.
- Do not deploy or apply this migration until the user reviews the target host's existing PostgreSQL state.

Repository schema files are not evidence that the migration has been applied or validated.

## Apply migration 003 — Work Manager

After migrations 001 and 002 are already applied, add the minimal Work Manager schema manually:

```bash
sudo -u postgres psql \
  --dbname=alice_conversations \
  --set=ON_ERROR_STOP=1 \
  --file=migrations/conversations/003_work_manager.sql
```

Migration 003 adds the `waiting` request state, links clarification requests to the original request, adds semantic `message_type` values while preserving standard `role`, and creates the one-to-one `conversation_work` state table. Existing messages are backfilled as `user` or `assistant_final`. The application role receives SELECT, INSERT, and UPDATE on `conversation_work`; transcript messages remain append-only.

Do not apply migration 003 until the application changes that write and read `message_type` and `conversation_work` are ready, and the user has reviewed the target host's PostgreSQL state.

### Migration 003 preflight and installation order

There is no automatic migration runner or migration-history table. Before applying 003 to an existing database, inspect the actual schema; do not infer migration state from repository files or from application startup.

Run these read-only checks against `alice_conversations` as a PostgreSQL administrator:

```sql
SELECT
    to_regclass('alice_chat.conversations') AS conversations,
    to_regclass('alice_chat.conversation_requests') AS requests,
    to_regclass('alice_chat.messages') AS messages,
    to_regclass('alice_chat.telegram_state') AS telegram_state,
    to_regclass('alice_chat.conversation_work') AS conversation_work;

SELECT column_name
FROM information_schema.columns
WHERE table_schema = 'alice_chat'
  AND table_name = 'messages'
  AND column_name = 'message_type';

SELECT column_name
FROM information_schema.columns
WHERE table_schema = 'alice_chat'
  AND table_name = 'conversation_requests'
  AND column_name = 'resumes_request_id';

SELECT conname, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE connamespace = 'alice_chat'::regnamespace
  AND conrelid = 'alice_chat.conversation_requests'::regclass
ORDER BY conname;
```

For an existing installation, the expected precondition is that 001 and 002 are present, while 003's `message_type`, `resumes_request_id`, and `conversation_work` additions are absent. Take and verify a PostgreSQL backup before applying 003. If the schema is partially migrated or differs from that precondition, stop and inspect it; do not rerun 003 or manually patch it by guesswork.

For a fresh installation, apply in this order: 001, 002, then 003. For an existing installation with 001 and 002 already applied, apply only 003 after the preflight and backup. In both cases, run the application only after the migration has completed successfully and the service role can read/write the new table and columns. The migration runner records applied versions and checksums; repository presence alone is not evidence that a server has applied them.


## Migration 004: durable Telegram work-result outbox

Alice applies `004_telegram_work_outbox.sql` automatically after migrations 001, 002, and 003 when automatic migrations are enabled.
Do not edit or rerun an already-applied migration. The new table stores one durable
result per background work request, keyed uniquely by `request_id`. Completion
of a Telegram-origin work request inserts its final response into the outbox in
the same transaction that stores `assistant_final` and marks the request
completed.

The Telegram poller claims outbox rows with a time-limited lease, sends the text
to the originating private chat, and marks the row delivered only after Telegram
accepts every message chunk. Failed or expired deliveries become eligible for
retry. This is at-least-once delivery: Telegram's `sendMessage` API has no
idempotency key, so a process crash after Telegram accepts a message but before
the database acknowledgement can cause that message to be sent again. The
unique request constraint prevents duplicate outbox records, not that unavoidable
network acknowledgement window.
