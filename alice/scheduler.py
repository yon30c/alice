"""Durable two-hour event reminders for every Nextcloud calendar."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_DATABASE_PATH = "/srv/alice/scheduler/scheduler.db"
DEFAULT_POLL_SECONDS = 60
REMINDER_OFFSET_MINUTES = 120
MAX_REMINDER_OFFSETS = 10
MAX_REMINDER_OFFSET_MINUTES = 525600


@dataclass(frozen=True, slots=True)
class ReminderPolicy:
    collection_url: str
    item_type: str
    uid: str
    offsets_minutes: tuple[int, ...]
    enabled: bool = True


def normalize_collection_url(value: str) -> str:
    if not value or len(value) > 2048:
        raise ValueError("A valid Nextcloud collection URL is required.")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("A valid Nextcloud collection URL is required.")
    path = parsed.path
    final_segment = path.rstrip("/").rsplit("/", 1)[-1]
    if final_segment.casefold().endswith(".ics"):
        path = path.rstrip("/").rsplit("/", 1)[0] + "/"
    elif not path.endswith("/"):
        path += "/"
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_source_datetime(
    value: str, timezone_name: str, *, task_due: bool = False
) -> datetime:
    if "T" not in value and " " not in value:
        parsed_date = date.fromisoformat(value)
        return datetime.combine(parsed_date, time(9, 0), tzinfo=ZoneInfo(timezone_name))
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed.astimezone(ZoneInfo(timezone_name))


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


class SchedulerStore:
    """SQLite persistence for event reminder plans and delivery state."""

    def __init__(self, path: str | Path = DEFAULT_DATABASE_PATH) -> None:
        self.path = Path(path)
        self._connection: sqlite3.Connection | None = None

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS reminder_policies (
                collection_url TEXT NOT NULL,
                item_type TEXT NOT NULL CHECK (item_type IN ('event', 'task')),
                uid TEXT NOT NULL,
                offsets_json TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (collection_url, item_type, uid)
            );
            CREATE TABLE IF NOT EXISTS planned_reminders (
                occurrence_key TEXT PRIMARY KEY,
                collection_url TEXT NOT NULL,
                item_type TEXT NOT NULL DEFAULT 'event',
                uid TEXT NOT NULL,
                occurrence_id TEXT NOT NULL,
                offset_minutes INTEGER NOT NULL DEFAULT 120,
                due_at_utc TEXT NOT NULL,
                remind_at_utc TEXT NOT NULL,
                source_signature TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'planned',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS planned_reminders_due_idx
                ON planned_reminders(state, remind_at_utc);
            """
        )
        legacy_policies = db.execute("SELECT * FROM reminder_policies").fetchall()
        with db:
            for policy in legacy_policies:
                canonical = normalize_collection_url(policy["collection_url"])
                if canonical != policy["collection_url"]:
                    db.execute(
                        """INSERT INTO reminder_policies
                           (collection_url, item_type, uid, offsets_json, enabled, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?)
                           ON CONFLICT(collection_url, item_type, uid) DO UPDATE SET
                           offsets_json=excluded.offsets_json, enabled=excluded.enabled,
                           updated_at=excluded.updated_at""",
                        (canonical, policy["item_type"], policy["uid"], policy["offsets_json"],
                         policy["enabled"], policy["updated_at"]),
                    )
                    db.execute(
                        "DELETE FROM reminder_policies WHERE collection_url=? AND item_type=? AND uid=?",
                        (policy["collection_url"], policy["item_type"], policy["uid"]),
                    )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(planned_reminders)")}
        for name, definition in (
            ("calendar_name", "TEXT NOT NULL DEFAULT ''"),
            ("summary", "TEXT NOT NULL DEFAULT ''"),
            ("sent_at", "TEXT"),
            ("last_error", "TEXT"),
            ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE planned_reminders ADD COLUMN {name} {definition}")
        db.commit()
        os.chmod(self.path, 0o600)
        self._connection = db

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RuntimeError("Scheduler store is not open.")
        return self._connection

    def set_policy(
        self, collection_url: str, item_type: str, uid: str,
        offsets_minutes: list[int] | tuple[int, ...],
    ) -> ReminderPolicy:
        if item_type not in {"event", "task"}:
            raise ValueError("item_type must be 'event' or 'task'.")
        collection_url = normalize_collection_url(collection_url)
        if not uid or len(uid) > 500:
            raise ValueError("A valid Nextcloud item UID is required.")
        offsets = tuple(sorted(set(offsets_minutes)))
        if len(offsets) > MAX_REMINDER_OFFSETS:
            raise ValueError(f"At most {MAX_REMINDER_OFFSETS} reminder offsets are allowed.")
        if any(not isinstance(value, int) or value < 0 or value > MAX_REMINDER_OFFSET_MINUTES for value in offsets):
            raise ValueError("Reminder offsets must be integers between 0 and 525600 minutes.")
        now = _utc_iso(_utc_now())
        with self._db():
            self._db().execute(
                """INSERT INTO reminder_policies
                   (collection_url, item_type, uid, offsets_json, enabled, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(collection_url, item_type, uid) DO UPDATE SET
                   offsets_json=excluded.offsets_json, enabled=excluded.enabled, updated_at=excluded.updated_at""",
                (collection_url, item_type, uid, json.dumps(offsets), int(bool(offsets)), now),
            )
        return ReminderPolicy(collection_url, item_type, uid, offsets, bool(offsets))

    def get_policy(self, collection_url: str, item_type: str, uid: str) -> ReminderPolicy | None:
        collection_url = normalize_collection_url(collection_url)
        row = self._db().execute(
            "SELECT * FROM reminder_policies WHERE collection_url=? AND item_type=? AND uid=?",
            (collection_url, item_type, uid),
        ).fetchone()
        if row is None:
            return None
        return ReminderPolicy(row["collection_url"], row["item_type"], row["uid"], tuple(json.loads(row["offsets_json"])), bool(row["enabled"]))

    def policies(self) -> list[ReminderPolicy]:
        rows = self._db().execute("SELECT * FROM reminder_policies WHERE enabled=1").fetchall()
        return [ReminderPolicy(row["collection_url"], row["item_type"], row["uid"], tuple(json.loads(row["offsets_json"])), bool(row["enabled"])) for row in rows]

    def planned_count(self) -> int:
        row = self._db().execute("SELECT COUNT(*) AS count FROM planned_reminders WHERE state='planned'").fetchone()
        return int(row["count"])

    def reconcile_item(
        self, policy: ReminderPolicy, *, occurrence_id: str,
        due_at: datetime, source_signature: str,
    ) -> set[str]:
        now = _utc_iso(_utc_now())
        due_utc = _utc_iso(due_at)
        seen: set[str] = set()
        with self._db():
            for offset in policy.offsets_minutes:
                key = hashlib.sha256("\0".join(
                    (policy.collection_url, policy.item_type, policy.uid, occurrence_id, str(offset))
                ).encode("utf-8")).hexdigest()
                seen.add(key)
                self._db().execute(
                    """INSERT INTO planned_reminders (
                       occurrence_key, collection_url, item_type, uid, occurrence_id,
                       offset_minutes, due_at_utc, remind_at_utc, source_signature,
                       state, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                       ON CONFLICT(occurrence_key) DO UPDATE SET
                       due_at_utc=excluded.due_at_utc, remind_at_utc=excluded.remind_at_utc,
                       source_signature=excluded.source_signature, state='planned',
                       updated_at=excluded.updated_at
                       WHERE planned_reminders.state != 'obsolete'
                       OR planned_reminders.source_signature != excluded.source_signature""",
                    (key, policy.collection_url, policy.item_type, policy.uid, occurrence_id,
                     offset, due_utc, _utc_iso(due_at - timedelta(minutes=offset)),
                     source_signature, now, now),
                )
        return seen

    def obsolete_missing(self, collection_url: str, item_type: str, seen_keys: set[str]) -> int:
        rows = self._db().execute(
            "SELECT occurrence_key FROM planned_reminders WHERE collection_url=? AND item_type=? AND state='planned'",
            (collection_url, item_type),
        ).fetchall()
        missing = [row["occurrence_key"] for row in rows if row["occurrence_key"] not in seen_keys]
        if missing:
            now = _utc_iso(_utc_now())
            with self._db():
                self._db().executemany(
                    "UPDATE planned_reminders SET state='obsolete', updated_at=? WHERE occurrence_key=? AND state='planned'",
                    [(now, key) for key in missing],
                )
        return len(missing)

    def reconcile_event(
        self,
        *,
        collection_url: str,
        calendar_name: str,
        uid: str,
        occurrence_id: str,
        due_at: datetime,
        summary: str,
    ) -> str:
        import hashlib

        key = hashlib.sha256(
            "\0".join((collection_url, uid, occurrence_id, str(REMINDER_OFFSET_MINUTES))).encode("utf-8")
        ).hexdigest()
        now = _utc_iso(_utc_now())
        due_utc = _utc_iso(due_at)
        remind_utc = _utc_iso(due_at - timedelta(minutes=REMINDER_OFFSET_MINUTES))
        signature = json.dumps(
            {"due": due_utc, "summary": summary, "calendar": calendar_name},
            ensure_ascii=False,
            sort_keys=True,
        )
        with self._db():
            self._db().execute(
                """
                INSERT INTO planned_reminders (
                    occurrence_key, collection_url, item_type, uid, occurrence_id,
                    offset_minutes, due_at_utc, remind_at_utc, source_signature,
                    state, created_at, updated_at, calendar_name, summary
                ) VALUES (?, ?, 'event', ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?)
                ON CONFLICT(occurrence_key) DO UPDATE SET
                    due_at_utc=excluded.due_at_utc,
                    remind_at_utc=excluded.remind_at_utc,
                    source_signature=excluded.source_signature,
                    calendar_name=excluded.calendar_name,
                    summary=excluded.summary,
                    state='planned',
                    updated_at=excluded.updated_at
                WHERE planned_reminders.sent_at IS NULL
                """,
                (
                    key, collection_url, uid, occurrence_id, REMINDER_OFFSET_MINUTES,
                    due_utc, remind_utc, signature, now, now, calendar_name, summary,
                ),
            )
        return key

    def obsolete_missing(
        self,
        collection_url: str,
        item_type_or_seen: str | set[str],
        seen_keys: set[str] | None = None,
    ) -> int:
        if seen_keys is None:
            item_type = None
            seen = item_type_or_seen
        else:
            item_type = str(item_type_or_seen)
            seen = seen_keys
        query = (
            "SELECT occurrence_key FROM planned_reminders "
            "WHERE collection_url=? AND state='planned' AND sent_at IS NULL"
        )
        params: list[Any] = [collection_url]
        if item_type is not None:
            query += " AND item_type=?"
            params.append(item_type)
        rows = self._db().execute(query, params).fetchall()
        missing = [row["occurrence_key"] for row in rows if row["occurrence_key"] not in seen]
        if missing:
            now = _utc_iso(_utc_now())
            with self._db():
                self._db().executemany(
                    "UPDATE planned_reminders SET state='obsolete', updated_at=? WHERE occurrence_key=?",
                    [(now, key) for key in missing],
                )
        return len(missing)

    def obsolete_unlisted_calendars(self, active_collection_urls: set[str]) -> int:
        rows = self._db().execute(
            "SELECT DISTINCT collection_url FROM planned_reminders WHERE state='planned' AND sent_at IS NULL"
        ).fetchall()
        stale = [row["collection_url"] for row in rows if row["collection_url"] not in active_collection_urls]
        if not stale:
            return 0
        now = _utc_iso(_utc_now())
        with self._db():
            self._db().executemany(
                "UPDATE planned_reminders SET state='obsolete', updated_at=? WHERE collection_url=? AND state='planned' AND sent_at IS NULL",
                [(now, url) for url in stale],
            )
        return len(stale)

    def due_reminders(
        self, collection_urls: set[str], limit: int = 50
    ) -> list[dict[str, Any]]:
        if not collection_urls:
            return []
        now = _utc_iso(_utc_now())
        placeholders = ",".join("?" for _ in collection_urls)
        rows = self._db().execute(
            f"""
            SELECT occurrence_key, collection_url, calendar_name, summary,
                   due_at_utc, remind_at_utc, attempts
            FROM planned_reminders
            WHERE state='planned' AND sent_at IS NULL
              AND remind_at_utc<=? AND due_at_utc>?
              AND collection_url IN ({placeholders})
            ORDER BY remind_at_utc LIMIT ?
            """,
            (now, now, *sorted(collection_urls), limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def mark_sent(self, occurrence_key: str) -> None:
        now = _utc_iso(_utc_now())
        with self._db():
            self._db().execute(
                """
                UPDATE planned_reminders
                SET sent_at=?, last_error=NULL, updated_at=?
                WHERE occurrence_key=? AND sent_at IS NULL
                """,
                (now, now, occurrence_key),
            )

    def mark_failed(self, occurrence_key: str, error_type: str) -> None:
        now = _utc_iso(_utc_now())
        with self._db():
            self._db().execute(
                """
                UPDATE planned_reminders
                SET attempts=attempts+1, last_error=?, updated_at=?
                WHERE occurrence_key=? AND sent_at IS NULL
                """,
                (error_type[:80], now, occurrence_key),
            )


class SchedulerWorker:
    """Reconcile all calendars and deliver durable reminders to the private Telegram chat."""

    def __init__(
        self,
        store: SchedulerStore,
        nextcloud: Any,
        timezone_name: str,
        telegram_token: str,
        telegram_chat_id: int,
        poll_seconds: int = DEFAULT_POLL_SECONDS,
    ) -> None:
        self.store = store
        self.nextcloud = nextcloud
        self.timezone_name = timezone_name
        self.telegram_token = telegram_token.strip()
        self.telegram_chat_id = telegram_chat_id
        self.poll_seconds = max(15, poll_seconds)

    async def run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("Alice reminder cycle failed (%s).", type(error).__name__)
            await asyncio.sleep(self.poll_seconds)

    async def poll_once(self) -> None:
        if not self.nextcloud.config.read_enabled:
            return
        discovery = await asyncio.to_thread(self.nextcloud.list_calendars)
        calendars = discovery.get("calendars") if discovery.get("status") == "success" else None
        if not isinstance(calendars, list):
            raise RuntimeError("Nextcloud calendar discovery failed.")
        now = datetime.now(ZoneInfo(self.timezone_name))
        range_start = (now - timedelta(days=1)).isoformat()
        range_end = (now + timedelta(days=365)).isoformat()

        active_collections = {
            item.get("url") for item in calendars
            if isinstance(item, dict) and isinstance(item.get("url"), str)
        }
        self.store.obsolete_unlisted_calendars(active_collections)

        reconciled_collections: set[str] = set()
        for calendar in calendars:
            if not isinstance(calendar, dict):
                continue
            name, collection_url = calendar.get("name"), calendar.get("url")
            if not isinstance(name, str) or not name or not isinstance(collection_url, str) or not collection_url:
                continue
            try:
                result = await asyncio.to_thread(
                    self.nextcloud.list_events,
                    name,
                    range_start,
                    range_end,
                )
                if result.get("status") != "success" or not isinstance(result.get("events"), list):
                    raise RuntimeError("Calendar event query failed.")
                seen: set[str] = set()
                for event in result["events"]:
                    uid, start = event.get("uid"), event.get("start")
                    if (
                        not uid
                        or not isinstance(start, str)
                        or "T" not in start
                        or (event.get("status") or "").upper() == "CANCELLED"
                    ):
                        continue
                    try:
                        due_at = _parse_source_datetime(start, self.timezone_name)
                    except ValueError:
                        logger.warning("Alice skipped an event with an unsupported start date (calendar=%s).", name[:80])
                        continue
                    if due_at <= now:
                        continue
                    occurrence_id = str(event.get("recurrence_id") or start)
                    seen.add(
                        self.store.reconcile_event(
                            collection_url=collection_url,
                            calendar_name=name,
                            uid=str(uid),
                            occurrence_id=occurrence_id,
                            due_at=due_at,
                            summary=str(event.get("summary") or "Evento sin título"),
                        )
                    )
                self.store.obsolete_missing(collection_url, seen)
                reconciled_collections.add(collection_url)
            except Exception as error:
                logger.warning(
                    "Alice could not reconcile calendar %s (%s).",
                    name[:100],
                    type(error).__name__,
                )

        await self._deliver_due(reconciled_collections)

    async def _deliver_due(self, reconciled_collections: set[str]) -> None:
        for reminder in self.store.due_reminders(reconciled_collections):
            due_at = datetime.fromisoformat(reminder["due_at_utc"]).astimezone(
                ZoneInfo(self.timezone_name)
            )
            text = (
                f"⏰ Dentro de dos horas: {reminder['summary']}\n"
                f"Calendario: {reminder['calendar_name']}\n"
                f"Hora: {due_at.strftime('%d/%m/%Y a las %H:%M')}"
            )
            try:
                await asyncio.to_thread(self._send_telegram_message, text)
                self.store.mark_sent(reminder["occurrence_key"])
                logger.info("Alice event reminder delivered (calendar=%s).", reminder["calendar_name"][:80])
            except Exception as error:
                self.store.mark_failed(reminder["occurrence_key"], type(error).__name__)
                logger.warning("Alice event reminder delivery failed (%s).", type(error).__name__)

    def _send_telegram_message(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
        payload = json.dumps(
            {
                "chat_id": self.telegram_chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise RuntimeError("Telegram rejected reminder delivery.")
