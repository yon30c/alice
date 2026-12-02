"""Retired legacy A1 smoke check.

This script configured embedded Ladybug/LanceDB and called Cognee remember/recall
without an explicit user identity. That does not match the current Debian
PostgreSQL/PGVector + Neo4j configuration or Alice's authorization contract.

Do not restore or bypass this guard. A replacement must use MemoryGateway,
explicit identity/tenant/dataset scope, and a separately approved disposable
dataset. See docs/memory-gateway-contract.md and docs/a1-local-integration.md.
"""

raise SystemExit(
    "This legacy Cognee smoke check is disabled: it selects Ladybug/LanceDB "
    "and does not pass an explicit Cognee identity. Use the future "
    "MemoryGateway integration check after its security contract is implemented."
)
