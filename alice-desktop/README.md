# Alice Desktop

Native Windows desktop client for Alice local-first Gateway.

This package is being built by adapting the preserved Tkinter prototype in
`../Bender/`. The original prototype remains unchanged as a migration
reference until the replacement is integrated and reviewed.

## Responsibilities

- Present the Alice desktop UI and procedural avatar.
- Capture microphone audio and play audio returned by the Gateway.
- Send one new user message per turn to Alice existing
  `POST /v1/chat/completions` endpoint.
- Keep conversation identifiers locally; never own the transcript, memory,
  summary, personality prompt, tools, or inference.

## Gateway configuration

Set these environment variables in the Windows user or process environment:

- `ALICE_GATEWAY_URL`: Gateway base URL; defaults to
  `http://10.0.0.81:8000`.
- `ALICE_API_KEY`: Bearer token configured on the Debian Gateway. It must
  remain outside the repository and must not be written to desktop settings.

The first persistent turn uses a new UUID and `conversation_action=create`.
Subsequent turns use that UUID and `conversation_action=continue`. Every
logical turn receives a new `request_id`; a retry of the same logical turn
must reuse the exact same `PendingTurn` so the Gateway can enforce idempotency.

The current Gateway supports non-streaming persistent text chat. Transcript
restoration in the visible UI and remote audio transport are not implemented
yet; see [the migration plan](../docs/alice-desktop-migration.md).

## Development status

Initial Gateway transport module added. The adapted UI, Windows packaging,
remote STT/TTS, and runtime validation remain pending.
