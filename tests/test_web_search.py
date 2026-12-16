from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from alice.web_search import _safe_public_url, resolve_engine, web_search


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

    def test_invalid_query_is_rejected_without_network(self) -> None:
        import asyncio
        result = asyncio.run(web_search("  "))
        self.assertFalse(result["success"])


if __name__ == "__main__":
    unittest.main()
