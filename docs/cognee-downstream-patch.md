# Cognee downstream patch: adapter factory context

**Status:** patch artifact and source-checking helper only. It is not yet wired into Alice's dependency installation or deployment. No Cognee source checkout, installed package, host configuration, database, or runtime was changed.

## Pin

- Cognee version: `1.6.11`
- Upstream source commit: `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`
- Patch: `patches/cognee-1.6.11/0001-alice-adapter-factory-context.patch`

The patch changes only the registry branches in the graph and vector engine factories. The official Cognee adapter registries remain the extension point; Alice will register its own factory callables under the existing `ladybug` and `lancedb` provider keys.

## Context forwarded

The graph registry factory now receives the same local-engine context otherwise consumed by the built-in Ladybug branch: provider, absolute graph file path, subprocess flag, Kuzu thread/buffer/database-size settings, and dataset handler. Existing connection fields continue to be forwarded.

The vector registry factory now receives the subprocess flag, dataset handler and schema in addition to its existing URL, key, embedding engine, database name and generic connection fields. This prevents registry-based Alice factories from silently losing the built-in LanceDB subprocess selection.

The patch does not itself implement Alice adapters, workers, path authorization, provisioning policy, or runtime registration. Those remain later implementation stages.

## Verify and apply against a source checkout

Use a separate Cognee source checkout at the exact pinned commit. The helper validates both the Git HEAD and Cognee's declared package version, refuses partial patch states, and runs `git apply --check` before any write.

From the Alice repository root:

```bash
python scripts/apply_cognee_factory_patch.py /path/to/cognee-source
```

This is check-only and changes nothing. After reviewing a successful result, apply explicitly:

```bash
python scripts/apply_cognee_factory_patch.py /path/to/cognee-source --apply
```

Then build/install Cognee from that patched source as a downstream deployment artifact. Alice's current `pyproject.toml` still pins the upstream PyPI release; this helper does not alter the installed environment or make the patched wheel available automatically. Do not run Alice against an unpatched wheel while the future Alice factories depend on these extra arguments.

If upstream source differs, the helper fails closed. Do not use `git apply --3way`, force the patch, or relax the revision check; review the new upstream call path and create a separately reviewed patch.

## Offline test coverage

`tests/test_cognee_factory_patch.py` uses a disposable local Git fixture and does not import Cognee or access a database. It covers:

- check-only verification leaves the source files byte-for-byte unchanged;
- explicit application modifies the two factory files and a second check recognizes the complete applied state;
- a mismatched Git revision is rejected;
- a mismatched declared package version is rejected;
- a partial patch state is rejected.

These tests are committed for the user to run locally. They were not executed during repository work.

## Validation boundary

The patch and helper have not been executed against a real Cognee checkout in this change. The offline fixture tests verify the helper's control flow and patch application mechanics, not the upstream source's runtime behavior. Before deployment, the helper must be run in check-only mode against a separate checkout of the exact pinned Cognee commit, reviewed, and only then explicitly applied. Build the patched Cognee artifact separately; no runtime factory or adapter should be enabled until the subsequent adapter/worker acceptance tests pass.
