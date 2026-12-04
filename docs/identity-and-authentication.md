# Alice v0.1 identity and authentication design

**Status:** selected design; initial server-side resolver implemented in `alice/memory_identity.py`. It has not yet been wired to a MemoryGateway operation or runtime-validated. No users, tenants, datasets, ACLs, sessions, credentials or infrastructure were created or changed.

## Decision

Alice v0.1 is a single-owner personal assistant. The configured `ALICE_API_KEY` is the bearer credential for that one owner. Do not introduce a local username/password account system, browser sessions, a second authentication database or multi-user identity resolution in this release.

This is an explicit single-owner trust model, not a claim that the API key can distinguish multiple people. Anyone who obtains the key can act as the owner. Therefore the Alice API must remain reachable only through loopback or a dedicated access-restricted Docker network, and the Open WebUI instance must itself be restricted to the owner. Do not expose Alice or the shared Open WebUI credential to untrusted users or the public LAN.

Open WebUI's browser login is not forwarded as a trusted per-user identity assertion: Open WebUI calls Alice with a shared configured API credential. Alice must not trust user IDs, tenant IDs, dataset IDs, forwarded identity headers, request metadata or model-generated arguments supplied by the client.

## Identity model

There are four stable Cognee UUIDs, configured by the operator after the bootstrap workflow has established and independently verified the records:

| Identifier | Meaning | Required invariant |
|---|---|---|
| `human_user_id` | The human owner in Cognee | Active ordinary user, non-superuser, no unexpected parent |
| `tenant_id` | The owner's personal tenant | Tenant owner is exactly `human_user_id`; human is an explicit member and has it selected |
| `service_user_id` | Alice's dedicated Cognee service principal | Active non-superuser; no parent; not tenant owner; explicit tenant member; no admin role or tenant-admin capabilities |
| `dataset_id` | The one personal memory dataset | Owned by the service user, in the personal tenant, with reviewed graph/vector metadata |

These UUIDs are stable identity configuration, not secrets. They must nevertheless be protected against unauthorized modification because changing them changes the memory scope. The API key is a secret and must never be stored in this identity document or in the Cognee selector JSON.

The human and service user are distinct principals. The human owns the tenant. The service user is a member, not owner. Initial dataset ACLs are exactly service-user `read` and `write`; no `delete` or `share`.

## Request authentication and identity binding

1. Open WebUI sends the configured Alice Bearer credential to Alice Core.
2. Alice Core validates it using the existing constant-time API-key comparison.
3. Successful authentication means the request is from the one authorized owner under the single-owner deployment assumption.
4. Trusted server configuration supplies the four Cognee UUIDs and the reviewed graph/vector provider-handler tuple.
5. Alice constructs a fresh immutable `MemoryIdentityContext` for the request, including a new request UUID. No identity field is read from the HTTP body, model arguments, retrieved memory, Open WebUI metadata or arbitrary headers.
6. MemoryGateway validates the current database invariants using the dedicated read-only PostgreSQL connection before any Cognee operation.
7. If any UUID is absent, malformed, unresolved or inconsistent, memory is unavailable and fails closed. Chat can continue without claiming that memory was read or written.

The API key authenticates the one owner; it does not replace Cognee authorization. Every memory operation still verifies tenant ownership/membership, service-user least privilege, dataset ownership/tenant, exact provider/handler metadata and the exact ACL allowlist.

## Configuration and lifecycle

- Keep `ALICE_API_KEY` in the existing protected runtime secret configuration. Never commit it, print it, place it in the preflight JSON or pass it as a command-line argument.
- Keep the four UUID selectors in protected server-side process environment, separate from the API key. The resolver requires `ALICE_MEMORY_HUMAN_USER_ID`, `ALICE_MEMORY_TENANT_ID`, `ALICE_MEMORY_SERVICE_USER_ID` and `ALICE_MEMORY_DATASET_ID`. Do not define them until the operator-controlled bootstrap has produced and verified the records.
- The preflight configuration's `selectors` are operator-controlled inspection selectors; they are not runtime authorization input and must not be accepted from a chat request.
- No UUID is inferred from the first database row, Cognee's default user, an email address, a display name or an implicit Cognee helper.
- Provisioning remains a separate explicit operator workflow. Ordinary chat and memory requests never create or repair users, tenants, memberships, datasets, ACLs or storage.
- Changing the API key rotates the owner's credential but does not change the human, tenant, service or dataset UUIDs.
- If multi-user support is ever required, replace this single-owner binding with a separately reviewed authenticated-session model. Do not treat Open WebUI user metadata or a shared API key as sufficient multi-user identity.

## Current implementation boundary

Already present:
- `alice.main.require_api_key()` protects `/v1/models` and `/v1/chat/completions` with a constant-time Bearer comparison; `require_memory_authorization()` is available for future memory endpoints and authenticates before resolving memory scope.
- `MemoryIdentityContext` is an immutable typed context and rejects non-UUID values and identical human/service IDs.
- `validate_memory_scope()` verifies the Cognee human, tenant, service user, membership, least privilege, dataset metadata and exact ACL using SELECT-only queries.
- `read_only_memory_connection()` provides a separate least-privilege database connection boundary.

