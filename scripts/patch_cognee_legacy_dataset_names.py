"""Apply Alice's narrowly scoped Cognee 1.6.11 dataset-name compatibility patch.

The patch preserves Cognee's authorization and UUID resolution. It only skips the
creation-name validator when the caller selected an existing dataset by UUID.
Run explicitly inside Alice's virtual environment; this script never runs at
application startup and never touches database contents.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import UUID

EXPECTED_VERSION = "1.6.11"
TARGET_MODULE = "cognee.modules.pipelines.layers.resolve_authorized_user_datasets"
ORIGINAL = """    for dataset in authorized_datasets:
        check_dataset_name(dataset.name)
"""
PATCHED = """    for identifier, dataset in zip(datasets, authorized_datasets):
        try:
            UUID(str(identifier))
        except (TypeError, ValueError):
            check_dataset_name(dataset.name)
"""


class PatchError(RuntimeError):
    pass


def target_path() -> Path:
    spec = importlib.util.find_spec(TARGET_MODULE)
    if spec is None or spec.origin is None:
        raise PatchError(f"Cannot locate Cognee module: {TARGET_MODULE}")
    path = Path(spec.origin).resolve()
    if path.name != "resolve_authorized_user_datasets.py":
        raise PatchError("Cognee resolver resolved to an unexpected file.")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify whether the compatibility patch is already applied without writing",
    )
    args = parser.parse_args()

    try:
        version = importlib.metadata.version("cognee")
        if version != EXPECTED_VERSION:
            raise PatchError(
                f"Expected Cognee {EXPECTED_VERSION}, found {version}; refusing to patch."
            )

        path = target_path()
        source = path.read_text(encoding="utf-8")

        if PATCHED in source:
            print(f"Already patched: {path}")
            return 0
        if source.count(ORIGINAL) != 1:
            raise PatchError(
                "The expected unmodified resolver block was not found exactly once; "
                "no files were changed."
            )
        if args.check:
            print(f"Patch is applicable but not installed: {path}")
            return 1

        backup = path.with_name(path.name + ".alice-original")
        if backup.exists():
            if backup.read_text(encoding="utf-8") != source:
                raise PatchError(
                    f"Existing backup differs from current source: {backup}; refusing."
                )
        else:
            shutil.copy2(path, backup)

        updated = source.replace(ORIGINAL, PATCHED, 1)
        fd, temporary_name = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(updated)
                handle.flush()
                os.fsync(handle.fileno())
            shutil.copystat(path, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

        print(f"Applied Cognee {EXPECTED_VERSION} compatibility patch: {path}")
        print(f"Original source backup: {backup}")
        print("Restart Alice before using memory writes.")
        return 0
    except (OSError, PatchError, importlib.metadata.PackageNotFoundError) as error:
        print(f"Patch not applied: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
