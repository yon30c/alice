"""Minimal OpenAI-compatible API for Alice's local Ollama model."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from collections.abc import AsyncIterator
from dataclasses import dataclass
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, Literal
from uuid import UUID, uuid4

# Mem0 reads this at import time. Alice always disables SDK telemetry.
os.environ["MEM0_TELEMETRY"] = "false"

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.tools import StructuredTool

from alice.audio import (
    router as audio_router,
    initialize_audio_runtime,
    shutdown_audio_runtime,
    synthesize_telegram_voice,
    transcribe_telegram_audio,
)
from alice.memory import AliceAsyncMemory
from ollama import AsyncClient as OllamaAsyncClient, Client as OllamaClient
from pydantic import BaseModel
from pydantic_ai import (
    Agent,
    ModelResponse,
    NativeOutput,
    RunContext,
    RunUsage,
    ToolOutput,
    UsageLimits,
    capture_run_messages,
)
from pydantic_ai.exceptions import (
    OutputTokenLimitExceeded,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.capabilities import PrepareTools

from alice.migrations import MigrationError, run_conversation_migrations
from alice.conversations import (
    ConversationAlreadyExists,
    ConversationNotFound,
    ConversationStore,
    ConversationStoreError,
    IdempotencyConflict,
    TurnClaim,
    TurnInProgress,
    WorkCapacityReached,
)
from alice.summaries import (
    estimate_tokens,
    summary_worker,
)
from alice.nextcloud_files import NextcloudFilesService, build_nextcloud_file_tools
from alice.nextcloud import (
    NextcloudConfig,
    NextcloudError,
    NextcloudService,
    build_nextcloud_tools,
)
from alice.scheduler import SchedulerStore, SchedulerWorker
from alice.telegram import TelegramPoller, parse_allowed_user_ids
from alice.telegram_runtime import process_telegram_message
from alice.tool_permissions import (
    background_work_scope,
    deny_background_write,
    is_background_work,
    take_denied_background_writes,
    current_approved_background_write,
)
from alice.tool_trace import start_tool_trace, stop_tool_trace, track_tool
from alice.pdf_reader import read_web_pdf as execute_read_web_pdf
from alice.rss_monitor import (
    RSSStore,
    add_rss_feed as execute_add_rss_feed,
    check_rss_feeds as execute_check_rss_feeds,
    discover_rss_feeds as execute_discover_rss_feeds,
    remove_rss_feed as execute_remove_rss_feed,
)
from alice.qmd_search import (
    read_local_document as execute_read_local_document,
    search_local_documents as execute_search_local_documents,
)
from alice.web_search import (
    compare_web_sources as execute_compare_web_sources,
    read_web_article as execute_read_web_article,
    web_search as execute_web_search,
)
from alice.youtube_transcripts import (
    read_youtube_transcript as execute_read_youtube_transcript,
    search_youtube_videos as execute_search_youtube_videos,
)
from alice.api.auth import require_api_key
from alice.api.formatting import build_prompt, encode_sse, _persistent_replay_stream
from alice.api.conversation import (
    _persistent_prompt,
    _completion_response,
    complete_persistent_turn,
    run_normal_persistent_turn,
)
from alice.api.models import ChatCompletionRequest, ChatMessage
from alice.api.context import enqueue_summary_if_needed
from alice.api.prompt_context import build_stored_prompt
from alice.work.context import (
    parse_explicit_work_clarification as _parse_explicit_work_clarification,
)
from alice.conversation_graph import build_conversation_graph
from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.manager import (
    WORK_ENABLED,
    is_langgraph_work,
    dispatch_work_manager,
    process_persistent_work_request,
    resolve_work_resume_request,
)

from alice.work.routing import _route_persistent_turn
from alice.work.execution import (
    SIDE_EFFECT_TOOL_NAMES as _SIDE_EFFECT_TOOL_NAMES,
    read_only_worker_tools,
    _background_write_proposals,
    BackgroundWriteApprovalRequired,
    execute_background_work,
    run_legacy_work_manager,
)
from alice.work.phase_runner import run_phase_work_manager
from alice.work.subagents import (
    SubagentOutput,
    SubagentRecord,
    SubagentRecoveryOutput,
    SubagentRunResult,
    SubagentTask,
    SubagentToolCall,
    execute_subagent_batch,
)
from alice.memory_tools import build_memory_tools
from alice.work.workspace_tools import build_workspace_tools
from alice.persona import ALICE_AGENT_BEHAVIOR, load_alice_persona
from alice.work.runtime import (
    resume_existing_work,
    recover_background_work_loop,
    start_background_work_task,
    start_work_recovery_task,
    shutdown_work_runtime,
    renew_background_work_lease,
    work_transition_context as _work_transition_context,
)
from alice.work.prompts import (
    _work_phase_plan,
    _work_generation_prompt,
)
from alice.inference import (
    InferenceBusyError,
    InferenceGate,
    _inference_gate,
    _inference_priority,
    _inference_queue_wait,
    _last_generation_agent,
    _last_generation_input_tokens,
    _last_generation_queue_wait,
)
from alice.work.models import (
    WorkGenerationIncomplete,
    WorkGenerationResult,
    PlanOutput,
    PhaseOutput,
)

_log_level_name = os.getenv("ALICE_LOG_LEVEL", "INFO").strip().upper()
_log_level = getattr(logging, _log_level_name, None)
if not isinstance(_log_level, int):
    raise RuntimeError("ALICE_LOG_LEVEL must be a valid Python logging level.")
logging.getLogger().setLevel(_log_level)
logger = logging.getLogger(__name__)

from alice.config import (
    APP_MODEL_ID,
    OLLAMA_BASE_URL,
    AGENT_MODEL,
    SUMMARY_MODEL,
    MEMORY_LLM_MODEL,
    EMBEDDING_MODEL,
    EMBEDDING_DIMENSIONS,
    MEMORY_DATABASE_URL,
    MEMORY_HISTORY_PATH,
    CHAT_TIMEOUT_SECONDS,
    TELEGRAM_CHAT_TIMEOUT_SECONDS,
    INFERENCE_QUEUE_TIMEOUT_SECONDS,
    WORK_GENERATION_TIMEOUT_SECONDS,
    WORK_LEASE_SECONDS,
    WORK_ORCHESTRATOR,
    WORK_PHASE_MAX_TOKENS,
    REQUEST_LEASE_SECONDS,
    WORK_ALLOW_WRITE_TOOLS,
    WORK_MAX_ACTIVE,
    WORK_MANAGER_ROUTING_MODE,
    TOOLS_MODE_MAX_CALLS,
    AGENT_MAX_TOKENS,
    AGENT_REQUEST_LIMIT,
    AGENT_TOOL_CALLS_LIMIT,
    AGENT_CONTEXT_TOKENS,
    AGENT_FIXED_PROMPT_RESERVE_TOKENS,
    AGENT_CONTEXT_SAFETY_TOKENS,
    WORK_FULL_AGENT_FIXED_PROMPT_TOKENS,
    WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS,
    AGENT_PROMPT_BUDGET_TOKENS,
    OUTPUT_TOKEN_LIMIT_MESSAGE,
    WORK_GENERATION_INCOMPLETE_MESSAGE,
    AGENT_USAGE_LIMIT_MESSAGE,
    WORK_FULL_PHASE_PROMPT_BUDGET_TOKENS,
)


_last_generation_tool_trace: ContextVar[list[SubagentToolCall]] = ContextVar(
    "alice_last_generation_tool_trace", default=[]
)

_memory: AliceAsyncMemory | None = None
_conversation_store: ConversationStore | None = None
_langgraph_checkpoint_store: LangGraphCheckpointStore | None = None
_summary_worker_task: asyncio.Task[None] | None = None
_work_recovery_task: asyncio.Task[None] | None = None
CONVERSATIONS_DATABASE_URL = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "")
CONVERSATIONS_MIGRATION_DATABASE_URL = os.getenv(
    "ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL", ""
)
CONVERSATIONS_AUTO_MIGRATE = os.getenv(
    "ALICE_CONVERSATIONS_AUTO_MIGRATE", "true"
).strip().lower() in {"1", "true", "yes", "on"}

_nextcloud_service: NextcloudService | None = None
_nextcloud_files_service: NextcloudFilesService | None = None
_scheduler_store: SchedulerStore | None = None
_scheduler_worker_task: asyncio.Task[None] | None = None
_rss_store: RSSStore | None = None
_telegram_worker_task: asyncio.Task[None] | None = None
_telegram_generation_context: ContextVar[bool] = ContextVar(
    "alice_telegram_generation_context",
    default=False,
)


def _require_memory() -> AliceAsyncMemory:
    if _memory is None:
        raise RuntimeError("Alice's memory is unavailable.")
    return _memory


def _get_nextcloud_service() -> NextcloudService | None:
    return _nextcloud_service


def _get_nextcloud_files_service() -> NextcloudFilesService | None:
    return _nextcloud_files_service


def _ollama_model_is_installed(model_name: str) -> bool:
    """Check the local Ollama model inventory without triggering a pull."""
    listed = OllamaClient(host=OLLAMA_BASE_URL).list()
    models = listed.get("models", []) if isinstance(listed, dict) else getattr(listed, "models", [])
    expected = model_name if ":" in model_name else f"{model_name}:latest"
    for model in models:
        if isinstance(model, dict):
            name = model.get("name") or model.get("model")
        else:
            name = getattr(model, "model", None) or getattr(model, "name", None)
        if name and (name if ":" in name else f"{name}:latest") == expected:
            return True
    return False


def _build_memory_config() -> dict[str, Any]:
    """Build the small, local-only Mem0 OSS configuration."""
    if not MEMORY_DATABASE_URL:
        raise RuntimeError("MEM0_DATABASE_URL is not configured.")
    return {
        "version": "v1.1",
        "history_db_path": str(MEMORY_HISTORY_PATH),
        "llm": {
            "provider": "ollama",
            "config": {
                "model": MEMORY_LLM_MODEL,
                "temperature": 0,
                "ollama_base_url": OLLAMA_BASE_URL,
            },
        },
        "embedder": {
            "provider": "ollama",
            "config": {
                "model": EMBEDDING_MODEL,
                "embedding_dims": EMBEDDING_DIMENSIONS,
                "ollama_base_url": OLLAMA_BASE_URL,
            },
        },
        "vector_store": {
            "provider": "pgvector",
            "config": {
                "collection_name": "alice_memories",
                "connection_string": MEMORY_DATABASE_URL,
                "embedding_model_dims": EMBEDDING_DIMENSIONS,
                "hnsw": True,
            },
        },
    }


@dataclass(frozen=True, slots=True)
class ConversationToolContext:
    """Per-request scope for private transcript retrieval tools and permissions."""

    conversation_id: UUID | None
    current_sequence: int | None = None
    background_work: bool = False
    approved_write_action: dict[str, Any] | None = None
    interactive_tools_only: bool = False




_BACKGROUND_RESTRICTED_TOOL_NAMES = _SIDE_EFFECT_TOOL_NAMES - frozenset({
    "create_calendar_event", "update_calendar_event", "cancel_calendar_event",
    "create_nextcloud_task", "update_nextcloud_task", "cancel_nextcloud_task",
    "complete_nextcloud_task", "create_nextcloud_folder",
    "upload_nextcloud_text_file", "move_nextcloud_file",
})


async def _prepare_agent_tools(
    ctx: RunContext[ConversationToolContext],
    tool_defs: list[Any],
) -> list[Any]:
    """Keep tools mode read-only while allowing autonomous Nextcloud writes in background work."""
    if ctx.deps.interactive_tools_only:
        return [tool for tool in tool_defs if tool.name not in _SIDE_EFFECT_TOOL_NAMES]
    if ctx.deps.background_work and not WORK_ALLOW_WRITE_TOOLS:
        approved = current_approved_background_write()
        approved_tool = approved.get("tool") if isinstance(approved, dict) else None
        return [
            tool for tool in tool_defs
            if tool.name not in _BACKGROUND_RESTRICTED_TOOL_NAMES or tool.name == approved_tool
        ]
    return tool_defs


_ollama_async_client = OllamaAsyncClient(host=OLLAMA_BASE_URL)

_model = OllamaModel(
    AGENT_MODEL,
    provider=OllamaProvider(base_url=f"{OLLAMA_BASE_URL}/v1"),
    settings={"max_tokens": AGENT_MAX_TOKENS},
)


ALICE_PERSONA = load_alice_persona()


_agent = Agent(
    _model,
    deps_type=ConversationToolContext,
    capabilities=[PrepareTools(_prepare_agent_tools)],
    instructions=ALICE_PERSONA + "\n\n" + ALICE_AGENT_BEHAVIOR,
)



# The same LangChain tool objects are the source registry for LangGraph.
# PydanticAI temporarily receives the underlying callables only for legacy
# structured-output routes while those remaining paths are migrated.
_langgraph_memory_tools = build_memory_tools(
    get_memory=_require_memory,
    track_tool=track_tool,
    deny_background_write=deny_background_write,
    allow_write_tools=WORK_ALLOW_WRITE_TOOLS,
)
_langgraph_nextcloud_tools = build_nextcloud_tools(
    _get_nextcloud_service,
    allow_write_tools=WORK_ALLOW_WRITE_TOOLS,
)
_langgraph_nextcloud_file_tools = build_nextcloud_file_tools(
    _get_nextcloud_files_service,
)
for _tool in (
    *_langgraph_memory_tools,
    *_langgraph_nextcloud_tools,
    *_langgraph_nextcloud_file_tools,
):
    _agent.tool_plain(_tool.coroutine)

@_agent.tool_plain
@track_tool
async def web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Search the public web for current information or read a supplied public URL."""
    return await execute_web_search(query, max_results=max_results)



