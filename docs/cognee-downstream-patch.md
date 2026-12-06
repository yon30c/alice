# Cognee downstream patch: adapter factory context

**Status:** superseded historical patch proposal. The patch artifact, checker and application helper were removed on 2026-12-05 because the patch targeted a different source commit from the official Cognee 1.6.11 tag and native adapters worked without it.

> Do not recreate or apply this patch. Alice's active integration uses Cognee's public configuration and native adapters directly.

## Pin

- Cognee declared package version in the patch-base source: `1.6.11`
- Exact downstream patch-base commit required by the helper: `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`
- Official upstream `v1.6.11` tag commit: `c78a56ff4a705a6f46090a1fe6a3a9737f45e17b` (different commit; not the patch helper's accepted base)
- Patch: `patches/cognee-1.6.11/0001-alice-adapter-factory-context.patch`

The `f63e43e` commit is a later Cognee repository snapshot whose commit message concerns the MCP release workflow; it is used here only because the downstream patch and its checker were authored against that exact tree. It is not the official `v1.6.11` tag and must not be described as the worker/protocol pin. The patch changes only the registry branches in the graph and vector engine factories. The official Cognee adapter registries remain the extension point; Alice will register its own factory callables under the existing `ladybug` and `lancedb` provider keys.

## Context forwarded

The graph registry factory now receives the same local-engine context otherwise consumed by the built-in Ladybug branch: provider, absolute graph file path, subprocess flag, Kuzu thread/buffer/database-size settings, and dataset handler. Existing connection fields continue to be forwarded.

The vector registry factory now receives the subprocess flag, dataset handler and schema in addition to its existing URL, key, embedding engine, database name and generic connection fields. This prevents registry-based Alice factories from silently losing the built-in LanceDB subprocess selection.

The patch does not itself implement Alice adapters, workers, path authorization, provisioning policy, or runtime registration. Those remain later implementation stages.

## Verify and apply against a source checkout

Use a separate Cognee source checkout at the exact downstream patch-base commit (`f63e43e...`), not merely any checkout reporting version `1.6.11`. The helper validates both the Git HEAD and Cognee's declared package version, refuses partial patch states, and runs `git apply --check` before any write.

From the Alice repository root:

```bash
python scripts/apply_cognee_factory_patch.py /path/to/cognee-source
```

This is check-only and changes nothing. After reviewing a successful result, apply explicitly:

```bash
python scripts/apply_cognee_factory_patch.py /path/to/cognee-source --apply
```

Then build/install Cognee from that patched source as a downstream deployment artifact. Alice's current `pyproject.toml` still pins the upstream PyPI release; this helper does not alter the installed environment or make the patched wheel available automatically. Do not run Alice against an unpatched wheel while the future Alice factories depend on these extra arguments.

If the source is the official `v1.6.11` tag (`c78a56f...`) rather than the patch base (`f63e43e...`), the helper is expected to reject it. Do not change the helper's revision check to accept both revisions: first review the factory source differences and create a separately verified patch for the intended base. If upstream source differs, the helper fails closed. Do not use `git apply --3way`, force the patch, or relax the revision check; review the new upstream call path and create a separately reviewed patch.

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
