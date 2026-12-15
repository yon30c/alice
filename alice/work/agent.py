"""Construction of Alice Work's structured generation agent."""

from __future__ import annotations

from pydantic_ai import Agent


def create_work_agent(model: object) -> Agent:
    """Build the restricted agent used for structured Work generation."""
    return Agent(
        model,
        instructions=(
            "You are Alice's structured work component. Follow the supplied objective and "
            "return only the requested structured output."
        ),
    )
