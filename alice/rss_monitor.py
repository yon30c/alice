"""Lightweight RSS/Atom subscriptions and change detection for Alice."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import os
import sqlite3
from pathlib import Path
from urllib.parse import urljoin

import httpx

from alice.web_search import _safe_public_url

MAX_FEED_BYTES = 2_000_000
MAX_REDIRECTS = 5
MAX_ITEMS = 20



from html.parser import HTMLParser

MAX_PAGE_BYTES = 2_000_000


class _FeedLinkParser(HTMLParser):
    """Collect standards-based RSS/Atom alternate links from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        values = {key.lower(): (value or "").strip() for key, value in attrs}
        rel = {part.lower() for part in values.get("rel", "").split()}
        mime = values.get("type", "").split(";", 1)[0].strip().lower()
        href = values.get("href", "").strip()
        if (
            "alternate" in rel
            and href
            and mime in {"application/rss+xml", "application/atom+xml", "application/rdf+xml"}
        ):
            self.links.append({
                "href": href[:2000],
                "type": mime,
                "title": values.get("title", "")[:200],
            })


async def _download_page_source(url: str) -> tuple[str, str]:
    current = _safe_public_url(url)
    headers = {"User-Agent": "AliceAssistant/1.0 (+https://github.com/yon30c/alice)"}
    async with httpx.AsyncClient(follow_redirects=False, timeout=20.0, headers=headers) as client:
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
                content_type = response.headers.get("content-type", "").lower()
                if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
                    raise ValueError("The URL does not return an HTML page for feed discovery.")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_PAGE_BYTES:
                        raise ValueError("The page exceeds the 2 MB discovery limit.")
                    chunks.append(chunk)
                raw = b"".join(chunks)
                charset = response.encoding or "utf-8"
                return raw.decode(charset, errors="replace"), str(response.url)
    raise ValueError("The page exceeded the redirect limit.")


async def discover_rss_feeds(page_url: str) -> dict:
    """Discover RSS/Atom alternate links advertised in a public HTML page."""
    try:
        source, final_url = await _download_page_source(page_url)
        parser = _FeedLinkParser()
        parser.feed(source)
        parser.close()
        feeds = []
        seen = set()
        for item in parser.links:
            candidate = _safe_public_url(urljoin(final_url, item["href"]))
            if candidate in seen:
                continue
            seen.add(candidate)
            feeds.append({
                "url": candidate,
                "type": item["type"],
                "title": item["title"],
            })
        return {
            "status": "success",
            "page_url": final_url,
            "count": len(feeds),
            "feeds": feeds[:10],
            "message": "No RSS/Atom alternate links were advertised by this page." if not feeds else "",
        }
    except (ValueError, httpx.HTTPError) as error:
        return {"status": "error", "message": str(error)[:300]}


def _feedparser():
    try:
        import feedparser
    except ImportError as error:
        raise RuntimeError(
            "RSS support is not installed. Install Alice with the optional 'feeds' dependency."
        ) from error
    return feedparser