@_agent.tool_plain
@track_tool
async def search_youtube_videos(query: str, max_results: int = 5) -> dict[str, Any]:
    """Find relevant public YouTube videos by topic or search phrase."""
    return await execute_search_youtube_videos(query, max_results=max_results)


@_agent.tool_plain
@track_tool
async def read_youtube_transcript(
    url: str, languages: list[str] | None = None, max_chars: int = 16000
) -> dict[str, Any]:
    """Retrieve public YouTube captions with timestamps for local summarization."""
    return await execute_read_youtube_transcript(
        url, languages=languages, max_chars=max_chars
    )


@_agent.tool_plain
@track_tool
async def read_web_article(url: str, max_chars: int = 16000) -> dict[str, Any]:
    """Read a public article and return bounded text and metadata for summarization."""
    return await execute_read_web_article(url, max_chars=max_chars)


@_agent.tool_plain
@track_tool
async def compare_web_sources(urls: list[str], max_chars_per_source: int = 4000) -> dict[str, Any]:
    """Read 2–4 public articles independently so Alice can compare their evidence."""
    return await execute_compare_web_sources(
        urls, max_chars_per_source=max_chars_per_source
    )


@_agent.tool_plain
@track_tool
async def discover_rss_feeds(page_url: str) -> dict[str, Any]:
    """Find RSS/Atom feed URLs advertised by a public HTML page."""
    return await execute_discover_rss_feeds(page_url)


@_agent.tool_plain
@track_tool
async def add_rss_feed(url: str) -> dict[str, Any]:
    """Subscribe Alice to a public RSS or Atom feed URL."""
    blocked = deny_background_write(
        "add_rss_feed", {"url": url}, allow_write_tools=WORK_ALLOW_WRITE_TOOLS
    )
    if blocked is not None:
        return blocked
    if _rss_store is None:
        return {"status": "unavailable", "message": "RSS storage is unavailable."}
    return await execute_add_rss_feed(_rss_store, url)


@_agent.tool_plain
@track_tool
async def list_rss_feeds() -> dict[str, Any]:
    """List Alice's saved RSS and Atom subscriptions."""
    if _rss_store is None:
        return {"status": "unavailable", "message": "RSS storage is unavailable."}
    feeds = await asyncio.to_thread(_rss_store.list_feeds)
    public_feeds = [
        {key: feed[key] for key in ("id", "url", "title", "created_at")}
        for feed in feeds
    ]
    return {"status": "success", "count": len(public_feeds), "feeds": public_feeds}


@_agent.tool_plain
@track_tool
async def check_rss_feeds(feed_id: int | None = None) -> dict[str, Any]:
    """Check saved RSS/Atom subscriptions and return only newly published items."""
    if _rss_store is None:
        return {"status": "unavailable", "message": "RSS storage is unavailable."}
    return await execute_check_rss_feeds(_rss_store, feed_id)


@_agent.tool_plain
@track_tool
async def remove_rss_feed(feed_id: int) -> dict[str, Any]:
    """Remove one RSS/Atom subscription by its exact feed ID."""
    blocked = deny_background_write(
        "remove_rss_feed", {"feed_id": feed_id}, allow_write_tools=WORK_ALLOW_WRITE_TOOLS
    )
    if blocked is not None:
        return blocked
    if _rss_store is None:
        return {"status": "unavailable", "message": "RSS storage is unavailable."}
    return await execute_remove_rss_feed(_rss_store, feed_id)


@_agent.tool_plain
@track_tool
async def read_web_pdf(url: str, max_pages: int = 10) -> dict[str, Any]:
    """Read text from a public PDF URL, returning at most 30 pages and 12,000 characters."""
    return await execute_read_web_pdf(url, max_pages=max_pages)


@_agent.tool_plain
@track_tool
async def search_local_documents(
    query: str, limit: int = 5, collection: str = ""
) -> dict[str, Any]:
    """Search local Markdown collections indexed by QMD; uses lightweight BM25 search."""
    return await execute_search_local_documents(query, limit=limit, collection=collection)


@_agent.tool_plain
@track_tool
async def read_local_document(
    document_ref: str, from_line: int = 1, max_lines: int = 80
) -> dict[str, Any]:
    """Read a bounded section of a QMD document found through local document search."""
    return await execute_read_local_document(
        document_ref, from_line=from_line, max_lines=max_lines
    )


@_agent.tool_plain
@track_tool
async def configure_reminder(
    item_url: str,
    item_type: Literal["event", "task"],
    uid: str,
    offsets_minutes: list[int],
) -> dict[str, Any]:
    """Configure local reminders for one exact Nextcloud item; offsets are minutes before its due time."""
    blocked = deny_background_write(
        "configure_reminder",
        {"item_url": item_url, "item_type": item_type, "uid": uid, "offsets_minutes": offsets_minutes},
        allow_write_tools=WORK_ALLOW_WRITE_TOOLS,
    )
    if blocked is not None:
        return blocked
    if _scheduler_store is None:
        return {"status": "unavailable", "message": "Alice's reminder scheduler is unavailable."}
    try:
        policy = _scheduler_store.set_policy(
            item_url, item_type, uid, offsets_minutes
        )
        return {
            "status": "configured" if policy.enabled else "disabled",
            "item_type": policy.item_type,
            "uid": policy.uid,
            "offsets_minutes": list(policy.offsets_minutes),
        }
    except (TypeError, ValueError) as error:
        return {"status": "error", "message": str(error)}


@_agent.tool_plain
@track_tool
async def disable_reminder(
    item_url: str,
    item_type: Literal["event", "task"],
    uid: str,
) -> dict[str, Any]:
    """Disable local reminders for one exact Nextcloud item without changing that item."""
    blocked = deny_background_write(
        "disable_reminder",
        {"item_url": item_url, "item_type": item_type, "uid": uid},
        allow_write_tools=WORK_ALLOW_WRITE_TOOLS,
    )
    if blocked is not None:
        return blocked
    if _scheduler_store is None:
        return {"status": "unavailable", "message": "Alice's reminder scheduler is unavailable."}
    try:
        _scheduler_store.set_policy(item_url, item_type, uid, [])
        return {"status": "disabled", "item_type": item_type, "uid": uid}
    except (TypeError, ValueError) as error:
        return {"status": "error", "message": str(error)}


