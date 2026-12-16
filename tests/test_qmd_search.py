from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from alice.qmd_search import (
    read_local_document,
    search_local_documents,
)


class QmdSearchTests(unittest.TestCase):
    def test_search_returns_compact_json_results(self) -> None:
        payload = [{
            "docid": "#abc123",
            "file": "qmd://notes/meeting.md",
            "title": "Meeting notes",
            "score": 0.91,
            "line": 12,
            "snippet": "Relevant passage",
            "large_field": "must not leak to model",
        }]
        with patch(
            "alice.qmd_search._run_qmd",
            new=AsyncMock(return_value=(0, json.dumps(payload), "")),
        ) as run:
            result = asyncio.run(search_local_documents("meeting", limit=99))

        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["results"][0]["docid"], "#abc123")
        self.assertNotIn("large_field", result["results"][0])
        args = run.await_args.args
        self.assertEqual(args[:4], ("search", "meeting", "--format", "json"))
        self.assertEqual(args[-2:], ("-n", "10"))

    def test_search_rejects_invalid_collection(self) -> None:
        result = asyncio.run(
            search_local_documents("meeting", collection="../private")
        )
        self.assertFalse(result["success"])
        self.assertIn("Invalid QMD collection", result["message"])

    def test_search_rejects_empty_query_without_running_cli(self) -> None:
        with patch("alice.qmd_search._run_qmd", new=AsyncMock()) as run:
            result = asyncio.run(search_local_documents("  "))
        self.assertFalse(result["success"])
        run.assert_not_awaited()

    def test_document_retrieval_uses_bounded_line_range(self) -> None:
        with patch(
            "alice.qmd_search._run_qmd",
            new=AsyncMock(return_value=(0, "qmd://notes/meeting.md #abc123\\n1: Notes", "")),
        ) as run:
            result = asyncio.run(
                read_local_document("#abc123", from_line=10, max_lines=500)
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["max_lines"], 120)
        self.assertEqual(
            run.await_args.args,
            ("get", "#abc123", "--from", "10", "-l", "120"),
        )

    def test_document_retrieval_rejects_arbitrary_paths(self) -> None:
        with patch("alice.qmd_search._run_qmd", new=AsyncMock()) as run:
            result = asyncio.run(read_local_document("/etc/passwd"))
        self.assertFalse(result["success"])
        run.assert_not_awaited()

    def test_document_retrieval_rejects_path_traversal_uri(self) -> None:
        with patch("alice.qmd_search._run_qmd", new=AsyncMock()) as run:
            result = asyncio.run(
                read_local_document("qmd://notes/../../etc/passwd")
            )
        self.assertFalse(result["success"])
        run.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
