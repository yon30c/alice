from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from alice.web_search import (
    _DuckDuckGoParser,
    _extract_html_text,
    _extract_page_metadata,
    read_web_article,
    _safe_public_url,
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

    def test_invalid_query_is_rejected_without_network(self) -> None:
        import asyncio
        result = asyncio.run(web_search("  "))
        self.assertFalse(result["success"])


if __name__ == "__main__":
    unittest.main()
