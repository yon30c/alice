from __future__ import annotations

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alice.youtube_transcripts import (
    _fetch_transcript_sync,
    extract_youtube_video_id,
    read_youtube_transcript,
    search_youtube_videos,
)


class YouTubeTranscriptUrlTests(unittest.TestCase):
    def test_extracts_id_from_watch_url(self) -> None:
        self.assertEqual(
            extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=20"),
            "dQw4w9WgXcQ",
        )

    def test_extracts_id_from_short_and_shorts_urls(self) -> None:
        self.assertEqual(extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(
            extract_youtube_video_id("https://youtube.com/shorts/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )

    def test_rejects_non_youtube_hosts(self) -> None:
        with self.assertRaises(ValueError):
            extract_youtube_video_id("https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ")

    def test_rejects_invalid_video_ids(self) -> None:
        with self.assertRaises(ValueError):
            extract_youtube_video_id("https://www.youtube.com/watch?v=not-a-video")


class YouTubeTranscriptRetrievalTests(unittest.TestCase):
    def test_rejects_invalid_language_and_character_limits(self) -> None:
        invalid_language = asyncio.run(
            read_youtube_transcript("dQw4w9WgXcQ", languages=["../private"])
        )
        invalid_limit = asyncio.run(
            read_youtube_transcript("dQw4w9WgXcQ", max_chars=100)
        )
        invalid_language_shape = asyncio.run(
            read_youtube_transcript("dQw4w9WgXcQ", languages="es")
        )
        self.assertEqual(invalid_language["status"], "invalid_input")
        self.assertEqual(invalid_limit["status"], "invalid_input")
        self.assertEqual(invalid_language_shape["status"], "invalid_input")

    def test_uses_spanish_then_english_by_default(self) -> None:
        expected = {"success": True, "status": "success", "transcript": "Hola"}
        with patch(
            "alice.youtube_transcripts._fetch_transcript_sync",
            return_value=expected,
        ) as fetch:
            result = asyncio.run(
                read_youtube_transcript("https://youtu.be/dQw4w9WgXcQ")
            )
        self.assertEqual(result, expected)
        fetch.assert_called_once_with("dQw4w9WgXcQ", ["es", "en"], 16000)


    def test_sync_reader_truncates_long_transcripts(self) -> None:
        class FakeSession:
            pass

        class FakeTranscript:
            language = "Spanish"
            language_code = "es"
            is_generated = False

            def __iter__(self):
                return iter([
                    SimpleNamespace(text="x" * 1200, start=0.0, duration=30.0),
                ])

        class FakeApi:
            def __init__(self, http_client):
                self.http_client = http_client

            def fetch(self, video_id, languages):
                return FakeTranscript()

        with patch.dict(sys.modules, {
            "requests": SimpleNamespace(Session=FakeSession),
            "youtube_transcript_api": SimpleNamespace(YouTubeTranscriptApi=FakeApi),
        }):
            result = _fetch_transcript_sync("dQw4w9WgXcQ", ["es"], 1000)

        self.assertTrue(result["success"])
        self.assertTrue(result["truncated"])
        self.assertLessEqual(result["transcript_chars"], 1000)

    def test_missing_optional_dependency_is_reported_cleanly(self) -> None:
        with patch.dict(sys.modules, {
            "requests": None,
            "youtube_transcript_api": None,
        }):
            result = _fetch_transcript_sync("dQw4w9WgXcQ", ["es"], 1000)
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "dependency_missing")

    def test_sync_reader_formats_timestamps_and_metadata(self) -> None:
        class FakeSession:
            pass

        class FakeTranscript:
            language = "Spanish"
            language_code = "es"
            is_generated = True

            def __iter__(self):
                return iter([
                    SimpleNamespace(text="Hola mundo", start=0.0, duration=2.5),
                    SimpleNamespace(text="Siguiente idea", start=62.0, duration=3.0),
                ])

        class FakeApiWithTranscript:
            def __init__(self, http_client):
                self.http_client = http_client

            def fetch(self, video_id, languages):
                return FakeTranscript()

        fake_requests = SimpleNamespace(Session=FakeSession)
        fake_youtube = SimpleNamespace(YouTubeTranscriptApi=FakeApiWithTranscript)
        with patch.dict(sys.modules, {
            "requests": fake_requests,
            "youtube_transcript_api": fake_youtube,
        }):
            result = _fetch_transcript_sync("dQw4w9WgXcQ", ["es"], 2000)

        self.assertTrue(result["success"])
        self.assertEqual(result["language_code"], "es")
        self.assertTrue(result["is_generated"])
        self.assertIn("[00:00] Hola mundo", result["transcript"])
        self.assertIn("[01:02] Siguiente idea", result["transcript"])
        self.assertEqual(result["transcript_coverage_seconds"], 65.0)


class YouTubeVideoSearchTests(unittest.TestCase):
    def test_rejects_invalid_query_and_limit(self) -> None:
        invalid_query = asyncio.run(search_youtube_videos(" "))
        invalid_limit = asyncio.run(search_youtube_videos("python", max_results=11))
        self.assertEqual(invalid_query["status"], "invalid_input")
        self.assertEqual(invalid_limit["status"], "invalid_input")

    def test_extracts_only_youtube_videos_and_deduplicates(self) -> None:
        payload = {
            "success": True,
            "engine": "duckduckgo",
            "content": (
                "### Tutorial de Python\\n"
                "Source: https://www.youtube.com/watch?v=dQw4w9WgXcQ\\n"
                "Summary: Una introducción.\\n\\n"
                "---\\n\\n"
                "### Otro resultado\\n"
                "Source: https://example.com/article\\n"
                "Summary: No es un vídeo.\\n\\n"
                "---\\n\\n"
                "### Duplicado\\n"
                "Source: https://youtu.be/dQw4w9WgXcQ\\n"
                "Summary: Mismo vídeo."
            ),
        }
        with patch(
            "alice.youtube_transcripts.execute_web_search",
            return_value=payload,
        ) as search:
            result = asyncio.run(search_youtube_videos("python", max_results=3))
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["results"][0]["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(result["results"][0]["title"], "Tutorial de Python")
        search.assert_called_once_with("site:youtube.com/watch python", max_results=9)

    def test_reports_search_failure(self) -> None:
        with patch(
            "alice.youtube_transcripts.execute_web_search",
            return_value={"success": False, "engine": "duckduckgo", "message": "blocked"},
        ):
            result = asyncio.run(search_youtube_videos("python"))
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "search_failed")


if __name__ == "__main__":
    unittest.main()
