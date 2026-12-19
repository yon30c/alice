from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from alice import main as alice_main
from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work


def test_live_gemma4_executes_langgraph_work_against_postgres_checkpoints():
    """Opt-in live test: real Gemma4 planning/work/finalization, real PG checkpoints.

    No Alice production services or side-effecting tools are invoked. Specialist
    agents receive an empty toolset; the only external state is a unique
    LangGraph thread in the configured test PostgreSQL database.
    Run explicitly with ALICE_LIVE_GEMMA4_E2E=1 and pytest -s.
    """
    if os.getenv("ALICE_LIVE_GEMMA4_E2E") != "1":
        pytest.skip("Set ALICE_LIVE_GEMMA4_E2E=1 to run real local Gemma4 inference.")

    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        assert alice_main._ollama_model_is_installed(alice_main.AGENT_MODEL), (
            f"Configured Alice model is not installed: {alice_main.AGENT_MODEL}"
        )
        conversation_id = uuid4()
        request_id = uuid4()
        objective = (
            "Diseña conceptualmente un pequeño sistema de inventario para una librería. "
            "Esta prueba es exclusivamente de análisis y diseño: no crees archivos, "
            "no subas documentos, no consultes aplicaciones ni servicios externos, "
            "y no solicites herramientas. Todas las tareas deben poder completarse "
            "mediante razonamiento y especificaciones textuales. "
            "Divide el trabajo en tareas independientes cuando tenga sentido. "
            "Define el modelo de libro, las operaciones del catálogo, el control "
            "de existencias y las reglas de validación. Entrega decisiones concretas "
            "y criterios verificables."
        )
        claim = SimpleNamespace(
            conversation_id=conversation_id,
            request_id=request_id,
            user_sequence=1,
        )

        class TestStore:
            def __init__(self):
                self.checkpoints = []
                self.completed = None
                self.paused = None

            async def save_work_checkpoint(self, _claim, *, state_updates):
                self.checkpoints.append(state_updates)

            async def complete_turn(self, _claim, content, *, work_state_updates=None):
                self.completed = content
                if work_state_updates:
                    self.checkpoints.append({"langgraph": work_state_updates.get("langgraph", {})})

            async def pause_work(self, _claim, content):
                self.paused = content

        store = TestStore()
        checkpoint_store = LangGraphCheckpointStore(database_url)
        await checkpoint_store.open()
        try:
            planner, worker, finalizer = build_langgraph_callbacks(
                client=alice_main._ollama_async_client,
                model=alice_main.AGENT_MODEL,
                tools=[],
                inference_gate=alice_main._inference_gate,
                request_id=request_id,
                generation_timeout=alice_main.WORK_GENERATION_TIMEOUT_SECONDS,
                max_tokens=alice_main.WORK_PHASE_MAX_TOKENS,
            )
            result = await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoint_store,
                claim=claim,
                objective=objective,
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=lambda *_args: asyncio.sleep(0),
                max_concurrency=1,
            )
            assert result.strip()
            assert store.completed == result
            assert store.paused is None
            assert store.checkpoints
            final_state = store.checkpoints[-1]["langgraph"]
            assert final_state["final_result"] == result
            assert final_state["completed_count"] >= 1

            print("\n========== ALICE / GEMMA4 ==========")
            print(f"Modelo: {alice_main.AGENT_MODEL}")
            print(f"Tareas registradas: {final_state['task_count']}")
            print(f"Tareas completadas: {final_state['completed_count']}")
            print(f"Thread PostgreSQL: {request_id}")
            print("\n========== RESULTADO DE ALICE ==========")
            print(result)
        finally:
            delete_thread = getattr(checkpoint_store.saver, "adelete_thread", None)
            if delete_thread is not None:
                await delete_thread(str(request_id))
            await checkpoint_store.close()

    asyncio.run(scenario())
