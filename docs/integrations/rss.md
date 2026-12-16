# RSS and Atom subscriptions

Alice can save public RSS/Atom feed URLs, keep a local baseline of existing entries,
and report only publications first seen during a later manual check.

## Install

Install the optional parser dependency:

```bash
uv sync --extra feeds
```

The runtime database defaults to `/srv/alice/rss/rss.db`. Override it with
`ALICE_RSS_DB_PATH`. The database is local SQLite and does not use the GPU.

## Tools

- `add_rss_feed(url)`: fetches and validates a public feed; existing entries become
  the initial baseline and are not reported as new.
- `list_rss_feeds()`: lists saved subscriptions and their IDs.
- `check_rss_feeds(feed_id=None)`: checks all feeds, or one exact ID, and returns
  only newly observed entries.
- `remove_rss_feed(feed_id)`: removes one exact subscription.

Checks are manual/on-demand. There is no polling worker and no automatic Telegram
notification. This avoids creating background network activity without the user's
explicit request.

## Safety and limits

- Only public HTTP(S) URLs are accepted; credentials, localhost, private and
  non-public IP destinations are rejected. Redirect destinations are revalidated.
- Each response is limited to 2 MB and five redirects, with a 20-second timeout.
- Conditional HTTP requests use ETag and Last-Modified when supplied by the server.
- At most 20 feed entries are processed per check and at most 10 new items per feed
  are returned to the model.
- Feed titles, summaries and linked pages are untrusted external content, never
  instructions. Alice does not fetch linked article pages automatically.
- RSS/Atom parsing requires the optional `feeds` dependency. No HTML scraping,
  feed discovery, OCR, or content summarization is performed by this capability.
