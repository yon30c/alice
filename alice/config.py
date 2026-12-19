"""Centralized application configuration for Alice."""

import math
import os
from pathlib import Path

APP_MODEL_ID = "alice-local"
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
AGENT_MODEL = os.getenv("ALICE_AGENT_MODEL", "alice-gemma4:latest")
SUMMARY_MODEL = os.getenv("ALICE_SUMMARY_MODEL", "mimo-v2.6:latest")
MEMORY_LLM_MODEL = os.getenv("ALICE_MEMORY_LLM_MODEL", "mimo-v2.6:latest")
EMBEDDING_MODEL = os.getenv("ALICE_EMBEDDING_MODEL", "embeddinggemma-2:740m-q8_0")
EMBEDDING_DIMENSIONS = 768
MEMORY_DATABASE_URL = os.getenv("MEM0_DATABASE_URL", "")
MEMORY_HISTORY_PATH = Path(
    os.getenv("MEM0_HISTORY_DB_PATH", "/srv/alice/mem0/history.db")
)
CHAT_TIMEOUT_SECONDS = float(os.getenv("ALICE_CHAT_TIMEOUT_SECONDS", "120"))
if not 0 < CHAT_TIMEOUT_SECONDS <= 3540:
    raise RuntimeError("ALICE_CHAT_TIMEOUT_SECONDS must be greater than 0 and at most 3540.")
TELEGRAM_CHAT_TIMEOUT_SECONDS = float(
    os.getenv("ALICE_TELEGRAM_CHAT_TIMEOUT_SECONDS", "600")
)
if not 0 < TELEGRAM_CHAT_TIMEOUT_SECONDS <= 3540:
    raise RuntimeError(
        "ALICE_TELEGRAM_CHAT_TIMEOUT_SECONDS must be greater than 0 and at most 3540."
    )
INFERENCE_QUEUE_TIMEOUT_SECONDS = float(
    os.getenv("ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS", "930")
)
if not 0 < INFERENCE_QUEUE_TIMEOUT_SECONDS <= 3600:
    raise RuntimeError(
        "ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS must be greater than 0 and at most 3600."
    )
WORK_GENERATION_TIMEOUT_SECONDS = float(
    os.getenv("ALICE_WORK_GENERATION_TIMEOUT_SECONDS", "900")
)
if not 0 < WORK_GENERATION_TIMEOUT_SECONDS <= 3600:
    raise RuntimeError(
        "ALICE_WORK_GENERATION_TIMEOUT_SECONDS must be greater than 0 and at most 3600."
    )
if INFERENCE_QUEUE_TIMEOUT_SECONDS < WORK_GENERATION_TIMEOUT_SECONDS + 30:
    raise RuntimeError(
        "ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS must be at least 30 seconds greater "
        "than ALICE_WORK_GENERATION_TIMEOUT_SECONDS "
        f"(configured queue: {INFERENCE_QUEUE_TIMEOUT_SECONDS:g}s; "
        f"work generation: {WORK_GENERATION_TIMEOUT_SECONDS:g}s)."
    )
if INFERENCE_QUEUE_TIMEOUT_SECONDS < TELEGRAM_CHAT_TIMEOUT_SECONDS + 30:
    raise RuntimeError(
        "ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS must be at least 30 seconds greater "
        "than ALICE_TELEGRAM_CHAT_TIMEOUT_SECONDS "
        f"(configured queue: {INFERENCE_QUEUE_TIMEOUT_SECONDS:g}s; "
        f"Telegram generation: {TELEGRAM_CHAT_TIMEOUT_SECONDS:g}s)."
    )
WORK_LEASE_SECONDS = 390
WORK_ORCHESTRATOR = os.getenv("ALICE_WORK_ORCHESTRATOR", "legacy").strip().lower()
if WORK_ORCHESTRATOR not in {"legacy", "langgraph"}:
    raise RuntimeError("ALICE_WORK_ORCHESTRATOR must be legacy or langgraph.")
