# LanceDB 0.39.0 CPU compatibility investigation

**Status:** COMPLETED. LanceDB 0.39.0 and Pylance 12.0.0 were both source-built with a CPU-compatible baseline and validated on the Debian i7-3770. The full native Cognee/LadybugDB/LanceDB integration, disposable Gateway flows, targeted 24-test suite and guarded two-process production memory smoke subsequently passed. See [memory phase closure](memory-phase-closure.md).

## Decision

Keep Cognee 1.6.11, LadybugDB 0.22.3, LanceDB 0.39.0 and its matching Lance/Pylance 12.0.x line. The exact LanceDB 0.39.0 source build succeeded and passed an isolated import plus basic vector CRUD/search on the target CPU. Pylance 12.0.0 was built and validated with the same x86-64-v2 baseline. Do not move to PGVector or change pinned versions.

## Host constraint

The Alice host uses an Intel Core i7-3770 (Ivy Bridge), which does not support AVX2. The default upstream Cargo configuration for both LanceDB 0.39.0 and Lance/Pylance 12.0.0 selects Haswell (AVX2 + FMA + F16C) for x86-64 Linux. A standard binary built with that target can terminate with an illegal-instruction fault on this host.

Linux exposes the SSE3 CPUID feature as `pni` in `/proc/cpuinfo`; the x86-64-v2 check must use that name.

Upstream references:

- LanceDB Python installation and pre-Haswell build guidance: https://github.com/lancedb/lancedb/blob/v0.39.0/python/README.md
- Lance/Pylance 12.0.0 source build configuration: https://github.com/lance-format/lance/tree/v12.0.0
- Lance source build guidance: https://github.com/lance-format/lance/blob/main/CONTRIBUTING.md
- LanceDB pre-Haswell issue: https://github.com/lancedb/lancedb/issues/3324

## Why the published compat wheel is not a direct replacement

The upstream `lancedb-compat` package uses the same Python namespace/API but is published as a separate distribution. PyPI does not list a 0.39.0 compat release.

Cognee 1.6.11 requires `lancedb>=0.39.0,<0.40.0`. Therefore:

- `lancedb-compat==0.40.0` is outside Cognee's declared dependency range.
- `lancedb-compat==0.38.0` is below Cognee's minimum.
- Replacing the locked distribution with either release would violate the pinned dependency contract and is not an approved workaround.

References:

- https://pypi.org/project/lancedb-compat/
- https://github.com/topoteretes/cognee/releases/tag/v1.6.11

## LanceDB 0.39.0 build and host validation

The user ran `scripts/build_lancedb_cpu_compat.sh` on the Debian host. The script fetched the official `lancedb/lancedb` tag `v0.39.0` at commit `0c33b2754d0c498d8e2f9c147c41429a1b5d3f1b` and built with `RUSTFLAGS="-C target-cpu=x86-64-v2"`.

Result:

- Wheel: `.artifacts/lancedb-0.39.0-cpu-compat/wheels/lancedb-0.39.0-cp310-abi3-manylinux_2_39_x86_64.whl`
- SHA-256: `314e0b06922d23ee03fa42200dbc101b623c56a3d005ba88ba79e5a4758bf542`
- Metadata: `Name: lancedb`, `Version: 0.39.0`, `Requires-Python: >=3.10`
- Host glibc: 2.41; the wheel tag is `manylinux_2_39_x86_64`.
- Build duration reported by Cargo: 42 minutes 08 seconds.
- The user installed it only into `.artifacts/lancedb-0.39.0-cpu-compat/test-venv`.
- `import lancedb` returned version 0.39.0 successfully.
- A temporary local table accepted three vector rows; count, nearest-vector ordering and two-result retrieval all passed.
- No `Illegal instruction` occurred in those checks.

This validates the LanceDB extension import and a basic vector operation on the target CPU. It does not validate every LanceDB code path, Pylance, Cognee, LadybugDB, Ollama provider behavior, or end-to-end memory lifecycle.

## Pylance 12.0.0 — separate build completed

