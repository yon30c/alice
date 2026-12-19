from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic_ai import Agent

from alice import main as alice_main
from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.main import ConversationToolContext


def test_live_gemma4_builds_and_verifies_inventory_files(tmp_path: Path) -> None:
    """Real Gemma4 + real PydanticAI file tools + PostgreSQL, confined to tmp_path."""
    if os.getenv("ALICE_LIVE_GEMMA4_TOOLS_E2E") != "1":
        pytest.skip("Set ALICE_LIVE_GEMMA4_TOOLS_E2E=1 to run the live tool E2E test.")

    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario() -> None:
        assert alice_main._ollama_model_is_installed(alice_main.AGENT_MODEL), (
            f"Configured Alice model is not installed: {alice_main.AGENT_MODEL}"
        )

        workspace = (tmp_path / "alice-inventory-workspace").resolve()
        workspace.mkdir(parents=True)
        tool_calls: list[str] = []

        def safe_path(relative_path: str) -> Path:
            candidate = (workspace / relative_path).resolve()
            if candidate != workspace and workspace not in candidate.parents:
                raise ValueError("Path escapes the isolated workspace.")
            if candidate == workspace:
                raise ValueError("A file path is required.")
            return candidate

        def make_agent(needs_tools: bool) -> Agent:
            agent = Agent(
                alice_main._model,
                deps_type=ConversationToolContext,
                instructions=(
                    "You are a specialist software engineer. Work only on the assigned task. "
                    "Use the provided workspace tools to create or inspect real files. "
                    "When writing source code, the content argument must be raw, valid source text "
                    "with real newline characters. Never write escaped JSON representations such "
                    "as literal backslash-n or backslash-quote sequences. Do not stringify or "
                    "JSON-encode source code before passing it to the write tool. Read the file "
                    "back and ensure it is valid Python source. Never claim an artifact exists "
                    "until you have written and read it. Store every stock quantity as a Python int, "
                    "never as a string. receive and sell must reject non-integer or non-positive "
                    "quantities, and arithmetic must always remain integer arithmetic."
                ),
            )
            if needs_tools:
                @agent.tool_plain
                def write_workspace_file(path: str, content: str) -> dict[str, str]:
                    """Write UTF-8 text to a relative path inside the isolated workspace."""
                    target = safe_path(path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                    tool_calls.append("write:" + path)
                    return {"status": "written", "path": path, "bytes": str(target.stat().st_size)}

                @agent.tool_plain
                def read_workspace_file(path: str) -> dict[str, str]:
                    """Read a UTF-8 text file from the isolated workspace."""
                    target = safe_path(path)
                    if not target.is_file():
                        return {"status": "not_found", "path": path}
                    tool_calls.append("read:" + path)
                    return {"status": "read", "path": path, "content": target.read_text(encoding="utf-8")}

                @agent.tool_plain
                def list_workspace_files() -> dict[str, list[str]]:
                    """List files currently present in the isolated workspace."""
                    tool_calls.append("list")
                    return {"files": sorted(
                        path.relative_to(workspace).as_posix()
                        for path in workspace.rglob("*") if path.is_file()
                    )}
            return agent

        conversation_id = uuid4()
        request_id = uuid4()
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

            async def complete_turn(self, _claim, content: str) -> None:
                self.completed = content

            async def pause_work(self, _claim, content: str) -> None:
                self.paused = content

        store = TestStore()
        checkpoint_store = LangGraphCheckpointStore(database_url)
        await checkpoint_store.open()
        try:
            planner, worker, finalizer = build_langgraph_callbacks(
                generate=alice_main._run_agent_generation,
                claim=claim,
                request_id=request_id,
                agent_factory=make_agent,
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
                "No agregues un parámetro quantity a add_book. " "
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

            module_path = workspace / "inventory.py"
            readme_path = workspace / "README.md"
            assert store.completed == result
            assert store.paused is None
            assert module_path.is_file(), "Gemma4 did not create inventory.py."
            assert readme_path.is_file(), "Gemma4 did not create README.md."
            assert tool_calls, "No isolated workspace tool was called."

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

            print("\n========== ALICE / GEMMA4 / REAL FILE TOOLS ==========")
            print(f"Modelo: {alice_main.AGENT_MODEL}")
            print(f"Tareas completadas: {final_state['completed_count']}/{final_state['task_count']}")
            print(f"Llamadas a herramientas: {len(tool_calls)}")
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
