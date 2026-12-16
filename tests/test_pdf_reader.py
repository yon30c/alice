from __future__ import annotations

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alice.pdf_reader import _extract_pdf_text, read_web_pdf


class FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def extract_text(self) -> str:
        return self._text


class FakePdfReader:
    def __init__(self, stream: object, strict: bool = False) -> None:
        self.is_encrypted = False
        self.pages = [FakePage("First page text"), FakePage("Second page text")]
        self.metadata = SimpleNamespace(title="Test PDF")


class PdfReaderTests(unittest.TestCase):
    def test_extracts_text_and_metadata_with_page_bound(self) -> None:
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=FakePdfReader)}):
            result = _extract_pdf_text(b"%PDF-test", max_pages=1)

        self.assertTrue(result["success"])
        self.assertEqual(result["title"], "Test PDF")
        self.assertEqual(result["pages_total"], 2)
        self.assertEqual(result["pages_read"], 1)
        self.assertIn("First page text", result["content"])
        self.assertNotIn("Second page text", result["content"])
        self.assertTrue(result["truncated"])

    def test_encrypted_pdf_is_rejected(self) -> None:
        class EncryptedReader(FakePdfReader):
            def __init__(self, stream: object, strict: bool = False) -> None:
                super().__init__(stream, strict)
                self.is_encrypted = True

        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=EncryptedReader)}):
            with self.assertRaisesRegex(ValueError, "password-protected"):
                _extract_pdf_text(b"%PDF-test", max_pages=1)

    def test_missing_pypdf_has_install_guidance(self) -> None:
        with patch.dict(sys.modules, {"pypdf": None}):
            with self.assertRaisesRegex(RuntimeError, "uv sync --extra documents"):
                _extract_pdf_text(b"%PDF-test", max_pages=1)

    def test_page_limit_is_validated_without_network(self) -> None:
        result = asyncio.run(read_web_pdf("https://example.org/file.pdf", max_pages=31))
        self.assertFalse(result["success"])
        self.assertIn("between 1 and 30", result["message"])

    def test_private_url_is_rejected(self) -> None:
        result = asyncio.run(read_web_pdf("http://127.0.0.1/private.pdf"))
        self.assertFalse(result["success"])
        self.assertIn("non-public", result["message"])


if __name__ == "__main__":
    unittest.main()
