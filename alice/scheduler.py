"""Durable, local reminder planning for Alice.

Delivery is intentionally out of scope in this first scheduler slice. The worker
only reconciles Nextcloud state into SQLite plans; it never sends notifications.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DEFAULT_DATABASE_PATH = "/srv/alice/scheduler/scheduler.db"
DEFAULT_TASK_DUE_TIME = time(9, 0)
DEFAULT_POLL_SECONDS = 60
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
    """Normalize a CalDAV collection or resource URL to its collection URL.

    CalDAV item hrefs commonly end in a .ics resource filename; scheduler
    policies must instead use the parent collection URL returned by discovery.
    """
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


def _parse_source_datetime(value: str, timezone_name: str, *, task_due: bool = False) -> datetime:
    """Parse CalDAV date/date-time values into an aware local datetime."""
    zone = ZoneInfo(timezone_name)
    if "T" not in value and " " not in value:
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError("Unsupported CalDAV date value.") from error
        local_due_time = DEFAULT_TASK_DUE_TIME if task_due else time(9, 0)
        return datetime.combine(parsed_date, local_due_time, tzinfo=zone)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Unsupported CalDAV date-time value.") from error
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


def _utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _occurrence_key(
    collection_url: str,
    item_type: str,
    uid: str,
    occurrence_id: str,
    offset_minutes: int,
) -> str:
    raw = "\\0".join(
        (collection_url, item_type, uid, occurrence_id, str(offset_minutes))
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SchedulerStore:
    """SQLite persistence for per-item policies and planned reminder occurrences."""

    def __init__(self, path: str | Path = DEFAULT_DATABASE_PATH) -> None:
        self.path = Path(path)
        self._connection: sqlite3.Connection | None = None

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.executescript(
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
                item_type TEXT NOT NULL CHECK (item_type IN ('event', 'task')),
                uid TEXT NOT NULL,
                occurrence_id TEXT NOT NULL,
                offset_minutes INTEGER NOT NULL,
                due_at_utc TEXT NOT NULL,
                remind_at_utc TEXT NOT NULL,
                source_signature TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('planned', 'obsolete')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS planned_reminders_due_idx
                ON planned_reminders(state, remind_at_utc);
            CREATE INDEX IF NOT EXISTS planned_reminders_source_idx
                ON planned_reminders(collection_url, item_type, uid, state);
            """
        )
        # Repair policies written by earlier versions with an individual .ics
        # resource URL instead of the parent calendar collection URL.
        legacy_rows = connection.execute(
            """
            SELECT collection_url, item_type, uid, offsets_json, enabled, updated_at
            FROM reminder_policies
            """
        ).fetchall()
        with connection:
            for row in legacy_rows:
                canonical_url = normalize_collection_url(row["collection_url"])
                if canonical_url != row["collection_url"]:
                    connection.execute(
                        """
                        INSERT INTO reminder_policies
                            (collection_url, item_type, uid, offsets_json, enabled, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(collection_url, item_type, uid) DO UPDATE SET
                            offsets_json=excluded.offsets_json,
                            enabled=excluded.enabled,
                            updated_at=excluded.updated_at
                        """,
                        (
                            canonical_url, row["item_type"], row["uid"],
                            row["offsets_json"], row["enabled"], row["updated_at"],
                        ),
                    )
                    connection.execute(
                        """
                        DELETE FROM reminder_policies
                        WHERE collection_url=? AND item_type=? AND uid=?
                        """,
                        (row["collection_url"], row["item_type"], row["uid"]),
                    )
        os.chmod(self.path, 0o600)
        self._connection = connection

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RuntimeError("Scheduler store is not open.")
        return self._connection

    def set_policy(
        self,
        collection_url: str,
        item_type: str,
        uid: str,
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
        if any(
            not isinstance(value, int)
            or value < 0
            or value > MAX_REMINDER_OFFSET_MINUTES
            for value in offsets
        ):
            raise ValueError("Reminder offsets must be integers between 0 and 525600 minutes.")
        now = _utc_iso(_utc_now())
        enabled = bool(offsets)
        with self._db():
            self._db().execute(
                """
                INSERT INTO reminder_policies
                    (collection_url, item_type, uid, offsets_json, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(collection_url, item_type, uid) DO UPDATE SET
                    offsets_json=excluded.offsets_json,
                    enabled=excluded.enabled,
                    updated_at=excluded.updated_at
                """,
                (collection_url, item_type, uid, json.dumps(offsets), int(enabled), now),
            )
        return ReminderPolicy(collection_url, item_type, uid, offsets, enabled)

    def get_policy(
        self, collection_url: str, item_type: str, uid: str
    ) -> ReminderPolicy | None:
        row = self._db().execute(
            """
            SELECT collection_url, item_type, uid, offsets_json, enabled
            FROM reminder_policies
            WHERE collection_url=? AND item_type=? AND uid=?
            """,
            (collection_url, item_type, uid),
        ).fetchone()
        if row is None:
            return None
        return ReminderPolicy(
            row["collection_url"],
            row["item_type"],
            row["uid"],
            tuple(json.loads(row["offsets_json"])),
            bool(row["enabled"]),
        )

    def policies(self) -> list[ReminderPolicy]:
        rows = self._db().execute(
            """
            SELECT collection_url, item_type, uid, offsets_json, enabled
            FROM reminder_policies WHERE enabled=1
            """
        ).fetchall()
        return [
            ReminderPolicy(
                row["collection_url"],
                row["item_type"],
                row["uid"],
                tuple(json.loads(row["offsets_json"])),
                bool(row["enabled"]),
            )
            for row in rows
        ]

    def reconcile_item(
        self,
        policy: ReminderPolicy,
        *,
        occurrence_id: str,
        due_at: datetime,
        source_signature: str,
    ) -> set[str]:
        now = _utc_iso(_utc_now())
        due_utc = _utc_iso(due_at)
        seen: set[str] = set()
        db = self._db()
        with db:
            for offset in policy.offsets_minutes:
                key = _occurrence_key(
                    policy.collection_url,
                    policy.item_type,
                    policy.uid,
                    occurrence_id,
                    offset,
                )
                seen.add(key)
                remind_at = _utc_iso(due_at - timedelta(minutes=offset))
                db.execute(
                    """
                    INSERT INTO planned_reminders (
                        occurrence_key, collection_url, item_type, uid,
                        occurrence_id, offset_minutes, due_at_utc, remind_at_utc,
                        source_signature, state, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                    ON CONFLICT(occurrence_key) DO UPDATE SET
                        due_at_utc=excluded.due_at_utc,
                        remind_at_utc=excluded.remind_at_utc,
                        source_signature=excluded.source_signature,
                        state='planned',
                        updated_at=excluded.updated_at
                    WHERE planned_reminders.state != 'obsolete'
                       OR planned_reminders.source_signature != excluded.source_signature
                    """,
                    (
                        key, policy.collection_url, policy.item_type, policy.uid,
                        occurrence_id, offset, due_utc, remind_at,
                        source_signature, now, now,
                    ),
                )
        return seen

    def obsolete_missing(
        self, collection_url: str, item_type: str, seen_keys: set[str]
    ) -> int:
        rows = self._db().execute(
            """
            SELECT occurrence_key FROM planned_reminders
            WHERE collection_url=? AND item_type=? AND state='planned'
            """,
            (collection_url, item_type),
        ).fetchall()
        missing = [row["occurrence_key"] for row in rows if row["occurrence_key"] not in seen_keys]
        if not missing:
            return 0
        now = _utc_iso(_utc_now())
        with self._db():
            self._db().executemany(
                """
                UPDATE planned_reminders SET state='obsolete', updated_at=?
                WHERE occurrence_key=? AND state='planned'
                """,
                [(now, key) for key in missing],
            )
        return len(missing)

    def planned_count(self) -> int:
        row = self._db().execute(
            "SELECT COUNT(*) AS count FROM planned_reminders WHERE state='planned'"
        ).fetchone()
        return int(row["count"])


class SchedulerWorker:
    """Poll Nextcloud and persist plans; deliberately has no delivery adapter."""

    def __init__(
        self,
        store: SchedulerStore,
        nextcloud: Any,
        timezone_name: str,
        poll_seconds: int = DEFAULT_POLL_SECONDS,
    ) -> None:
        self.store = store
        self.nextcloud = nextcloud
        self.timezone_name = timezone_name
        self.poll_seconds = max(15, poll_seconds)

    async def run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Alice scheduler poll failed (%s); durable policies are retained.",
                    type(error).__name__,
                )
            await asyncio.sleep(self.poll_seconds)

    async def poll_once(self) -> None:
        config = self.nextcloud.config
        if not config.read_enabled:
            return
        calendar_result = await asyncio.to_thread(self.nextcloud.default_calendar_info)
        if calendar_result.get("status") != "success":
            raise RuntimeError("Nextcloud default calendar lookup failed.")
        calendar = calendar_result.get("calendar")
        if not isinstance(calendar, dict):
            raise RuntimeError("Nextcloud default calendar information is invalid.")
        policies = self.store.policies()
        policies_by_collection = {
            (policy.collection_url, policy.item_type, policy.uid): policy
            for policy in policies
        }
        now = datetime.now(ZoneInfo(self.timezone_name))
        range_start = (now - timedelta(days=1)).isoformat()
        range_end = (now + timedelta(days=365)).isoformat()

        if calendar.get("url") and calendar.get("name"):
            collection_url = calendar.get("url")
            calendar_name = calendar.get("name")
            if not collection_url or not calendar_name:
                continue
            for item_type in ("event", "task"):
                seen: set[str] = set()
                try:
                    if item_type == "event":
                        result = await asyncio.to_thread(
                            self.nextcloud.list_events,
                            calendar_name,
                            range_start,
                            range_end,
                        )
                        items = result.get("events", []) if result.get("status") == "success" else None
                    else:
                        result = await asyncio.to_thread(
                            self.nextcloud.list_tasks, calendar_name, False
                        )
                        items = result.get("tasks", []) if result.get("status") == "success" else None
                    if items is None:
                        continue
                    for item in items:
                        uid = item.get("uid")
                        if not uid:
                            continue
                        policy = policies_by_collection.get((collection_url, item_type, uid))
                        if policy is None or not policy.enabled:
                            continue
                        if item_type == "event" and (item.get("status") or "").upper() == "CANCELLED":
                            continue
                        if item_type == "task" and (
                            (item.get("status") or "").upper() == "COMPLETED"
                            or int(item.get("percent_complete") or 0) >= 100
                        ):
                            continue
                        due_value = item.get("start") if item_type == "event" else item.get("due")
                        if not due_value:
                            continue
                        due_at = _parse_source_datetime(
                            due_value,
                            self.timezone_name,
                            task_due=item_type == "task",
                        )
                        occurrence_id = (
                            item.get("recurrence_id")
                            or item.get("start")
                            or due_value
                        ) if item_type == "event" else due_value
                        signature = json.dumps(
                            {
                                "due": due_value,
                                "status": item.get("status"),
                                "summary": item.get("summary"),
                            },
                            sort_keys=True,
                            ensure_ascii=False,
                        )
                        seen.update(
                            self.store.reconcile_item(
                                policy,
                                occurrence_id=str(occurrence_id),
                                due_at=due_at,
                                source_signature=signature,
                            )
                        )
                    self.store.obsolete_missing(collection_url, item_type, seen)
                except Exception as error:
                    logger.warning(
                        "Alice scheduler could not reconcile %s collection %s (%s).",
                        item_type,
                        collection_url,
                        type(error).__name__,
                    )
