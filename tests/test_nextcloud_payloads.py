from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
import unittest

from alice.nextcloud import NextcloudService


class NextcloudCompactPayloadTests(unittest.TestCase):
    def test_event_listing_omits_descriptions_and_identifiers_by_default(self) -> None:
        component = {
            "uid": "event-123",
            "summary": "Reunión",
            "dtstart": datetime(2026, 12, 9, 10, 0),
            "dtend": datetime(2026, 12, 9, 11, 0),
            "recurrence-id": None,
            "description": "Información extensa del evento",
            "location": "Oficina",
            "status": "CONFIRMED",
        }
        event = SimpleNamespace(component=component, url="https://nextcloud.test/event-123")

        compact = NextcloudService._event_data(
            event, include_description=False, include_identifiers=False
        )
        detailed = NextcloudService._event_data(
            event, include_description=True, include_identifiers=True
        )

        self.assertNotIn("description", compact)
        self.assertNotIn("uid", compact)
        self.assertNotIn("url", compact)
        self.assertNotIn("recurrence_id", compact)
        self.assertEqual(compact["summary"], "Reunión")
        self.assertEqual(compact["location"], "Oficina")
        self.assertEqual(detailed["uid"], "event-123")
        self.assertEqual(detailed["url"], "https://nextcloud.test/event-123")
        self.assertEqual(detailed["description"], "Información extensa del evento")

    def test_task_listing_omits_descriptions_and_identifiers_by_default(self) -> None:
        component = {
            "uid": "task-456",
            "summary": "Preparar informe",
            "due": datetime(2026, 12, 11, 9, 0),
            "description": "Pasos detallados para completar la tarea",
            "priority": 3,
            "status": "NEEDS-ACTION",
            "percent-complete": 25,
        }
        task = SimpleNamespace(component=component, url="https://nextcloud.test/task-456")

        compact = NextcloudService._task_data(
            task, include_description=False, include_identifiers=False
        )
        detailed = NextcloudService._task_data(
            task, include_description=True, include_identifiers=True
        )

        self.assertNotIn("description", compact)
        self.assertNotIn("uid", compact)
        self.assertNotIn("url", compact)
        self.assertEqual(compact["summary"], "Preparar informe")
        self.assertEqual(compact["priority"], 3)
        self.assertEqual(compact["percent_complete"], 25)
        self.assertEqual(detailed["uid"], "task-456")
        self.assertEqual(detailed["url"], "https://nextcloud.test/task-456")
        self.assertEqual(detailed["description"], "Pasos detallados para completar la tarea")


if __name__ == "__main__":
    unittest.main()
