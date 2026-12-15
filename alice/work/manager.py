"""Execution switch for Alice Work.

Alice Work is intentionally dormant while Alice Normal is the only supported
execution mode. Keep Work implementation and persisted data intact; re-enable
this switch only after its runtime has been isolated behind this module.
"""

# Deliberately not environment-configurable: Work must not start accidentally.
WORK_ENABLED = False
