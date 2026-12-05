#!/usr/bin/env python3
"""Verify/apply Alice's exact-version Cognee adapter-factory source patch."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tomllib
from pathlib import Path

PINNED_COMMIT = "f63e43e4bc7df671ed3ca32a3dc4cdec616fb805"
PINNED_VERSION = "1.6.11"
PATCH_RELATIVE = Path("patches/cognee-1.6.11/0001-alice-adapter-factory-context.patch")
GRAPH_RELATIVE = Path("cognee/infrastructure/databases/graph/get_graph_engine.py")
VECTOR_RELATIVE = Path("cognee/infrastructure/databases/vector/create_vector_engine.py")
GRAPH_MARKER = "Alice downstream factory contract: preserve the complete local"
VECTOR_MARKER = "Alice downstream factory contract: preserve LanceDB's"


def run_git(source: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(source), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cognee_source", type=Path, help="Cognee 1.6.11 source checkout")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="apply the patch after all version and clean-state checks pass",
    )
    args = parser.parse_args()

    source = args.cognee_source.resolve()
    repo_root = Path(__file__).resolve().parents[1]
    patch = repo_root / PATCH_RELATIVE
    pyproject = source / "pyproject.toml"
    graph = source / GRAPH_RELATIVE
    vector = source / VECTOR_RELATIVE

    for required in (pyproject, graph, vector, patch):
        if not required.is_file():
            print(f"required file missing: {required}", file=sys.stderr)
            return 2

    try:
        head = run_git(source, "rev-parse", "HEAD")
        with pyproject.open("rb") as handle:
            project = tomllib.load(handle)
    except (OSError, subprocess.CalledProcessError, tomllib.TOMLDecodeError) as exc:
        print(f"cannot verify Cognee source checkout: {exc}", file=sys.stderr)
        return 2

    if head != PINNED_COMMIT:
        print("refusing: Cognee source commit does not match the pinned revision", file=sys.stderr)
        return 2
    if project.get("project", {}).get("version") != PINNED_VERSION:
        print("refusing: Cognee pyproject version is not 1.6.11", file=sys.stderr)
        return 2

    graph_text = graph.read_text(encoding="utf-8")
    vector_text = vector.read_text(encoding="utf-8")
    graph_applied = GRAPH_MARKER in graph_text
    vector_applied = VECTOR_MARKER in vector_text
    if graph_applied and vector_applied:
        print("verified: Alice factory-context patch is already present")
        return 0
    if graph_applied or vector_applied:
        print("refusing: partial Alice patch state detected", file=sys.stderr)
        return 2

    try:
        run_git(source, "apply", "--check", str(patch))
    except subprocess.CalledProcessError as exc:
        print(
            "refusing: patch does not apply cleanly to the pinned source; "
            "inspect the upstream source instead of forcing it",
            file=sys.stderr,
        )
        if exc.stderr:
            print(exc.stderr, file=sys.stderr)
        return 2

    if not args.apply:
        print("verified: exact Cognee revision and patch applicability; no files changed")
        return 0

    try:
        run_git(source, "apply", str(patch))
    except subprocess.CalledProcessError as exc:
        print(f"patch application failed: {exc.stderr}", file=sys.stderr)
        return 2

    print("applied: rebuild Cognee from this patched source before installing Alice")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
