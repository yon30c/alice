# Cognee 1.6.11 installation and verification

**Current status:** the installation and compatibility gates described here have since been completed. Alice's validated memory backends are LadybugDB 0.22.3 and LanceDB 0.39.0; PostgreSQL 17 stores Cognee relational metadata. The i7-3770-compatible LanceDB/Pylance builds and native Cognee memory flow passed user-run validation. See [memory phase closure](memory-phase-closure.md).

**Purpose:** install the project's already-locked Cognee dependency into Alice's local Python environment and verify package contents without opening any database.

## Dependency source of truth

- Direct dependency: `cognee[postgres-binary]==1.6.11` in `pyproject.toml`.
- Resolved dependency graph: committed `uv.lock`.
- Related embedded packages in the reviewed Debian/Linux resolution: Ladybug 0.22.3 and LanceDB 0.39.0.
- Exact upstream Cognee wheel: `cognee-1.6.11-py3-none-any.whl`, SHA-256 `d182df702670caec98f4ca3e53e78741df8ff6aa3a286f067c9f51295f0b2931`.

Do not install an unpinned `pip install cognee`, use `sudo pip`, or change package versions to work around an adapter problem.

## 1. Check and install the locked environment

From the Alice repository on Debian, as the ordinary project user:

```bash
uv --version
uv lock --check
uv sync --locked
```

If `uv lock --check` reports that the lockfile is stale, stop. Do not regenerate it on the server as an incidental part of installation. Review and commit a lockfile update as a separate repository change first.

`uv sync --locked` installs into the project's `.venv`. It does not create a Cognee dataset or run memory ingestion.

## 2. Verify package metadata and bundled worker files

```bash
uv run python scripts/verify_cognee_installation.py
```

The verifier checks installed distribution versions against `uv.lock` and checks the installed Cognee distribution's file inventory for the upstream worker protocol/harness modules. It uses only the Python standard library and package metadata. It does not import Cognee, Ladybug or LanceDB, start subprocesses, connect to a database, access Ollama, create stores, or mutate host services.

For a separate direct inspection of the original wheel archive, run:

```bash
uv run python scripts/inspect_cognee_wheel.py
```

That downloads the exact wheel into ignored `.artifacts/cognee/`, verifies its expected size, SHA-256 and ZIP integrity, and reports bundled Ladybug extension hashes. It does not extract, install, import or execute the wheel. The archive inspection is distinct from the installed-package check.

## 3. What these checks prove

| Check | Evidence |
|---|---|
| `uv lock --check` | Project dependency declarations match the committed lockfile |
| `uv sync --locked` | The locked project environment was installed successfully |
| `verify_cognee_installation.py` | Expected Cognee/Ladybug/LanceDB versions and upstream worker files are installed |
| `inspect_cognee_wheel.py` | Downloaded upstream Cognee wheel matches the independently recorded size/hash and expected archive inventory |

None of these checks proves database connectivity, schema compatibility, adapter correctness, memory persistence, or recall.

## 4. Validated backend and CPU compatibility

The final selected Cognee stack is:

- Cognee 1.6.11;
- PostgreSQL 17 for relational metadata and the configured Alice identity;
- LadybugDB 0.22.3 for graph storage;
- LanceDB 0.39.0 with Pylance 12.0.0 for vector storage;
- local Ollama for LLM and embedding inference.

Neo4j and PGVector are not selected memory backends. The standard prebuilt Lance binary was not suitable for the Intel i7-3770, so the pinned LanceDB and Pylance components were built with a compatible CPU baseline and validated by the user. Native Cognee and MemoryGateway integration, including production persistence across two fresh Python processes, subsequently passed. Do not follow the earlier Neo4j/PGVector or “wait for CPU validation” instructions in superseded project notes.

## 5. Completed integration gate

The package, CPU compatibility, native configuration, disposable Gateway operations, production identity and guarded production persistence checks are complete. Do not repeat production-write smoke checks as routine installation steps. The historical install commands above remain useful when reconstructing the locked environment; they are not an outstanding acceptance gate.