# Persistent chat turns can run the router and then the interactive agent while
# holding one inference reservation. Keep their request lease separate from the
# shorter Work Manager lease, which controls background-work recovery.
REQUEST_LEASE_SECONDS = max(
    WORK_LEASE_SECONDS,
    math.ceil(
        2 * max(CHAT_TIMEOUT_SECONDS, TELEGRAM_CHAT_TIMEOUT_SECONDS)
        + INFERENCE_QUEUE_TIMEOUT_SECONDS
        + 30
    ),
)
WORK_ALLOW_WRITE_TOOLS = os.getenv("ALICE_WORK_ALLOW_WRITE_TOOLS", "false").strip().lower() in {
    "1", "true", "yes", "on"
}
WORK_MAX_ACTIVE = int(os.getenv("ALICE_WORK_MAX_ACTIVE", "2"))
if not 1 <= WORK_MAX_ACTIVE <= 20:
    raise RuntimeError("ALICE_WORK_MAX_ACTIVE must be between 1 and 20.")
WORK_MANAGER_ROUTING_MODE = os.getenv("ALICE_WORK_MANAGER_ROUTING_MODE", "auto").strip().lower()
if WORK_MANAGER_ROUTING_MODE not in {"auto", "work", "normal"}:
    raise RuntimeError("ALICE_WORK_MANAGER_ROUTING_MODE must be auto, work, or normal.")
TOOLS_MODE_MAX_CALLS = int(os.getenv("ALICE_TOOLS_MODE_MAX_CALLS", "4"))
if not 1 <= TOOLS_MODE_MAX_CALLS <= 20:
    raise RuntimeError("ALICE_TOOLS_MODE_MAX_CALLS must be between 1 and 20.")
WORK_PHASE_MAX_ATTEMPTS = int(os.getenv("ALICE_WORK_PHASE_MAX_ATTEMPTS", "2"))
WORK_PHASE_RESULT_MAX_CHARS = int(os.getenv("ALICE_WORK_PHASE_RESULT_MAX_CHARS", "3000"))
WORK_FINAL_RESPONSE_MAX_CHARS = 12000
WORK_PHASE_MAX_TOKENS = int(os.getenv("ALICE_WORK_PHASE_MAX_TOKENS", "1536"))
WORK_PLAN_MAX_TOKENS = int(os.getenv("ALICE_WORK_PLAN_MAX_TOKENS", "1536"))
AGENT_MAX_TOKENS = int(os.getenv("ALICE_AGENT_MAX_TOKENS", "2048"))
AGENT_REQUEST_LIMIT = int(os.getenv("ALICE_AGENT_REQUEST_LIMIT", "24"))
AGENT_TOOL_CALLS_LIMIT = int(os.getenv("ALICE_AGENT_TOOL_CALLS_LIMIT", "30"))
AGENT_CONTEXT_TOKENS = int(
    os.getenv("ALICE_AGENT_CONTEXT_TOKENS", os.getenv("OLLAMA_CONTEXT_LENGTH", "8192"))
)
AGENT_FIXED_PROMPT_RESERVE_TOKENS = int(
    os.getenv("ALICE_AGENT_FIXED_PROMPT_RESERVE_TOKENS", "4096")
)
AGENT_CONTEXT_SAFETY_TOKENS = int(
    os.getenv("ALICE_AGENT_CONTEXT_SAFETY_TOKENS", "512")
)
WORK_FULL_AGENT_FIXED_PROMPT_TOKENS = int(
    os.getenv("ALICE_WORK_FULL_AGENT_FIXED_PROMPT_TOKENS", "5500")
)
WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS = int(
    os.getenv("ALICE_WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS", "0")
)
AGENT_PROMPT_BUDGET_TOKENS = (
    AGENT_CONTEXT_TOKENS
    - AGENT_MAX_TOKENS
    - AGENT_FIXED_PROMPT_RESERVE_TOKENS
    - AGENT_CONTEXT_SAFETY_TOKENS
)
OUTPUT_TOKEN_LIMIT_MESSAGE = (
    "No pude completar esta respuesta porque el modelo alcanzó su límite de contexto "
    "o generación. Este intento no se guardó como una respuesta completada; puedes "
    "intentarlo de nuevo con una petición más breve."
)
WORK_GENERATION_INCOMPLETE_MESSAGE = (
    "No pude interpretar una generación de Work Manager como un resultado válido. "
    "La solicitud quedó marcada como fallida y los avances confirmados se conservaron. "
    "Puedes pedirme que reintente o reorganice el trabajo."
)
AGENT_USAGE_LIMIT_MESSAGE = (
    "Detuve esta ejecución para evitar un ciclo excesivo de llamadas al modelo o herramientas. "
    "Este intento no se guardó como una respuesta completada; intenta dividir la tarea en pasos."
)
if AGENT_REQUEST_LIMIT < 1 or AGENT_TOOL_CALLS_LIMIT < 1:
    raise RuntimeError("Agent request and tool-call limits must be positive.")