The repository's `uv.lock` resolves Cognee 1.6.11 with `pylance==12.0.0`. This is a separate Python distribution and native extension; compiling LanceDB does not rebuild Pylance.

Inspection of the exact Lance source tag `v12.0.0` found:

- `python/pyproject.toml` declares the Python distribution name `pylance`.
- The Lance workspace version is `12.0.0` and its Rust minimum is 1.91.0.
- Both the root `.cargo/config.toml` and `python/.cargo/config.toml` set `target-cpu=haswell` and `+avx2,+fma,+f16c` for x86-64 Linux.
- PyPI's manylinux platform tag describes the glibc/platform baseline, not the CPU instruction-set baseline; it does not prove the published Pylance wheel is safe for Ivy Bridge.

The user built the exact `v12.0.0` source tag with `RUSTFLAGS="-C target-cpu=x86-64-v2"`, installed the resulting wheel into the project environment, and validated it as part of the complete Cognee integration. The build script remains available to reproduce the wheel if needed.

These build and runtime checks were completed by the user. The disposable Cognee and MemoryGateway tests passed; the guarded production smoke then validated persistence across two fresh Python processes and removed its exact temporary dataset. Do not repeat production writes as part of routine documentation or installation work.

The Pylance build can also be memory-intensive because the upstream release profile uses fat LTO and one codegen unit. Let it finish without running other heavy workloads; do not change optimization settings mid-build.

## Recorded validation path (completed)

1. The user confirmed the CPU-compatible x86-64-v2 baseline on the i7-3770.
2. The user built and validated the pinned LanceDB 0.39.0 and Pylance 12.0.0 components.
3. The user installed the compatible wheels and verified native imports/vector operations.
4. The user validated Cognee 1.6.11 with native LadybugDB/LanceDB adapters using disposable memory datasets.
5. The user completed the reduced MemoryGateway flows and the targeted 24-test suite.
6. The user completed the guarded production memory/persistence smoke across two fresh Python processes; exact temporary-dataset cleanup was verified.
7. Alice Core subsequently initialized the same Cognee identity and native configuration under systemd.

The LanceDB and Pylance source builds require Rust 1.91.0 or newer, Maturin, Protocol Buffers compiler (`protoc`) and the native build toolchain. Both scripts are build-only and do not install wheels or modify the active Alice environment.

## PGVector comparison and fallback

Cognee 1.6.11 has a built-in `PGVectorAdapter` and native dataset handlers. Alice's `cognee[postgres-binary]` extra installs Python-side PostgreSQL/pgvector dependencies. This does **not** install a PostgreSQL server or its `vector` extension.

PGVector is not selected: the native LadybugDB/LanceDB path was validated and is the approved backend combination.

- Alice uses PostgreSQL 17 for Cognee relational metadata.
- Cognee's default `pgvector` dataset handler creates a separate PostgreSQL database for each dataset. It requires a reachable PostgreSQL server, `CREATEDB` privilege and permission to install the extension in each new database.
- Cognee 1.6.11 also has `pgvector_shared`, but it requires `ENABLE_BACKEND_ACCESS_CONTROL=true` and a PostgreSQL relational database; it creates a schema per dataset in that shared relational database. It cannot share Alice's current SQLite relational store.
- The adapter requires the PostgreSQL `vector` extension at version 0.7.0 or newer (the pinned host/extension must be verified).

Do not change the selected storage backends, pinned versions, lockfile or server configuration without explicit approval.

References to exact Cognee 1.6.11 source:

- `cognee/infrastructure/databases/vector/create_vector_engine.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorAdapter.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorSharedDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/config.py`

## Validation boundary

The CPU-compatible LanceDB 0.39.0 and Pylance 12.0.0 builds, native Cognee/LadybugDB/LanceDB path, disposable MemoryGateway checks and guarded production persistence validation all passed. The targeted Gateway/configuration suite passed 24 tests. This investigation is closed; remaining backup/restore and retrieval-quality work is separate operational hardening.
