from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from alice import main as alice_main
from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.workspace_tools import build_workspace_tools


def test_live_gemma4_builds_and_verifies_inventory_files(
    tmp_path: Path, monkeypatch
) -> None:
    """Real Gemma4 + LangGraph workspace tools + PostgreSQL, confined to tmp_path."""
    if os.getenv("ALICE_LIVE_GEMMA4_TOOLS_E2E") != "1":
        pytest.skip("Set ALICE_LIVE_GEMMA4_TOOLS_E2E=1 to run the live tool E2E test.")

    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario() -> None:
        assert alice_main._ollama_model_is_installed(alice_main.AGENT_MODEL), (
            f"Configured Alice model is not installed: {alice_main.AGENT_MODEL}"
        )

        # Workspace tools resolve their root from Path.home(); isolate HOME so
        # this opt-in test cannot touch a real Alice workspace.
        monkeypatch.setenv("HOME", str(tmp_path))
        conversation_id = uuid4()
        request_id = uuid4()
        workspace = (
            tmp_path / ".local" / "share" / "alice" / "workspaces" / str(request_id)
        ).resolve()
        tools = build_workspace_tools(request_id)

        claim = SimpleNamespace(
            conversation_id=conversation_id,
            request_id=request_id,
            user_sequence=1,
        )

        class TestStore:
            def __init__(self) -> None:
                self.checkpoints: list[dict[str, object]] = []
                self.completed: str | None = None
                self.paused: str | None = None

            async def save_work_checkpoint(self, _claim, *, state_updates):
                self.checkpoints.append(state_updates)

            async def complete_turn(
                self, _claim, content: str, *, work_state_updates=None
            ) -> None:
                self.completed = content
                if work_state_updates:
                    self.checkpoints.append({"langgraph": work_state_updates.get("langgraph", {})})

            async def pause_work(self, _claim, content: str) -> None:
                self.paused = content

        store = TestStore()
        checkpoint_store = LangGraphCheckpointStore(database_url)
        await checkpoint_store.open()
        try:
            planner, worker, finalizer = build_langgraph_callbacks(
                client=alice_main._ollama_async_client,
                model=alice_main.AGENT_MODEL,
                tools=tools,
                inference_gate=alice_main._inference_gate,
                request_id=request_id,
                generation_timeout=alice_main.WORK_GENERATION_TIMEOUT_SECONDS,
                max_tokens=alice_main.WORK_PHASE_MAX_TOKENS,
            )
            objective = (
                "Construye un módulo Python funcional para inventario de una librería "
                "dentro del workspace. DEBES usar las herramientas para crear archivos. "
                "Crea inventory.py con una clase Inventory y esta API exacta: "
                "add_book(isbn, title) registra un libro con existencias iniciales en cero; "
                "receive(isbn, quantity) suma unidades; sell(isbn, quantity) resta unidades "
                "y lanza ValueError si no hay existencias suficientes; stock(isbn) debe ser "
                "un método invocable que devuelve las existencias. Guarda los datos en un "
                "atributo privado como _books o _inventory; NUNCA uses stock como nombre "
                "de atributo o diccionario, porque debe ser el método. Ningún atributo de "
                "instancia puede ocultar add_book, receive, sell o stock. "
                "No agregues un parámetro quantity a add_book. "
                "Representa cada libro con un registro privado cuyo campo stock sea un int, "
                "inicializado exactamente en 0. receive debe sumar int(quantity) validado "
                "al stock numérico, nunca concatenar cadenas. "
                "Crea README.md con ejemplos de uso. "
                "Divide el trabajo en tareas pequeñas y marca needs_tools=true en cada "
                "tarea que deba crear o inspeccionar archivos. No uses rutas absolutas."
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

            inventory_paths = list(workspace.rglob("inventory.py"))
            readme_paths = list(workspace.rglob("README.md"))
            assert store.completed == result
            assert store.paused is None
            assert len(inventory_paths) == 1, (
                f"Expected one inventory.py artifact, found: {inventory_paths}"
            )
            assert len(readme_paths) == 1, (
                f"Expected one README.md artifact, found: {readme_paths}"
            )
            module_path = inventory_paths[0]
            readme_path = readme_paths[0]
            assert module_path.is_file()
            assert readme_path.is_file()

            spec = importlib.util.spec_from_file_location("alice_live_inventory", module_path)
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            assert hasattr(module, "Inventory"), "inventory.py has no Inventory class."

            inventory = module.Inventory()
            inventory.add_book("9780000000001", "Libro de prueba")
            inventory.receive("9780000000001", 5)
            assert inventory.stock("9780000000001") == 5
            inventory.sell("9780000000001", 2)
            assert inventory.stock("9780000000001") == 3
            with pytest.raises((ValueError, RuntimeError)):
                inventory.sell("9780000000001", 4)

            final_state = store.checkpoints[-1]["langgraph"]
            assert final_state["final_result"] == result
            assert final_state["blocked_count"] == 0
            assert all(
                task["status"] in {"completed", "decomposed"}
                for task in final_state["tasks"]
            )

            print("\n========== ALICE / GEMMA4 / REAL LANGGRAPH TOOLS ==========")
            print(f"Modelo: {alice_main.AGENT_MODEL}")
            print(f"Tareas completadas: {final_state['completed_count']}/{final_state['task_count']}")
            print(f"Workspace: {workspace}")
            print(f"Archivos: {', '.join(sorted(p.name for p in workspace.iterdir() if p.is_file()))}")
            print("\n========== RESULTADO DE ALICE ==========")
            print(result)
        finally:
            delete_thread = getattr(checkpoint_store.saver, "adelete_thread", None)
            if delete_thread is not None:
                await delete_thread(str(request_id))
            await checkpoint_store.close()

    asyncio.run(scenario())
