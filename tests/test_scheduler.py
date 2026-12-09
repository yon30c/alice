from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from alice.scheduler import SchedulerStore, _parse_source_datetime, normalize_collection_url


class SchedulerCollectionUrlTests(unittest.TestCase):
    def test_item_resource_url_normalizes_to_parent_collection(self) -> None:
        self.assertEqual(
            normalize_collection_url(
                "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/event-uid.ics"
            ),
            "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/",
        )

    def test_collection_url_remains_canonical(self) -> None:
        value = "https://cloud.example/dav/calendars/user/test/"
        self.assertEqual(normalize_collection_url(value), value)


class SchedulerDateTests(unittest.TestCase):
    def test_date_only_task_due_defaults_to_nine_am_dominican_time(self) -> None:
        due = _parse_source_datetime(
            "2026-12-12", "America/Santo_Domingo", task_due=True
        )
        self.assertEqual((due.hour, due.minute), (9, 0))
        self.assertEqual(due.tzinfo, ZoneInfo("America/Santo_Domingo"))

    def test_aware_datetime_is_converted_to_configured_timezone(self) -> None:
        due = _parse_source_datetime(
            "2026-12-12T14:00:00Z", "America/Santo_Domingo", task_due=True
        )
        self.assertEqual((due.hour, due.minute), (10, 0))

    def test_utc_datetime_at_local_midnight_is_not_treated_as_date_only(self) -> None:
        due = _parse_source_datetime(
            "2026-12-11T04:00:00Z", "America/Santo_Domingo", task_due=True
        )
        self.assertEqual((due.year, due.month, due.day), (2026, 12, 11))
        self.assertEqual((due.hour, due.minute), (0, 0))
        self.assertEqual(due.tzinfo, ZoneInfo("America/Santo_Domingo"))


class SchedulerStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "scheduler.db"
        self.store = SchedulerStore(self.database)
        self.store.open()

    def tearDown(self) -> None:
        self.store.close()
        self.temp_dir.cleanup()

    def test_policy_is_persisted_and_offsets_are_normalized(self) -> None:
        policy = self.store.set_policy(
            "https://cloud.example/dav/calendar/test/",
            "task",
            "task-uid",
            [60, 15, 60],
        )
        self.assertEqual(policy.offsets_minutes, (15, 60))
        self.assertEqual(
            self.store.get_policy(policy.collection_url, "task", "task-uid"),
            policy,
        )

    def test_policy_given_item_resource_url_is_stored_under_collection(self) -> None:
        policy = self.store.set_policy(
            "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/event-uid.ics",
            "event",
            "event-uid",
            [10],
        )
        self.assertEqual(
            policy.collection_url,
            "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/",
        )
        self.assertEqual(self.store.policies(), [policy])

    def test_open_migrates_legacy_item_url_policy(self) -> None:
        self.store.close()
        import sqlite3
        connection = sqlite3.connect(self.database)
        connection.execute(
            """
            INSERT INTO reminder_policies
                (collection_url, item_type, uid, offsets_json, enabled, updated_at)
            VALUES (?, 'event', ?, '[10]', 1, '2026-12-09T02:47:26+00:00')
            """,
            (
                "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/event-uid.ics",
                "event-uid",
            ),
        )
        connection.commit()
        connection.close()
        self.store.open()
        policies = self.store.policies()
        self.assertEqual(len(policies), 1)
        self.assertEqual(
            policies[0].collection_url,
            "http://127.0.0.1:8080/remote.php/dav/calendars/admin/alice-test/",
        )

    def test_empty_offsets_disable_policy(self) -> None:
        policy = self.store.set_policy(
            "https://cloud.example/dav/calendar/test/",
            "event",
            "event-uid",
            [],
        )
        self.assertFalse(policy.enabled)
        self.assertEqual(self.store.policies(), [])

    def test_reconciliation_is_idempotent_and_can_obsolete_stale_items(self) -> None:
        policy = self.store.set_policy(
            "https://cloud.example/dav/calendar/test/",
            "task",
            "task-uid",
            [30, 10],
        )
        due = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)
        seen = self.store.reconcile_item(
            policy,
            occurrence_id="2026-12-12",
            due_at=due,
            source_signature="due=2026-12-12",
        )
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.store.planned_count(), 2)

        self.store.reconcile_item(
            policy,
            occurrence_id="2026-12-12",
            due_at=due,
            source_signature="due=2026-12-12",
        )
        self.assertEqual(self.store.planned_count(), 2)
        self.assertEqual(
            self.store.obsolete_missing(policy.collection_url, "task", set()),
            2,
        )
        self.assertEqual(self.store.planned_count(), 0)


if __name__ == "__main__":
    unittest.main()