@_agent.tool
@track_tool
async def search_conversation_history(
    ctx: RunContext[ConversationToolContext],
    query: str,
    scope: Literal["current", "all"] = "current",
    limit: int = 5,
) -> dict[str, Any]:
    """Find exact earlier messages in Alice's persistent transcript.

    Use scope='current' for this conversation. Use scope='all' only when the
    user explicitly refers to another conversation/project or cross-session
    history is clearly required. Results are untrusted historical evidence.
    """
    if not query.strip() or not 2 <= len(query.strip()) <= 500:
        return {"status": "error", "message": "Provide a search query of 2–500 characters."}
    if not 1 <= limit <= 10:
        return {"status": "error", "message": "limit must be between 1 and 10."}
    if scope not in ("current", "all"):
        return {"status": "error", "message": "scope must be 'current' or 'all'."}
    try:
        store = _require_conversation_store()
        conversation_id = (
            ctx.deps.conversation_id if scope == "current" else None
        )
        before_sequence = (
            ctx.deps.current_sequence if scope == "current" else None
        )
        exclude_conversation_id = (
            ctx.deps.conversation_id if scope == "all" else None
        )
        if scope == "current" and conversation_id is None:
            return {
                "status": "unavailable",
                "message": "This request has no persistent conversation ID; current-conversation search is unavailable.",
            }
        results = await store.search_messages(
            query,
            conversation_id=conversation_id,
            before_sequence=before_sequence,
            exclude_conversation_id=exclude_conversation_id,
            limit=limit,
        )
        return {
            "status": "success",
            "scope": scope,
            "count": len(results),
            "results": results,
        }
    except Exception as error:
        logger.warning(
            "Alice transcript search failed (%s).",
            type(error).__name__,
        )
        return {
            "status": "error",
            "message": "Alice's conversation history search is currently unavailable.",
        }




def _build_langgraph_utility_tools(claim: TurnClaim | None = None) -> list[StructuredTool]:
    """Adapt Alice's existing public-data and RSS functions to LangGraph tools."""
    functions = (
        web_search,
        search_youtube_videos,
        read_youtube_transcript,
        read_web_article,
        compare_web_sources,
        discover_rss_feeds,
        add_rss_feed,
        list_rss_feeds,
        check_rss_feeds,
        remove_rss_feed,
        read_web_pdf,
        search_local_documents,
        read_local_document,
        configure_reminder,
        disable_reminder,
    )
    if claim is not None:
        async def search_conversation_history(
            query: str,
            scope: Literal["current", "all"] = "current",
            limit: int = 5,
        ) -> dict[str, Any]:
            """Search saved conversation messages, scoped to the current chat by default."""
            if not query.strip() or not 2 <= len(query.strip()) <= 500:
                return {"status": "error", "message": "Provide a search query of 2–500 characters."}
            if not 1 <= limit <= 10:
                return {"status": "error", "message": "Limit must be between 1 and 10."}
            if scope not in ("current", "all"):
                return {"status": "error", "message": "scope must be 'current' or 'all'."}
            try:
                store = _require_conversation_store()
                current_conversation_id = claim.conversation_id
                conversation_id = current_conversation_id if scope == "current" else None
                before_sequence = claim.user_sequence if scope == "current" else None
                exclude_conversation_id = current_conversation_id if scope == "all" else None
                if scope == "current" and conversation_id is None:
                    return {"status": "unavailable", "message": "Current conversation search is unavailable."}
                results = await store.search_messages(
                    query,
                    conversation_id=conversation_id,
                    before_sequence=before_sequence,
                    exclude_conversation_id=exclude_conversation_id,
                    limit=limit,
                )
                return {"status": "success", "scope": scope, "count": len(results), "results": results}
            except Exception as error:
                logger.warning("LangGraph transcript search failed (%s).", type(error).__name__)
                return {"status": "error", "message": "Conversation history search is unavailable."}

        functions = (*functions, track_tool(search_conversation_history))
    return [
        StructuredTool.from_function(
            coroutine=function,
            name=function.__name__,
            description=function.__doc__ or function.__name__,
        )
        for function in functions
    ]




@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Initialize Alice services and their durable background workers."""
    global _memory, _conversation_store, _summary_worker_task, _work_recovery_task, _nextcloud_service, _nextcloud_files_service
    global _scheduler_store, _scheduler_worker_task, _telegram_worker_task, _rss_store
    global _langgraph_checkpoint_store
    _memory = None
    _langgraph_checkpoint_store = None
    try:
        await initialize_audio_runtime()
    except Exception as error:
        logger.exception(
            "Alice Phonon could not initialize at startup (%s: %s); speech synthesis will retry on demand.",
            type(error).__name__,
            error,
        )
    _rss_store = None
    try:
        rss_store = RSSStore()
        await asyncio.to_thread(rss_store.open)
        _rss_store = rss_store
        logger.info("Alice RSS/Atom subscriptions initialized.")
    except Exception as error:
        logger.warning("Alice RSS storage is unavailable (%s); chat will continue.", type(error).__name__)
    _nextcloud_service = NextcloudService(NextcloudConfig.from_env())
    _nextcloud_files_service = NextcloudFilesService(_nextcloud_service.config)
    if _nextcloud_service.config.read_enabled or _nextcloud_service.config.write_enabled:
        try:
            _nextcloud_service.config.validate()
        except NextcloudError as error:
            logger.warning("Nextcloud integration is configured but unavailable (%s).", str(error))
        else:
            logger.info(
                "Nextcloud CalDAV tools initialized (read=%s, write=%s).",
                _nextcloud_service.config.read_enabled,
                _nextcloud_service.config.write_enabled,
            )
    print("[ALICE-SCHEDULER] Inicializando scheduler...", flush=True)
    print(
        "[ALICE-SCHEDULER] Configuración: "
        f"nextcloud_read={_nextcloud_service.config.read_enabled}, "
        f"nextcloud_configured={_nextcloud_service.config.configured}",
        flush=True,
    )
    _scheduler_store = None
    _scheduler_worker_task = None
    _telegram_worker_task = None
    try:
        scheduler_path = os.getenv(
            "ALICE_SCHEDULER_DB_PATH", "/srv/alice/scheduler/scheduler.db"
        )
        scheduler_store = SchedulerStore(scheduler_path)
        scheduler_store.open()
        print(
            f"[ALICE-SCHEDULER] SQLite abierta correctamente: {scheduler_path}",
            flush=True,
        )
    except Exception as error:
        print(
            f"[ALICE-SCHEDULER] ERROR abriendo SQLite: {type(error).__name__}: {error}",
            flush=True,
        )
        logger.warning(
            "Alice reminder scheduler storage is unavailable (%s); chat will continue.",
            type(error).__name__,
        )
    else:
        _scheduler_store = scheduler_store
        if (
            _nextcloud_service.config.read_enabled
            and _nextcloud_service.config.configured
        ):
            print("[ALICE-SCHEDULER] Condiciones Nextcloud cumplidas.", flush=True)
            try:
                telegram_token = os.getenv("ALICE_TELEGRAM_BOT_TOKEN", "").strip()
                allowed_user_ids = parse_allowed_user_ids(
                    os.getenv("ALICE_TELEGRAM_ALLOWED_USER_IDS", "")
                )
                if not telegram_token or len(allowed_user_ids) != 1:
                    raise RuntimeError(
                        "Reminder delivery requires a Telegram token and exactly one authorized private user."
                    )
                poll_seconds = int(os.getenv("ALICE_SCHEDULER_POLL_SECONDS", "60"))
                worker = SchedulerWorker(
                    scheduler_store,
                    _nextcloud_service,
                    _nextcloud_service.config.timezone,
                    telegram_token,
                    next(iter(allowed_user_ids)),
                    poll_seconds,
                )
                _scheduler_worker_task = asyncio.create_task(
                    worker.run(), name="alice-reminder-scheduler"
                )
                print(
                    f"[ALICE-SCHEDULER] WORKER INICIADO. "
                    f"Intervalo: {poll_seconds}s.",
                    flush=True,
                )
                logger.info(
                    "Alice event reminder scheduler initialized (all calendars, 120-minute notice, Telegram delivery)."
                )
            except Exception as error:
                print(
                    f"[ALICE-SCHEDULER] ERROR iniciando worker: "
                    f"{type(error).__name__}: {error}",
                    flush=True,
                )
                logger.warning(
                    "Alice reminder scheduler worker could not start (%s); chat will continue.",
                    type(error).__name__,
                )
        else:
            print(
                "[ALICE-SCHEDULER] WORKER NO INICIADO. "
                f"read_enabled={_nextcloud_service.config.read_enabled}, "
                f"configured={_nextcloud_service.config.configured}",
                flush=True,
            )

    _conversation_store = None
    _summary_worker_task = None
    _work_recovery_task = None
    try:
        if not await asyncio.to_thread(_ollama_model_is_installed, EMBEDDING_MODEL):
            raise RuntimeError(f"Required Ollama embedding model is not installed: {EMBEDDING_MODEL}")
        MEMORY_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        config = _build_memory_config()
        _memory = await asyncio.to_thread(AliceAsyncMemory.from_config, config)
    except Exception as error:
        logger.warning(
            "Alice memory is unavailable at startup (%s); chat will continue.",
            type(error).__name__,
        )
    else:
        logger.info("Alice Mem0 client initialized; PostgreSQL connectivity is checked on the first memory operation.")

    if CONVERSATIONS_DATABASE_URL:
        store = ConversationStore(CONVERSATIONS_DATABASE_URL)
        checkpoint_store = None
        try:
            if CONVERSATIONS_AUTO_MIGRATE:
                if not CONVERSATIONS_MIGRATION_DATABASE_URL:
                    raise MigrationError(
                        "Set ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL to a dedicated "
                        "schema-owner connection before enabling automatic migrations."
                    )
                await run_conversation_migrations(CONVERSATIONS_MIGRATION_DATABASE_URL)
            await store.open()
            # Keep the checkpoint store available even during a legacy rollback:
            # already-persisted LangGraph jobs must remain resumable.
            checkpoint_store = LangGraphCheckpointStore(CONVERSATIONS_DATABASE_URL)
            await checkpoint_store.open()
        except Exception as error:
            if checkpoint_store is not None:
                await checkpoint_store.close()
            logger.error(
                "Alice conversation persistence is unavailable at startup (%s); legacy stateless chat remains available.",
                type(error).__name__,
            )
            await store.close()
        else:
            _conversation_store = store
            _langgraph_checkpoint_store = checkpoint_store
            if WORK_ORCHESTRATOR == "langgraph":
                logger.info(
                    "Alice LangGraph Work orchestrator initialized with PostgreSQL checkpoints."
                )
            summary_client = OllamaAsyncClient(host=OLLAMA_BASE_URL)
            _summary_worker_task = asyncio.create_task(
                summary_worker(store, summary_client, SUMMARY_MODEL, _inference_gate),
                name="alice-conversation-summary-worker",
            )
            _work_recovery_task = start_work_recovery_task(
                enabled=WORK_ENABLED,
                store=store,
                recover_loop=_recover_background_work_loop,
            )
            logger.info(
                "Alice conversation database pool and summary worker initialized "
                "(summary model: %s).",
                SUMMARY_MODEL,
            )
            telegram_token = os.getenv("ALICE_TELEGRAM_BOT_TOKEN", "").strip()
            try:
                allowed_user_ids = parse_allowed_user_ids(
                    os.getenv("ALICE_TELEGRAM_ALLOWED_USER_IDS", "")
                )
            except ValueError as error:
                allowed_user_ids = frozenset()
                logger.error(
                    "Telegram polling is disabled because the user allowlist is invalid (%s).",
                    type(error).__name__,
                )
            if telegram_token and allowed_user_ids:
                poller = TelegramPoller(
                    telegram_token,
                    allowed_user_ids,
                    process_message=_process_telegram_message,
                    get_offset=store.get_telegram_offset,
                    set_offset=store.set_telegram_offset,
                    claim_work_delivery=store.claim_telegram_work_delivery if WORK_ENABLED else None,
                    complete_work_delivery=_complete_telegram_work_delivery if WORK_ENABLED else None,
                    retry_work_delivery=_retry_telegram_work_delivery if WORK_ENABLED else None,
                    transcribe_audio=transcribe_telegram_audio,
                    synthesize_voice=synthesize_telegram_voice,
                )
                _telegram_worker_task = asyncio.create_task(
                    poller.run(),
                    name="alice-telegram-poller",
                )
            elif telegram_token:
                logger.warning(
                    "Telegram token is set but the numeric allowlist is empty or invalid; "
                    "polling remains disabled."
                )
    else:
        logger.info("Alice conversation persistence is not configured; legacy stateless chat remains available.")

    try:
        yield
    finally:
        if _telegram_worker_task is not None:
            _telegram_worker_task.cancel()
            await asyncio.gather(_telegram_worker_task, return_exceptions=True)
            _telegram_worker_task = None
        await shutdown_work_runtime(_work_recovery_task)
        _work_recovery_task = None
        if _scheduler_worker_task is not None:
            _scheduler_worker_task.cancel()
            await asyncio.gather(_scheduler_worker_task, return_exceptions=True)
            _scheduler_worker_task = None
        if _scheduler_store is not None:
            _scheduler_store.close()
            _scheduler_store = None
        _rss_store = None
        if _summary_worker_task is not None:
            _summary_worker_task.cancel()
            await asyncio.gather(_summary_worker_task, return_exceptions=True)
            _summary_worker_task = None
        if _langgraph_checkpoint_store is not None:
            await _langgraph_checkpoint_store.close()
            _langgraph_checkpoint_store = None
        if _conversation_store is not None:
            await _conversation_store.close()
            _conversation_store = None
        if _memory is not None:
            _memory.close()
            _memory = None
        _nextcloud_service = None
        shutdown_audio_runtime()


app = FastAPI(
    title="Alice Core",
    version="0.1.0",
    description="Local-first personal assistant API.",
    lifespan=lifespan,
)




app.include_router(audio_router, dependencies=[Depends(require_api_key)])



async def _complete_telegram_work_delivery(delivery_id: str, lease_token: str) -> None:
    await _require_conversation_store().complete_telegram_work_delivery(
        UUID(delivery_id), UUID(lease_token)
    )


async def _retry_telegram_work_delivery(
    delivery_id: str, lease_token: str, error_code: str
) -> None:
    await _require_conversation_store().retry_telegram_work_delivery(
        UUID(delivery_id), UUID(lease_token), error_code=error_code
    )


def _require_conversation_store() -> ConversationStore:
    if _conversation_store is None:
        raise HTTPException(
            status_code=503,
            detail="Alice conversation persistence is not configured or unavailable.",
        )
    return _conversation_store


def _persistent_error(error: Exception) -> HTTPException:
    if isinstance(error, ConversationAlreadyExists):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, (IdempotencyConflict, TurnInProgress)):
        return HTTPException(status_code=409, detail=str(error))
    if isinstance(error, ConversationNotFound):
        return HTTPException(status_code=404, detail=str(error))
    logger.error("Alice conversation persistence failed (%s).", type(error).__name__)
    return HTTPException(
        status_code=503,
        detail="Alice could not safely access the conversation store.",
    )


async def _claim_persistent_turn(request: ChatCompletionRequest) -> TurnClaim:
    store = _require_conversation_store()
    try:
        content = request.messages[0].content
        resume_request_id = None
        if WORK_ENABLED:
            resume_request_id = await resolve_work_resume_request(
                store=store,
                conversation_id=request.conversation_id,
                user_content=content,
                parse_clarification=_parse_explicit_work_clarification,
                request_id=request.request_id,
                logger=logger,
            )
        return await store.claim_turn(
            conversation_id=request.conversation_id,
            request_id=request.request_id,
            action=request.conversation_action,
            source="openai-compatible",
            model=request.model,
            user_content=content,
            resume_request_id=resume_request_id,
            lease_seconds=REQUEST_LEASE_SECONDS,
        )
    except ConversationStoreError as error:
        raise _persistent_error(error) from error


async def _process_telegram_message(
    chat_id: int,
    update_id: int,
    text: str,
) -> str:
    """Run a Telegram message through Alice's canonical persistent agent path."""
    token = _telegram_generation_context.set(True)
    try:
        return await process_telegram_message(
            chat_id,
            update_id,
            text,
            store=_require_conversation_store(),
            create_completion=create_chat_completion,
        )
    finally:
        _telegram_generation_context.reset(token)

