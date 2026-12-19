from __future__ import annotations

import unittest

from alice.work.models import PlanOutput, PlanPhaseOutput, PlanSubagentOutput
from alice.work.plan import sanitize_work_plan


class WorkPlanSubagentTests(unittest.TestCase):
    def test_phase_can_have_independent_subagents_with_dependencies(self) -> None:
        plan = PlanOutput(
            phases=[
                PlanPhaseOutput(
                    title="Implement feature",
                    instruction="Implement independent parts",
                    done_when="All specialist results are integrated",
                    needs_tools=True,
                    subagents=[
                        PlanSubagentOutput(
                            id="data",
                            title="Data layer",
                            objective="Implement the data layer",
                            acceptance_criteria="Data layer exposes the required operations",
                            needs_tools=True,
                        ),
                        PlanSubagentOutput(
                            id="api",
                            title="API layer",
                            objective="Implement the API layer",
                            acceptance_criteria="API layer consumes the data layer correctly",
                            depends_on=["data"],
                        ),
                    ],
                ),
                PlanPhaseOutput(
                    title="Verify integration",
                    instruction="Review the integrated result",
                    done_when="The integration review is complete",
                    needs_tools=True,
                    depends_on=[1],
                ),
            ]
        )

        phases = sanitize_work_plan(plan)

        self.assertEqual(len(phases[0].subagents), 2)
        self.assertEqual(phases[0].subagents[0].id, "phase1-data")
        self.assertTrue(phases[0].subagents[0].needs_tools)
        self.assertEqual(phases[0].subagents[1].depends_on, ["phase1-data"])
        self.assertEqual(phases[1].subagents, [])

    def test_phase_without_subagents_remains_valid(self) -> None:
        plan = PlanOutput(
            phases=[
                PlanPhaseOutput(
                    title="Draft",
                    instruction="Draft from supplied context",
                    done_when="Draft is complete",
                    needs_tools=False,
                ),
                PlanPhaseOutput(
                    title="Review",
                    instruction="Review the draft",
                    done_when="Review is complete",
                    needs_tools=False,
                    depends_on=[1],
                ),
            ]
        )

        phases = sanitize_work_plan(plan)

        self.assertTrue(all(not phase.subagents for phase in phases))


if __name__ == "__main__":
    unittest.main()
