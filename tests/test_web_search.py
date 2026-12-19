from __future__ import annotations

import importlib.util
import os
import unittest
from unittest.mock import patch

from alice.web_search import (
    _DuckDuckGoParser,
    _extract_html_text,
    _extract_feed_content,
    _extract_page_metadata,
    read_web_article,
    _safe_public_url,
    compare_web_sources,
    resolve_engine,
    web_search,
)


class WebSearchConfigurationTests(unittest.TestCase):
    def test_auto_prefers_tavily(self) -> None:
        with patch.dict(os.environ, {"ALICE_WEB_SEARCH_ENGINE": "auto", "TAVILY_API_KEY": "x"}, clear=True):
            self.assertEqual(resolve_engine(), "tavily")

    def test_auto_uses_keyless_youcom_without_credentials(self) -> None:
        with patch.dict(os.environ, {"ALICE_WEB_SEARCH_ENGINE": "auto"}, clear=True):
            self.assertEqual(resolve_engine(), "youcom")

    def test_explicit_engine_wins(self) -> None:
        with patch.dict(os.environ, {"ALICE_WEB_SEARCH_ENGINE": "duckduckgo", "TAVILY_API_KEY": "x"}, clear=True):
            self.assertEqual(resolve_engine(), "duckduckgo")

    def test_unknown_engine_falls_back_to_auto(self) -> None:
        with patch.dict(os.environ, {"ALICE_WEB_SEARCH_ENGINE": "unknown"}, clear=True):
            self.assertEqual(resolve_engine(), "youcom")

    def test_private_ip_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _safe_public_url("http://127.0.0.1/admin")

    def test_local_hostname_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _safe_public_url("http://localhost/admin")

    def test_credentials_in_url_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _safe_public_url("https://user:pass@example.com/")

    def test_duckduckgo_parser_keeps_result_title_url_and_snippet(self) -> None:
        parser = _DuckDuckGoParser()
        parser.feed(
            '<a class="result__a" href="https://example.org">Example</a>'
            '<a class="result__snippet">A useful summary.</a>'
        )
        self.assertEqual(
            parser.items,
            [{"url": "https://example.org", "title": "Example", "summary": "A useful summary."}],
        )

    def test_scrapling_parser_extracts_main_content(self) -> None:
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch

        class FakeCandidate:
            def get_all_text(self, **kwargs: object) -> str:
                return "Main article content"

        class FakeSelector:
            def __init__(self, source: str, url: str) -> None:
                self.source = source
                self.url = url

            def css(self, selector: str) -> list[FakeCandidate]:
                return [FakeCandidate()]

        with patch.dict(sys.modules, {"scrapling": SimpleNamespace(Selector=FakeSelector)}):
            self.assertEqual(
                _extract_html_text("<html></html>", "https://example.org"),
                "Main article content",
            )

    def test_html_parser_fallback_works_without_scrapling(self) -> None:
        import sys
        from unittest.mock import patch

        with patch.dict(sys.modules, {"scrapling": None}):
            text = _extract_html_text(
                "<html><script>ignore()</script><body><p>Readable text</p></body></html>",
                "https://example.org",
            )
        self.assertEqual(text, "Readable text")


    def test_article_metadata_extracts_title_author_and_date(self):
        metadata = _extract_page_metadata("""
            <html><head>
              <title>Fallback title</title>
              <meta property="og:title" content="Article headline">
              <meta name="author" content="Jane Doe">
              <meta property="article:published_time" content="2026-12-16T08:00:00Z">
              <meta name="description" content="Short description">
            </head></html>
        """)
        self.assertEqual(metadata["title"], "Article headline")
        self.assertEqual(metadata["author"], "Jane Doe")
        self.assertEqual(metadata["published"], "2026-12-16T08:00:00Z")
        self.assertEqual(metadata["description"], "Short description")

    def test_article_metadata_falls_back_to_html_title(self):
        metadata = _extract_page_metadata("<title>Plain page title</title>")
        self.assertEqual(metadata["title"], "Plain page title")

    def test_article_reader_rejects_invalid_character_limit(self):
        import asyncio
        result = asyncio.run(read_web_article("https://8.8.8.8/article", max_chars=10))
        self.assertFalse(result["success"])
        self.assertIn("max_chars", result["message"])

    def test_article_reader_returns_bounded_content_and_metadata(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        payload = {
            "success": True, "url": "https://8.8.8.8/article",
            "title": "Example", "author": "Author", "published": "",
            "description": "", "content": "x" * 9000,
        }
        with patch("alice.web_search._fetch_page", new=AsyncMock(return_value=payload)):
            result = asyncio.run(read_web_article("https://8.8.8.8/article", max_chars=2000))
        self.assertTrue(result["success"])
        self.assertEqual(result["content_chars"], 2000)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["title"], "Example")


    def test_article_reader_supports_16000_character_limit(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        payload = {
            "success": True, "url": "https://8.8.8.8/article",
            "content": "x" * 20000,
        }
        with patch("alice.web_search._fetch_page", new=AsyncMock(return_value=payload)):
            result = asyncio.run(read_web_article("https://8.8.8.8/article", max_chars=16000))
        self.assertTrue(result["success"])
        self.assertEqual(result["content_chars"], 16000)
        self.assertTrue(result["truncated"])

    def test_source_comparison_requires_two_to_four_urls(self):
        import asyncio
        result = asyncio.run(compare_web_sources(["https://8.8.8.8/a"]))
        self.assertFalse(result["success"])
        self.assertIn("2 and 4", result["message"])

    def test_source_comparison_rejects_duplicate_urls(self):
        import asyncio
        result = asyncio.run(compare_web_sources([
            "https://8.8.8.8/a", "https://8.8.8.8/a",
        ]))
        self.assertFalse(result["success"])
        self.assertIn("two distinct", result["message"])

    def test_source_comparison_reads_sources_independently(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        async def fake_reader(url: str, max_chars: int):
            return {"success": True, "url": url, "content": f"Article at {url}", "truncated": False}

        with patch("alice.web_search.read_web_article", new=AsyncMock(side_effect=fake_reader)) as reader:
            result = asyncio.run(compare_web_sources([
                "https://8.8.8.8/a", "https://1.1.1.1/b",
            ]))
        self.assertTrue(result["success"])
        self.assertEqual(result["successful_count"], 2)
        self.assertEqual(len(result["sources"]), 2)
        self.assertEqual(reader.await_count, 2)

    def test_source_comparison_reports_insufficient_successes(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        async def fake_reader(url: str, max_chars: int):
            return {"success": url.endswith("/a"), "url": url, "content": "Readable" if url.endswith("/a") else "", "message": "blocked"}

        with patch("alice.web_search.read_web_article", new=AsyncMock(side_effect=fake_reader)):
            result = asyncio.run(compare_web_sources([
                "https://8.8.8.8/a", "https://1.1.1.1/b",
            ]))
        self.assertFalse(result["success"])
        self.assertEqual(result["successful_count"], 1)
        self.assertIn("not reliable", result["message"])

    def test_invalid_query_is_rejected_without_network(self) -> None:
        import asyncio
        result = asyncio.run(web_search("  "))
        self.assertFalse(result["success"])


@unittest.skipUnless(
    importlib.util.find_spec("feedparser"),
    "feedparser optional dependency is not installed",
)
class WebSearchFeedExtractionTests(unittest.TestCase):
    def test_rss_feed_extraction_preserves_titles_dates_and_links(self):
        source = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Python Blog</title>
          <item><title>Python release</title>
            <link>https://blog.python.org/2026/12/release.html</link>
            <pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate>
            <description><![CDATA[<p>Release announcement.</p>]]></description>
          </item>
        </channel></rss>"""
        result = _extract_feed_content(source)
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "Python Blog")
        self.assertIn("Python release", result["content"])
        self.assertIn("Tue, 15 Dec 2026 10:00:00 GMT", result["content"])
        self.assertIn("https://blog.python.org/2026/12/release.html", result["content"])
        self.assertIn("Release announcement.", result["content"])

    def test_atom_feed_extraction_preserves_entry_links(self):
        source = b"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Python Atom</title>
          <entry><title>Atom post</title>
            <link href="https://example.org/post" rel="alternate"/>
            <updated>2026-12-14T10:00:00Z</updated>
            <summary>Atom summary</summary>
          </entry>
        </feed>"""
        result = _extract_feed_content(source)
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "Python Atom")
        self.assertIn("Atom post", result["content"])
        self.assertIn("https://example.org/post", result["content"])
        self.assertIn("2026-12-14T10:00:00Z", result["content"])

    def test_empty_valid_rss_feed_is_preserved(self):
        source = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>arXiv cs.AI</title>
            <link>https://arxiv.org/</link>
            <description>AI research updates</description>
          </channel>
        </rss>"""
        result = _extract_feed_content(source)
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "arXiv cs.AI")
        self.assertIn("Entries: 0", result["content"])

    def test_non_feed_xml_returns_none(self):
        self.assertIsNone(_extract_feed_content(b"<root><message>not a feed</message></root>"))


if __name__ == "__main__":
    unittest.main()
