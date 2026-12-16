from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alice.rss_monitor import RSSStore, _FeedLinkParser


class RSSStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = RSSStore(str(Path(self.temp_dir.name) / "rss.db"))
        self.store.open()

    def tearDown(self):
        self.temp_dir.cleanup()


    def test_discovers_only_declared_rss_and_atom_alternate_links(self):
        parser = _FeedLinkParser()
        parser.feed("""
            <html><head>
              <link rel="alternate" type="application/rss+xml" href="/feed.xml" title="News">
              <link rel="alternate" type="application/atom+xml; charset=utf-8" href="/atom.xml">
              <link rel="stylesheet" type="text/css" href="/style.css">
              <link rel="alternate" type="text/html" href="/page">
            </head></html>
        """)
        self.assertEqual(len(parser.links), 2)
        self.assertEqual(parser.links[0]["href"], "/feed.xml")
        self.assertEqual(parser.links[0]["title"], "News")
        self.assertEqual(parser.links[1]["type"], "application/atom+xml")

    def test_add_feed_records_baseline_and_lists_it(self):
        result = self.store.add_feed(
            "https://example.org/feed.xml", "Example", "etag-1", "yesterday",
            [{"id": "post-1"}],
        )
        self.assertEqual(result["status"], "added")
        self.assertEqual(result["baseline_items"], 1)
        feeds = self.store.list_feeds()
        self.assertEqual(len(feeds), 1)
        self.assertEqual(feeds[0]["title"], "Example")

    def test_duplicate_feed_is_not_added_twice(self):
        first = self.store.add_feed("https://example.org/feed.xml", "Example", "", "", [])
        second = self.store.add_feed("https://example.org/feed.xml", "Example", "", "", [])
        self.assertEqual(first["status"], "added")
        self.assertEqual(second["status"], "exists")
        self.assertEqual(len(self.store.list_feeds()), 1)

    def test_only_unseen_items_are_returned(self):
        feed = self.store.add_feed(
            "https://example.org/feed.xml", "Example", "", "",
            [{"id": "old"}],
        )
        feed_id = feed["feed_id"]
        new = self.store.mark_new(
            feed_id, "etag-2", "today",
            [{"id": "old", "title": "Old"}, {"id": "new", "title": "New"}],
        )
        self.assertEqual([item["id"] for item in new], ["new"])
        self.assertEqual(self.store.mark_new(feed_id, "", "", [{"id": "new"}]), [])

    def test_remove_feed(self):
        feed = self.store.add_feed("https://example.org/feed.xml", "Example", "", "", [])
        self.assertTrue(self.store.remove_feed(feed["feed_id"]))
        self.assertFalse(self.store.remove_feed(feed["feed_id"]))
        self.assertEqual(self.store.list_feeds(), [])


if __name__ == "__main__":
    unittest.main()
