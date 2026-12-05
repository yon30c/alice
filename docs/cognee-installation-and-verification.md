# Cognee 1.6.11 installation and verification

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

## 4. Backend and CPU safety boundary

The current host's intended Cognee backend is Neo4j + PostgreSQL/PGVector. First runtime integration must use that configured backend, a trusted service identity, and an explicitly authorized disposable dataset through MemoryGateway. The retired legacy embedded smoke script must remain disabled because it bypasses the current identity and storage contract.

The Alice-owned Ladybug/LanceDB workers are a separate embedded-backend implementation. The host CPU is Intel i7-3770 and lacks AVX2; the standard LanceDB wheel is already known to crash on this CPU with an invalid-opcode failure. Package installation and metadata inspection are safe to perform, but do not import or execute LanceDB on this host until a compatible runtime build is separately verified. Do not substitute versions outside the lockfile.

## 5. Next integration gate

After the user provides successful package-verification output, continue with a read-only Cognee backend preflight against the existing Neo4j and PostgreSQL/PGVector configuration. It must verify the exact service identity, tenant, dataset and ACL before opening any Cognee context. Only after that preflight should a separate disposable-dataset provisioning and round-trip procedure be prepared. Do not use the legacy smoke script, implicit default user, global prune, or an unscoped dataset selector.
