# LanceDB 0.39.0 CPU compatibility investigation

**Status:** source and package-metadata investigation; no package was imported, built, installed, or executed. No tests or server changes were performed.

## Decision

Keep Cognee 1.6.11 and its required LanceDB 0.39.x line. First attempt a CPU-compatible build of the exact LanceDB 0.39.0 source. Do not move to PGVector unless that route fails or cannot be validated.

## Host constraint

The Alice host uses an Intel Core i7-3770 (Ivy Bridge), which does not support AVX2. The standard LanceDB x86-64 wheel is built for Haswell (AVX2 + FMA + F16C) and can terminate with an illegal-instruction fault on pre-Haswell CPUs during `import lancedb`.

Upstream references:

- LanceDB Python installation guidance: https://github.com/lancedb/lancedb/blob/main/python/README.md
- LanceDB pre-Haswell issue: https://github.com/lancedb/lancedb/issues/3324
- Lance source build guidance: https://github.com/lance-format/lance/blob/main/CONTRIBUTING.md

## Why the published compat wheel is not a direct replacement

The upstream `lancedb-compat` package uses the same Python namespace/API but is published as a separate distribution. PyPI currently lists compat releases 0.38.0, 0.40.0 and 0.41.0; there is no 0.39.0 compat release listed.

Cognee 1.6.11 requires `lancedb>=0.39.0,<0.40.0`. Therefore:

- `lancedb-compat==0.40.0` is outside Cognee's declared dependency range.
- `lancedb-compat==0.38.0` is below Cognee's minimum.
- Replacing the locked distribution with either release would violate the pinned dependency contract and is not an approved workaround.

References:

- https://pypi.org/project/lancedb-compat/
- https://pypi.org/project/lancedb-compat/0.40.0/
- https://github.com/topoteretes/cognee/releases/tag/v1.6.11

## Preferred investigation path

1. Confirm the host's CPU flags include the complete x86-64-v2 baseline required by the upstream compatibility build. Do not infer this only from the CPU model.
2. Obtain the exact LanceDB 0.39.0 source distribution and verify its published hash.
3. Inspect its Rust/Cargo build configuration and bundled Lance core version.
4. Build the 0.39.0 wheel from source using the upstream-documented lower CPU baseline (the LanceDB documentation currently gives `RUSTFLAGS="-C target-cpu=x86-64-v2" maturin build --release`). Verify that no package-specific Cargo configuration overrides this baseline.
5. Inspect the resulting wheel's native extension and metadata. Confirm it still reports LanceDB 0.39.0 and preserves the expected Python API.
6. Check the embedded Lance core against Cognee 1.6.11's pinned `pylance==12.0.x` expectation. Cognee documents that LanceDB 0.39.x bundles Lance 12.0 and pairs it with pylance 12.0.x for bounded compaction. Do not mix core versions.
7. Install only in a disposable project environment on the Debian host, then verify import and a minimal local table create/write/read/delete round trip. The user performs and reports these runtime tests.
8. Only after those checks, test Cognee's native LanceDB adapter against a disposable Cognee dataset.

## Fallback

If a compatible 0.39.0 build cannot be produced or validated without changing Cognee's pinned dependency contract, evaluate PGVector against the exact Cognee 1.6.11 source and configuration. LadybugDB remains the graph backend.

## Validation boundary

This document records upstream package metadata, Cognee's version constraint, and the proposed source-build route. It does not prove that the build succeeds on the Alice host, that the resulting wheel is compatible with pylance 12.0.x, or that Cognee's runtime path works. No server, database, dataset, environment, or lockfile was modified.
