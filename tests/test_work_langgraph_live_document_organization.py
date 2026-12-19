from __future__ import annotations

import asyncio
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


def test_live_gemma4_organizes_notes_into_documents(
    tmp_path: Path, monkeypatch
) -> None:
    """Real Gemma4 + LangGraph tools organize source notes into verified documents."""
    if os.getenv("ALICE_LIVE_GEMMA4_DOCUMENTS_E2E") != "1":
        pytest.skip(
            "Set ALICE_LIVE_GEMMA4_DOCUMENTS_E2E=1 to run the live document E2E test."
        )

    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario() -> None:
        assert alice_main._ollama_model_is_installed(alice_main.AGENT_MODEL), (
            f"Configured Alice model is not installed: {alice_main.AGENT_MODEL}"
        )

        # Isolate the request workspace so the test cannot touch user files.
        monkeypatch.setenv("HOME", str(tmp_path))
        conversation_id = uuid4()
        request_id = uuid4()
        workspace = (
            tmp_path / ".local" / "share" / "alice" / "workspaces" / str(request_id)
        ).resolve()
        source_dir = workspace / "entrada"
        source_dir.mkdir(parents=True)
        (source_dir / "notas_reunion.txt").write_text(
            "Reunion de coordinacion del equipo de biblioteca.\n"
            "Fecha acordada: 15 de enero.\n"
            "Lugar: Sala Norte.\n"
            "Hora: 9:30.\n"
            "Pendiente: preparar el inventario de libros antes de la reunion.\n",
            encoding="utf-8",
        )
        (source_dir / "notas_operativas.txt").write_text(
            "Rutina de apertura: revisar la recepcion, encender las luces y "
            "comprobar que las salidas esten despejadas.\n"
            "Seguridad: verificar los extintores y reportar cualquier equipo "
            "danado al responsable de operaciones.\n",
            encoding="utf-8",
        )
        (source_dir / "recursos.txt").write_text(
            "Recursos compartidos: catalogo de la biblioteca, formulario de "
            "solicitud de materiales y calendario de actividades.\n"
            "Antes de compartir un documento, comprobar que la version sea "
            "la vigente.\n",
            encoding="utf-8",
        )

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
                    self.checkpoints.append(
                        {"langgraph": work_state_updates.get("langgraph", {})}
                    )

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
                "Organiza las notas de la carpeta entrada en un pequeño paquete "
                "de documentos claro y profesional. Lee los tres archivos originales "
                "y conserva sus datos importantes sin inventar información. Crea "
                "documentos separados y bien redactados para: reuniones, procedimientos "
                "operativos y recursos compartidos. Organiza los documentos en carpetas "
                "con nombres descriptivos y crea un README.md que explique la estructura "
                "y el contenido. Puedes crear copias organizadas; no es necesario borrar "
                "ni modificar los originales. Utiliza las herramientas para leer y crear "
                "los archivos. Verifica leyendo los documentos finales y comprueba que "
                "la información de las notas originales quedó recogida. No escribas código."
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

            created_files = [
                path for path in workspace.rglob("*")
                if path.is_file() and "entrada" not in path.relative_to(workspace).parts
            ]
            markdown_files = [path for path in created_files if path.suffix.lower() == ".md"]

            assert store.paused is None, (
                f"Alice pausó el trabajo:\n{store.paused}"
            )
            assert store.completed == result, (
                f"El resultado no fue persistido como completado:\n{result}"
            )
            assert len(markdown_files) >= 4, (
                "Expected three organized documents plus an index/README; "
                f"found: {[p.relative_to(workspace).as_posix() for p in markdown_files]}"
            )

            combined_content = "\n".join(
                path.read_text(encoding="utf-8") for path in markdown_files
            ).casefold()
            required_facts = (
                "15 de enero",
                "sala norte",
                "9:30",
                "inventario",
                "recepcion",
                "extintores",
                "catalogo",
                "calendario",
            )
            missing_facts = [
                fact for fact in required_facts if fact not in combined_content
            ]
            assert not missing_facts, (
                "Organized documents omitted source facts: " + ", ".join(missing_facts)
            )

            final_state = store.checkpoints[-1]["langgraph"]
            assert final_state["final_result"] == result
            assert final_state["blocked_count"] == 0
            assert all(
                task["status"] in {"completed", "decomposed"}
                for task in final_state["tasks"]
            )

            print("\n========== ALICE / GEMMA4 / DOCUMENT ORGANIZATION ==========")
            print(f"Modelo: {alice_main.AGENT_MODEL}")
            print(
                f"Tareas completadas: "
                f"{final_state['completed_count']}/{final_state['task_count']}"
            )
            print(f"Workspace: {workspace}")
            print("Documentos creados:")
            for path in sorted(markdown_files):
                print(f" - {path.relative_to(workspace).as_posix()}")
            print("\n========== RESULTADO DE ALICE ==========")
            print(result)
        finally:
            delete_thread = getattr(checkpoint_store.saver, "adelete_thread", None)
            if delete_thread is not None:
                await delete_thread(str(request_id))
            await checkpoint_store.close()

    asyncio.run(scenario())