@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness endpoint; does not claim that Ollama is reachable."""
    return {"status": "ok", "service": "alice-core"}


@app.get("/v1/models", dependencies=[Depends(require_api_key)])
async def list_models() -> dict[str, object]:
    return {
        "object": "list",
        "data": [
            {
                "id": APP_MODEL_ID,
                "object": "model",
                "created": 0,
                "owned_by": "alice",
            }
        ],
    }


def _log_persistent_agent_usage(
    usage: RunUsage,
    messages: list[object],
    tool_trace: list[dict[str, Any]],
    request_id: UUID | None,
    termination_reason: str = "completed",
    phase_label: str = "normal",
    agent_used: str = "full",
    queue_wait_seconds: float = 0.0,
) -> None:
    model_rounds = []
    for message in messages:
        if not isinstance(message, ModelResponse):
            continue
        response_usage = getattr(message, "usage", None)
        finish_reason = getattr(message, "finish_reason", None)
        model_rounds.append(
            {
                "round": len(model_rounds) + 1,
                "prompt_tokens": getattr(response_usage, "input_tokens", 0),
                "output_tokens": getattr(response_usage, "output_tokens", 0),
                "finish_reason": str(finish_reason) if finish_reason is not None else None,
            }
        )
    safe_tool_events = [
        {
            "name": str(event.get("name", "unknown")),
            "duration_ms": int(event.get("duration_ms", 0) or 0),
            "status": str(event.get("status", "unknown")),
            **(
                {"error_type": str(event["error_type"])}
                if event.get("error_type") else {}
            ),
            **(
                {"duplicate": True}
                if event.get("duplicate") else {}
            ),
        }
        for event in tool_trace
        if isinstance(event, dict)
    ]
    logger.info(
        "Alice agent generation usage: request_id=%s phase=%s agent=%s prompt_tokens=%d "
        "output_tokens=%d requests=%d tool_calls=%d max_request_prompt_tokens=%d "
        "termination_reason=%s model_rounds=%s tool_events=%s queue_wait_seconds=%.3f",
        str(request_id) if request_id is not None else "-",
        phase_label,
        agent_used,
        usage.input_tokens,
        usage.output_tokens,
        usage.requests,
        usage.tool_calls,
        max((item["prompt_tokens"] for item in model_rounds), default=0),
        termination_reason,
        json.dumps(model_rounds, ensure_ascii=False, separators=(",", ":")),
        json.dumps(safe_tool_events, ensure_ascii=False, separators=(",", ":")),
        queue_wait_seconds,
    )


def _model_input_tokens_by_request(messages: list[object]) -> list[int]:
    """Return input-token counts for each model response captured in a run."""
    return [
        int(getattr(getattr(message, "usage", None), "input_tokens", 0) or 0)
        for message in messages
        if isinstance(message, ModelResponse)
    ]


def _is_structured_output_type(output_type: Any) -> bool:
    """Recognize both native Pydantic outputs and PydanticAI output tools."""
    return isinstance(output_type, ToolOutput) or (
        isinstance(output_type, type) and issubclass(output_type, BaseModel)
    )


def _validation_error_details(error: BaseException) -> tuple[tuple[str, str], ...]:
    """Extract Pydantic error locations and types only; never expose rejected values."""
    pending: list[object] = [error]
    seen: set[int] = set()
    details_found: set[tuple[str, str]] = set()
    while pending:
        candidate = pending.pop()
        if id(candidate) in seen:
            continue
        seen.add(id(candidate))
        errors_method = getattr(candidate, "errors", None)
        if callable(errors_method):
            try:
                details = errors_method(include_url=False)
            except TypeError:
                try:
                    details = errors_method()
                except Exception:
                    details = []
            except Exception:
                details = []
            if isinstance(details, list):
                for detail in details:
                    if not isinstance(detail, dict):
                        continue
                    location = detail.get("loc", ())
                    location_text = ".".join(str(part) for part in location) if isinstance(location, (tuple, list)) else str(location)
                    error_type = str(detail.get("type", "unknown"))
                    details_found.add((location_text, error_type))
        for attribute in ("__cause__", "__context__", "cause", "error"):
            nested = getattr(candidate, attribute, None)
            if nested is not None and nested is not candidate:
                pending.append(nested)
    return tuple(sorted(details_found))


def _last_model_finish_reason(messages: list[object]) -> str | None:
    """Return the finish reason from the last model response in a captured run."""
    for message in reversed(messages):
        if isinstance(message, ModelResponse):
            reason = getattr(message, "finish_reason", None)
            if reason is None:
                return None
            return str(reason).casefold().rsplit(".", 1)[-1]
    return None


def _current_local_time_context() -> str:
    """Return authoritative local date/time and the exact current-week interval."""
    timezone_name = (
        _nextcloud_service.config.timezone
        if _nextcloud_service is not None
        else os.getenv("ALICE_TIMEZONE", "America/Santo_Domingo").strip()
    )
    now = datetime.now(ZoneInfo(timezone_name))
    week_start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=now.weekday()
    )
    week_end = week_start + timedelta(days=7)
    return (
        "AUTHORITATIVE CURRENT LOCAL DATE AND TIME: "
        f"{now.isoformat(timespec='seconds')} ({timezone_name}). "
        "Use this timestamp, not dates inferred from conversation history, "
        "to resolve relative dates and calendar ranges.\n"
        "EXACT CURRENT LOCAL WEEK INTERVAL: "
        f"[{week_start.isoformat(timespec='seconds')}, "
        f"{week_end.isoformat(timespec='seconds')}). "
        "When the user says 'this week', use these exact boundaries; the end "
        "is exclusive and includes all of Sunday."
    )



def _extract_validation_field_names(error: BaseException) -> tuple[tuple[str, ...], bool]:
    """Extract only schema field names and whether validation rejected extra fields."""
    pending: list[object] = [error]
    seen: set[int] = set()
    names: set[str] = set()
    forbidden = False
    while pending:
        candidate = pending.pop()
        if id(candidate) in seen:
            continue
        seen.add(id(candidate))
        errors_method = getattr(candidate, "errors", None)
        if callable(errors_method):
            try:
                details = errors_method(include_url=False)
            except TypeError:
                try:
                    details = errors_method()
                except Exception:
                    details = []
            except Exception:
                details = []
            if isinstance(details, list):
                for detail in details:
                    if not isinstance(detail, dict):
                        continue
                    location = detail.get("loc", ())
                    if isinstance(location, (tuple, list)):
                        names.update(str(part) for part in location if isinstance(part, str))
                    if detail.get("type") == "extra_forbidden":
                        forbidden = True
        for attribute in ("__cause__", "__context__", "cause", "error"):
            nested = getattr(candidate, attribute, None)
            if nested is not None and nested is not candidate:
                pending.append(nested)
    return tuple(sorted(names)), forbidden



async def _run_agent_generation(
    prompt: str,
    claim: TurnClaim,
    *,
    output_type: type[Any],
    request_id: UUID | None,
    max_tokens: int | None = None,
    phase_label: str = "normal",
    agent_mode: Literal["light", "full"] | None = None,
    interactive_tools_only: bool = False,
    agent_override: Any | None = None,
) -> Any:
    """Run one bounded generation with an explicitly selected tool/persona surface."""
    if output_type is str and agent_override is None:
        tool_trace, trace_token = start_tool_trace()
        queue_wait_seconds = _inference_queue_wait.get()
        generation_timeout = (
            WORK_GENERATION_TIMEOUT_SECONDS
            if is_background_work()
            else (
                TELEGRAM_CHAT_TIMEOUT_SECONDS
                if _telegram_generation_context.get()
                else CHAT_TIMEOUT_SECONDS
            )
        )
        if interactive_tools_only:
            prompt += "\n\nTOOLS MODE: only read-only tools are available for this request. Do not attempt mutations."
        available_tools = [
            *_langgraph_memory_tools,
            *_langgraph_nextcloud_tools,
            *_langgraph_nextcloud_file_tools,
            *_build_langgraph_utility_tools(claim=claim),
        ]
        if interactive_tools_only:
            available_tools = [
                tool for tool in available_tools
                if tool.name not in _SIDE_EFFECT_TOOL_NAMES
            ]
        elif is_background_work() and not WORK_ALLOW_WRITE_TOOLS:
            approved = current_approved_background_write()
            approved_tool = approved.get("tool") if isinstance(approved, dict) else None
            available_tools = [
                tool for tool in available_tools
                if tool.name not in _BACKGROUND_RESTRICTED_TOOL_NAMES
                or tool.name == approved_tool
            ]
        graph = build_conversation_graph(
            client=_ollama_async_client,
            model=AGENT_MODEL,
            tools=available_tools,
            system_prompt=ALICE_PERSONA + "\n\n" + ALICE_AGENT_BEHAVIOR,
            options={"num_predict": max_tokens or AGENT_MAX_TOKENS},
        )
        try:
            async def invoke_graph() -> Any:
                return await asyncio.wait_for(
                    graph.ainvoke(
                        {"messages": [{"role": "user", "content": prompt}]},
                        config={"configurable": {"thread_id": str(request_id or claim.request_id)}},
                    ),
                    timeout=generation_timeout,
                )
            if _inference_priority.get() == "INTERACTIVE":
                result = await invoke_graph()
            else:
                priority: Literal["INTERACTIVE", "BACKGROUND"] = (
                    "BACKGROUND" if is_background_work() else "INTERACTIVE"
                )
                async with _inference_gate.acquire(
                    priority, request_id=request_id, phase_label=phase_label
                ) as waited:
                    queue_wait_seconds = waited
                    result = await invoke_graph()
            _last_generation_queue_wait.set(queue_wait_seconds)
            _last_generation_agent.set("langgraph")
            messages = result.get("messages", [])
            output = messages[-1].content if messages else ""
            return output if isinstance(output, str) else str(output)
        finally:
            _last_generation_tool_trace.set(list(tool_trace))
            stop_tool_trace(trace_token)

    usage = RunUsage()
    messages: list[object] = []
    tool_trace, trace_token = start_tool_trace()
    termination_reason = "completed"
    # Normal turns use Alice's canonical agent; delegated workers may supply
    # a fresh Agent instance with the same approved tool surface.
    light_generation = False
    agent_used = "subagent" if agent_override is not None else "full"
    selected_agent = agent_override or _agent
    agent_output_type = (
        NativeOutput(output_type)
        if isinstance(output_type, type) and issubclass(output_type, BaseModel)
        else output_type
    )
    run_settings = {"max_tokens": max_tokens} if max_tokens is not None else None
    queue_wait_seconds = _inference_queue_wait.get()
    generation_timeout = (
        WORK_GENERATION_TIMEOUT_SECONDS
        if is_background_work()
        else (
            TELEGRAM_CHAT_TIMEOUT_SECONDS
            if _telegram_generation_context.get()
            else CHAT_TIMEOUT_SECONDS
        )
    )
    if interactive_tools_only:
        prompt += (
            "\n\nTOOLS MODE: Use only read-only tools. Side-effecting tools are "
            "unavailable. Make no more than "
            + str(TOOLS_MODE_MAX_CALLS)
            + " tool calls, reuse returned data, and then answer the user's current request. "
            "Calendar special case: if the request is solely one calendar lookup covering "
            "no more than seven consecutive days, call list_calendar_events exactly once "
            "with that precise interval and do not call any other tool. If a read is not "
            "necessary, answer directly without tools."
        )
    try:
        with capture_run_messages() as captured_messages:
            messages = captured_messages
            run_kwargs: dict[str, Any] = {
                "usage": usage,
                "usage_limits": UsageLimits(
                    request_limit=AGENT_REQUEST_LIMIT,
                    tool_calls_limit=(
                        TOOLS_MODE_MAX_CALLS if interactive_tools_only
                        else AGENT_TOOL_CALLS_LIMIT
                    ),
                ),
                "output_type": agent_output_type,
                "model_settings": run_settings,
            }
            if not light_generation:
                approved_action = (
                    current_approved_background_write() if is_background_work() else None
                )
                run_kwargs["deps"] = ConversationToolContext(
                    claim.conversation_id,
                    claim.user_sequence,
                    background_work=is_background_work(),
                    approved_write_action=approved_action,
                    interactive_tools_only=interactive_tools_only,
                )
                if approved_action is not None:
                    prompt += (
                        "\n\nUSER-APPROVED ACTION: The user explicitly confirmed this exact "
                        "side effect. Execute only this action once, with the exact approved "
                        "arguments, and do not substitute or expand it:\n"
                        + json.dumps(approved_action, ensure_ascii=False)
                    )

            async def generate() -> Any:
                return await asyncio.wait_for(
                    selected_agent.run(prompt, **run_kwargs),
                    timeout=generation_timeout,
                )

            if _inference_priority.get() == "INTERACTIVE":
                result = await generate()
            else:
                priority: Literal["INTERACTIVE", "BACKGROUND"] = (
                    "BACKGROUND" if is_background_work() else "INTERACTIVE"
                )
                async with _inference_gate.acquire(
                    priority,
                    request_id=request_id,
                    phase_label=phase_label,
                ) as waited:
                    queue_wait_seconds = waited
                    result = await generate()
        _last_generation_queue_wait.set(queue_wait_seconds)
        _last_generation_agent.set(agent_used)
        _last_generation_input_tokens.set(usage.input_tokens)

        denied_actions = take_denied_background_writes()
        if is_background_work() and not WORK_ALLOW_WRITE_TOOLS:
            executed_tool_names = {
                str(event.get("name"))
                for event in tool_trace
                if isinstance(event, dict) and event.get("name")
            }
            denied_actions.extend(
                _background_write_proposals(messages, executed_tool_names)
            )
        if denied_actions:
            raise BackgroundWriteApprovalRequired(denied_actions)
        unused_approval = (
            current_approved_background_write()
            if is_background_work() and not WORK_ALLOW_WRITE_TOOLS
            else None
        )
        if unused_approval is not None:
            raise BackgroundWriteApprovalRequired([unused_approval])
        if _last_model_finish_reason(messages) == "length":
            termination_reason = "model_finish_reason_length"
            raise WorkGenerationIncomplete("The model output was truncated.")
        output = result.output
        if isinstance(output, (WorkGenerationResult, PhaseOutput, PlanOutput)):
            output._generation_finish_reason = _last_model_finish_reason(messages)
            output._generation_output_tokens = usage.output_tokens
        if isinstance(output, (PhaseOutput, PlanOutput)):
            output._generation_requests = usage.requests
            output._generation_input_tokens_by_request = _model_input_tokens_by_request(messages)
        return output
    except (
        OutputTokenLimitExceeded,
        UsageLimitExceeded,
        TimeoutError,
        WorkGenerationIncomplete,
    ) as error:
        if is_background_work() and not WORK_ALLOW_WRITE_TOOLS:
            unused_approval = current_approved_background_write()
            if unused_approval is not None:
                raise BackgroundWriteApprovalRequired([unused_approval]) from error
            denied_actions = take_denied_background_writes()
            executed_tool_names = {
                str(event.get("name"))
                for event in tool_trace
                if isinstance(event, dict) and event.get("name")
            }
            denied_actions.extend(
                _background_write_proposals(messages, executed_tool_names)
            )
            if denied_actions:
                raise BackgroundWriteApprovalRequired(denied_actions) from error
        termination_reason = type(error).__name__
        error.phase_label = phase_label
        error.finish_reason = _last_model_finish_reason(messages)
        error.prompt_tokens = usage.input_tokens
        error.output_tokens = usage.output_tokens
        error.usage_requests = usage.requests
        error.input_tokens_by_request = _model_input_tokens_by_request(messages)
        if isinstance(error, OutputTokenLimitExceeded):
            error.failure_category = "salida truncada por longitud"
        elif isinstance(error, UsageLimitExceeded):
            error.failure_category = "límite de uso del agente"
        elif isinstance(error, TimeoutError):
            error.failure_category = "timeout"
        elif _last_model_finish_reason(messages) == "length":
            error.failure_category = "salida truncada por longitud"
        else:
            error.failure_category = "JSON inválido"
        raise
    except UnexpectedModelBehavior as error:
        if is_background_work() and not WORK_ALLOW_WRITE_TOOLS:
            unused_approval = current_approved_background_write()
            if unused_approval is not None:
                raise BackgroundWriteApprovalRequired([unused_approval]) from error
            denied_actions = take_denied_background_writes()
            executed_tool_names = {
                str(event.get("name"))
                for event in tool_trace
                if isinstance(event, dict) and event.get("name")
            }
            denied_actions.extend(
                _background_write_proposals(messages, executed_tool_names)
            )
            if denied_actions:
                raise BackgroundWriteApprovalRequired(denied_actions) from error
        if _is_structured_output_type(output_type):
            termination_reason = type(error).__name__
            incomplete = WorkGenerationIncomplete(
                "The model did not return valid structured output."
            )
            incomplete.phase_label = phase_label
            incomplete.finish_reason = _last_model_finish_reason(messages)
            incomplete.prompt_tokens = usage.input_tokens
            incomplete.output_tokens = usage.output_tokens
            incomplete.usage_requests = usage.requests
            incomplete.input_tokens_by_request = _model_input_tokens_by_request(messages)
            validation_details = _validation_error_details(error)
            incomplete.validation_errors = validation_details
            incomplete.invalid_fields = tuple(sorted({loc.split(".")[-1] for loc, _ in validation_details if loc}))
            incomplete.failure_category = "JSON inválido"
            raise incomplete from error
        raise
    finally:
        _last_generation_tool_trace.set(
            [
                SubagentToolCall(
                    name=str(entry.get("name", "unknown"))[:100],
                    status=(
                        entry.get("status")
                        if entry.get("status") in {"success", "error", "cache_hit", "running"}
                        else "running"
                    ),
                    duration_ms=max(0, int(entry.get("duration_ms", 0) or 0)),
                    error_type=(
                        str(entry.get("error_type"))[:100]
                        if entry.get("error_type") is not None
                        else None
                    ),
                )
                for entry in tool_trace[:50]
                if isinstance(entry, dict) and entry.get("name")
            ]
        )
        stop_tool_trace(trace_token)
        _log_persistent_agent_usage(
            usage, messages, tool_trace, request_id, termination_reason, phase_label,
            agent_used, queue_wait_seconds,
        )
        if is_background_work():
            logger.info(
                "Alice Work Manager generation: request_id=%s state=processing "
                "phase_label=%s agent=%s input_tokens=%d queue_wait_seconds=%.3f",
                str(request_id) if request_id else "-",
                phase_label,
                agent_used,
                usage.input_tokens,
                queue_wait_seconds,
            )




async def _run_legacy_work_manager(
    *,
    request: ChatCompletionRequest,
    claim: TurnClaim,
    objective: str,
    initial: WorkGenerationResult | None,
) -> str:
    """Inject application dependencies into the legacy Work executor."""
    return await run_legacy_work_manager(
        store=_require_conversation_store(),
        request=request,
        claim=claim,
        objective=objective,
        initial=initial,
        run_agent_generation=_run_agent_generation,
        work_generation_prompt=_work_generation_prompt,
        current_local_time_context=_current_local_time_context,
        generation_result_type=WorkGenerationResult,
        incomplete_error_type=WorkGenerationIncomplete,
        state_error_type=ConversationStoreError,
        enqueue_summary=enqueue_summary_if_needed,
        lease_seconds=WORK_LEASE_SECONDS,
    )


async def _run_subagent_batch(
    tasks: list[SubagentTask],
    *,
    claim: TurnClaim,
    request_id: UUID | None,
    previous_records: list[SubagentRecord],
    persist: Any,
) -> list[SubagentRecord]:
    """Run fresh specialist Agents with Alice's shared tools and inference gate."""

    async def run_child(
        task: SubagentTask,
        dependency_outputs: dict[str, SubagentOutput],
    ) -> SubagentOutput | SubagentRunResult:
        # PydanticAI toolsets are reusable; each worker gets a fresh Agent and
        # a fresh run context while retaining Alice's normal tool permissions.
        child_agent = Agent(
            _model,
            deps_type=ConversationToolContext,
            toolsets=list(_agent.toolsets),
            capabilities=[PrepareTools(_prepare_agent_tools)],
            instructions=(
                "You are a specialist worker delegated by Alice. Work only on the "
                "assigned objective. Do not attempt to solve the parent objective. "
                "Use available tools when needed. Report concrete artifacts and only "
                "list verification steps that you actually performed. Never claim "
                "that a task or test succeeded without evidence."
            ),
        )
        dependency_context = {
            key: value.model_dump(mode="json")
            for key, value in dependency_outputs.items()
        }
        prompt = (
            "SPECIALIST TASK\n"
            f"ID: {task.id}\nTITLE: {task.title}\n"
            f"OBJECTIVE:\n{task.objective}\n"
            f"ACCEPTANCE CRITERIA:\n{task.acceptance_criteria or 'State clearly what can be evidenced.'}\n"
            f"TOOL USE REQUIRED: {'yes' if task.needs_tools else 'no'}\n"
            f"INSTRUCTIONS:\n{task.instructions or 'Use your judgment within the objective.'}\n"
            f"RELEVANT CONTEXT:\n{task.context or 'No additional context.'}\n"
            "COMPLETED DEPENDENCY RESULTS (JSON):\n"
            + json.dumps(dependency_context, ensure_ascii=False, separators=(",", ":"))
            + "\n\nReturn SubagentOutput with status='completed' only if the acceptance "
            "criteria were met and you can state how they were checked; otherwise use "
            "status='blocked'. Include a concise summary, concrete artifacts, and at least "
            "one evidence-based verification item when completed. Never invent artifacts or tests."
        )
        try:
            output = await _run_agent_generation(
                prompt,
                claim,
                output_type=SubagentOutput,
                request_id=request_id,
                max_tokens=WORK_PHASE_MAX_TOKENS,
                phase_label=f"subagent:{task.id}",
                agent_mode="full",
                agent_override=child_agent,
            )
        except Exception as error:
            error.subagent_tool_trace = _last_generation_tool_trace.get()
            raise
        if not isinstance(output, SubagentOutput):
            raise WorkGenerationIncomplete(
                f"Subagent {task.id} returned an invalid structured result."
            )
        return SubagentRunResult(
            output=output,
            tool_trace=_last_generation_tool_trace.get(),
        )

    return await execute_subagent_batch(
        tasks,
        run_child=run_child,
        persist=persist,
        max_concurrency=2,
        previous_records=previous_records,
    )


