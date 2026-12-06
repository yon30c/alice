# Alice Cognee identity provisioning

**Status:** production identity and PostgreSQL read-only access verified with `--check`. A guarded production memory/persistence runner is prepared but has not yet been executed. Gateway runtime remains inactive.
**Pinned stack:** Cognee 1.6.11, PostgreSQL relational metadata, LadybugDB 0.22.3 graph, LanceDB 0.39.0 vectors.

## Purpose

Alice uses one dedicated Cognee User for its own personal memory. This identity is distinct from Alice's HTTP Bearer API key and is never selected by the model or a request parameter.

There is no separate human Cognee principal, personal tenant, service-user membership, tenant reconciler, or parallel ACL authorization layer. Cognee remains responsible for its native dataset authorization and lifecycle. Alice loads the exact configured user and passes it to every memory API call.

## Identity policy

The identity must be:

- created through Cognee's public create_user() API;
- active and verified (is_active=True, is_verified=True);
- is_superuser=False;
- parent_user_id=None;
- without the admin role;
- passwordless/non-login (password=None in Cognee's public API);
- identified by its configured UUID, not by a model-provided value.

The reserved email is configured as ALICE_COGNEE_USER_EMAIL and uses the non-deliverable .invalid domain. The UUID returned by Cognee is stored as ALICE_MEMORY_USER_ID. The provisioning script never calls get_default_user(), creates a default/superuser account, prints credentials, or changes an existing identity to make it fit.

## Production provisioning result

The operator created the production identity in the approved PostgreSQL database `alice`, using the approved `alice_app` role and reserved email `alice-memory@example.invalid`.

The UUID is stored in the private `.env` file and deliberately omitted from repository documentation. The subsequent `--check` completed successfully:

- the configured UUID and reserved email resolve to the same Cognee user;
- the user is active and verified;
- the user is not a superuser, has no parent and has no admin role.

No dataset, ACL, migration, server service or host-storage operation was performed during identity creation or verification.

## Required Cognee environment

The private file selected by COGNEE_ENV_FILE must contain the production Cognee configuration. At minimum:

- DB_PROVIDER=postgres;
- ENABLE_BACKEND_ACCESS_CONTROL=true;
- ENABLE_AUTO_MIGRATIONS=false;
- GRAPH_DATABASE_PROVIDER=ladybug and GRAPH_DATASET_DATABASE_HANDLER=ladybug;
- VECTOR_DB_PROVIDER=lancedb and VECTOR_DATASET_DATABASE_HANDLER=lancedb;
- local Ollama LLM and embedding providers/endpoints;
- separate, absolute, existing SYSTEM_ROOT_DIRECTORY and DATA_ROOT_DIRECTORY;
- ALICE_COGNEE_USER_EMAIL=alice-memory@example.invalid;
- ALICE_MEMORY_USER_ID set to the UUID returned by Cognee.

The script and runtime helper require COGNEE_ENV_FILE to point to the exact absolute private environment file; they do not rely on Cognee's working-directory search. They check the PostgreSQL provider, backend access control, disabled automatic migrations, local Ollama endpoints and native local storage configuration. The provisioning command is additionally pinned to the approved production PostgreSQL target (127.0.0.1 or localhost, port 5432, database alice, role alice_app) and requires both Cognee storage roots to be existing directories beneath /srv/alice/cognee. It refuses the disposable smoke target (port 55432, database alice_cognee_smoke, role alice_smoke) and smoke storage roots. It does not create directories, run migrations, create datasets, alter ACLs, or modify server services. The PostgreSQL schema must already be migrated to the pinned Cognee version by a separately approved administrative action.

## Operator procedure

The production identity is already provisioned. For future verification, run from the Alice repository with the project's installed Python environment:

~~~bash
export COGNEE_ENV_FILE="$(realpath .env)"
.venv/bin/python scripts/provision_alice_memory_identity.py --check
~~~

Use `--create` only when intentionally provisioning a missing production identity after reviewing the target and receiving explicit operator approval. Do not use the disposable smoke-test environment or its identity for production.

The `--check` mode performs only Cognee configuration and identity reads. The `--create` mode may insert exactly one Cognee user row using the public Cognee API. Neither mode runs migrations or creates a dataset. If the database schema is absent, outdated, ambiguous, or inaccessible, the command stops; it does not repair it.

## Dataset lifecycle

The Gateway calls Cognee's public remember(), recall(), update() and forget() APIs with the explicitly loaded Alice user. The first remember() for a dataset name lets Cognee create that dataset through its native path. Alice does not maintain a second dataset registry or manually manipulate graph/vector stores.

Cognee 1.6.11's native new-dataset path grants its creator read, write, delete and share. Alice does not expose dataset-sharing tools or Cognee ACL mutation to the model; the share permission is an upstream default, not an Alice sharing feature. Do not add a custom ACL reconciliation layer unless a concrete requirement or observed issue makes that necessary.

Alice may autonomously create, organize, update, recall and delete its own memory data and datasets. This authority does not extend to PostgreSQL schema/migrations, database credentials, host directories, system services, permissions or infrastructure.

## Remaining production validation

The read-only `--check` was already completed successfully against the approved production database. It verified that the configured UUID and reserved email resolve to the same Cognee user and that the identity has the expected non-privileged state. This exercised PostgreSQL connectivity and the identity lookup; do not repeat it as if it were still pending.

The remaining functional check is documented in [the guarded production MemoryGateway procedure](cognee-production-memory-smoke.md) and implemented by `scripts/cognee_production_memory_smoke.py`. It creates one unique temporary production dataset, exits the writer process, then verifies source persistence and graph recall in a fresh process before updating and deleting only that dataset. It refuses other database targets and requires an explicit `--confirm-production-write` flag. It never runs migrations or activates the Gateway.

Run that procedure only after reviewing its scope. The command validates the Unix account that runs it; because Alice's service is not deployed, a future service-manager account must be checked separately during deployment. Keep Gateway runtime inactive until deployment and activation are explicitly approved.

After this functional gate, hybrid retrieval evaluation remains a separate quality decision. Do not change the current graph-only retrieval policy solely on theoretical grounds.

## Safety boundary

No provisioning command is exposed to Alice's model tools or HTTP API. Identity creation requires the explicit `--create` mode and operator approval. No command here changes the host, Docker, PostgreSQL roles, schema or migrations. Human approval remains required for infrastructure, service, credential, permission and deployment administration.
