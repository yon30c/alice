from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alice.lexical import fuse_ranked_results, normalize_lexical_text
from alice.memory import _extract_entities_if_available


class LexicalNormalizationTests(unittest.TestCase):
    def test_normalization_preserves_spanish_and_english_words(self) -> None:
        normalized = normalize_lexical_text(
            "Mañana tendremos the meeting; Alice está running."
        )
        self.assertEqual(
            normalized,
            "mañana tendremos the meeting alice está running",
        )

    def test_empty_and_non_text_values_are_safe(self) -> None:
        self.assertEqual(normalize_lexical_text(""), "")
        self.assertEqual(normalize_lexical_text(None), "")


class EntityExtractionFallbackTests(unittest.TestCase):
    def test_missing_spacy_does_not_break_memory_retrieval(self) -> None:
        with patch(
            "alice.memory.mem0_main.extract_entities",
            side_effect=RuntimeError("optional spaCy model unavailable"),
        ):
            self.assertEqual(_extract_entities_if_available("consulta de prueba"), [])

    def test_available_entity_extraction_is_preserved(self) -> None:
        with patch(
            "alice.memory.mem0_main.extract_entities",
            return_value=["Alice"],
        ):
            self.assertEqual(_extract_entities_if_available("Alice"), ["Alice"])


class HybridRetrievalTests(unittest.TestCase):
    @staticmethod
    def result(memory_id: str, score: float, text: str) -> SimpleNamespace:
        return SimpleNamespace(
            id=memory_id,
            score=score,
            payload={"data": text},
        )

    def test_keyword_only_candidate_survives_semantic_threshold(self) -> None:
        semantic = [self.result("vector-low", 0.04, "weak vector match")]
        keyword = [self.result("lexical-hit", 0.18, "exact text match")]

        results = fuse_ranked_results(
            semantic,
            keyword,
            threshold=0.1,
            top_k=5,
            explain=True,
        )

        self.assertEqual([item["id"] for item in results], ["lexical-hit"])
        self.assertEqual(results[0]["score_details"]["semantic_rank"], None)
        self.assertEqual(results[0]["score_details"]["keyword_rank"], 1)

    def test_vector_only_candidate_still_obeys_threshold(self) -> None:
        semantic = [
            self.result("below", 0.05, "below threshold"),
            self.result("above", 0.6, "above threshold"),
        ]

        results = fuse_ranked_results(
            semantic,
            [],
            threshold=0.1,
            top_k=5,
        )

        self.assertEqual([item["id"] for item in results], ["above"])
        self.assertGreater(results[0]["score"], 0.9)

    def test_candidate_found_by_both_channels_ranks_above_single_channel(self) -> None:
        semantic = [
            self.result("semantic-first", 0.9, "semantic"),
            self.result("shared", 0.7, "shared"),
        ]
        keyword = [self.result("shared", 0.2, "shared")]

        results = fuse_ranked_results(
            semantic,
            keyword,
            threshold=0.1,
            top_k=5,
        )

        self.assertEqual(results[0]["id"], "shared")
        self.assertGreater(results[0]["score"], results[1]["score"])

    def test_expired_memories_are_excluded_from_both_channels(self) -> None:
        expired = SimpleNamespace(
            id="expired",
            score=0.9,
            payload={"data": "old", "expiration_date": "2000-01-01"},
        )
        results = fuse_ranked_results(
            [expired],
            [expired],
            threshold=0.1,
            top_k=5,
        )
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
