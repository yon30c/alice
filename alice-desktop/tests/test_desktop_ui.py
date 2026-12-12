import math
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from alice_desktop.preferences import DEFAULTS
from alice_desktop.qt_app import AliceDesktop, VoiceCore


class DesktopLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_core_stays_visible_beside_chat_at_responsive_sizes(self):
        client = Mock()
        client.new_conversation_id.return_value = (
            "00000000-0000-0000-0000-000000000001"
        )
        client.base_url = "https://gateway.test"
        client.api_key = "x" * 32

        with (
            patch(
                "alice_desktop.qt_app.load_settings",
                return_value=dict(DEFAULTS),
            ),
            patch("alice_desktop.qt_app.GatewayClient", return_value=client),
            patch.object(AliceDesktop, "refresh_conversations"),
            patch.object(AliceDesktop, "_sync_voice_listener"),
        ):
            window = AliceDesktop()
            try:
                self.assertIs(window.tabs.currentWidget(), window.home_page)
                window.open_settings()
                self.assertIs(window.tabs.currentWidget(), window.settings_page)
                window.tabs.setCurrentWidget(window.home_page)
                window.chat_visible = True
                window._apply_chat_visibility()
                window.show()

                for width, height in (
                    (700, 500),
                    (820, 600),
                    (1024, 700),
                    (1400, 900),
                ):
                    with self.subTest(size=(width, height)):
                        window.resize(width, height)
                        self.application.processEvents()

                        core = window.voice_core
                        core_origin = core.mapTo(window.main_content, QPoint(0, 0))
                        chat_left = window.chat_content.geometry().left()

                        self.assertTrue(core.isVisible())
                        self.assertTrue(window.chat_content.isVisible())
                        self.assertGreaterEqual(core.width(), 160)
                        self.assertGreaterEqual(core.height(), 160)
                        self.assertAlmostEqual(
                            core_origin.x() + core.width() / 2,
                            window.main_content.width() / 2,
                            delta=1,
                        )
                        self.assertLessEqual(
                            core_origin.x() + core.width(), chat_left
                        )
            finally:
                window.close()

    def test_idle_core_shows_its_side_profile_during_a_3d_turn(self):
        core = VoiceCore("resonancia")
        core.resize(360, 380)

        def visible_width(phase):
            core.phase = phase
            image = QImage(core.size(), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            core.render(image)
            background = image.pixelColor(0, 0)
            visible_x = []
            for y in range(image.height()):
                for x in range(image.width()):
                    color = image.pixelColor(x, y)
                    if max(
                        abs(color.red() - background.red()),
                        abs(color.green() - background.green()),
                        abs(color.blue() - background.blue()),
                    ) > 12:
                        visible_x.append(x)
            return max(visible_x) - min(visible_x) + 1

        front_width = visible_width(0)
        side_width = visible_width(math.pi / (2 * 0.28))

        self.assertLess(side_width, front_width / 2)


if __name__ == "__main__":
    unittest.main()
