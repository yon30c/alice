"""Ollama structured-generation callbacks for the LangGraph Work graph.

LangGraph owns planning, execution, dependencies, retries, and persistence.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from uuid import UUID
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError
from ollama import AsyncClient
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from alice.conversation_graph import build_conversation_graph
from alice.tool_trace import start_tool_trace, stop_tool_trace

from alice.work.langgraph_runtime import (
    GraphPlanOutput,
    GraphTask,
    TaskExecution,
)




def build_langgraph_callbacks(
    *,
    client: AsyncClient,
    model: str,
    tools: Sequence[BaseTool],
    inference_gate: Any,
    request_id: UUID,
    generation_timeout: float,
    max_tokens: int,
) -> tuple[
    Callable[[str], Awaitable[Sequence[GraphTask]]],
    Callable[[GraphTask, Mapping[str, Mapping[str, object]]], Awaitable[TaskExecution]],
    Callable[[str, Sequence[Mapping[str, object]]], Awaitable[str]],
]:
    """Create planner, isolated worker, and finalizer callbacks for a work request."""

    async def structured_call(
        prompt: str,
        output_type: type[BaseModel] | type[str],
        *,
        phase_label: str,
        worker_tools: bool = False,
    ) -> tuple[Any, list[dict[str, Any]]]:
        """Run one isolated generation; workers use LangGraph's native ToolNode loop."""
        trace: list[dict[str, Any]] = []
        trace_token = None
        if worker_tools:
            trace, trace_token = start_tool_trace()
        try:
            graph = build_conversation_graph(
                client=client,
                model=model,
                tools=list(tools) if worker_tools else [],
                system_prompt=(
                    "You are a specialist worker inside Alice. Execute only the assigned task. "
                    "Use tools when required. Never invent tool results, files, or verification. "
                    "Return only the requested JSON object after tool execution."
                ),
                options={
                    "temperature": 0 if output_type is not str else 0.2,
                    "num_predict": max_tokens,
                },
                response_format=(
                    output_type.model_json_schema()
                    if output_type is not str
                    else None
                ),
            )
            async with inference_gate.acquire(
                "BACKGROUND",
                request_id=request_id,
                phase_label=phase_label,
            ):
                state = await asyncio.wait_for(
                    graph.ainvoke({"messages": [HumanMessage(content=prompt)]}),
                    timeout=generation_timeout,
                )
            messages = state.get("messages", [])
            content = getattr(messages[-1], "content", "") if messages else ""
            if not isinstance(content, str) or not content.strip():
                raise ValueError(f"LangGraph {phase_label} returned an empty response.")
            if output_type is str:
                return content.strip(), trace
            try:
                payload = json.loads(content)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"LangGraph {phase_label} returned invalid JSON: {error.msg}"
                ) from error
            try:
                return output_type.model_validate(payload), trace
            except ValidationError:
                # Small local repair loop for structured worker output. Gemma may
                # return a completed analysis without the mandatory evidence field.
                # Ask it to repair only the contract; never manufacture evidence.
                if output_type is not TaskExecution:
                    raise
                repair_prompt = (
                    prompt
                    + "\n\nSTRUCTURED OUTPUT REPAIR (attempt 2 of 2): "
                    "Your previous JSON violated the TaskExecution contract. "
                    "Return a corrected JSON object only. If status is completed, "
                    "verification MUST contain at least one concrete evidence item "
                    "grounded in the work you actually described or performed. "
                    "For reasoning-only work, identify the concrete deliverable "
                    "present in your summary and how it addresses the stated "
                    "acceptance criteria. Do not claim tool use, tests, files, or "
                    "external checks that did not occur. If you cannot support "
                    "completion, use blocked or decompose as appropriate."
                )
                async with inference_gate.acquire(
                    "BACKGROUND",
                    request_id=request_id,
                    phase_label=f"{phase_label}:contract_repair",
                ):
                    repaired_state = await asyncio.wait_for(
                        graph.ainvoke({"messages": [HumanMessage(content=repair_prompt)]}),
                        timeout=generation_timeout,
                    )
                repaired_messages = repaired_state.get("messages", [])
                repaired_content = (
                    getattr(repaired_messages[-1], "content", "")
                    if repaired_messages else ""
                )
                if not isinstance(repaired_content, str) or not repaired_content.strip():
                    raise ValueError(
                        f"LangGraph {phase_label} contract repair returned an empty response."
                    )
                try:
                    repaired_payload = json.loads(repaired_content)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"LangGraph {phase_label} contract repair returned invalid JSON: {error.msg}"
                    ) from error
                return output_type.model_validate(repaired_payload), trace
        finally:
            if trace_token is not None:
                stop_tool_trace(trace_token)

    async def planner(objective: str) -> Sequence[GraphTask]:
        prompt = (
            "PLAN THE USER'S COMPLEX WORK. Do not execute tasks.\n"
            f"OBJECTIVE:\n{objective}\n\n"
            "Return GraphPlanOutput with 1 to 12 independent or dependency-linked tasks. "
            "Each task needs a unique short id, title, objective, and observable "
            "acceptance_criteria. Set depends_on only to IDs in this plan. Avoid cycles. "
            "CAPABILITY CLASSIFICATION IS REQUIRED. Set needs_tools=true for every task "
            "that must create, edit, read, inspect, list, search, download, upload, or "
            "otherwise interact with files, applications, services, or external data. "
            "Set it false only for pure reasoning, design, or analysis that needs no tool. "
            "If the objective asks for files or other side effects, do not mark those tasks "
            "as tool-free. Keep artifact-producing tasks small and explicit: name the exact "
            "artifact and the operation required. A parent task marked needs_tools=true "
            "passes that capability to all descendants automatically. Give each task only "
            "the instructions and context it needs. Prefer parallel tasks when genuinely "
            "independent. Keep each task small enough for one specialist; broad tasks "
            "should be decomposed by their worker later. Do not include execution status "
            "or claim any work is complete. Use simple unique IDs such as task_1, task_2."
        )
        output, _ = await structured_call(
            prompt,
            GraphPlanOutput,
            phase_label="langgraph:plan",
        )
        if not isinstance(output, GraphPlanOutput):
            output = GraphPlanOutput.model_validate(output)
        # Do not let a planner silently downgrade an objective that explicitly
        # requires filesystem/tool work. The model still decides decomposition;
        # this deterministic guard only preserves the capability surface.
        objective_text = objective.casefold()
        # Ignore explicitly negated actions ("no crees archivos", "no uses
        # herramientas"). A keyword-only check misclassified this test objective
        # as tool-required even though it explicitly forbids all side effects.
        positive_objective = re.sub(r"\bno\s+\w+\b", "", objective_text)
        explicit_tool_request = bool(re.search(
            r"\b(?:usa|usar|utiliza|utilizar|necesito|requiere|requieren)\s+"
            r"(?:las?\s+)?(?:herramientas?|tools?)\b|"
            r"\b(?:tool-enabled|tool use required)\b",
            positive_objective,
        ))
        file_operation = bool(re.search(
            r"\b(?:crear|crea|escribir|escribe|editar|edita|leer|lee|"
            r"inspeccionar|listar|create|write|edit|read|inspect|list)\b",
            positive_objective,
        ))
        file_context = bool(re.search(
            r"\b(?:archivo|archivos|fichero|ficheros|file|files|workspace|"
            r"filesystem|directorio|carpeta|ruta|inventory\.py|readme\.md)\b",
            positive_objective,
        ))
        explicit_tool_prohibition = bool(re.search(
            r"\bno\s+(?:\w+\s+){0,2}(?:herramientas?|tools?)\b|"
            r"\bsin\s+(?:usar\s+)?(?:herramientas?|tools?)\b",
            objective_text,
        ))
        if explicit_tool_prohibition and not explicit_tool_request:
            # An explicit prohibition is authoritative: a planner must not turn
            # a reasoning-only request into filesystem or external tool work.
            output.tasks = [
                task.model_copy(update={"needs_tools": False})
                for task in output.tasks
            ]
        elif explicit_tool_request or (file_operation and file_context):
            output.tasks = [
                task.model_copy(update={"needs_tools": True})
                for task in output.tasks
            ]
        return output.tasks

    async def worker(
        task: GraphTask,
        dependencies: Mapping[str, Mapping[str, object]],
    ) -> TaskExecution:
        dependency_json = json.dumps(
            dependencies, ensure_ascii=False, separators=(",", ":")
        )
        workspace_task_id = re.sub(r"[^A-Za-z0-9._-]+", "_", task.id).strip("._") or "task"
        prompt = (
            "SPECIALIST WORKER TASK\n"
            f"ID: {task.id}\nTITLE: {task.title}\n"
            f"OBJECTIVE:\n{task.objective}\n"
            f"ACCEPTANCE CRITERIA:\n{task.acceptance_criteria}\n"
            f"TOOL USE REQUIRED: {'yes' if task.needs_tools else 'no'}\n"
            f"INSTRUCTIONS:\n{task.instructions or 'Use your judgment within this task.'}\n"
            f"RELEVANT CONTEXT:\n{task.context or 'No additional context.'}\n"
            "COMPLETED DEPENDENCY RESULTS (JSON):\n"
            f"{dependency_json}\n\n"
            "EXECUTE ONLY THIS TASK, not the overall objective.\n"
            "When TOOL USE REQUIRED is yes, tools are mandatory, not optional. You have "
            "been given the tools needed for this task. Call the appropriate tool to "
            "perform the actual operation; do not merely describe code or pretend that "
            "a file was created. For file tasks, write under "
            f"tasks/{workspace_task_id}/ using a relative path, then read that exact path "
            "and inspect the returned content. You may also use "
            "copy_workspace_file(source_path, destination_path) to organize an existing "
            "workspace document into its final folder without rewriting its contents. "
            "List the workspace files when useful. "
            "Never use absolute paths or write outside your task subdirectory. "
            "If TOOL USE REQUIRED is no, do not claim to have "
            "performed external or filesystem actions.\n"
            "Return exactly one TaskExecution state. The states are mutually exclusive: "
            "completed means the task is finished, verification is non-empty, and children "
            "is empty; blocked means progress is impossible and children is empty; decompose "
            "means the task is not complete and children contains 1 to 12 smaller child briefs. "
            "NEVER combine completed or blocked with children. If more work is needed, choose "
            "decompose, not completed. For a tool-required task, verification must identify "
            "the actual tool operation and its returned evidence; artifacts must contain "
            "real paths returned by the tools. CHILD OUTPUT SCHEMA IS STRICT: every "
            "item in children must be a GraphTask with exactly these fields: id (a unique "
            "short string), title (string), objective (string), acceptance_criteria "
            "(ONE plain string, never an array), depends_on (array of child IDs, usually "
            "empty), needs_tools (boolean), instructions (string), context (string). "
            "Do not put summary inside a child; the parent TaskExecution.summary describes "
            "why it was decomposed. Example child: "
            '{"id":"book_entity","title":"Book entity","objective":"Define the book fields.",'
            '"acceptance_criteria":"A complete field list and constraints are specified.",'
            '"depends_on":[],"needs_tools":false,"instructions":"","context":""}. '
            "Do not omit id or replace acceptance_criteria with a list. Do not add fields "
            "to GraphTask. Children of a tool-required task inherit the required tool "
            "capability. If a required tool is genuinely unavailable or fails, use "
            "status=blocked and explain the exact failure. Never invent actions, tests, "
            "files, tool results, or verification."
        )
        output, tool_trace = await structured_call(
            prompt,
            TaskExecution,
            phase_label=f"langgraph:worker:{task.id}",
            worker_tools=task.needs_tools,
        )
        if not isinstance(output, TaskExecution):
            output = TaskExecution.model_validate(output)
        successful_calls = [
            item for item in tool_trace
            if item.get("status") in {"success", "cache_hit"}
        ]
        written_paths = {
            str(item["workspace_path"])
            for item in successful_calls
            if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
            and isinstance(item.get("workspace_path"), str)
        }
        task_text = " ".join((
            task.title, task.objective, task.acceptance_criteria, task.instructions
        )).casefold()
        requires_workspace_copy = bool(
            re.search(
                r"\\b(?:copy|copied|move|moved|organize|organise|copiar|copia|mover|"
                r"organizar|organiza)\\b",
                task_text,
            )
            and re.search(
                r"\\b(?:file|files|document|documents|folder|folders|directory|"
                r"directories|archivo|archivos|documento|documentos|carpeta|carpetas|"
                r"directorio|directorios)\\b",
                task_text,
            )
        )
        requires_workspace_write = bool(
            re.search(
                r"\b(?:create|write|edit|modify|save|generate|implement|build|develop|"
                r"crear|crea|escribir|escribe|editar|edita|modificar|modifica|guardar|"
                r"guarda|generar|genera|implementar|desarrollar|construir)\b",
                task_text,
            )
            and re.search(
                r"\b(?:file|files|archivo|archivos|fichero|ficheros|"
                r"script|document|documento|readme|module|modulo|code|codigo|código|\.py|\.md)\b",
                task_text,
            )
        )
        missing_required_tool_call = (
            output.status == "completed"
            and task.needs_tools
            and not successful_calls
        )
        missing_required_write = (
            output.status == "completed"
            and (requires_workspace_write or requires_workspace_copy)
            and not written_paths
        )
        if missing_required_tool_call or missing_required_write:
            # A completed narrative is not evidence of an operation. Give the
            # worker one bounded tool-enabled correction pass, preserving the
            # task's actual requested operation instead of assuming every task
            # is a file-write task.
            if requires_workspace_copy:
                correction = (
                    "This task requires organizing existing files. First call "
                    "list_workspace_files to identify the exact source paths. Then call "
                    "copy_workspace_file for every required source/destination pair, "
                    "placing destinations in the requested folders. Do not claim a copy "
                    "occurred without a successful tool result. The orchestrator will "
                    "read back copied files for verification."
                )
            elif requires_workspace_write:
                correction = (
                    "You MUST call write_workspace_file now and provide the complete "
                    "contents for the exact required artifact. Use a relative path "
                    "under your task directory. Do not merely describe or claim a file "
                    "exists. Then call read_workspace_file on that exact path."
                )
            else:
                correction = (
                    "You MUST use the appropriate available tool to perform the exact "
                    "operation required by this task. Do not merely describe the action "
                    "or claim it happened. Use the returned tool result as evidence."
                )
            write_repair_prompt = (
                prompt
                + "\n\nMANDATORY TOOL-EXECUTION CORRECTION (one final attempt): "
                + correction
                + " Return TaskExecution JSON grounded in actual tool results."
            )
            repaired_output, repair_tool_trace = await structured_call(
                write_repair_prompt,
                TaskExecution,
                phase_label=f"langgraph:worker:{task.id}:tool_repair",
                worker_tools=True,
            )
            if not isinstance(repaired_output, TaskExecution):
                repaired_output = TaskExecution.model_validate(repaired_output)
            output = repaired_output
            tool_trace.extend(repair_tool_trace)
            successful_calls = [
                item for item in tool_trace
                if item.get("status") in {"success", "cache_hit"}
            ]
            written_paths = {
                str(item["workspace_path"])
                for item in successful_calls
                if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
                and isinstance(item.get("workspace_path"), str)
            }
            written_artifacts = {
                str(Path(str(item["workspace_root"])) / str(item["workspace_path"]))
                for item in successful_calls
                if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
                and isinstance(item.get("workspace_root"), str)
                and isinstance(item.get("workspace_path"), str)
            }
        if task.needs_tools and output.status == "completed" and not successful_calls:
            return TaskExecution(
                status="blocked",
                summary=(
                    "La tarea requería herramientas, pero no se registró ninguna "
                    "ejecución exitosa tras un intento de corrección. " + output.summary[:800]
                ),
            )
        if task.needs_tools and output.status == "completed":
            # A dependency result is passed to downstream workers as durable
            # evidence. Never publish model-authored artifact paths: only paths
            # returned by successful workspace writes may cross that boundary.
            # The model's artifact list is advisory, not authoritative. Gemma
            # occasionally returns a path with a different name/case even after a
            # real write. Publish only paths observed in successful write calls;
            # never pass model-invented paths to dependent workers.
            missing_files = []
            for item in successful_calls:
                if item.get("name") not in {"write_workspace_file", "copy_workspace_file"}:
                    continue
                root = item.get("workspace_root")
                relative_path = item.get("workspace_path")
                if not isinstance(root, str) or not isinstance(relative_path, str):
                    continue
                if not (Path(root) / relative_path).is_file():
                    missing_files.append(relative_path)
            if missing_files:
                return TaskExecution(
                    status="blocked",
                    summary=(
                        "El registro contiene escrituras cuyo archivo ya no existe "
                        "en el workspace; no se publicarán como resultados de "
                        "dependencia: " + ", ".join(sorted(set(missing_files))[:12])
                    ),
                )
        if output.status == "completed" and requires_workspace_write and not written_paths:
            return TaskExecution(
                status="blocked",
                summary=(
                    "La tarea exige crear o modificar un artefacto, pero no se registró "
                    "ninguna escritura real en el workspace tras un intento de corrección."
                ),
            )
        read_paths = {
            str(item["workspace_path"])
            for item in successful_calls
            if item.get("name") == "read_workspace_file"
            and isinstance(item.get("workspace_path"), str)
        }
        written_artifacts = {
            str(Path(str(item["workspace_root"])) / str(item["workspace_path"]))
            for item in successful_calls
            if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
            and isinstance(item.get("workspace_root"), str)
            and isinstance(item.get("workspace_path"), str)
        }
        if output.status == "completed" and written_paths - read_paths:
            missing_paths = sorted(written_paths - read_paths)
            missing = ", ".join(missing_paths)
            # A successful write without read-back is an incomplete verification,
            # not an immediate terminal block. Give the same worker one focused
            # correction pass with the exact paths it must inspect. The workspace
            # is durable, so this pass can verify the existing files without
            # recreating them or losing the first attempt's tool evidence.
            # Tool selection is model-controlled, but verification itself is an
            # orchestration invariant. Invoke the scoped read tool deterministically,
            # then let the model inspect the actual returned contents.
            read_tool = next(
                (item for item in tools if item.name == "read_workspace_file"),
                None,
            )
            if read_tool is None:
                return TaskExecution(
                    status="blocked",
                    summary="No está disponible la herramienta de lectura del workspace.",
                )
            repair_trace: list[dict[str, Any]] = []
            repair_token = None
            read_results: dict[str, dict[str, Any]] = {}
            try:
                repair_trace, repair_token = start_tool_trace()
                for relative_path in missing_paths:
                    result = await read_tool.ainvoke({"path": relative_path})
                    if not isinstance(result, dict) or result.get("status") != "success":
                        return TaskExecution(
                            status="blocked",
                            summary=(
                                "No se pudo verificar mediante lectura el artefacto "
                                + relative_path
                                + ": "
                                + str(result.get("message", "resultado de lectura inválido"))
                            ),
                        )
                    read_results[relative_path] = result
            finally:
                if repair_token is not None:
                    stop_tool_trace(repair_token)
            tool_trace.extend(repair_trace)
            read_paths.update(
                str(item["workspace_path"])
                for item in repair_trace
                if item.get("name") == "read_workspace_file"
                and item.get("status") == "success"
                and isinstance(item.get("workspace_path"), str)
            )
            inspection_prompt = (
                prompt
                + "\n\nORCHESTRATOR-VERIFIED FILE READ-BACK (actual tool results):\n"
                + json.dumps(read_results, ensure_ascii=False, separators=(",", ":"))
                + "\nInspect these exact contents against the acceptance criteria. "
                "Return TaskExecution JSON. Do not claim tests or runtime behavior "
                "were executed unless they actually were. If a concrete defect exists, "
                "return blocked or decompose with the needed correction."
            )
            inspected_output, _ = await structured_call(
                inspection_prompt,
                TaskExecution,
                phase_label=f"langgraph:worker:{task.id}:verification_inspection",
                worker_tools=False,
            )
            if not isinstance(inspected_output, TaskExecution):
                inspected_output = TaskExecution.model_validate(inspected_output)
            output = inspected_output
            successful_calls = [
                item for item in tool_trace
                if item.get("status") in {"success", "cache_hit"}
            ]
            written_paths = {
                str(item["workspace_path"])
                for item in successful_calls
                if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
                and isinstance(item.get("workspace_path"), str)
            }
            written_artifacts = {
                str(Path(str(item["workspace_root"])) / str(item["workspace_path"]))
                for item in successful_calls
                if item.get("name") in {"write_workspace_file", "copy_workspace_file"}
                and isinstance(item.get("workspace_root"), str)
                and isinstance(item.get("workspace_path"), str)
            }
            if output.status == "completed" and written_paths - read_paths:
                still_missing = ", ".join(sorted(written_paths - read_paths))
                return TaskExecution(
                    status="blocked",
                    summary=(
                        "Se escribieron artefactos, pero no se verificaron mediante "
                        "lectura: " + still_missing
                    ),
                )
        if successful_calls and output.status == "completed":
            evidence = [
                f"ToolNode ejecutó {item.get('name')} "
                f"(status={item.get('status')}, duration_ms={item.get('duration_ms', 0)})."
                for item in successful_calls
            ]
            output = output.model_copy(update={
                "artifacts": (
                    sorted(written_artifacts or written_paths)
                    if written_paths else output.artifacts
                )[:80],
                "verification": [*output.verification, *evidence, *[
                    f"Artefacto {path} escrito y leído de vuelta en el workspace."
                    for path in sorted(written_artifacts or written_paths)
                ]][:80],
            })
        return output

    async def finalizer(
        objective: str,
        results: Sequence[Mapping[str, object]],
    ) -> str:
        compact_results = json.dumps(
            list(results), ensure_ascii=False, separators=(",", ":")
        )
        prompt = (
            "Synthesize the verified results of a completed work graph for Alice's user. "
            "Be direct and truthful. Distinguish completed work from limitations. "
            "Do not claim anything beyond the supplied evidence.\n"
            f"ORIGINAL OBJECTIVE:\n{objective}\n\n"
            f"VERIFIED TASK RESULTS (JSON):\n{compact_results}\n\n"
            "Return a concise, useful final response in natural Spanish unless the "
            "objective clearly requires another language."
        )
        output, _ = await structured_call(
            prompt,
            str,
            phase_label="langgraph:finalize",
        )
        if not isinstance(output, str) or not output.strip():
            raise ValueError("LangGraph finalizer returned an empty response.")
        return output.strip()

    return planner, worker, finalizer
