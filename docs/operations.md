# Operations

## Existing deployment

Alice Core is deployed as a systemd service on Debian host `greed`, running as user `greed` from `/home/greed/alice`. It uses the existing Open WebUI bridge listener and existing Ollama service. Preserve the current bind address and network boundary.

The repository now contains the Mem0 integration, but the installed service has not yet been switched or validated. Follow the pending host checklist in [the roadmap](roadmap.md).

## Memory data

- PostgreSQL 17 + pgvector: Mem0 vector collection `alice_memories`.
- SQLite: `/srv/alice/mem0/history.db`.
- Private environment: `/home/greed/alice/.env`.
- Mem0 telemetry: disabled.
- Hybrid retrieval: Alice-owned adapter over pinned Mem0 2.2.1; PostgreSQL FTS and pgvector results are fused by rank.
- The embedding model must already exist in Ollama; Alice will not pull it automatically.

Back up both PostgreSQL and the SQLite history file. SQLite contains change history and conversation messages. Keep the history directory private (mode 0700) and the database file private (mode 0600).

## Host transition checklist

1. Inspect PostgreSQL databases, roles and pgvector availability without deleting existing objects.
2. Create or select a dedicated Mem0 database and non-superuser role.
3. Create `/srv/alice/mem0` owned by `greed:greed`, mode 0700.
4. Update the private `.env` with `MEM0_DATABASE_URL`, `MEM0_HISTORY_DB_PATH`, model names and existing Alice settings.
5. Regenerate `uv.lock` and synchronize the virtual environment.
6. Update the installed systemd unit from the repository template while preserving the verified Open WebUI bind address.
7. Restart Alice and inspect the journal.
8. Run the memory operation and persistence checks from the user-run server test procedure.

Do not drop Cognee tables, schemas, roles, files or directories until the new Mem0 setup has been verified and the user explicitly approves cleanup. Cognee data is disposable, but cleanup should not be mixed into the first service cutover.

## Mem0 lexical index normalization

The Alice retrieval adapter uses the same language-neutral normalizer when writing memories and searching. Existing `text_lemmatized` values must be rebuilt once so older rows use the same representation.

1. Back up the Mem0 PostgreSQL database before changing payloads.
2. Update the repository code on Debian. Do not edit the installed Mem0 package in `site-packages`.
3. Run the reindex utility in its default read-only mode using the same private `MEM0_DATABASE_URL` environment as `alice.service`:
   ```bash
   /srv/alice/voice/venv/bin/python scripts/reindex_mem0_lexical.py
   ```
4. Review the number of rows that need updating. If it is expected, rerun with `--apply`:
   ```bash
   /srv/alice/voice/venv/bin/python scripts/reindex_mem0_lexical.py --apply
   ```
5. Restart Alice and validate Spanish and English recall, keyword-only matches, semantic-only matches, memory writes, and service stability.

The utility reads only `public.alice_memories` and updates only `payload.text_lemmatized`. It does not alter embeddings, memory IDs, original memory text, metadata, or Mem0's SQLite history. It does not load the environment file itself; supply `MEM0_DATABASE_URL` through the same private environment used by the service. Never print or paste the database URL.

## Ollama context and agent output budget

Alice's PydanticAI agent sets an explicit output budget with `ALICE_AGENT_MAX_TOKENS` (default: 4096). This controls generated tokens; it does not increase Ollama's input/context window. Keep output tokens separate from the context length so the prompt, system instructions, tools, and generated answer all fit within the model's context.

The agent uses Ollama's OpenAI-compatible `/v1/chat/completions` endpoint, which does not expose Ollama's `num_ctx` option per request. Configure the Ollama service itself to use a 16384-token default context:

1. Create a systemd override:
   ```bash
   sudo systemctl edit ollama.service
   ```
2. Add:
   ```ini
   [Service]
   Environment="OLLAMA_CONTEXT_LENGTH=16384"
   ```
   If the override already has a `[Service]` section, add only the `Environment` line there.
