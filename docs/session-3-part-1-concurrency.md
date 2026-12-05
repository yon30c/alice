# Session 3 — Part 1: concurrency and interruption boundaries

## Cross-process operation serialization

Alice's public memory lifecycle operations, recovery, and derived-store reconciliation share one operation guard.

The guard combines:
- A process-local `asyncio.Lock`, which serializes tasks in one Alice process.
- A PostgreSQL transaction-scoped advisory lock with one fixed deployment-wide key, which serializes Alice workers connected to the same Cognee database.

The advisory lock creates no schema objects and requires no additional table DML grants. Its transaction stays open while Cognee performs its independent database and embedded-store operations. PostgreSQL releases the lock if the owning connection or process disappears. Failure to acquire the lock blocks the operation.

The lock is deployment-wide rather than per-dataset because the LanceDB dataset-routing collection is shared across datasets. Cognee's existing dataset lock remains in place for dataset-specific pipeline and embedded-store operations. This deliberately conservative choice reduces throughput in exchange for a single serialization boundary until cross-process behavior of the shared route store and embedded adapters is proven.

## Remaining partial-failure boundary

The advisory lock prevents overlapping Alice gateway operations; it does not turn Cognee's multi-phase deletion into one atomic transaction. An interruption can still leave routing entries, graph/vector stores, relational rows, evidence, and source files at different lifecycle stages.

Source-file snapshots are currently held in memory. A process crash can therefore lose the exact raw/original file locations needed to complete cleanup. Part 2 must design a durable, owner-scoped cleanup-intent record and define its lifecycle before any source file can be unlinked after a restart.

No journal table or filesystem journal was added in this part. The current runtime privilege and schema contract does not yet authorize either persistence design, and introducing one without reviewing migration ownership, write privileges, atomicity, and crash recovery would weaken rather than improve the safety boundary.

## Verification limits

- No tests were executed.
- No migrations, SQL grants, or host operations were performed.
- PostgreSQL advisory-lock behavior is implemented using PostgreSQL's built-in API, but remains unverified against the deployed database and runtime role.
- This lock coordinates Alice workers that use this gateway and the same Cognee database. It does not coordinate unrelated processes that bypass Alice's gateway and mutate Cognee stores directly.
