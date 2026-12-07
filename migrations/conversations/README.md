# Conversation database migrations

## Scope and safety

Conversation persistence uses the existing PostgreSQL server but a separate database, `alice_conversations`, and a dedicated non-superuser login role, `alice_chat_app`. Mem0 remains isolated in its existing `alice_memory` database and `alice_app` role.

These files are operator-run migrations. Alice application startup must never create databases, roles, schemas, or run schema migrations automatically.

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

The migration creates schema `alice_chat`, tables, constraints, indexes, and grants required DML access to `alice_chat_app`. Default privileges are also set for future tables created by the same migration owner. Run future migrations using the same migration owner or configure matching default privileges explicitly.

The application role receives schema usage and table SELECT/INSERT/UPDATE/DELETE only. It is not granted superuser, role creation, database creation, or schema ownership.

## Initial schema

Migration 001 creates:

- `alice_chat.conversations`: conversation identity, source, lifecycle state, and sequence counter.
- `alice_chat.conversation_requests`: per-turn idempotency key, payload fingerprint, processing state, and recoverable lease.
- `alice_chat.messages`: immutable user/assistant transcript rows, sequence ordering, and PostgreSQL full-text search vector.
- `alice_chat.conversation_summaries`: immutable, versioned summaries with exact transcript coverage and predecessor linkage.
- `alice_chat.summary_jobs`: durable incremental-summary work with retry and lease state.

Messages are retained; no foreign key cascades delete conversation content. Summary rows reference the exact message sequence they cover. Request IDs are unique within a conversation, and each request can have at most one user and one assistant message.

The generated search vector uses PostgreSQL's `simple` text configuration to avoid assuming every message is Spanish-only or English-only. Query construction and ranking remain application responsibilities.

## Connection configuration (future application setting)

The planned application setting is `ALICE_CONVERSATIONS_DATABASE_URL`, pointing to the existing local PostgreSQL service and the `alice_conversations` database. It must be stored only in the private server environment file, never committed. The current application does not yet read this setting.

## Operational requirements before activation

- Verify the database, role, schema, grants, and connection from the Alice service account.
- Include `alice_conversations` in PostgreSQL backup and restore procedures independently of Mem0.
- Test restore of transcripts, request state, summaries, and pending summary jobs.
- Ensure the app uses a bounded connection pool and closes it at shutdown.
- Implement sequence allocation under a row lock on the conversation record.
- Implement request claiming/retry under a transaction and lease token; do not hold a database transaction open while waiting for Ollama inference.
- Commit the final assistant message and request completion atomically.
- Do not mark a summary job complete until the summary row and job state are committed together.
- Do not deploy or apply this migration until the user reviews the target host's existing PostgreSQL state.

Repository schema files are not evidence that the migration has been applied or validated.
