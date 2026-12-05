#!/usr/bin/env python3
"""Verify the locked Cognee runtime packages without importing or opening them."""

from __future__ import annotations

import importlib.metadata
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "uv.lock"
EXPECTED = {
    "cognee": "1.6.11",
    "ladybug": "0.22.3",
    "lancedb": "0.39.0",
}
REQUIRED_COGNEE_FILES = {
    "cognee_db_workers/__init__.py",
    "cognee_db_workers/harness.py",
    "cognee_db_workers/kuzu_protocol.py",
    "cognee_db_workers/kuzu_worker.py",
    "cognee_db_workers/lancedb_protocol.py",
    "cognee_db_workers/lancedb_worker.py",
}


def main() -> int:
    if not LOCK_PATH.is_file():
        print(f"FAIL: lockfile not found: {LOCK_PATH}", file=sys.stderr)
        return 2

    with LOCK_PATH.open("rb") as stream:
        lock = tomllib.load(stream)

    locked = {
        (package["name"], package["version"])
        for package in lock.get("package", [])
    }

    failures: list[str] = []
    print("Alice Cognee installation verification (metadata only)")
    print(f"Lockfile: {LOCK_PATH}")

    for distribution, expected_version in EXPECTED.items():
        if (distribution, expected_version) not in locked:
            failures.append(
                f"{distribution}: expected pin {expected_version} is absent from uv.lock"
            )
            continue
        try:
            installed_version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            failures.append(f"{distribution}: distribution is not installed")
            continue
        status = "OK" if installed_version == expected_version else "MISMATCH"
        print(
            f"{status}: {distribution} installed={installed_version} "
            f"expected={expected_version}"
        )
        if installed_version != expected_version:
            failures.append(
                f"{distribution}: installed {installed_version}, expected {expected_version}"
            )

    try:
        cognee_dist = importlib.metadata.distribution("cognee")
    except importlib.metadata.PackageNotFoundError:
        cognee_dist = None

    if cognee_dist is not None:
        installed_files = {
            str(path).replace("\\", "/")
            for path in (cognee_dist.files or [])
        }
        missing = sorted(REQUIRED_COGNEE_FILES - installed_files)
        if missing:
            failures.append(
                "Cognee distribution is missing expected worker files: "
                + ", ".join(missing)
            )
        else:
            print("OK: expected upstream worker files are present in the Cognee distribution")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        print("Package verification failed.", file=sys.stderr)
        return 1

    print("PASS: locked Cognee package metadata and worker file inventory match.")
    print(
        "No Cognee modules were imported; no database, worker, network service, "
        "or dataset was opened."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
