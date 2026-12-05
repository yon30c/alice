# LanceDB 0.39.0 CPU compatibility investigation

**Status:** source and package-metadata investigation; no package was imported, built, installed, or executed. No tests or server changes were performed.

## Decision

Keep Cognee 1.6.11 and its required LanceDB 0.39.x line. First attempt a CPU-compatible build of the exact LanceDB 0.39.0 source. Do not move to PGVector unless that route fails or cannot be validated.

## Host constraint

The Alice host uses an Intel Core i7-3770 (Ivy Bridge), which does not support AVX2. The standard LanceDB x86-64 wheel targets Haswell (AVX2 + FMA + F16C) and can terminate with an illegal-instruction fault on pre-Haswell CPUs during `import lancedb`.

Upstream references:

- LanceDB Python installation guidance: https://github.com/lancedb/lancedb/blob/main/python/README.md
- Lance source build guidance: https://github.com/lance-format/lance/blob/main/CONTRIBUTING.md
- LanceDB pre-Haswell issue: https://github.com/lancedb/lancedb/issues/3324

## Why the published compat wheel is not a direct replacement

The upstream `lancedb-compat` package uses the same Python namespace/API but is published as a separate distribution. PyPI lists compat releases 0.38.0, 0.40.0 and 0.41.0; there is no 0.39.0 compat release listed.

Cognee 1.6.11 requires `lancedb>=0.39.0,<0.40.0`. Therefore:

- `lancedb-compat==0.40.0` is outside Cognee's declared dependency range.
- `lancedb-compat==0.38.0` is below Cognee's minimum.
- Replacing the locked distribution with either release would violate the pinned dependency contract and is not an approved workaround.

References:

- https://pypi.org/project/lancedb-compat/
- https://pypi.org/project/lancedb-compat/0.40.0/
- https://github.com/topoteretes/cognee/releases/tag/v1.6.11

## Preferred investigation path

Upstream Lance now documents a supported pre-Haswell source-build baseline. Ivy Bridge supports the x86-64-v2 instruction baseline; it does not support the default Haswell baseline.

1. Confirm the host CPU flags include the complete x86-64-v2 baseline. Do not infer this only from the CPU model.
2. Obtain the exact upstream source tree at the official LanceDB tag `v0.39.0`. The PyPI lock entry contains wheels but no source-distribution artifact, so do not assume `pip download --no-binary` can provide the source.
3. Inspect the tag's Rust/Cargo build configuration and bundled Lance core version. The tag pins Lance 12.0.0 and declares Rust 1.91.0 as its minimum toolchain.
4. Build from the `python/` directory at that tag using the documented lower baseline: `RUSTFLAGS="-C target-cpu=x86-64-v2" maturin build --release`. The tag's `.cargo/config.toml` explicitly sets Haswell for x86-64 Linux, so verify that the environment `RUSTFLAGS` override is actually applied in the build log/artifacts; do not assume it.
5. Inspect the resulting wheel's native extension and metadata. Confirm it still reports LanceDB 0.39.0 and preserves the expected Python API.
6. Check the embedded Lance core against Cognee 1.6.11's pinned `pylance==12.0.x` expectation. Cognee documents that LanceDB 0.39.x bundles Lance 12.0 and pairs it with pylance 12.0.x for bounded compaction. Do not mix core versions.
7. Install only in a disposable project environment on Debian, then verify import, SIMD selection and a minimal local table create/write/read/delete round trip. The user performs and reports these runtime checks.
8. Only after those checks, test Cognee's native LanceDB adapter against a disposable Cognee dataset.

The source build needs Rust 1.91.0 or newer, maturin 1.10+, Protocol Buffers compiler (`protoc`) and the native build toolchain (C/C++ compiler, linker and required system development libraries); it may take time and is not guaranteed until built and tested on the target. Alice provides `scripts/build_lancedb_cpu_compat.sh` to check prerequisites, fetch the exact upstream commit, set the CPU baseline and build the wheel into `.artifacts/`. It does not install the wheel or modify the active environment.

## PGVector comparison and fallback

Cognee 1.6.11 has a built-in `PGVectorAdapter` and native dataset handlers. Alice's `cognee[postgres-binary]` extra already installs the Python-side pgvector/asyncpg dependencies. This does **not** install a PostgreSQL server or its `vector` extension.

PGVector is not currently the simpler path for this repository:

- Alice's documented relational metadata store is SQLite, not PostgreSQL.
- Cognee's default `pgvector` dataset handler creates a separate PostgreSQL database for each dataset. It requires a reachable PostgreSQL server, `CREATEDB` privilege and permission to install the extension in each new database.
- Cognee 1.6.11 also has `pgvector_shared`, but it requires `ENABLE_BACKEND_ACCESS_CONTROL=true` and a PostgreSQL relational database; it creates a schema per dataset in that shared relational database. It cannot share Alice's current SQLite relational store.
- The adapter requires the PostgreSQL `vector` extension at version 0.7.0 or newer (the pinned host/extension must be verified).

If the exact 0.39.0 source build fails or the resulting wheel cannot be validated, PGVector remains the next candidate. At that point inspect whether PostgreSQL is already available on the target host; otherwise compare the cost of adding and maintaining a local PostgreSQL service against the build route before switching. Do not silently convert Alice's relational database or install/start a new server.

References to exact Cognee 1.6.11 source:

- `cognee/infrastructure/databases/vector/create_vector_engine.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorAdapter.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorSharedDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/config.py`

## Fallback

If a compatible 0.39.0 build cannot be produced or validated without changing Cognee's pinned dependency contract, evaluate PGVector against the exact Cognee 1.6.11 source and the actual PostgreSQL availability/privileges on Debian. LadybugDB remains the graph backend.

## Validation boundary

This document records upstream build guidance, Cognee's exact provider/handler implementation, and package constraints. It does not prove that the build succeeds on the Alice host, that the resulting wheel is compatible with pylance 12.0.x, or that Cognee's runtime path works. No server, database, dataset, environment, or lockfile was modified.
