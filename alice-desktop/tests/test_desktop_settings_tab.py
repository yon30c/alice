import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication

from alice_desktop.preferences import DEFAULTS
from alice_desktop.qt_app import AliceDesktop


class DesktopSettingsTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_settings_are_a_separate_tab_and_home_remains_default(self):
        client = Mock()
        client.new_conversation_id.return_value = (
            "00000000-0000-0000-0000-000000000001"
        )
        client.base_url = "https://gateway.test"
        client.api_key = "x" * 40

        with (
            patch(
                "alice_desktop.qt_app.load_settings",
                return_value=dict(DEFAULTS),
            ),
            patch("alice_desktop.qt_app.GatewayClient", return_value=client),
            patch("alice_desktop.qt_app.load_api_key", return_value=""),
            patch("alice_desktop.qt_app.list_audio_devices", return_value=[]),
            patch.object(AliceDesktop, "refresh_conversations"),
            patch.object(AliceDesktop, "_sync_voice_listener"),
        ):
            window = AliceDesktop()
            try:
                self.assertEqual(window.tabs.count(), 2)
                self.assertIs(window.tabs.currentWidget(), window.home_page)
                self.assertEqual(window.tabs.tabText(0), "Alice")
                self.assertEqual(window.tabs.tabText(1), "Ajustes")
                window.tabs.setCurrentWidget(window.settings_page)
                self.assertIs(window.tabs.currentWidget(), window.settings_page)
                window.tabs.setCurrentWidget(window.home_page)
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