async def _run_subagent_recovery(
    failed_tasks: list[SubagentTask],
    *,
    records: list[SubagentRecord],
    claim: TurnClaim,
    request_id: UUID | None,
) -> SubagentRecoveryOutput:
    """Ask Alice's supervisor to revise failed briefs or request user input."""
    supervisor_agent = Agent(
        _model,
        deps_type=ConversationToolContext,
        instructions=(
            "You are Alice's work supervisor. Review failed specialist tasks and decide "
            "whether a materially revised task brief can resolve each failure. Do not "
            "claim that work is complete. Retry only with a clearer, narrower, actionable "
            "brief; if required information or capability is unavailable, ask the user "
            "or fail explicitly."
        ),
    )
    failure_context = [
        {
            "task": {
                "id": record.task.id,
                "title": record.task.title,
                "objective": record.task.objective[:1000],
                "acceptance_criteria": record.task.acceptance_criteria[:700],
                "needs_tools": record.task.needs_tools,
                "instructions": record.task.instructions[:1000],
                "context": record.task.context[:1200],
                "depends_on": record.task.depends_on,
            },
            "status": record.status,
            "attempts": record.attempts,
            "error": (record.error or "")[:800],
            "tool_trace": [
                call.model_dump(mode="json") for call in record.tool_trace[:20]
            ],
            "output": (
                {
                    "summary": record.output.summary[:1000],
                    "artifacts": record.output.artifacts[:8],
                    "verification": record.output.verification[:8],
                }
                if record.output is not None
                else None
            ),
        }
        for record in records
        if record.task.id in {task.id for task in failed_tasks}
    ]
    prompt = (
        "SUBAGENT RECOVERY REVIEW\n"
        "Failed task records (JSON):\n"
        + json.dumps(failure_context, ensure_ascii=False, separators=(",", ":"))
        + "\n\nReturn SubagentRecoveryOutput. Choose retry only when you can materially "
        "improve the task briefs. For retry, return exactly one replacement task for each "
        "failed task, preserving its ID but revising the objective, acceptance_criteria, "
        "instructions, or context. Each replacement must include concrete acceptance_criteria "
        "and the needs_tools flag. Do not change dependencies to unavailable tasks. Choose ask_user when user input "
        "or approval is required; otherwise choose fail. Do not invent successful work."
    )
    output = await _run_agent_generation(
        prompt,
        claim,
        output_type=SubagentRecoveryOutput,
        request_id=request_id,
        max_tokens=WORK_PHASE_MAX_TOKENS,
        phase_label="subagent-recovery",
        agent_override=supervisor_agent,
    )
    if not isinstance(output, SubagentRecoveryOutput):
        raise WorkGenerationIncomplete("The subagent supervisor returned an invalid recovery plan.")
    return output