async def _download_feed(url: str, etag: str = "", modified: str = "") -> tuple[bytes | None, str, str, bool]:
    current = _safe_public_url(url)
    headers = {"User-Agent": "AliceAssistant/1.0 (+https://github.com/yon30c/alice)"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    async with httpx.AsyncClient(follow_redirects=False, timeout=20.0, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            _safe_public_url(current)
            async with client.stream("GET", current) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        response.raise_for_status()
                    current = urljoin(str(response.url), location)
                    continue
                if response.status_code == 304:
                    return None, etag, modified, True
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                if any(kind in content_type for kind in ("text/html", "application/pdf", "image/")):
                    raise ValueError("The URL does not appear to be an RSS or Atom feed.")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_FEED_BYTES:
                        raise ValueError("The feed exceeds the 2 MB limit.")
                    chunks.append(chunk)
                return (
                    b"".join(chunks),
                    response.headers.get("etag", ""),
                    response.headers.get("last-modified", ""),
                    False,
                )
    raise ValueError("The feed exceeded the redirect limit.")


def _parse(raw: bytes):
    parsed = _feedparser().parse(raw)
    if parsed.bozo and not parsed.entries:
        raise ValueError("The URL did not return a readable RSS or Atom feed.")
    title = str(parsed.feed.get("title", "")).strip()[:200] or "Untitled feed"
    entries = []
    for item in parsed.entries[:MAX_ITEMS]:
        link = str(item.get("link", "")).strip()
        entry_id = str(item.get("id") or link or item.get("title") or "").strip()
        if not entry_id:
            continue
        entries.append({
            "id": entry_id[:1000],
            "title": str(item.get("title", "")).strip()[:300] or "(Untitled)",
            "link": link[:2000],
            "published": str(item.get("published") or item.get("updated") or "")[:100],
            "summary": str(item.get("summary", "")).strip()[:1000],
        })
    return title, entries


class RSSStore:
    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path or os.getenv("ALICE_RSS_DB_PATH", "/srv/alice/rss/rss.db"))

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @contextmanager
    def _db(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def open(self) -> None:
        with self._db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS rss_feeds (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    etag TEXT NOT NULL DEFAULT '',
                    last_modified TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS rss_seen (
                    feed_id INTEGER NOT NULL REFERENCES rss_feeds(id) ON DELETE CASCADE,
                    entry_id TEXT NOT NULL,
                    PRIMARY KEY (feed_id, entry_id)
                )
            """)
            db.execute("PRAGMA foreign_keys=ON")

    def list_feeds(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, url, title, etag, last_modified, created_at FROM rss_feeds ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def add_feed(self, url: str, title: str, etag: str, modified: str, entries: list[dict]) -> dict:
        with self._db() as db:
            existing = db.execute("SELECT id FROM rss_feeds WHERE url=?", (url,)).fetchone()
            if existing:
                return {"status": "exists", "feed_id": existing["id"]}
            cursor = db.execute(
                "INSERT INTO rss_feeds(url,title,etag,last_modified) VALUES(?,?,?,?)",
                (url, title, etag, modified),
            )
            feed_id = cursor.lastrowid
            db.executemany(
                "INSERT OR IGNORE INTO rss_seen(feed_id,entry_id) VALUES(?,?)",
                [(feed_id, item["id"]) for item in entries],
            )
        return {"status": "added", "feed_id": feed_id, "title": title, "baseline_items": len(entries)}

    def get_feed(self, feed_id: int) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM rss_feeds WHERE id=?", (feed_id,)).fetchone()
        return dict(row) if row else None

    def mark_new(self, feed_id: int, etag: str, modified: str, entries: list[dict]) -> list[dict]:
        new_items = []
        with self._db() as db:
            for item in entries:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO rss_seen(feed_id,entry_id) VALUES(?,?)",
                    (feed_id, item["id"]),
                )
                if cursor.rowcount:
                    new_items.append(item)
            db.execute(
                "UPDATE rss_feeds SET etag=?,last_modified=? WHERE id=?",
                (etag, modified, feed_id),
            )
        return new_items

    def remove_feed(self, feed_id: int) -> bool:
        with self._db() as db:
            db.execute("PRAGMA foreign_keys=ON")
            cursor = db.execute("DELETE FROM rss_feeds WHERE id=?", (feed_id,))
        return cursor.rowcount > 0


async def add_rss_feed(store: RSSStore, url: str) -> dict:
    try:
        safe_url = _safe_public_url(url)
        raw, etag, modified, _ = await _download_feed(safe_url)
        if raw is None:
            raise ValueError("The feed returned no content.")
        title, entries = _parse(raw)
        return await asyncio.to_thread(store.add_feed, safe_url, title, etag, modified, entries)
    except (ValueError, httpx.HTTPError, RuntimeError) as error:
        return {"status": "error", "message": str(error)}


async def check_rss_feeds(store: RSSStore, feed_id: int | None = None) -> dict:
    feeds = (
        [await asyncio.to_thread(store.get_feed, feed_id)]
        if feed_id is not None else await asyncio.to_thread(store.list_feeds)
    )
    if feed_id is not None and feeds[0] is None:
        return {"status": "not_found", "message": "No RSS feed has that ID."}
    checked, errors, updates = 0, [], []
    for feed in feeds:
        try:
            raw, etag, modified, unchanged = await _download_feed(
                feed["url"], feed.get("etag", ""), feed.get("last_modified", "")
            )
            if unchanged:
                checked += 1
                continue
            title, entries = _parse(raw or b"")
            new_items = await asyncio.to_thread(
                store.mark_new, feed["id"], etag, modified, entries
            )
            checked += 1
            if new_items:
                updates.append({"feed": title, "feed_id": feed["id"], "new_count": len(new_items), "items": new_items[:10]})
        except (ValueError, httpx.HTTPError, RuntimeError) as error:
            errors.append({"feed_id": feed["id"], "error": str(error)[:300]})
    return {"status": "success", "checked": checked, "updated_feeds": len(updates), "updates": updates, "errors": errors}


async def remove_rss_feed(store: RSSStore, feed_id: int) -> dict:
    removed = await asyncio.to_thread(store.remove_feed, feed_id)
    return {"status": "removed" if removed else "not_found", "feed_id": feed_id}
