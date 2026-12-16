"""Bounded text extraction from public PDF URLs."""

from __future__ import annotations

import asyncio
import logging
from io import BytesIO
from urllib.parse import urljoin

import httpx

from alice.web_search import _safe_public_url

logger = logging.getLogger(__name__)

MAX_PDF_BYTES = 12 * 1024 * 1024
MAX_PDF_PAGES = 30
MAX_PDF_CHARS = 12_000
MAX_REDIRECTS = 5


def _extract_pdf_text(data: bytes, max_pages: int) -> dict:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError(
            "PDF reading is optional. Install it with: uv sync --extra documents"
        ) from None

    reader = PdfReader(BytesIO(data), strict=False)
    if reader.is_encrypted:
        raise ValueError("This PDF is password-protected; encrypted PDFs are not supported.")
    page_count = len(reader.pages)
    if page_count == 0:
        raise ValueError("The PDF contains no pages.")

    selected_count = min(page_count, max_pages)
    chunks: list[str] = []
    chars = 0
    pages_read = 0
    for index in range(selected_count):
        pages_read += 1
        page_text = (reader.pages[index].extract_text() or "").strip()
        if not page_text:
            continue
        block = f"--- Page {index + 1} ---\n{page_text}"
        remaining = MAX_PDF_CHARS - chars
        if remaining <= 0:
            break
        if len(block) > remaining:
            block = block[:remaining]
        chunks.append(block)
        chars += len(block)
        if chars >= MAX_PDF_CHARS:
            break

    content = "\n\n".join(chunks).strip()
    if not content:
        raise ValueError(
            "No selectable text was found. This may be a scanned PDF; OCR is not included."
        )
    metadata = reader.metadata
    title = str(metadata.title).strip() if metadata and metadata.title else ""
    return {
        "success": True,
        "title": title or None,
        "pages_total": page_count,
        "pages_read": pages_read,
        "content": content,
        "truncated": page_count > pages_read or chars >= MAX_PDF_CHARS,
    }


async def read_web_pdf(url: str, max_pages: int = 10) -> dict:
    """Download and extract a bounded amount of text from a public PDF URL."""
    if not 1 <= max_pages <= MAX_PDF_PAGES:
        return {
            "success": False,
            "message": f"max_pages must be between 1 and {MAX_PDF_PAGES}.",
        }

    try:
        current = _safe_public_url(url)
        headers = {\n            "User-Agent": "AliceAssistant/1.0 (+https://github.com/yon30c/alice)"\n        }
        async with httpx.AsyncClient(
            follow_redirects=False, timeout=30.0, headers=headers
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                _safe_public_url(current)
                async with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            response.raise_for_status()
                        current = urljoin(str(response.url), location)
                        continue
                    response.raise_for_status()
                    content_length = response.headers.get("content-length")
                    if content_length and int(content_length) > MAX_PDF_BYTES:
                        raise ValueError("The PDF exceeds the 12 MB download limit.")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_PDF_BYTES:
                            raise ValueError("The PDF exceeds the 12 MB download limit.")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    if not data.startswith(b"%PDF-"):
                        raise ValueError("The URL did not return a valid PDF file.")
                    result = await asyncio.wait_for(
                        asyncio.to_thread(_extract_pdf_text, data, max_pages),
                        timeout=30.0,
                    )
                    result["url"] = current
                    return result
            raise ValueError(f"URL exceeded the maximum of {MAX_REDIRECTS} redirects.")
    except Exception as exc:
        logger.warning("Alice PDF extraction failed (%s)", type(exc).__name__)
        return {"success": False, "url": url, "message": str(exc)}


__all__ = ["read_web_pdf"]