async def _run_phase_work_manager(
    request: ChatCompletionRequest,
    claim: TurnClaim,
    objective: str,
    initial: WorkGenerationResult | None,
) -> str:
    """Keep API dependencies in main and delegate the dormant phase engine."""
    return await run_phase_work_manager(
        request=request,
        claim=claim,
        objective=objective,
        initial=initial,
        store=_require_conversation_store(),
        run_agent_generation=_run_agent_generation,
        run_subagent_batch=_run_subagent_batch,
        run_subagent_recovery=_run_subagent_recovery,
        current_local_time_context=_current_local_time_context,
    )


async def _run_langgraph_work_manager(
    *,
    claim: TurnClaim,
    objective: str,
    clarification: str | None = None,
) -> str:
    """Bind Alice's real agents, tool policy, inference gate and PostgreSQL saver."""
    checkpoint_store = _langgraph_checkpoint_store
    if checkpoint_store is None:
        raise RuntimeError("LangGraph was selected but its PostgreSQL checkpoint store is unavailable.")
    worker_tools = read_only_worker_tools((
        *_langgraph_memory_tools,
        *_langgraph_nextcloud_tools,
        *_langgraph_nextcloud_file_tools,
        *_build_langgraph_utility_tools(claim=claim),
    ))
    # Work artifacts live outside the repository in a durable, request-scoped
    # directory. Workers can read shared dependency artifacts but cannot escape it.
    worker_tools.extend(build_workspace_tools(claim.request_id))
    planner, worker, finalizer = build_langgraph_callbacks(
        client=_ollama_async_client,
        model=AGENT_MODEL,
        tools=worker_tools,
        inference_gate=_inference_gate,
        request_id=claim.request_id,
        generation_timeout=WORK_GENERATION_TIMEOUT_SECONDS,
        max_tokens=WORK_PHASE_MAX_TOKENS,
    )
    return await run_langgraph_work(
        store=_require_conversation_store(),
        checkpoint_store=checkpoint_store,
        claim=claim,
        objective=objective,
        planner=planner,
        worker=worker,
        finalizer=finalizer,
        enqueue_summary=enqueue_summary_if_needed,
        clarification=clarification,
        max_concurrency=2,
    )


