# Cognee 1.6.11: legacy dataset-name compatibility patch

## Status

A reproducible downstream compatibility patch is provided for the pinned
Cognee 1.6.11 installation. It has **not** been applied to the operator's Debian
environment and has not been runtime-validated there.

## Defect

Cognee's native resolver accepts an existing dataset UUID, resolves it through
the user's permission records, and then unconditionally validates the stored
dataset name. The validator rejects spaces and dots. Consequently, an
owner-authorized historical dataset such as `Personal Notes` cannot be used
for a native write even when selected by its UUID.

Relevant upstream code at the pinned tag:

- [Resolver](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/pipelines/layers/resolve_authorized_user_datasets.py)
- [Name validator](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/data/methods/check_dataset_name.py)
- [UUID lookup](https://github.com/topoteretes/cognee/blob/v1.6.11/cognee/modules/data/methods/get_dataset_ids.py)

The same unconditional validation remains in the inspected current upstream
resolver. Upgrading Cognee alone is therefore not a demonstrated remedy.

## Intended correction

Keep Cognee's existing identity resolution, ownership/permission checks,
dataset lookup/creation, and native `add()` / `cognify()` pipeline unchanged.
Apply the dataset-name validator only when the original selector is a name.
When the selector is a UUID (including a UUID string), the existing dataset
must already have been found and authorized before the validator is skipped.

The patch changes only the final validation loop in
`resolve_authorized_user_datasets.py`:

```python
for identifier, dataset in zip(datasets, authorized_datasets):
    try:
        UUID(str(identifier))
    except (TypeError, ValueError):
        check_dataset_name(dataset.name)
```

This does not rename datasets, create duplicates, bypass authorization, or
write directly to PostgreSQL, LadybugDB, or LanceDB.

## Apply on Debian

First pull the reviewed Alice commit. Stop Alice so no process is using
the resolver while it is replaced. Then, from `~/alice`, run:

```bash
cd ~/alice
sudo systemctl stop alice
.venv/bin/python scripts/patch_cognee_legacy_dataset_names.py --check
.venv/bin/python scripts/patch_cognee_legacy_dataset_names.py
```

The `--check` command exits with status 1 when the patch is applicable but
not yet installed; that is the expected pre-application result. Continue with
the apply command only if it reports the expected Cognee 1.6.11 source.

The first command is read-only. The second command:

1. Requires the installed Cognee version to be exactly `1.6.11`.
2. Requires the upstream resolver block to match exactly once.
3. Creates `resolve_authorized_user_datasets.py.alice-original` beside the
   installed module, unless an identical backup already exists.
4. Writes the narrowly patched source atomically.
5. Refuses unknown or already-diverged source rather than guessing.

The script is an explicit operator action. Alice startup does not patch
`site-packages` automatically. No database migration is involved or requested.

After applying, restart the Alice service:

```bash
sudo systemctl restart alice
sudo systemctl status alice --no-pager
```

## Verification gate

Do not retry the original memory write until the operator confirms the patch
was applied and Alice restarted. Then perform a controlled memory write to the
existing `Personal Notes` dataset and verify all of the following:

- The Gateway resolves the existing dataset by its already-authorized UUID.
- Cognee reports a successful native remember operation.
- The item appears in `list_memory_items` for that exact dataset.
- Recall returns the saved fact.
- The dataset name and ID remain unchanged.
- No migration warning is mistaken for a successful write.

The patch script does not run tests or perform a memory write. The operator
runs runtime validation on Debian.

## Rollback

Stop Alice, then restore the saved original source file over the patched
`resolve_authorized_user_datasets.py` in the same virtual environment using
the backup path printed by the script. Restart Alice afterwards. Do not restore
or alter any Cognee database files for this code-only rollback.
