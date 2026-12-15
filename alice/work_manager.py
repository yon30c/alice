"""Backward-compatible imports for Alice Work output contracts.

The implementation lives in :mod:`alice.work.models`.
"""

from alice.work.models import (
    AgentTurnResult,
    FinalOutput,
    LegacyWorkPhase,
    PhaseOutput,
    PlanOutput,
    PlanPhaseOutput,
    WORK_MAX_PHASES,
    WORK_ROUTING_INSTRUCTIONS,
    WorkGenerationIncomplete,
    WorkGenerationResult,
    WorkPhase,
    WorkRoutingDecision,
)

__all__ = [
    "AgentTurnResult",
    "FinalOutput",
    "LegacyWorkPhase",
    "PhaseOutput",
    "PlanOutput",
    "PlanPhaseOutput",
    "WORK_MAX_PHASES",
    "WORK_ROUTING_INSTRUCTIONS",
    "WorkGenerationIncomplete",
    "WorkGenerationResult",
    "WorkPhase",
    "WorkRoutingDecision",
]
