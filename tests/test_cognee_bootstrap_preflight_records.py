"""Offline tests for fail-closed DatasetDatabase metadata matching."""

from __future__ import annotations

import unittest

from scripts.cognee_bootstrap_preflight_records import _dataset_database_metadata_matches


def dataset() -> dict[str, str]:
    return {
        "id": "dataset-1",
        "owner_id": "service-user-1",
    }


def metadata() -> dict[str, str]:
    return {
        "dataset_id": "dataset-1",
        "owner_id": "service-user-1",
        "graph_database_provider": "neo4j",
        "graph_dataset_database_handler": "neo4j_community",
        "vector_database_provider": "pgvector",
        "vector_dataset_database_handler": "pgvector_shared",
    }


def matches(dataset_row=None, metadata_row=None) -> bool:
    return _dataset_database_metadata_matches(
        dataset_row if dataset_row is not None else dataset(),
        metadata_row if metadata_row is not None else metadata(),
        expected_graph_provider="neo4j",
        expected_graph_dataset_database_handler="neo4j_community",
        expected_vector_provider="pgvector",
        expected_vector_dataset_database_handler="pgvector_shared",
    )


class DatasetDatabaseMetadataTests(unittest.TestCase):
    def test_exact_graph_and_vector_metadata_passes(self) -> None:
        self.assertTrue(matches())

    def test_wrong_dataset_or_owner_fails(self) -> None:
        wrong_dataset = metadata()
        wrong_dataset["dataset_id"] = "other-dataset"
        self.assertFalse(matches(metadata_row=wrong_dataset))

        wrong_owner = metadata()
        wrong_owner["owner_id"] = "other-owner"
        self.assertFalse(matches(metadata_row=wrong_owner))

    def test_wrong_graph_provider_or_handler_fails(self) -> None:
        for field, value in (
            ("graph_database_provider", "ladybug"),
            ("graph_dataset_database_handler", "neo4j"),
        ):
            with self.subTest(field=field):
                observed = metadata()
                observed[field] = value
                self.assertFalse(matches(metadata_row=observed))

    def test_wrong_vector_provider_or_handler_fails(self) -> None:
        for field, value in (
            ("vector_database_provider", "lancedb"),
            ("vector_dataset_database_handler", "pgvector"),
        ):
            with self.subTest(field=field):
                observed = metadata()
                observed[field] = value
                self.assertFalse(matches(metadata_row=observed))

    def test_missing_graph_or_vector_metadata_fails(self) -> None:
        for field in (
            "graph_database_provider",
            "graph_dataset_database_handler",
            "vector_database_provider",
            "vector_dataset_database_handler",
        ):
            with self.subTest(field=field):
                observed = metadata()
                del observed[field]
                self.assertFalse(matches(metadata_row=observed))

    def test_missing_dataset_or_dataset_database_row_fails(self) -> None:
        self.assertFalse(matches(dataset_row=None, metadata_row=None))
        self.assertFalse(_dataset_database_metadata_matches(
            None,
            metadata(),
            expected_graph_provider="neo4j",
            expected_graph_dataset_database_handler="neo4j_community",
            expected_vector_provider="pgvector",
            expected_vector_dataset_database_handler="pgvector_shared",
        ))
        self.assertFalse(_dataset_database_metadata_matches(
            dataset(),
            None,
            expected_graph_provider="neo4j",
            expected_graph_dataset_database_handler="neo4j_community",
            expected_vector_provider="pgvector",
            expected_vector_dataset_database_handler="pgvector_shared",
        ))


if __name__ == "__main__":
    unittest.main()