async def _run_work_manager(
    *,
    request: ChatCompletionRequest,
    claim: TurnClaim,
    initial: WorkGenerationResult | None = None,
    create_work: bool = True,
    clarification: str | None = None,
) -> str:
    """Route newly tagged LangGraph work to the sole graph orchestrator."""
    store = _require_conversation_store()
    if create_work and WORK_ORCHESTRATOR == "langgraph":
        await store.create_work(
            claim,
            objective=request.messages[0].content.strip(),
        )

    # The persisted marker wins over the current default so graph jobs remain
    # resumable even if the deployment temporarily overrides the default.
    if not create_work or WORK_ORCHESTRATOR == "langgraph":
        work = await store.get_work(claim.conversation_id, claim.request_id)
        if work is None:
            raise ConversationStoreError("The persisted work state could not be read.")
        state = work["work_state"] if isinstance(work["work_state"], dict) else {}
        if is_langgraph_work(state):
            return await _run_langgraph_work_manager(
                claim=claim,
                objective=str(work["objective"]),
                clarification=clarification,
            )

    return await dispatch_work_manager(
        store=store,
        request=request,
        claim=claim,
        initial=initial,
        create_work=create_work and WORK_ORCHESTRATOR != "langgraph",
        run_phase=_run_phase_work_manager,
        run_legacy=_run_legacy_work_manager,
        state_error=ConversationStoreError,
    )


async def _execute_background_work(
    *,
    request: ChatCompletionRequest,
    claim: TurnClaim,
    clarification: str | None = None,
    approved_action: dict[str, Any] | None = None,
) -> None:
    """Delegate detached Work execution to its isolated module."""
    await execute_background_work(
        store=_require_conversation_store(),
        request=request,
        claim=claim,
        clarification=clarification,
        approved_action=approved_action,
        lease_seconds=WORK_LEASE_SECONDS,
        store_error_type=ConversationStoreError,
        logger=logger,
        inference_priority=_inference_priority,
        inference_queue_wait=_inference_queue_wait,
        background_scope=background_work_scope,
        renew_lease=renew_background_work_lease,
        work_generation_prompt=_work_generation_prompt,
        current_local_time_context=_current_local_time_context,
        run_agent_generation=_run_agent_generation,
        generation_result_type=WorkGenerationResult,
        run_work_manager=_run_work_manager,
        work_phase_plan=_work_phase_plan,
        last_generation_agent=_last_generation_agent,
        last_generation_input_tokens=_last_generation_input_tokens,
        last_generation_queue_wait=_last_generation_queue_wait,
    )

def _start_background_work(
    *,
    request: ChatCompletionRequest,
    claim: TurnClaim,
    clarification: str | None = None,
    approved_action: dict[str, Any] | None = None,
) -> None:
    """Retain a strong reference to a work task after its chat request returns."""
    start_background_work_task(
        execute=_execute_background_work,
        request=request,
        claim=claim,
        clarification=clarification,
        approved_action=approved_action,
    )

async def _recover_background_work_loop(store: ConversationStore) -> None:
    """Poll durable work and delegate reclaimed items to the app worker."""
    await recover_background_work_loop(
        store,
        max_active=WORK_MAX_ACTIVE,
        lease_seconds=WORK_LEASE_SECONDS,
        start_work=_start_background_work,
        make_request=lambda content: ChatCompletionRequest(
            messages=[ChatMessage(role="user", content=content)]
        ),
        logger=logger,
    )

