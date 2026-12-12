# Telegram integration

## Scope and behavior

Telegram is a transport client for the existing Alice Core agent. It does not create a second agent, memory instance, conversation database, scheduler, or desktop dependency.

The Telegram transport supports private text messages and voice notes from explicitly allowlisted Telegram user IDs. It uses Telegram Bot API long polling (getUpdates); it does not register a webhook, expose an inbound port, or widen Alice's existing bind address. Group chats, channels, arbitrary attachments, and outbound scheduler notifications remain outside scope.

## Configuration

Keep the BotFather token only in the private /home/greed/alice/.env file:

~~~dotenv
ALICE_TELEGRAM_BOT_TOKEN=...
ALICE_TELEGRAM_ALLOWED_USER_IDS=123456789
~~~

The allowlist accepts comma-separated numeric Telegram user IDs. Usernames are not an authentication mechanism. Alice accepts a message only when the sender ID is allowlisted, the chat is private, and the chat ID equals the sender ID. An absent token or empty allowlist leaves polling disabled.

Never commit, print, paste into chat, or log the bot token. The HTTP client deliberately suppresses exception text because Telegram Bot API URLs contain the token.

## Database migration

Alice applies conversation migrations 001–004 automatically at startup when
`ALICE_CONVERSATIONS_AUTO_MIGRATE=true`. Configure both
`ALICE_CONVERSATIONS_DATABASE_URL` (runtime `alice_chat_app` login) and
`ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL` (separate schema-owner login)
in the private service environment. The migration runner records checksums,
uses a PostgreSQL advisory lock, and baselines complete migrations already
present in an existing database. It stops on partial schemas or changed
applied migration files. Never point either URL at `alice_memory`.

See [Conversation database migrations](../migrations/conversations/README.md)
for database-role provisioning and upgrade behavior. Telegram polling starts
only after the complete conversation schema, including migration 002 and the
durable work outbox in migration 004, has been verified.
## Conversation identity and retries

A private Telegram chat maps deterministically to one Alice conversation UUID. Each Telegram update maps to a deterministic request UUID. Alice uses the existing persistent chat path, including transcript storage, progressive summaries, Mem0 memory, Nextcloud tools, and the same PydanticAI agent.

The poller handles one update at a time and does not acknowledge it by advancing the offset until processing and delivery have succeeded and the new offset has been persisted. This deliberately keeps the implementation small and prevents a process restart from silently discarding an update whose background task was only scheduled. While a message is being processed, Telegram polling pauses and later updates wait at Telegram; `/status` is subject to the same ordering and cannot interrupt a long-running turn.

Each Telegram update maps to a deterministic request ID. If processing fails or the process stops before the offset is committed, Telegram can deliver the update again and Alice reuses that request ID. Completed turns replay their stored final response; a Work Manager request already in `waiting` replays its persisted clarification question. Active leases are allowed to expire before a retry can claim the same request. A crash after Telegram accepted a reply but before the offset was committed can still cause that reply to be sent again. Delivery is at least once, not exactly once.

The `/status`, `/trabajos`, and `/estado` commands list Work Manager tasks across Alice's conversations. They identify whether the lease is still active, whether a task is waiting, or whether its lease expired, and indicate whether it originated in Telegram or another interface. These commands are informational: a clarification must be sent in the original conversation where the task began.

## Limits and operations

- Incoming text is limited to 4000 characters to fit the existing Alice persistent API contract.
- Telegram voice notes and audio messages are accepted only after the same private-chat allowlist check. Downloads are capped at 10 MB; decoded audio is limited to 60 seconds.
- PyAV decodes WAV/OGG/Opus locally; faster-whisper transcribes with the configured local model on CUDA. No external transcription service is used.
- Alice sends the normal text response first, followed by a Phonon-generated OGG/Opus voice reply. If speech synthesis or voice delivery fails, the text response remains delivered and the update is not replayed solely to retry audio.
- Telegram uses `ALICE_PHONON_DEFAULT_VOICE` (Danae by default). Set it to one of the configured Phonon voice IDs to change the default. This environment setting is not yet synchronized with the per-client persistent voice preference used by Alice Desktop.
- Outgoing plain-text responses are split into chunks of at most 4000 characters.
- The poller retries transient transport or inference errors and is cancelled with the FastAPI lifespan. Alice Core converts a model output-token-limit failure into a stored assistant notice, so Telegram delivers the notice and acknowledges the update instead of retrying the same permanently failing generation.
- If the conversation database is unavailable or automatic schema migration/verification fails, Telegram polling does not start; ordinary stateless API behavior remains available.
- Repository changes do not imply the service has been restarted or Telegram audio has been tested end to end. The user runs host validation and tests on Debian.


After configuring both database URLs and deploying the repository update, restart Alice and inspect journalctl -u alice.service for the migration summary and schema verification. Then send a short text message and a voice note (under 60 seconds) to @AlicePersonalAgentBot. Confirm that each produces a text reply and that the voice note also produces an audio reply. Confirm the persistent conversation appears in GET /v1/conversations. Do not send the bot token as a test message.
