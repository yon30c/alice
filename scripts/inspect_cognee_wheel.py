#!/usr/bin/env python3
"""Download and inspect the exact Cognee 1.6.11 wheel without importing it."""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "1.6.11"
WHEEL_NAME = f"cognee-{VERSION}-py3-none-any.whl"
WHEEL_URL = (
    "https://files.pythonhosted.org/packages/34/95/"
    "07a550a50903fadb6ff90894586c703908a64a2c9a872d6a8ced9810c0c0/"
    + WHEEL_NAME
)
EXPECTED_SHA256 = "d182df702670caec98f4ca3e53e78741df8ff6aa3a286f067c9f51295f0b2931"
EXPECTED_SIZE = 25_173_607


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(path: Path, force: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        return
    temporary = path.with_suffix(path.suffix + ".part")
    try:
        request = urllib.request.Request(
            WHEEL_URL,
            headers={"User-Agent": "Alice-Cognee-Wheel-Audit/1.0"},
        )
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open("wb") as out:
            while block := response.read(1024 * 1024):
                out.write(block)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def inspect(path: Path) -> int:
    size = path.stat().st_size
    digest = sha256_file(path)
    if size != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"ERROR: wheel integrity mismatch: size={size}, sha256={digest}",
            file=sys.stderr,
        )
        return 2

    try:
        with zipfile.ZipFile(path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                print(f"ERROR: corrupt ZIP member: {bad_member}", file=sys.stderr)
                return 3
            names = archive.namelist()
            required = {
                "cognee_db_workers/harness.py",
                "cognee_db_workers/kuzu_protocol.py",
                "cognee_db_workers/kuzu_worker.py",
                "cognee_db_workers/lancedb_protocol.py",
                "cognee_db_workers/lancedb_worker.py",
            }
            missing = sorted(required.difference(names))
            if missing:
                print("ERROR: expected worker files missing: " + ", ".join(missing), file=sys.stderr)
                return 4

            extensions = sorted(
                (
                    info for info in archive.infolist()
                    if info.filename.endswith(".lbug_extension")
                ),
                key=lambda info: info.filename,
            )
            print(f"Wheel: {path}")
            print(f"Version: {VERSION}")
            print(f"Size: {size}")
            print(f"SHA-256: {digest}")
            print("ZIP integrity: OK")
            print("Required worker package entries: present")
            print("Ladybug extension entries:")
            if not extensions:
                print("  (none found)")
            for info in extensions:
                content = archive.read(info)
                print(
                    f"  {info.filename} size={info.file_size} "
                    f"sha256={hashlib.sha256(content).hexdigest()}"
                )
            print("Archive members:")
            for name in sorted(names):
                if name.startswith(("cognee/", "cognee_db_workers/")):
                    print(f"  {name}")
    except zipfile.BadZipFile:
        print("ERROR: downloaded file is not a valid wheel ZIP", file=sys.stderr)
        return 5

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".artifacts/cognee") / WHEEL_NAME,
        help="where to save the downloaded wheel (default: .artifacts/cognee/)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="download again even if the output file already exists",
    )
    args = parser.parse_args()

    try:
        download(args.output, args.force)
    except Exception as exc:
        print(f"ERROR: download failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return inspect(args.output)


if __name__ == "__main__":
    raise SystemExit(main())
