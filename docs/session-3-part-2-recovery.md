# Session 3 — Part 2: recovery and persistence review

## Baseline and scope

- Repository: `yon30c/alice`
- Branch: `work/memory-gateway-contract-and-legacy-smoke-guard`
- Starting HEAD: `9dd8cb189b0c6199315ee14f65b59301333b037e`
- Cognee source pin: 1.6.11, commit `f63e43e4bc7df671ed3ca32a3dc4cdec616fb805`
- This is a source-level GitHub review only. No tests, server commands, migrations, SQL grants or host changes were performed.

## Implemented correction: validate configured roots before resolving them

The storage identity resolver previously called `Path.resolve()` on the raw environment path before passing the result to later path checks. That erased evidence of a symlink in `SYSTEM_ROOT_DIRECTORY`, `DATA_ROOT_DIRECTORY`, or one of their ancestor components. This contradicted the documented root policy.

The resolver now calls `validate_memory_root()` on the original absolute path. That validator uses `lstat()` for every component and rejects missing paths, symlinks and non-directory components before the canonical root is accepted. The two configured roots remain separate and non-nested. Added focused unit cases for a symlinked root and symlinked ancestor; tests were not run.

## Recovery and idempotency findings

### Derived-store rebuild

The current rebuild design is restartable when PostgreSQL source records and their files remain intact:

1. Reauthorize the exact owner, tenant and dataset.
2. Inspect source inventory, ACL, storage metadata, source paths and checkpoint artifacts.
3. Acquire the dataset lock and repeat the inspection.
4. Drop only the exact dataset's graph/vector stores.
5. Re-run foreground, non-incremental `cognify` against the same source dataset.
6. Reinspect source IDs and dependencies; optionally run the full graph/vector audit before reporting repair.

An interruption after store deletion or during `cognify` leaves the authoritative Data rows and files intact. A later recovery can repeat the exact scoped drop and rebuild; it does not need to insert source records again. This is idempotent at the derived-store boundary, not a transaction across graph, vectors and PostgreSQL.

### Source deletion

Item forget, replacement/merge and dataset deletion still snapshot source locations only in process memory. Cognee commits source Data deletion before all evidence/file cleanup is complete. If Alice stops after that commit, the exact file-location snapshot may be lost. Existing safeguards preserve uncertain files and refuse broad scans, but they cannot autonomously resume every cleanup phase after restart.

Dataset deletion is also a multi-phase Cognee operation. It may remove routing entries and one or both physical stores before all relational cleanup completes. The current postconditions correctly prevent a false success response, but no durable phase record exists from which a fresh process can reconstruct every completed step.

## Why no existing table was repurposed

The current schema/DML review does not authorize an Alice cleanup-intent table. `pipeline_runs` is Cognee's pipeline execution ledger; query/result history, provenance evidence and dataset configuration each have independent domain semantics. Storing deletion intents in any of them would couple Alice recovery to Cognee-owned records and could corrupt their lifecycle assumptions.

A file journal under `SYSTEM_ROOT_DIRECTORY` was also not introduced. The current contract does not establish a dedicated journal directory's ownership/mode, descriptor-relative no-follow operations, atomic rename/fsync guarantees or recovery enumeration. The existing `lstat()` path validator alone cannot close the race between validating a path and opening it.

## Required durable journal before crash-resumable deletion

The safe direction is a separate Alice-owned PostgreSQL relation, created by an operator-controlled migration and granted to the runtime role with exact DML only. It must survive deletion of the Cognee Dataset row, so it must not have cascading FKs to Cognee's `datasets` or `data` tables.

Minimum record: operation UUID; immutable owner/tenant/dataset UUIDs; closed operation kind and phase/status; exact pre-delete Data IDs plus raw/original file URIs; exact approved storage metadata for dataset deletion; monotonic revision for compare-and-swap; timestamps and sanitized error state. Enforce one active intent per owner/tenant/dataset. Runtime may SELECT/INSERT/UPDATE/DELETE this table only; no DDL, ownership, TRUNCATE, REFERENCES or triggers. Both runtime configuration preflight and bootstrap preflight must verify the table definition and grants.

This migration/grant is an administrative deployment change. It was intentionally not applied or smuggled into the runtime path. Until it exists, zero-reference files whose cleanup state is uncertain remain preserved and operations remain partial rather than claiming crash-safe completion.

## Advisory-lock connection-pool risk

The deployment-wide PostgreSQL advisory lock holds one connection from Cognee's async relational engine for the entire protected operation. Cognee's nested relational calls may require a second connection from the same pool. If the pool has only one available connection, the operation can wait indefinitely for a connection held by its own lock guard. The deployed pool size and PostgreSQL connection budget have not been verified. Preflight must prove at least the lock connection plus one operation connection and sufficient server headroom, or the lock must use a separately managed pool.

## Result

- Fixed a real root-symlink validation gap in the identity resolver.
- Added regression cases for root and ancestor symlinks (not executed).
- Confirmed derived-store rebuild can be repeated from preserved source records after interruption.
- Confirmed durable source-deletion recovery is not implemented and must not be claimed.
- Defined the minimum separate Alice-owned journal and preflight contract.
- Identified the advisory-lock pool-size prerequisite.
- No tests, migrations, grants, server operations or configuration changes were performed.


## Follow-up implementation on the same branch

The review above established the journal requirement. Subsequent commits in the same work branch implement that design:

- Added `migrations/001_alice_memory_cleanup_intents.sql` for a separate Alice-owned journal with no Cognee foreign keys, a single pending intent per owner/tenant/dataset, and exact pending lookup indexes. The migration is operator-controlled and has not been applied.
- Added `alice/memory_journal.py` with immutable owner/tenant/dataset scope, durable source/storage snapshots, monotonic phase transitions and revision compare-and-swap.
- Connected `forget_item`, replacement/merge and dataset deletion to journal creation before destructive steps. A failed journal insert prevents the corresponding deletion.
- Added restart recovery for item forget, replacement/merge and dataset deletion. Dataset deletion recovery resumes only after revalidating the dataset/ACL/storage when the row remains, or proving relational-child absence when the Dataset row is already gone.
- Added the `recover_pending_memory_cleanup` agent tool and invoke recovery before new memory mutations. There is no background startup scheduler yet.
- Source files with zero Data references are still preserved if Cognee may hold a concurrent stored-file claim. The intent remains partial; non-destructive memory work can continue, but further destructive work on that dataset is blocked.
- Runtime preflight now verifies journal structure and exact column-level grants. The runtime role receives table SELECT, narrowly scoped INSERT/UPDATE columns, and no DELETE or DDL. Bootstrap preflight verifies types, nullability, constraints, isolation and both indexes.
- Fixed the configured-root symlink validation gap described above.

The operator must apply the migration in the configured PostgreSQL schema and grant the exact column-level privileges documented in `docs/memory-gateway-contract.md` before runtime preflight can pass. No migration, grant, server change or test execution was performed during this GitHub work.