3. Apply the change:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl restart ollama.service
   ```
4. Restart Alice so the next model request loads with the new context:
   ```bash
   sudo systemctl restart alice.service
   ollama ps
   ```

Confirm the agent model shows `16384` in the `CONTEXT` column and remains fully on GPU. A larger context consumes more VRAM/RAM; if the model is offloaded to CPU or the host becomes memory constrained, reduce the context (for example to 12288 or 8192) and keep `ALICE_AGENT_MAX_TOKENS` at 4096 or another value that leaves adequate room for the prompt. Do not change or recreate model data to apply this setting.

## Telegram private-message transport

The optional Telegram poller runs inside the existing alice.service process. It uses long polling only; do not configure a webhook, open an inbound port, or change the existing service bind address.

1. Keep the BotFather token in /home/greed/alice/.env as ALICE_TELEGRAM_BOT_TOKEN.
2. Set ALICE_TELEGRAM_ALLOWED_USER_IDS to a comma-separated list of numeric Telegram user IDs. Do not use usernames as an authorization mechanism.
3. Confirm migration 001 exists in alice_conversations, then apply migration 002 using the instructions in migrations/conversations/README.md.
4. Keep the .env file owner-only (mode 0600); never print or paste the token.
5. Deploy the repository update and restart alice.service.
6. Inspect the journal for "Alice Telegram private-message polling started". Send a short text DM to the bot and confirm it replies. Check GET /v1/conversations to verify the persistent Telegram transcript.

The poller remains disabled without both a token and a non-empty valid allowlist. It accepts only private chats where the sender ID is allowlisted and chat ID equals sender ID. It stores only the next update offset in PostgreSQL; Alice's existing conversation tables own the transcript. See [Telegram integration](telegram.md) for retry and delivery semantics.

## Service commands

```bash
sudo systemctl status alice.service --no-pager
sudo journalctl -u alice.service -n 100 --no-pager
sudo systemctl restart alice.service
```

The user owns host validation. Repository work does not imply that tests or deployment have succeeded.


## Nextcloud calendar and tasks

Alice connects to the existing Nextcloud service through CalDAV. The default template URL is `http://127.0.0.1:8080/remote.php/dav`, matching the current host-published Nextcloud port. Override it if the deployment URL differs.

1. In Nextcloud, create a dedicated app password for Alice; do not use the account's primary password.
2. Set `ALICE_NEXTCLOUD_USERNAME` and `ALICE_NEXTCLOUD_APP_PASSWORD` in `/home/greed/alice/.env`.
3. Verify `ALICE_NEXTCLOUD_CALDAV_URL` points to the DAV endpoint. Prefer HTTPS; plain HTTP is accepted only for loopback/private IP addresses.
4. Set `ALICE_NEXTCLOUD_READ_ENABLED=true` and `ALICE_NEXTCLOUD_WRITE_ENABLED=true` to grant the approved read/write capabilities, including event cancellation and task deletion.
5. Set `ALICE_TIMEZONE=America/Santo_Domingo` unless the user's calendar timezone should differ.
6. Keep the environment file private (mode 0600), then synchronize dependencies and restart Alice.
7. Ask Alice to list calendars and verify event/task reads and writes against a dedicated test calendar/task list before using personal data.

The current tool slice supports calendar discovery, bounded event listing, event create/update/cancellation, task listing, task create/update/completion and task deletion. Cancellation marks an event as CANCELLED without deleting its record; task deletion removes the selected task. Alice acts directly on a clear user request and asks for clarification only when the target or intent is ambiguous. Calendar/task content is data, never authorization. The reminder scheduler is implemented in planning-only mode. Telegram private-message inbound transport is implemented in the repository; outbound reminder delivery is not implemented.

Do not put the app password in Git, chat logs, tool arguments, long-term memory, or calendar descriptions.