if AGENT_MAX_TOKENS < 1024:
    raise RuntimeError("ALICE_AGENT_MAX_TOKENS must be at least 1024.")
if AGENT_CONTEXT_TOKENS < 2048 or AGENT_PROMPT_BUDGET_TOKENS < 256:
    raise RuntimeError(
        "The configured agent context leaves less than 256 tokens for the request prompt; "
        "adjust ALICE_AGENT_CONTEXT_TOKENS, ALICE_AGENT_MAX_TOKENS, or the reserved budgets."
    )
if not 1 <= WORK_PHASE_MAX_ATTEMPTS <= 5:
    raise RuntimeError("ALICE_WORK_PHASE_MAX_ATTEMPTS must be between 1 and 5.")
if not 1 <= WORK_PHASE_RESULT_MAX_CHARS <= 12000:
    raise RuntimeError("ALICE_WORK_PHASE_RESULT_MAX_CHARS must be between 1 and 12000.")
if WORK_PHASE_RESULT_MAX_CHARS > WORK_PHASE_MAX_TOKENS * 3:
    raise RuntimeError(
        "ALICE_WORK_PHASE_RESULT_MAX_CHARS must be no greater than "
        "ALICE_WORK_PHASE_MAX_TOKENS * 3; reduce the result limit or increase "
        "the phase output-token limit."
    )
if not 256 <= WORK_PLAN_MAX_TOKENS <= AGENT_MAX_TOKENS:
    raise RuntimeError(
        "ALICE_WORK_PLAN_MAX_TOKENS must be between 256 and ALICE_AGENT_MAX_TOKENS."
    )
if not 769 <= WORK_PHASE_MAX_TOKENS <= AGENT_MAX_TOKENS:
    raise RuntimeError(
        "ALICE_WORK_PHASE_MAX_TOKENS must be greater than 768 and no greater than "
        "ALICE_AGENT_MAX_TOKENS."
    )
if WORK_FULL_AGENT_FIXED_PROMPT_TOKENS < 0 or WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS < 0:
    raise RuntimeError("Work Manager fixed prompt reserves cannot be negative.")
WORK_FULL_PHASE_PROMPT_BUDGET_TOKENS = (
    AGENT_CONTEXT_TOKENS
    - WORK_PHASE_MAX_TOKENS
    - AGENT_CONTEXT_SAFETY_TOKENS
    - WORK_FULL_AGENT_FIXED_PROMPT_TOKENS
)
if WORK_FULL_PHASE_PROMPT_BUDGET_TOKENS < 256:
    raise RuntimeError(
        "ALICE_WORK_PHASE_MAX_TOKENS does not fit the configured context with the full "
        "Alice agent: context - phase output - safety reserve - full-agent system/tools "
        f"reserve leaves {WORK_FULL_PHASE_PROMPT_BUDGET_TOKENS} prompt tokens; at least "
        "256 are required. Increase ALICE_AGENT_CONTEXT_TOKENS or reduce "
        "ALICE_WORK_PHASE_MAX_TOKENS / ALICE_WORK_FULL_AGENT_FIXED_PROMPT_TOKENS."
    )
