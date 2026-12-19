"""LangGraph-owned conversational tool loop backed directly by Ollama.

This module deliberately contains no agent framework adapter. Application code
supplies LangChain-compatible tools; LangGraph owns model/tool routing.
"""
from __future__ import annotations

from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from ollama import AsyncClient


class ConversationState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _ollama_message(message: BaseMessage) -> dict[str, Any]:
    if isinstance(message, SystemMessage):
        role = "system"
    elif isinstance(message, HumanMessage):
        role = "user"
    elif isinstance(message, AIMessage):
        role = "assistant"
    else:
        # ToolMessage is represented by Ollama's tool role.
        role = "tool"
    result: dict[str, Any] = {"role": role, "content": message.content}
    if getattr(message, "tool_call_id", None):
        result["tool_name"] = getattr(message, "name", None)
    if isinstance(message, AIMessage) and message.tool_calls:
        result["tool_calls"] = [
            {
                "type": "function",
                "function": {"name": call["name"], "arguments": call["args"]},
            }
            for call in message.tool_calls
        ]
    return result


def _as_ai_message(response: Any) -> AIMessage:
    message = response.message
    tool_calls = []
    for index, call in enumerate(message.tool_calls or []):
        function = call.function
        arguments = function.arguments or {}
        if isinstance(arguments, str):
            import json
            arguments = json.loads(arguments)
        tool_calls.append(
            {
                "name": function.name,
                "args": arguments,
                "id": f"ollama_call_{uuid4().hex}_{index}",
                "type": "tool_call",
            }
        )
    return AIMessage(content=message.content or "", tool_calls=tool_calls)


def build_conversation_graph(
    *,
    client: AsyncClient,
    model: str,
    tools: list[BaseTool],
    system_prompt: str,
    options: dict[str, Any] | None = None,
    response_format: str | dict[str, Any] | None = None,
):
    """Build a single conversational graph with a native Ollama tool cycle."""
    tool_node = ToolNode(tools) if tools else None
    tool_schemas = [convert_to_openai_tool(tool) for tool in tools]

    async def call_model(state: ConversationState) -> dict[str, list[BaseMessage]]:
        messages: list[BaseMessage] = [
            SystemMessage(content=system_prompt),
            *state["messages"],
        ]
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [_ollama_message(item) for item in messages],
            "options": options or {},
        }
        if tool_schemas:
            kwargs["tools"] = tool_schemas
        if response_format is not None and (
            not tool_schemas
            or any(isinstance(item, ToolMessage) for item in state["messages"])
        ):
            # Keep the initial tool-selection turn unconstrained. Once tools have
            # returned evidence, constrain the worker's final structured output.
            kwargs["format"] = response_format
        response = await client.chat(**kwargs)
        return {"messages": [_as_ai_message(response)]}

    def route_after_model(state: ConversationState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    builder = StateGraph(ConversationState)
    builder.add_node("model", call_model)
    builder.add_edge(START, "model")
    if tool_node is not None:
        builder.add_node("tools", tool_node)
        builder.add_conditional_edges("model", route_after_model, {"tools": "tools", END: END})
        builder.add_edge("tools", "model")
    else:
        builder.add_edge("model", END)
    return builder.compile()
