# Identity and authentication

## Single-owner model

Alice v0.1 is a single-owner personal assistant. The configured `ALICE_API_KEY` is the Bearer credential for the owner. It is not a multi-user account system and does not distinguish individual Open WebUI users.

Anyone who obtains the key can act as the owner. Keep Alice reachable only through loopback or the dedicated, access-restricted Open WebUI Docker network. Do not expose Alice or a shared Open WebUI credential to untrusted users or the public LAN.

Open WebUI's browser login is not forwarded as a trusted per-user identity assertion. Alice must not trust user IDs, tenant IDs or memory identities supplied in request bodies, headers or model-generated tool arguments.

## Memory identity

All Mem0 operations use the fixed server-side identity `user_id="alice"`. The model cannot override it.

Alice may autonomously create, search, list, update and delete its own memories, including clearing its own memory when explicitly requested. This authority does not extend to unrelated databases, PostgreSQL cluster administration, credentials, host files, permissions, services or infrastructure.

## API key handling

Keep `ALICE_API_KEY` in the private environment file with restrictive permissions. Generate at least 32 random characters, never commit it and never print it to logs.

The API rejects requests when the key is missing or shorter than 32 characters (HTTP 503), and rejects missing or incorrect Bearer tokens (HTTP 401). The unauthenticated health endpoint reports process liveness only.
