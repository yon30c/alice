"""Durable two-hour event reminders for every Nextcloud calendar."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_DATABASE_PATH = "/srv/alice/scheduler/scheduler.db"
DEFAULT_POLL_SECONDS = 60
REMINDER_OFFSET_MINUTES = 120


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_source_datetime(value: str, timezone_name: str) -> datetime:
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

    def obsolete_missing(self, collection_url: str, seen_keys: set[str]) -> int:
        rows = self._db().execute(
            """
            SELECT occurrence_key FROM planned_reminders
            WHERE collection_url=? AND state='planned' AND sent_at IS NULL
            """,
            (collection_url,),
        ).fetchall()
        missing = [row["occurrence_key"] for row in rows if row["occurrence_key"] not in seen_keys]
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

    def due_reminders(self, limit: int = 50) -> list[dict[str, Any]]:
        now = _utc_iso(_utc_now())
        rows = self._db().execute(
            """
            SELECT occurrence_key, calendar_name, summary, due_at_utc, remind_at_utc,
                   attempts
            FROM planned_reminders
            WHERE state='planned' AND sent_at IS NULL
              AND remind_at_utc<=? AND due_at_utc>?
            ORDER BY remind_at_utc LIMIT ?
            """,
            (now, now, limit),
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
            except Exception as error:
                logger.warning(
                    "Alice could not reconcile calendar %s (%s).",
                    name[:100],
                    type(error).__name__,
                )

        await self._deliver_due()

    async def _deliver_due(self) -> None:
        for reminder in self.store.due_reminders():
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
