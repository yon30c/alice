# LanceDB 0.39.0 CPU compatibility investigation

**Status:** LanceDB 0.39.0 has been source-built, installed in a disposable virtual environment, imported, and exercised with a local vector-table round trip on the Debian i7-3770 host. The full Cognee stack is **not yet validated**: Cognee 1.6.11 also pins a separate native package, `pylance==12.0.0`, which needs its own pre-Haswell build and runtime check. No active Alice environment, server service, production database, or lockfile has been changed.

## Decision

Keep Cognee 1.6.11, LadybugDB 0.22.3, LanceDB 0.39.0 and its matching Lance/Pylance 12.0.x line. The exact LanceDB 0.39.0 source build succeeded and passed an isolated import plus basic vector CRUD/search on the target CPU. Before installing Cognee into that disposable environment, build and validate Pylance 12.0.0 with the same x86-64-v2 baseline. Do not move to PGVector or change pinned versions.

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

## Pylance 12.0.0 is a separate compatibility requirement

The repository's `uv.lock` resolves Cognee 1.6.11 with `pylance==12.0.0`. This is a separate Python distribution and native extension; compiling LanceDB does not rebuild Pylance.

Inspection of the exact Lance source tag `v12.0.0` found:

- `python/pyproject.toml` declares the Python distribution name `pylance`.
- The Lance workspace version is `12.0.0` and its Rust minimum is 1.91.0.
- Both the root `.cargo/config.toml` and `python/.cargo/config.toml` set `target-cpu=haswell` and `+avx2,+fma,+f16c` for x86-64 Linux.
- PyPI's manylinux platform tag describes the glibc/platform baseline, not the CPU instruction-set baseline; it does not prove the published Pylance wheel is safe for Ivy Bridge.

Therefore do not install the published Pylance 12.0.0 wheel on the target CPU before validating it. Use `scripts/build_pylance_cpu_compat.sh` to fetch the exact `v12.0.0` source tag and build its Python package with `RUSTFLAGS="-C target-cpu=x86-64-v2"`. The script checks the CPU/toolchain, verifies the tag's package versions, writes the wheel under `.artifacts/pylance-12.0.0-cpu-compat/wheels/`, and does not install it.

After the build:

1. Verify the generated wheel metadata and SHA-256.
2. Install the custom Pylance wheel into the existing disposable LanceDB test environment.
3. Import `lance` and inspect `lance.simd_info()` if the 12.0.0 API exposes it; also run a minimal Pylance/Lance operation.
4. Only then install the exact Cognee 1.6.11 project dependency set into that disposable environment, checking that the custom `lancedb==0.39.0` and `pylance==12.0.0` wheels remain installed.
5. Run a native Cognee memory smoke test against temporary system/data roots and a disposable dataset, with LadybugDB 0.22.3 and LanceDB 0.39.0. Do not point this test at Alice's real memory directories or datasets.

The Pylance build can also be memory-intensive because the upstream release profile uses fat LTO and one codegen unit. Let it finish without running other heavy workloads; do not change optimization settings mid-build.

## Preferred validation path

1. Confirm the host CPU flags include the complete x86-64-v2 baseline.
2. Build exact LanceDB 0.39.0 source with the documented lower baseline.
3. Verify the resulting wheel metadata/hash and run import plus local vector-table operations in a disposable environment.
4. Build exact Pylance 12.0.0 source with the same lower baseline.
5. Verify its metadata/hash, import and native runtime behavior in the same disposable environment.
6. Install Cognee 1.6.11 and its pinned dependencies there, preserving both locally built wheels.
7. Exercise Cognee's native high-level memory API with a disposable dataset, then confirm that its configured graph and vector adapters are the native LadybugDB and LanceDB implementations.
8. Only after the direct path is proven, decide which parts of the existing oversized Alice memory gateway and custom bootstrap/recovery machinery can be removed. Do not enable the Gateway runtime before the user accepts the results.

The LanceDB and Pylance source builds require Rust 1.91.0 or newer, Maturin, Protocol Buffers compiler (`protoc`) and the native build toolchain. Both scripts are build-only and do not install wheels or modify the active Alice environment.

## PGVector comparison and fallback

Cognee 1.6.11 has a built-in `PGVectorAdapter` and native dataset handlers. Alice's `cognee[postgres-binary]` extra installs Python-side PostgreSQL/pgvector dependencies. This does **not** install a PostgreSQL server or its `vector` extension.

PGVector is not currently the simpler path for this repository:

- Alice's documented relational metadata store is SQLite, not PostgreSQL.
- Cognee's default `pgvector` dataset handler creates a separate PostgreSQL database for each dataset. It requires a reachable PostgreSQL server, `CREATEDB` privilege and permission to install the extension in each new database.
- Cognee 1.6.11 also has `pgvector_shared`, but it requires `ENABLE_BACKEND_ACCESS_CONTROL=true` and a PostgreSQL relational database; it creates a schema per dataset in that shared relational database. It cannot share Alice's current SQLite relational store.
- The adapter requires the PostgreSQL `vector` extension at version 0.7.0 or newer (the pinned host/extension must be verified).

Do not install/start PostgreSQL, alter relational storage, change the lockfile or modify server configuration without explicit approval.

References to exact Cognee 1.6.11 source:

- `cognee/infrastructure/databases/vector/create_vector_engine.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorAdapter.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/pgvector/PGVectorSharedDatasetDatabaseHandler.py`
- `cognee/infrastructure/databases/vector/config.py`

## Validation boundary

LanceDB 0.39.0 has passed the limited user-run host checks documented above. Pylance 12.0.0 and the complete Cognee/LadybugDB/LanceDB path remain unvalidated. No Cognee integration test, project test suite, active Alice environment change, lockfile update, server change, or production database operation has been performed.
