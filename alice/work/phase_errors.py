"""Pure failure-category helpers for phase execution."""

from __future__ import annotations

from typing import Any


_PREVIOUS_CATEGORY_ALIASES = {
    "salida truncada por longitud": "truncado por longitud",
    "falta result": "campo vacío",
    "campo no permitido": "JSON inválido",
}
_VALID_PHASE_FAILURE_CATEGORIES = {
    "truncado por longitud",
    "campo vacío",
    "JSON inválido",
    "timeout",
}


def normalize_phase_failure_category(value: Any) -> str | None:
    """Normalize a persisted category before including it in a retry prompt."""
    if not isinstance(value, str):
        return None
    return _PREVIOUS_CATEGORY_ALIASES.get(value, value)


def classify_phase_failure(error: Exception) -> str:
    """Map a generation exception to the stable category stored in checkpoints."""
    category = getattr(error, "failure_category", None)
    if category in _VALID_PHASE_FAILURE_CATEGORIES:
        return category
    if isinstance(error, TimeoutError):
        return "timeout"
    if category == "salida truncada por longitud":
        return "truncado por longitud"
    return "JSON inválido"