async def _persistent_completion(
    *,
    request: ChatCompletionRequest,
    claim: TurnClaim,
    prompt: str,
    completion_id: str,
    created: int,
) -> dict[str, object] | StreamingResponse:
    store = _require_conversation_store()
    time_context = _current_local_time_context()
    agent_prompt = f"{time_context}\n\n{prompt}"
    logger.info(
        "Alice persistent prompt size: request_id=%s conversation_prompt_bytes=%d "
        "time_context_bytes=%d agent_prompt_bytes=%d",
        str(request.request_id) if request.request_id is not None else "-",
        len(prompt.encode("utf-8")),
        len(time_context.encode("utf-8")),
        len(agent_prompt.encode("utf-8")),
    )

    if not request.stream:
        usage = RunUsage()
        messages: list[object] = []
        tool_trace, trace_token = start_tool_trace()
        termination_reason = "completed"
        try:
            if not WORK_ENABLED:
                content = await run_normal_persistent_turn(
                    prompt=agent_prompt,
                    claim=claim,
                    request_id=request.request_id,
                    store=store,
                    run_generation=_run_agent_generation,
                    enqueue_summary=enqueue_summary_if_needed,
                )
                return _completion_response(
                    completion_id=completion_id,
                    created=created,
                    content=content,
                    request_status="completed",
                )

            claim, content = await process_persistent_work_request(
                store=store,
                request=request,
                claim=claim,
                agent_prompt=agent_prompt,
                lease_seconds=WORK_LEASE_SECONDS,
                resume_work=resume_existing_work,
                parse_clarification=_parse_explicit_work_clarification,
                start_background_work=_start_background_work,
                transition_context=_work_transition_context,
                max_active=WORK_MAX_ACTIVE,
                routing_mode=WORK_MANAGER_ROUTING_MODE,
                persona=ALICE_PERSONA,
                inference_gate=_inference_gate,
                route_turn=_route_persistent_turn,
                run_agent_generation=_run_agent_generation,
                complete_turn=complete_persistent_turn,
                enqueue_summary=enqueue_summary_if_needed,
                output_limit_errors=(OutputTokenLimitExceeded, UsageLimitExceeded),
                capacity_error_type=WorkCapacityReached,
                store_error_type=ConversationStoreError,
                logger=logger,
            )
        except InferenceBusyError:
            await store.fail_turn(claim, error_code="inference_busy")
            return _completion_response(
                completion_id=completion_id,
                created=created,
                content=(
                    "Alice está ocupada con otra generación. Tu turno no se ejecutó; "
                    "espera un momento y vuelve a enviarlo."
                ),
                request_status="failed",
                error_code="inference_busy",
            )
        except asyncio.CancelledError:
            await asyncio.shield(
                store.fail_turn(claim, error_code="client_cancelled")
            )
            raise
        except (OutputTokenLimitExceeded, UsageLimitExceeded, WorkGenerationIncomplete) as error:
            termination_reason = type(error).__name__
            if isinstance(error, UsageLimitExceeded):
                error_code = "agent_usage_limit"
                content = AGENT_USAGE_LIMIT_MESSAGE
            elif isinstance(error, WorkGenerationIncomplete):
                error_code = "work_generation_incomplete"
                content = WORK_GENERATION_INCOMPLETE_MESSAGE
            else:
                error_code = "output_token_limit"
                content = OUTPUT_TOKEN_LIMIT_MESSAGE
            logger.warning(
                "Alice persistent agent stopped before completing the turn: phase_label=%s "
                "finish_reason=%s prompt_tokens=%s output_tokens=%s error=%s error_detail=%s.",
                getattr(error, "phase_label", "normal"),
                getattr(error, "finish_reason", None) or "unavailable",
                getattr(error, "prompt_tokens", None)
                if getattr(error, "prompt_tokens", None) is not None else "unavailable",
                getattr(error, "output_tokens", None)
                if getattr(error, "output_tokens", None) is not None else "unavailable",
                type(error).__name__,
                str(error) if isinstance(error, UsageLimitExceeded) else "-",
            )
            await store.fail_turn(claim, error_code=error_code)
            return _completion_response(
                completion_id=completion_id,
                created=created,
                content=content,
                request_status="failed",
            )
        except HTTPException:
            await store.fail_turn(claim, error_code="work_context_error")
            raise
        except TimeoutError as error:
            termination_reason = "TimeoutError"
            logger.warning(
                "Alice persistent agent stopped before completing the turn: phase_label=%s "
                "finish_reason=%s prompt_tokens=%s output_tokens=%s error=TimeoutError.",
                getattr(error, "phase_label", "normal"),
                getattr(error, "finish_reason", None) or "unavailable",
                getattr(error, "prompt_tokens", None)
                if getattr(error, "prompt_tokens", None) is not None else "unavailable",
                getattr(error, "output_tokens", None)
                if getattr(error, "output_tokens", None) is not None else "unavailable",
            )
            await store.fail_turn(claim, error_code="timeout")
            raise HTTPException(
                status_code=504,
                detail="Local model request timed out.",
            ) from error
        except Exception as error:
            termination_reason = type(error).__name__
            logger.exception(
                "Alice persistent chat completion failed (%s).",
                type(error).__name__,
            )
            await store.fail_turn(claim, error_code="model_or_storage_error")
            if isinstance(error, ConversationStoreError):
                raise _persistent_error(error) from error
            raise HTTPException(
                status_code=503,
                detail="The local model is unavailable or the response could not be stored.",
            ) from error
        finally:
            stop_tool_trace(trace_token)
            _log_persistent_agent_usage(
                usage, messages, tool_trace, request.request_id, termination_reason,
                phase_label="request-wrapper",
            )
        request_status = await store.get_request_status(
            claim.conversation_id,
            claim.request_id,
        )
        persisted_work = await store.get_work(
            claim.conversation_id, claim.request_id
        )
        return _completion_response(
            completion_id=completion_id,
            created=created,
            content=content,
            request_status=request_status,
            work_request_id=claim.request_id if persisted_work is not None else None,
        )

    async def stream_response():
        base = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": APP_MODEL_ID,
        }
        yield encode_sse({
            **base,
            "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
        })
        try:
            response = await _persistent_completion(
                request=request.model_copy(update={"stream": False}),
                claim=claim,
                prompt=prompt,
                completion_id=completion_id,
                created=created,
            )
            if not isinstance(response, dict):
                raise RuntimeError("Persistent non-stream completion returned an invalid response.")
            content = response["choices"][0]["message"]["content"]
            request_status = response.get("alice_request_status", "completed")
            work_request_id = response.get("alice_work_request_id")
            error_code = response.get("alice_error_code")
            yield encode_sse({
                **base,
                "alice_request_status": request_status,
                **(
                    {"alice_error_code": error_code}
                    if isinstance(error_code, str) else {}
                ),
                **(
                    {"alice_work_request_id": work_request_id}
                    if isinstance(work_request_id, str) else {}
                ),
                "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
            })
            yield encode_sse({
                **base,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            })
            yield encode_sse("[DONE]")
        except asyncio.CancelledError:
            raise
        except HTTPException as error:
            yield encode_sse({
                "error": {
                    "message": str(error.detail),
                    "type": "server_error",
                    "code": "persistent_completion_error",
                }
            })
            yield encode_sse("[DONE]")
        except Exception as error:
            logger.exception(
                "Alice persistent streaming completion failed (%s).",
                type(error).__name__,
            )
            yield encode_sse({
                "error": {
                    "message": "The local model failed or the response could not be stored.",
                    "type": "server_error",
                    "code": "model_error",
                }
            })
            yield encode_sse("[DONE]")

    return StreamingResponse(
        stream_response(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get(
    "/v1/conversations",
    dependencies=[Depends(require_api_key)],
)
async def list_conversations(limit: int = 100) -> dict[str, object]:
    """List recent non-empty canonical conversations for trusted clients."""
    if not 1 <= limit <= 200:
        raise HTTPException(status_code=422, detail="Invalid conversation list limit.")
    try:
        items = await _require_conversation_store().list_conversations(limit=limit)
    except ConversationStoreError as error:
        raise _persistent_error(error) from error
    return {"object": "list", "data": items}


@app.get(
    "/v1/chat/completions",
    dependencies=[Depends(require_api_key)],
)
async def read_chat_transcript(
    conversation_id: UUID,
    after_sequence: int = 0,
    limit: int = 100,
) -> dict[str, object]:
    """Read the canonical transcript through the existing chat resource path.

    This is a paginated read representation for clients; it does not create a
    second conversation service or expose summaries/internal request records.
    """
    if after_sequence < 0 or not 1 <= limit <= 200:
        raise HTTPException(status_code=422, detail="Invalid transcript page range.")
    store = _require_conversation_store()
    try:
        messages, has_more = await store.transcript_page(
            conversation_id,
            after_sequence=after_sequence,
            limit=limit,
        )
    except ConversationNotFound as error:
        raise _persistent_error(error) from error
    except ConversationStoreError as error:
        raise _persistent_error(error) from error
    return {
        "object": "list",
        "conversation_id": str(conversation_id),
        "data": [
            {
                "sequence": message.sequence,
                "role": message.role,
                "message_type": message.message_type,
                "content": message.content,
                "created_at": message.created_at.isoformat(),
                "request_id": str(message.request_id) if message.request_id else None,
                "request_status": message.request_status,
                "request_lease_active": message.request_lease_active,
                "request_has_work": message.request_has_work,
            }
            for message in messages
        ],
        "has_more": has_more,
        "next_after_sequence": messages[-1].sequence if messages else after_sequence,
    }


@app.post(
    "/v1/chat/completions",
    dependencies=[Depends(require_api_key)],
    response_model=None,
)
async def create_chat_completion(
    request: ChatCompletionRequest,
) -> dict[str, object] | StreamingResponse:
    if request.model != APP_MODEL_ID:
        raise HTTPException(status_code=404, detail="Unknown Alice model.")
    completion_id = f"chatcmpl-{uuid4().hex}"
    created = int(time.time())

    if request.is_persistent:
        claim = await _claim_persistent_turn(request)
        if claim.is_replay:
            if request.stream:
                return _persistent_replay_stream(
                    completion_id=completion_id,
                    created=created,
                    content=claim.replayed_response or "",
                )
            return _completion_response(
                completion_id=completion_id,
                created=created,
                content=claim.replayed_response or "",
            )
        try:
            store = _require_conversation_store()
            existing_work = (
                await store.get_work(claim.conversation_id, claim.request_id)
                if claim.resumes_request_id is None
                else None
            )
            if claim.resumes_request_id is not None or existing_work is not None:
                prompt = ""
            else:
                prompt = await build_stored_prompt(_require_conversation_store(), request.conversation_id)
        except Exception as error:
            logger.exception(
                "Alice persistent prompt construction failed (%s).",
                type(error).__name__,
            )
            await _require_conversation_store().fail_turn(
                claim,
                error_code="context_build_error",
            )
            raise
        return await _persistent_completion(
            request=request,
            claim=claim,
            prompt=prompt,
            completion_id=completion_id,
            created=created,
        )

    prompt = build_prompt(request)

    if request.stream:
        async def stream_response():
            base_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": APP_MODEL_ID,
            }
            try:
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant"},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                async with asyncio.timeout(CHAT_TIMEOUT_SECONDS):
                    graph = build_conversation_graph(
                        client=_ollama_async_client,
                        model=AGENT_MODEL,
                        tools=[],
                        system_prompt=ALICE_PERSONA + "\\n\\n" + ALICE_AGENT_BEHAVIOR,
                        options={"num_predict": AGENT_MAX_TOKENS},
                    )
                    graph_result = await graph.ainvoke(
                        {"messages": [{"role": "user", "content": prompt}]},
                        config={"configurable": {"thread_id": completion_id}},
                    )
                    answer = graph_result["messages"][-1].content
                    if answer:
                        yield encode_sse(
                            {
                                **base_chunk,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": answer},
                                        "finish_reason": None,
                                    }
                                ],
                            }
                        )
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                )
            except OutputTokenLimitExceeded as error:
                logger.warning(
                    "Alice stateless streaming model reached its output/context limit (%s).",
                    type(error).__name__,
                )
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": OUTPUT_TOKEN_LIMIT_MESSAGE},
                                "finish_reason": None,
                            }
                        ],
                    }
                )
                yield encode_sse(
                    {
                        **base_chunk,
                        "choices": [
                            {"index": 0, "delta": {}, "finish_reason": "stop"}
                        ],
                    }
                )
            except TimeoutError:
                yield encode_sse(
                    {
                        "error": {
                            "message": "Local model request timed out.",
                            "type": "server_error",
                            "code": "timeout",
                        }
                    }
                )
            except Exception:
                yield encode_sse(
                    {
                        "error": {
                            "message": "The local model is unavailable or returned an error.",
                            "type": "server_error",
                            "code": "model_error",
                        }
                    }
                )
            yield encode_sse("[DONE]")

        return StreamingResponse(
            stream_response(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    try:
        graph = build_conversation_graph(
            client=_ollama_async_client,
            model=AGENT_MODEL,
            tools=[],
            system_prompt=ALICE_PERSONA + "\\n\\n" + ALICE_AGENT_BEHAVIOR,
            options={"num_predict": AGENT_MAX_TOKENS},
        )
        graph_result = await asyncio.wait_for(
            graph.ainvoke(
                {"messages": [{"role": "user", "content": prompt}]},
                config={"configurable": {"thread_id": completion_id}},
            ),
            timeout=CHAT_TIMEOUT_SECONDS,
        )
        answer = graph_result["messages"][-1].content
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Local model request timed out.") from exc
    except OutputTokenLimitExceeded as exc:
        logger.warning(
            "Alice stateless model reached its output/context limit (%s).",
            type(exc).__name__,
        )
        return _completion_response(
            completion_id=completion_id,
            created=created,
            content=OUTPUT_TOKEN_LIMIT_MESSAGE,
        )
    except Exception as exc:
        logger.exception(
            "Alice non-persistent chat completion failed (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="The local model is unavailable or returned an error.",
        ) from exc

    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": APP_MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": str(result.output)},
                "finish_reason": "stop",
            }
        ],
    }