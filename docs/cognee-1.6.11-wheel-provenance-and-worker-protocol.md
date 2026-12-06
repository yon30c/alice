# Cognee 1.6.11 wheel provenance and worker protocol audit

**Status:** historical source/provenance audit. The artifact provenance findings remain useful; the proposed custom worker/protocol direction was superseded by direct native Cognee integration. The native LadybugDB/LanceDB path and guarded production memory validation have since passed; see [memory phase closure](memory-phase-closure.md).

> No custom Alice worker/proxy layer is active. Keep only the artifact provenance and CPU-compatibility findings relevant to the selected Cognee/Ladybug/LanceDB versions.

## 1. Locked artifact identity

Alice's `uv.lock` resolves the registry package `cognee==1.6.11` and records:

- Wheel: `cognee-1.6.11-py3-none-any.whl`
- URL: `https://files.pythonhosted.org/packages/34/95/07a550a50903fadb6ff90894586c703908a64a2c9a872d6a8ced9810c0c0/cognee-1.6.11-py3-none-any.whl`
- SHA-256: `d182df702670caec98f4ca3e53e78741df8ff6aa3a286f067c9f51295f0b2931`
- Size: 25,173,607 bytes
- PyPI upload: 2026-11-26

The sdist is `cognee-1.6.11.tar.gz`, SHA-256 `21057ab36646579e4c8a7fcfba7972410403c3331ec14869cd0acc26268f71f8`, size 43,471,452 bytes.

PyPI's release page reports a PEP 740 publish attestation for the wheel. Its publishing identity is GitHub Actions in `topoteretes/cognee`, publishing commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`, which is also the official `v1.6.11` tag commit. This resolves the source-origin question for the published artifact: it is not merely an assumption based on the version string or an unrelated patch-base commit.

## 2. Release workflow and package inclusion

At the attested commit, `.github/workflows/release.yml` performs the PyPI build as follows:

1. Checks out the release ref.
2. Installs uv and Python.
3. Runs `uv sync --locked --all-extras`.
4. Runs `scripts/fetch_ladybug_json_extension.sh`.
5. Runs `uv build`.
6. Checks that each fetched Ladybug extension version appears in the built wheel.
7. Attests the distributions with GitHub build provenance and publishes using PyPI Trusted Publishing.

The source `pyproject.toml` pins `hatchling==1.32.0`, sets `hatchling.build`, and configures wheel packages as `cognee`, `cognee_db_workers`, and `kuzu`. It explicitly includes `cognee_db_workers/ladybug_extensions/**/*.lbug_extension` as build artifacts in both sdist and wheel because the wheel is built from the sdist.

Therefore, the exact release source includes the worker package, and the release process deliberately adds and checks the bundled Ladybug JSON extension binaries. The binary extension files are generated/fetched during release and are not ordinary tracked source files; their exact wheel contents still require archive inspection.

## 3. Exact upstream worker protocol at the attested commit

The following source files were inspected at commit `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`:

- `cognee_db_workers/kuzu_protocol.py`
- `cognee_db_workers/kuzu_worker.py`
- `cognee_db_workers/lancedb_protocol.py`
- `cognee_db_workers/lancedb_worker.py`
- `cognee_db_workers/harness.py`
- `cognee_db_workers/_kuzu_helpers.py`

### Ladybug (upstream package still names the worker Kuzu)

The protocol exposes open/init/close database, open/close connection, execute-fetch-all, JSON install and extension load operations. Most importantly, `OP_CONN_EXECUTE_FETCH_ALL` receives a query string and optional parameter object and passes them directly to `conn.execute(query, params)`. This is a general query-language capability, not a semantic allowlist. The helper materializes all rows but does not constrain query intent or enforce dataset ownership predicates.

Alice must continue to own its worker implementation and must not expose this generic operation to MemoryGateway. The upstream `kuzu_worker.worker_main` is a transport/reference implementation, not a safe semantic boundary for Alice.

### LanceDB

The upstream protocol includes:

- connect, table names, create/open/drop table;
- count, Arrow export, add, delete, release and schema;
- optimize, fragment compaction, version pruning and payload schema evolution;
- query, vector-search and merge-insert builder execution.

The delete operation accepts a raw `where: str`. The query/vector-search/merge-insert operations serialize a root call, a list of builder chain steps, a terminal method name and arbitrary args/kwargs. The worker applies each step using `getattr(builder, method_name)(*args, **kwargs)`, then dynamically resolves the terminal method. This is an open-ended engine-builder surface, not a bounded filter vocabulary. The add operation accepts the record forms supported by LanceDB, including tables, batches and readers; it does not independently validate Alice's owner/dataset identity.

The upstream worker also exposes create/drop, optimize, compaction, version pruning and schema evolution. Alice must not reuse that full dispatch table as its ordinary memory worker.

## 4. Implications for Alice's custom protocol

The upstream source confirms the current design decision:

- Physical store/table handles alone do not constrain semantic operations.
- A raw Ladybug query is arbitrary database authority within the open connection.
- A raw LanceDB predicate can delete records outside the intended logical dataset if the predicate omits or misstates membership.
- Dynamic builder chains can reach methods and options beyond the methods Alice intends to support.
- Write batches must be validated row-by-row against the worker-bound dataset context.
- The upstream protocol's provisioning and maintenance operations are intentionally broader than Alice's normal memory-operation contract.

Alice's custom workers must therefore replace these surfaces with typed operations, fixed query templates, worker-injected scope predicates, fixed table/collection identifiers, bounded batches/results, and explicit provisioning/deletion capabilities. The parent proxies must not expose the legacy raw methods as compatibility shortcuts.

## 5. Remaining artifact-level verification

Still required on a controlled environment with network access:

1. Download the exact wheel URL from `uv.lock`.
2. Verify its SHA-256 against the lockfile before opening it.
3. List and extract only the relevant package entries into a temporary, non-runtime inspection directory.
4. Compare the extracted Python source files and package paths against the attested source commit; record any generated or transformed differences.
5. Inspect the exact bundled Ladybug extension paths, sizes and hashes, without loading them into the running server.
6. Do not install, import, or execute the wheel as part of this inspection.

The failed download attempt in the original audit environment means no archive contents or binary extension hashes are claimed here. This provenance limitation is independent of the later successful Debian runtime validation of the compatible pinned packages and native Cognee memory path.

## 6. Source references

- PyPI release and wheel provenance: `https://pypi.org/project/cognee/1.6.11/`
- Attested source commit: `https://github.com/topoteretes/cognee/tree/c78a56ff4a705a6f46090a1fe6a3a9737f45e17b`
- Release workflow: `https://github.com/topoteretes/cognee/blob/c78a56ff4a705a6f46090a1fe6a3a9737f45e17b/.github/workflows/release.yml`
- Alice lockfile: `uv.lock`
