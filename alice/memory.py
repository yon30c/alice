"""Alice's compatibility adapter for the pinned Mem0 OSS 2.2.1 runtime.

Mem0 2.2.1 imports its NLP and ranking helpers into mem0.memory.main at
module-import time. Keep these narrowly-scoped overrides here rather than
editing site-packages; review this adapter whenever the Mem0 pin changes.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from mem0.configs.base import MemoryItem
from mem0.memory import main as mem0_main
from mem0.memory.main import AsyncMemory as Mem0AsyncMemory
from mem0.utils import lemmatization as mem0_lemmatization
from mem0.utils import spacy_models

from alice.lexical import fuse_ranked_results, normalize_lexical_text

logger = logging.getLogger(__name__)


def _require_preinstalled_spacy_model() -> None:
    """Allow an installed English spaCy model, but never download one at runtime."""
    try:
        import spacy
    except ImportError as error:
        raise RuntimeError("spaCy is optional; language-neutral lexical search remains available.") from error

    if not spacy.util.is_package("en_core_web_sm"):
        raise RuntimeError(
            "Mem0's optional en_core_web_sm model is not installed; automatic downloads are disabled."
        )


# Mem0's default loader downloads en_core_web_sm and can call sys.exit() when
# no package installer is present. Fail closed into Mem0's no-model path.
spacy_models._ensure_model_available = _require_preinstalled_spacy_model

# Mem0 imports this function into mem0.memory.main, where add/update/search
# use it. Replace the English-only lemmatizer with the same language-neutral
# normalization used by PostgreSQL FTS and the one-time reindex utility.
mem0_lemmatization.lemmatize_for_bm25 = normalize_lexical_text
mem0_main.lemmatize_for_bm25 = normalize_lexical_text


def _extract_entities_if_available(query: str) -> list[str]:
    """Entity boosts are optional; missing spaCy must not break memory retrieval."""
    try:
        return mem0_main.extract_entities(query) or []
    except Exception as error:
        logger.info(
            "Mem0 entity extraction unavailable; continuing without entity boosts (%s).",
            type(error).__name__,
        )
        return []


class AliceAsyncMemory(Mem0AsyncMemory):
    """Mem0 AsyncMemory with language-neutral hybrid retrieval."""

    async def _search_vector_store(
        self,
        query: str,
        filters: dict[str, Any],
        limit: int,
        threshold: float = 0.1,
        explain: bool = False,
        show_expired: bool = False,
    ) -> list[dict[str, Any]]:
        if threshold is None:
            threshold = 0.1

        normalized_query = normalize_lexical_text(query)
        embeddings = await asyncio.to_thread(
            self.embedding_model.embed,
            query,
            "search",
        )
        internal_limit = max(limit * 4, 60)

        async def _keyword_search() -> list[Any]:
            search = getattr(self.vector_store, "keyword_search", None)
            if not callable(search):
                return []
            try:
                results = await asyncio.to_thread(
                    search,
                    query=normalized_query,
                    top_k=internal_limit,
                    filters=filters,
                )
                return results or []
            except Exception as error:
                logger.warning(
                    "Mem0 lexical search failed; continuing with semantic results (%s).",
                    type(error).__name__,
                )
                return []

        semantic_results, keyword_results = await asyncio.gather(
            asyncio.to_thread(
                self.vector_store.search,
                query=query,
                vectors=embeddings,
                top_k=internal_limit,
                filters=filters,
            ),
            _keyword_search(),
        )

        query_entities = await asyncio.to_thread(_extract_entities_if_available, query)
        entity_boosts: dict[str, float] = {}
        if query_entities:
            entity_boosts = await self._compute_entity_boosts_async(query_entities, filters)

        scored_results = fuse_ranked_results(
            semantic_results,
            keyword_results,
            threshold=threshold,
            top_k=limit,
            show_expired=show_expired,
            entity_boosts=entity_boosts,
            explain=explain,
        )

        promoted_payload_keys = [
            "user_id",
            "agent_id",
            "run_id",
            "actor_id",
            "role",
            "attributed_to",
            "expiration_date",
        ]
        core_and_promoted_keys = {
            "data",
            "hash",
            "created_at",
            "updated_at",
            "id",
            "text_lemmatized",
            "attributed_to",
            *promoted_payload_keys,
        }

        memories: list[dict[str, Any]] = []
        for scored in scored_results:
            payload = scored.get("payload") or {}
            if not payload.get("data"):
                continue

            memory = MemoryItem(
                id=scored["id"],
                memory=payload.get("data", ""),
                hash=payload.get("hash"),
                created_at=payload.get("created_at"),
                updated_at=payload.get("updated_at"),
                score=scored["score"],
            ).model_dump()

            for key in promoted_payload_keys:
                if key in payload:
                    memory[key] = payload[key]

            additional_metadata = {
                key: value
                for key, value in payload.items()
                if key not in core_and_promoted_keys
            }
            if additional_metadata:
                if not memory.get("metadata"):
                    memory["metadata"] = {}
                memory["metadata"].update(additional_metadata)

            if explain and "score_details" in scored:
                memory["score_details"] = scored["score_details"]

            memories.append(memory)

        return memories
