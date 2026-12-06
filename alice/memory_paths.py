"""Canonical, symlink-aware path checks for Alice's private memory stores."""

from __future__ import annotations

import os
import stat
from pathlib import Path


class UnsafeMemoryPathError(ValueError):
    """A memory path cannot be proven to stay inside its configured root."""


def validate_memory_root(root: str | Path) -> Path:
    """Return an absolute normalized directory after rejecting symlinks in every component."""
    try:
        candidate = Path(os.path.normpath(os.fspath(root)))
        if not candidate.is_absolute() or len(candidate.parts) < 2:
            raise UnsafeMemoryPathError(
                "The configured memory root must be a dedicated absolute directory."
            )

        current = Path(candidate.anchor)
        for index, part in enumerate(candidate.parts[1:]):
            current = current / part
            try:
                mode = current.lstat().st_mode
            except (OSError, RuntimeError):
                raise UnsafeMemoryPathError(
                    "The configured memory root is inaccessible or incomplete."
                ) from None
            if stat.S_ISLNK(mode):
                raise UnsafeMemoryPathError("Symbolic links are not allowed in memory roots.")
            if index < len(candidate.parts[1:]) - 1 and not stat.S_ISDIR(mode):
                raise UnsafeMemoryPathError("A memory-root component is not a directory.")
            if index == len(candidate.parts[1:]) - 1 and not stat.S_ISDIR(mode):
                raise UnsafeMemoryPathError("The configured memory root is not a directory.")
        return candidate
    except UnsafeMemoryPathError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise UnsafeMemoryPathError("The configured memory root could not be validated safely.") from None


def validate_memory_path(
    path: str | Path,
    root: str | Path,
    *,
    expected_kind: str,
    must_exist: bool = False,
) -> Path:
    """Validate lexical containment and existing components without following symlinks."""
    if expected_kind not in {"file", "directory"}:
        raise ValueError("expected_kind must be 'file' or 'directory'")

    try:
        canonical_root = validate_memory_root(root)
        candidate = Path(os.path.normpath(os.fspath(path)))
        if not candidate.is_absolute():
            raise UnsafeMemoryPathError("Memory paths must be absolute.")
        relative = candidate.relative_to(canonical_root)
        if not relative.parts:
            raise UnsafeMemoryPathError("A memory path cannot be the storage root itself.")

        current = canonical_root
        for index, part in enumerate(relative.parts):
            current = current / part
            final = index == len(relative.parts) - 1
            try:
                mode = current.lstat().st_mode
            except FileNotFoundError:
                if must_exist:
                    raise UnsafeMemoryPathError("A required memory path is missing.") from None
                return candidate
            except OSError:
                raise UnsafeMemoryPathError("A memory path component is inaccessible.") from None

            if stat.S_ISLNK(mode):
                raise UnsafeMemoryPathError("Symbolic links are not allowed in memory paths.")
            if not final and not stat.S_ISDIR(mode):
                raise UnsafeMemoryPathError("An intermediate memory path is not a directory.")
            if final and expected_kind == "file" and not stat.S_ISREG(mode):
                raise UnsafeMemoryPathError("The memory path is not a regular file.")
            if final and expected_kind == "directory" and not stat.S_ISDIR(mode):
                raise UnsafeMemoryPathError("The memory path is not a directory.")

        return candidate
    except UnsafeMemoryPathError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise UnsafeMemoryPathError("The memory path could not be validated safely.") from None
