from __future__ import annotations

import logging
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

from alice.work.manager import decide_persistent_turn
from alice.work.models import WorkRoutingDecision


class _InferenceGate:
    @asynccontextmanager
    async def acquire(self, *_args, **_kwargs):
        yield


class _OutputLimit(Exception):
    pass


class PersistentTurnRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.claim = object()
        self.request_id = uuid4()
        self.gate = _InferenceGate()
        self.logger = logging.getLogger("test.work.routing")

    async def decide(
        self,
        *,
        routing_mode: str = "auto",
        capacity_available: bool = True,
        route_turn: AsyncMock | None = None,
        run_agent_generation: AsyncMock | None = None,
    ):
        route_turn = route_turn or AsyncMock(
            return_value=WorkRoutingDecision(
                reason="Conversación sencilla.",
                mode="normal",
                response="Hola, ¿en qué te ayudo?",
            )
        )
        run_agent_generation = run_agent_generation or AsyncMock(
            return_value="Respuesta generada."
        )
        result = await decide_persistent_turn(
            agent_prompt="Prompt de Alice",
            user_content="Mensaje del usuario",
            request_id=self.request_id,
            claim=self.claim,
            routing_mode=routing_mode,
            capacity_available=capacity_available,
            persona="Alice",
            inference_gate=self.gate,
            route_turn=route_turn,
            run_agent_generation=run_agent_generation,
            output_limit_errors=(_OutputLimit,),
            store_error_type=RuntimeError,
            logger=self.logger,
        )
        return result, route_turn, run_agent_generation

    async def test_auto_normal_returns_router_answer_without_background_work(self) -> None:
        (routing, answer), route, generate = await self.decide()

        self.assertEqual(routing.mode, "normal")
        self.assertEqual(answer, "Hola, ¿en qué te ayudo?")
        route.assert_awaited_once()
        generate.assert_not_awaited()

    async def test_auto_tools_runs_interactive_agent_tools(self) -> None:
        route = AsyncMock(
            return_value=WorkRoutingDecision(
                reason="Necesita una consulta.",
                mode="tools",
            )
        )
        (routing, answer), _, generate = await self.decide(route_turn=route)

        self.assertEqual(routing.mode, "tools")
        self.assertEqual(answer, "Respuesta generada.")
        generate.assert_awaited_once_with(
            "Prompt de Alice",
            self.claim,
            output_type=str,
            request_id=self.request_id,
            interactive_tools_only=True,
        )

    async def test_auto_work_returns_acknowledgement_for_langgraph_handoff(self) -> None:
        route = AsyncMock(
            return_value=WorkRoutingDecision(
                reason="Entregable complejo.",
                mode="work",
                response="Voy a organizar ese trabajo.",
            )
        )
        (routing, answer), _, generate = await self.decide(route_turn=route)

        self.assertEqual(routing.mode, "work")
        self.assertIsNone(answer)
        generate.assert_not_awaited()

    async def test_full_capacity_does_not_start_or_route_background_work(self) -> None:
        (routing, answer), route, generate = await self.decide(
            capacity_available=False
        )

        self.assertEqual(routing.mode, "normal")
        self.assertIsNone(answer)
        route.assert_not_awaited()
        generate.assert_not_awaited()

    async def test_auto_escalates_generation_limit_to_work(self) -> None:
        route = AsyncMock(
            side_effect=[
                WorkRoutingDecision(
                    reason="Respuesta normal.",
                    mode="normal",
                ),
                WorkRoutingDecision(
                    reason="Trabajo demasiado extenso.",
                    mode="work",
                    response="Lo dividiré y continuaré trabajando.",
                ),
            ]
        )
        generate = AsyncMock(side_effect=_OutputLimit("limit"))

        (routing, answer), _, _ = await self.decide(
            route_turn=route,
            run_agent_generation=generate,
        )

        self.assertEqual(routing.mode, "work")
        self.assertIsNone(answer)
        self.assertEqual(route.await_count, 2)
        self.assertTrue(route.await_args_list[1].kwargs["force_work"])


if __name__ == "__main__":
    unittest.main()