Implemented in source (runtime validation pending):
- `alice.memory_identity.resolve_memory_identity()` reads the four required UUID selectors and `ALICE_MEMORY_DATABASE_URL` from protected process environment only.
- The resolver pins the reviewed storage target (`neo4j` / `neo4j_community`, `pgvector` / `pgvector_shared`), creates a fresh immutable `MemoryIdentityContext` with a new request UUID, and fails closed on missing or malformed configuration.
- `resolve_memory_identity()` performs no database connection, Cognee call, provisioning or mutation. `alice.main.require_memory_authorization()` validates the Bearer credential first, then invokes `authorize_memory_scope()`, which resolves the identity once, opens a fresh read-only transaction and runs `validate_memory_scope()`. After the transaction succeeds, it returns an immutable `AuthorizedMemoryContext` containing that exact identity context, the pinned storage target and a matching authorization proof. The bundle excludes the database URL and connection, and verifies that the proof's UUIDs and request ID match the context. This dependency is reserved for future memory endpoints and is not attached to chat.
- `AuthorizedMemoryContext` also carries a non-secret PostgreSQL identity fingerprint (database name, TCP server address and port) captured inside Alice's read-only authorization transaction. Before loading a Cognee principal, `alice.memory_cognee.verify_cognee_runtime_configuration()` requires `ENABLE_AUTO_MIGRATIONS=false` and Cognee per-dataset backend access control, verifies the effective graph/vector provider-handler tuple, and compares the database fingerprint with the Cognee async engine using a separate transaction explicitly set to read-only. Mismatches, enabled migrations, disabled dataset isolation, non-PostgreSQL configuration and unverifiable TCP identity fail closed. These runtime checks are implemented but have not yet been executed on the host.
- `alice.memory_cognee.load_cognee_service_user()` is a separate, lazy Cognee adapter. When explicitly called with the authorized bundle, it first verifies the database fingerprint, then uses Cognee's UUID-based `get_user()` lookup and checks the loaded service principal's identity, type, active/non-superuser state, null parent, selected tenant, loaded tenant membership and absence of an `admin` role. It is not called during import, authentication or chat, and it performs no memory read/write or provisioning.

Still not implemented:
- Wiring the authenticated authorization dependency into an actual MemoryGateway operation.
- Cognee remember/recall calls with explicit service-user context and concurrency-safe tenant handling.

Until those items are implemented and verified, do not connect memory to the chat route. The existing global API key must not be described as multi-user authentication, and the current chat route must not claim to have a human identity context.

## Deployment security requirements

- Keep Alice bound to `127.0.0.1` until Open WebUI's Docker network path is explicitly reviewed.
- If a Docker bridge listener is later required, bind only to the dedicated bridge interface and restrict access to the expected Open WebUI container/network. Do not use `0.0.0.0` as a convenience.
- Protect the Open WebUI account and its configured Alice API credential. A user who can configure arbitrary models or read connection credentials may be able to reuse the shared credential.
- Do not log Authorization headers, API keys, UUID selectors, raw database URLs or Cognee connection metadata.
- The health endpoint may remain unauthenticated only as a liveness response and must not disclose identity or configuration.

## Acceptance criteria

- Missing or invalid Bearer credential is rejected before identity resolution.
- A valid owner credential resolves exactly one server-configured identity; no client-supplied identity value can override it.
- Missing or invalid UUID configuration disables memory without preventing safe chat.
- The runtime context is constructed server-side and is immutable.
- Memory operations fail closed when any database authorization invariant fails.
- No Cognee default-user fallback, implicit user creation or tenant mutation is reachable.
- API-key rotation does not alter identity UUIDs.
- The API is not exposed to untrusted users or the public LAN.
- No multi-user or session-authentication claim is made until a separate design and implementation are approved.

## Additional Cognee local-only gates

The lazy Cognee runtime adapter now also requires TELEMETRY_DISABLED to be explicitly enabled and COGNEE_LOG_SEARCH_HISTORY to be explicitly false. These are required because the pinned Cognee release sends telemetry externally by default and persists search question/answer text by default. The checks run before importing Cognee modules in the runtime verification path; they do not set or alter environment variables. Runtime environment values on the host have not been inspected or changed.
The runtime verification also requires the base/stage LLM and embedding providers to use Ollama, explicitly configured model endpoints to be loopback-only, and alternate LLM fallback configuration to be absent. This enforces the local model boundary in source; it has not been runtime-validated against the host.
The runtime gate additionally requires ENABLE_LAST_ACCESSED=false, because Cognee otherwise updates Data.last_accessed after a successful retrieval.
The runtime adapter also requires CACHING=false and AUTO_FEEDBACK=false. Cognee otherwise resolves session_id=None to a default session and may read session history or run automatic feedback analysis during recall.
The runtime gate also rejects a missing or default `NEO4J_ENCRYPTION_KEY` before importing Cognee. The pinned Community handler otherwise falls back to the literal `test_key`, which is not acceptable for Alice.
The Cognee runtime adapter rejects the current neo4j_community graph handler. Community Edition does not provide the database-enforced least-privilege role boundary Alice requires; a no-DDL adapter alone cannot compensate for a graph principal with full access.
Fail-closed scope: the current runtime gate rejects the Neo4j provider entirely, not just the neo4j_community handler. Changing the handler name alone is not proof of Enterprise edition or no-DDL initialization.