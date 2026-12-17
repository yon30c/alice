"""Centralized application configuration for Alice."""

import math
import os
from pathlib import Path

APP_MODEL_ID = "alice-local"
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
AGENT_MODEL = os.getenv("ALICE_AGENT_MODEL", "alice-mimo-v2.6:latest")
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
if INFERENCE_QUEUE_TIMEOUT_SECONDS < TELEGRAM_CHAT_TIMEOUT_SECONDS + 30:
    raise RuntimeError(
        "ALICE_INFERENCE_QUEUE_TIMEOUT_SECONDS must be at least 30 seconds greater "
        "than ALICE_TELEGRAM_CHAT_TIMEOUT_SECONDS "
        f"(configured queue: {INFERENCE_QUEUE_TIMEOUT_SECONDS:g}s; "
        f"Telegram generation: {TELEGRAM_CHAT_TIMEOUT_SECONDS:g}s)."
    )
REQUEST_LEASE_SECONDS = math.ceil(
    INFERENCE_QUEUE_TIMEOUT_SECONDS
    + max(CHAT_TIMEOUT_SECONDS, TELEGRAM_CHAT_TIMEOUT_SECONDS)
    + 30
)
if REQUEST_LEASE_SECONDS > 3600:
    raise RuntimeError(
        "The configured inference queue and chat timeouts require a request lease "
        "longer than the 3600-second maximum."
    )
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
