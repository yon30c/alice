"""Durable LangGraph runner for Alice background Work."""

from __future__ import annotations

from typing import Any, Callable

from alice.work.langgraph_runtime import _latest_tasks, build_work_graph


def _public_state(state: dict[str, Any], thread_id: str) -> dict[str, object]:
    tasks = _latest_tasks(state.get("task_updates", []))
    return {
        "thread_id": thread_id,
        "tasks": list(tasks.values()),
        "task_count": len(tasks),
        "completed_count": sum(
            item.get("status") == "completed" for item in tasks.values()
        ),
        "blocked_count": sum(
            item.get("status") == "blocked" for item in tasks.values()
        ),
        "error": state.get("error"),
        "final_result": state.get("final_result"),
    }


async def run_langgraph_work(
    *,
    store: Any,
    checkpoint_store: Any,
    claim: Any,
    objective: str,
    planner: Any,
    worker: Any,
    finalizer: Any,
    enqueue_summary: Callable[..., Any],
    clarification: str | None = None,
    max_concurrency: int = 2,
) -> str:
    """Run or resume one durable graph and bridge its state to conversation_work."""
    if not 1 <= max_concurrency <= 4:
        raise ValueError("LangGraph max_concurrency must be between 1 and 4.")

    thread_id = str(claim.request_id)
    config = {
        "configurable": {"thread_id": thread_id},
        "max_concurrency": max_concurrency,
        # A valid 12-task dependency chain exceeds LangGraph's default of 25
        # supersteps because dispatch runs between task executions.
        "recursion_limit": 256,
    }
    graph = build_work_graph(
        planner=planner,
        worker=worker,
        finalizer=finalizer,
        checkpointer=checkpoint_store.saver,
    )

    snapshot = await graph.aget_state(config)
    if snapshot.values:
        state = dict(snapshot.values)
        if state.get("final_result"):
            final_result = str(state["final_result"])
            await store.complete_turn(
                claim,
                final_result,
                work_state_updates={
                    "langgraph": _public_state(state, thread_id),
                    "langgraph_thread_id": thread_id,
                    "langgraph_status": "completed",
                },
            )
            await enqueue_summary(store, claim.conversation_id)
            return final_result
        if snapshot.next:
            invocation_input = None
        elif state.get("error") and clarification and clarification.strip():
            latest = _latest_tasks(state.get("task_updates", []))
            blocked = [
                item for item in latest.values()
                if item.get("status") == "blocked"
            ]
            if not blocked:
                raise RuntimeError(
                    "The previous LangGraph attempt ended blocked without a blocked task."
                )
            resumed_updates = []
            for item in blocked:
                context = str(item.get("context", "")).strip()
                clarification_context = (
                    "\n\nUSER CLARIFICATION:\n" + clarification.strip()
                )
                resumed_updates.append({
                    **item,
                    "status": "pending",
                    "attempts": int(item.get("attempts", 0)) + 1,
                    "context": (context + clarification_context)[-3000:],
                })
            # Re-enter at dispatch: completed work remains checkpointed and only
            # previously blocked tasks become runnable with the user's new input.
            await graph.aupdate_state(
                config,
                {"task_updates": resumed_updates, "error": None},
                as_node="dispatch",
            )
            invocation_input = None
        else:
            raise RuntimeError(
                "The previous LangGraph attempt ended without a final result. "
                "A user clarification is required to resume a blocked graph."
            )
    else:
        invocation_input = {"objective": objective}

    async for state_value in graph.astream(
        invocation_input,
        config=config,
        stream_mode="values",
        # A hard process exit must not outrun an asynchronously persisted
        # checkpoint from a completed task. Sync durability commits each
        # superstep before the graph advances to the next one.
        durability="sync",
    ):
        state = dict(state_value)
        await store.save_work_checkpoint(
            claim,
            state_updates={
                "langgraph": _public_state(state, thread_id),
                "langgraph_thread_id": thread_id,
                "langgraph_status": (
                    "completed" if state.get("final_result")
                    else "blocked" if state.get("error")
                    else "processing"
                ),
            },
        )

    final_result = state.get("final_result")
    if isinstance(final_result, str) and final_result.strip():
        await store.complete_turn(
            claim,
            final_result.strip(),
            work_state_updates={
                "langgraph": _public_state(state, thread_id),
                "langgraph_thread_id": thread_id,
                "langgraph_status": "completed",
            },
        )
        await enqueue_summary(store, claim.conversation_id)
        return final_result.strip()

    error = state.get("error")
    if isinstance(error, str) and error.strip():
        await store.pause_work(
            claim,
            "El trabajo quedó bloqueado y necesita tu intervención:\n\n" + error,
        )
        return error

    raise RuntimeError("LangGraph finished without a final result or blocked reason.")
