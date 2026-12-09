"""Language-neutral lexical normalization and hybrid memory ranking for Alice."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timezone
from typing import Any

_WORD_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)
_RRF_K = 60
_ENTITY_BOOST_FACTOR = 0.2


def normalize_lexical_text(text: str | None) -> str:
    """Normalize words without assuming English morphology.

    Accents and non-Latin letters are preserved. The same function is used
    when writing memory payloads, searching, and reindexing existing rows.
    """
    if not isinstance(text, str) or not text:
        return ""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(_WORD_PATTERN.findall(normalized))


def _value(result: Any, key: str, default: Any = None) -> Any:
    if isinstance(result, dict):
        return result.get(key, default)
    return getattr(result, key, default)


def _is_expired(payload: dict[str, Any] | None) -> bool:
    if not payload:
        return False
    expiration_date = payload.get("expiration_date")
    if not expiration_date:
        return False
    try:
        return date.fromisoformat(str(expiration_date)) < datetime.now(timezone.utc).date()
    except ValueError:
        return False


def fuse_ranked_results(
    semantic_results: list[Any] | None,
    keyword_results: list[Any] | None,
    *,
    threshold: float,
    top_k: int,
    show_expired: bool = False,
    entity_boosts: dict[str, float] | None = None,
    explain: bool = False,
) -> list[dict[str, Any]]:
    """Union semantic and PostgreSQL FTS candidates, then apply RRF.

    PostgreSQL ts_rank_cd and vector similarity have incomparable score
    distributions. Reciprocal-rank fusion avoids pretending their raw scores
    share a common scale. A semantic threshold applies only to vector-only
    candidates; a lexical match can independently admit a memory.
    """
    semantic_rankings: dict[str, dict[str, Any]] = {}
    keyword_rankings: dict[str, dict[str, Any]] = {}
    candidates: dict[str, dict[str, Any]] = {}

    for rank, result in enumerate(semantic_results or [], start=1):
        memory_id = _value(result, "id")
        if memory_id is None:
            continue
        memory_id = str(memory_id)
        payload = _value(result, "payload", {}) or {}
        if not show_expired and _is_expired(payload):
            continue
        try:
            semantic_score = float(_value(result, "score", 0.0) or 0.0)
        except (TypeError, ValueError):
            semantic_score = 0.0
        semantic_rankings[memory_id] = {
            "rank": rank,
            "score": semantic_score,
        }
        candidates[memory_id] = {
            "id": memory_id,
            "payload": payload,
        }

    for rank, result in enumerate(keyword_results or [], start=1):
        memory_id = _value(result, "id")
        if memory_id is None:
            continue
        memory_id = str(memory_id)
        payload = _value(result, "payload", {}) or {}
        if not show_expired and _is_expired(payload):
            continue
        try:
            raw_score = float(_value(result, "score", 0.0) or 0.0)
        except (TypeError, ValueError):
            raw_score = 0.0
        keyword_rankings[memory_id] = {
            "rank": rank,
            "score": raw_score,
        }
        candidate = candidates.setdefault(
            memory_id,
            {"id": memory_id, "payload": payload},
        )
        if not candidate.get("payload") and payload:
            candidate["payload"] = payload

    active_channels = int(bool(semantic_rankings)) + int(bool(keyword_rankings))
    if not active_channels:
        return []

    maximum_rrf = active_channels / (_RRF_K + 1)
    entity_boosts = entity_boosts or {}
    scored: list[dict[str, Any]] = []

    for memory_id, candidate in candidates.items():
        semantic = semantic_rankings.get(memory_id)
        keyword = keyword_rankings.get(memory_id)
        semantic_score = semantic["score"] if semantic else 0.0

        # Keep low-semantic-score candidates when the independent lexical
        # search found them. The threshold still gates vector-only matches.
        if semantic and semantic_score < threshold and keyword is None:
            continue

        rrf_raw = 0.0
        if semantic:
            rrf_raw += 1.0 / (_RRF_K + semantic["rank"])
        if keyword:
            rrf_raw += 1.0 / (_RRF_K + keyword["rank"])

        rrf_score = min(rrf_raw / maximum_rrf, 1.0)
        try:
            entity_boost = max(0.0, float(entity_boosts.get(memory_id, 0.0)))
        except (TypeError, ValueError):
            entity_boost = 0.0
        final_score = min(rrf_score + entity_boost * _ENTITY_BOOST_FACTOR, 1.0)

        item = {
            "id": memory_id,
            "score": final_score,
            "payload": candidate["payload"],
        }
        if explain:
            item["score_details"] = {
                "semantic_score": semantic_score,
                "semantic_rank": semantic["rank"] if semantic else None,
                "keyword_rank": keyword["rank"] if keyword else None,
                "keyword_raw_score": keyword["score"] if keyword else 0.0,
                "rrf_score": rrf_score,
                "entity_boost": entity_boost,
                "final_score": final_score,
                "threshold": threshold,
            }
        scored.append(item)

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:top_k]
