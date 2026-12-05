# Alice Cognee identity provisioning

**Status:** implementation prepared; production identity has not been created or checked.  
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

The reserved email is configured as ALICE_COGNEE_USER_EMAIL and should use the non-deliverable .invalid domain. The UUID returned by Cognee is stored as ALICE_MEMORY_USER_ID. The provisioning script never calls get_default_user(), creates a default/superuser account, prints credentials, or changes an existing identity to make it fit.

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
- ALICE_MEMORY_USER_ID after the first successful creation.

The script and runtime helper require COGNEE_ENV_FILE to point to the exact absolute private environment file; they do not rely on Cognee's working-directory search. They check the PostgreSQL provider, backend access control, disabled automatic migrations, local Ollama endpoints and native local storage configuration. The provisioning command is additionally pinned to the approved production PostgreSQL target (127.0.0.1 or localhost, port 5432, database alice, role alice_app) and requires both Cognee storage roots to be existing directories beneath /srv/alice/cognee. It refuses the disposable smoke target (port 55432, database alice_cognee_smoke, role alice_smoke) and smoke storage roots. It does not create directories, run migrations, create datasets, alter ACLs, or modify server services. The PostgreSQL schema must already be migrated to the pinned Cognee version by a separately approved administrative action.

## Operator procedure

Run from the Alice repository with the project's installed Python environment. Do not use the disposable smoke-test environment or its identity for production.

1. Review the private production Cognee environment file. Confirm its PostgreSQL target is the intended Alice database and that its graph/vector roots are dedicated and already exist.
2. Set COGNEE_ENV_FILE to that exact file before Python imports Cognee.
3. Run the explicit creation command:

   ~~~bash
   export COGNEE_ENV_FILE="$(realpath .env)"
   .venv/bin/python scripts/provision_alice_memory_identity.py --create
   ~~~

4. The command either creates the one missing non-login Cognee user or verifies the existing reserved identity. Creation sets is_verified=True; verification rejects identities whose active or verified flags are not true. It prints the generated UUID, never a password.
5. Copy the printed UUID into the private environment file as ALICE_MEMORY_USER_ID=....
6. Run the read-only verification:

   ~~~bash
   .venv/bin/python scripts/provision_alice_memory_identity.py --check
   ~~~

7. Do not start or enable the Gateway as part of this procedure. Production memory operations require a separate explicit activation decision.

--check performs only Cognee configuration and identity reads. --create may insert exactly one Cognee user row using the public Cognee API. Neither mode runs migrations or creates a dataset. If the database schema is absent, outdated, ambiguous, or inaccessible, the command stops; it does not repair it.

## Dataset lifecycle

The Gateway calls Cognee's public remember(), recall(), update() and forget() APIs with the explicitly loaded Alice user. The first remember() for a dataset name lets Cognee create that dataset through its native path. Alice does not maintain a second dataset registry or manually manipulate graph/vector stores.

Cognee 1.6.11's native new-dataset path grants its creator read, write, delete and share. Alice does not expose dataset-sharing tools or Cognee ACL mutation to the model; the share permission is an upstream default, not an Alice sharing feature. Do not add a custom ACL reconciliation layer unless a concrete requirement or observed issue makes that necessary.

Alice may autonomously create, organize, update, recall and delete its own memory data and datasets. This authority does not extend to PostgreSQL schema/migrations, database credentials, host directories, system services, permissions or infrastructure.

## Validation still required

After the user explicitly approves the production identity creation and verifies it:

1. run the script in --check mode;
2. keep Gateway runtime inactive until the user explicitly approves activation;
3. perform a small production-dataset write/read/update/delete check only after that approval;
4. verify persistence across a controlled Alice/Cognee process restart;
5. verify the actual production storage roots and PostgreSQL target, without printing credentials.

The disposable smoke tests already validated the native API flow and the reduced Gateway. They do not prove that production credentials, database schema, filesystem ownership, or restart persistence are correct.

## Safety boundary

No provisioning command is exposed to Alice's model tools or HTTP API. The provisioning script has two explicit modes; identity creation requires --create. No command here changes the host, Docker, PostgreSQL roles, schema or migrations. Human approval remains required for infrastructure, service, credential, permission and deployment administration.
