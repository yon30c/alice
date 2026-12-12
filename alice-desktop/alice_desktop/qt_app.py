"""Alice Desktop's PySide6 interface."""

from __future__ import annotations

import math
import os
import queue
import random
import threading
from collections import deque
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .audio import (
    SILENCE_TIMEOUT_SECONDS,
    DesktopAudioError,
    list_audio_devices,
    listen_for_utterances,
    play_pcm,
    record_wav,
    split_speech_text,
)
from .gateway import (
    ConversationMissing,
    GatewayCancelled,
    GatewayClient,
    GatewayError,
    PendingTurn,
)
from .preferences import (
    DEFAULTS,
    TTS_VOICES,
    load_api_key,
    load_settings,
    save_api_key,
    save_settings,
)


COLORS = {
    "resonancia": "#40d9df",
    "canalla": "#f0bf67",
    "umbral": "#e99bb8",
}
BG = "#101319"
SURFACE = "#171b23"
SURFACE_RAISED = "#202630"
TEXT = "#eef1f5"
MUTED = "#9ca7b5"
SILENCE_TIMEOUT_LABEL = str(SILENCE_TIMEOUT_SECONDS).replace(".", ",")
MAX_QUEUED_VOICE_MESSAGES = 3


def stylesheet(style: str) -> str:
    accent = COLORS.get(style, COLORS["resonancia"])
    return f"""
        QWidget {{
            color: {TEXT};
            font-family: "Segoe UI";
            font-size: 10pt;
        }}
        QMainWindow, QDialog {{ background: {BG}; }}
        QWidget#header {{ background: {BG}; }}
        QWidget#sidebar {{
            background: {SURFACE};
            border: 1px solid #292f3a;
            border-radius: 14px;
        }}
        QWidget#chatPanel {{
            background: {BG};
        }}
        QWidget#voicePanel {{
            background: {BG};
        }}
        QTabWidget::pane {{
            border: 0;
            background: {BG};
        }}
        QTabBar::tab {{
            color: {MUTED};
            background: {SURFACE};
            padding: 8px 18px;
            border: 0;
        }}
        QTabBar::tab:selected {{
            color: {TEXT};
            background: {BG};
            border-bottom: 2px solid {accent};
        }}
        QLabel#brand {{
            font-size: 17pt;
            font-weight: 700;
            letter-spacing: 2px;
        }}
        QLabel#status {{
            color: {MUTED};
            font-size: 9pt;
        }}
        QLabel#state {{
            color: {accent};
            font-size: 9pt;
            font-weight: 600;
        }}
        QLabel#sectionTitle {{
            color: {MUTED};
            font-size: 9pt;
            font-weight: 700;
            letter-spacing: 1px;
        }}
        QPushButton {{
            background: {SURFACE_RAISED};
            border: 1px solid #303743;
            border-radius: 9px;
            padding: 9px 13px;
        }}
        QPushButton:hover {{ background: #2a313d; border-color: #46505e; }}
        QPushButton:pressed {{ background: #171b23; }}
        QPushButton:disabled {{ color: #68717d; background: #1a1e26; }}
        QPushButton#primary {{
            color: #101319;
            background: {accent};
            border-color: {accent};
            font-weight: 700;
        }}
        QPushButton#primary:hover {{ background: {accent}; }}
        QPushButton#record {{
            color: {accent};
            border-color: #3a4651;
        }}
        QPushButton#record[recording="true"] {{
            color: #ffffff;
            background: #a64f5a;
            border-color: #a64f5a;
        }}
        QPushButton#voiceRecord {{
            color: #101319;
            background: {accent};
            border: 0;
            border-radius: 15px;
            padding: 14px 24px;
            font-size: 11pt;
            font-weight: 700;
        }}
        QPushButton#voiceRecord:hover {{ background: {accent}; }}
        QPushButton#voiceRecord[recording="true"] {{
            color: #ffffff;
            background: #a64f5a;
        }}
        QPushButton#interrupt {{
            color: #f0b3b8;
        }}
        QLineEdit, QPlainTextEdit, QComboBox {{
            background: #11161e;
            border: 1px solid #343c48;
            border-radius: 9px;
            padding: 9px 10px;
            selection-background-color: {accent};
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
            border-color: {accent};
        }}
        QPlainTextEdit#composer {{
            border: 1px solid #343c48;
            background: {SURFACE};
            font-size: 11pt;
        }}
        QListWidget {{
            background: transparent;
            border: 0;
            outline: 0;
        }}
        QListWidget::item {{
            border-radius: 8px;
            padding: 10px 9px;
            margin: 2px 0;
        }}
        QListWidget::item:hover {{ background: #252b35; }}
        QListWidget::item:selected {{ background: #2a3542; color: {TEXT}; }}
        QScrollArea {{ background: {BG}; border: 0; }}
        QScrollBar:vertical {{
            width: 9px;
            background: transparent;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: #3a424e;
            border-radius: 4px;
            min-height: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        QCheckBox {{ spacing: 9px; }}
        QCheckBox::indicator {{
            width: 17px;
            height: 17px;
            border-radius: 5px;
            border: 1px solid #596371;
            background: #11161e;
        }}
        QCheckBox::indicator:checked {{
            background: {accent};
            border-color: {accent};
        }}
        QFrame#bubbleUser {{
            background: #23313b;
            border: 1px solid #344650;
            border-radius: 13px;
        }}
        QLabel#messageRole {{
            color: {accent};
            font-size: 8pt;
            font-weight: 700;
        }}
        QLabel#messageText {{ font-size: 10.5pt; }}
        QLabel#muted {{ color: {MUTED}; }}
        QMenu {{
            background: {SURFACE};
            border: 1px solid #333a46;
            padding: 5px;
        }}
        QMenu::item {{ padding: 8px 26px 8px 12px; border-radius: 5px; }}
        QMenu::item:selected {{ background: #2a3542; }}
    """


class VoiceCore(QWidget):
    def __init__(self, style: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.style_key = style
        self.state = "idle"
        self.phase = 0.0
        self.points: list[tuple[float, float, float, float, int, str, float]] = []
        self.setMinimumSize(160, 160)
        self.setMaximumSize(760, 760)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._build_points()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._advance)

    def _build_points(self) -> None:
        rng = random.Random(41)
        self.points.clear()
        for side in (-1, 1):
            for _ in range(230):
                u = rng.uniform(-1, 1)
                shell = 30 + 76 * math.cos(math.pi * u / 2) ** 1.6
                shell += 8 * math.sin(u * math.pi * 3)
                x = side * (shell * rng.uniform(0.82, 1.02)) + math.sin(u * math.pi) * 18
                depth = rng.uniform(-25, 25) * math.sqrt(max(0, 1 - u * u))
                self.points.append(
                    (
                        x,
                        u * 143,
                        rng.choice((0.7, 0.9, 1.15)),
                        rng.random() * math.tau,
                        side,
                        "shell",
                        depth,
                    )
                )
            for _ in range(45):
                angle = rng.random() * math.tau
                radius = rng.uniform(95, 145)
                self.points.append(
                    (
                        math.cos(angle) * radius,
                        math.sin(angle) * radius,
                        rng.choice((0.6, 0.8)),
                        rng.random() * math.tau,
                        side,
                        "halo",
                        rng.uniform(-28, 28),
                    )
                )
        for _ in range(90):
            angle = rng.random() * math.tau
            radius = min(23, abs(rng.gauss(0, 9)))
            self.points.append(
                (
                    math.cos(angle) * radius * 1.6,
                    math.sin(angle) * radius * 0.7,
                    1.0,
                    angle,
                    0,
                    "core",
                    rng.gauss(0, 8),
                )
            )

    def set_active(self, active: bool) -> None:
        if active and not self.timer.isActive():
            self.timer.start(40)
        elif not active and self.timer.isActive():
            self.timer.stop()

    def set_state(self, state: str) -> None:
        self.state = state
        self.update()

    def set_style(self, style: str) -> None:
        self.style_key = style if style in COLORS else "resonancia"
        self.update()

    def _advance(self) -> None:
        speed = {"idle": 0.025, "thinking": 0.07, "listening": 0.05, "speaking": 0.12}
        self.phase += speed.get(self.state, 0.025)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / 320, self.height() / 340)

        accent = QColor(COLORS.get(self.style_key, COLORS["resonancia"]))
        secondary = QColor("#a878f4" if self.style_key == "resonancia" else "#527f89")
        speed, strength = {
            "idle": (0.65, 0.025),
            "thinking": (2.2, 0.055),
            "listening": (1.5, 0.08),
            "speaking": (4.3, 0.1),
        }.get(self.state, (0.65, 0.025))
        breath = 1 + strength * math.sin(self.phase * speed * 7)
        turn_speed = {
            "idle": 0.28,
            "thinking": 0.18,
            "listening": 0.22,
            "speaking": 0.14,
        }.get(self.state, 0.28)
        turn = self.phase * turn_speed
        turn_cos, turn_sin = math.cos(turn), math.sin(turn)
        focal_length = 1500

        def project(x: float, y: float, z: float) -> tuple[float, float, float]:
            rotated_x = x * turn_cos + z * turn_sin
            rotated_z = -x * turn_sin + z * turn_cos
            perspective = focal_length / (focal_length - rotated_z)
            return rotated_x * perspective, y * perspective, rotated_z

        drift_x = math.sin(self.phase * 0.13) * 3.2
        drift_y = math.sin(self.phase * 0.19 + 1.4) * 2.2
        painter.translate(self.width() / 2 + drift_x, self.height() / 2 + drift_y)
        painter.scale(scale * breath, scale * breath)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index, (radius_x, radius_y, color) in enumerate(
            ((108, 153, accent), (93, 137, secondary))
        ):
            tilt = (0.24 if index == 0 else -0.24) + math.sin(self.phase * 0.16) * 0.04
            path = QPainterPath()
            for step in range(81):
                angle = step * math.tau / 80
                x, y = radius_x * math.cos(angle), radius_y * math.sin(angle)
                tilted_x = x * math.cos(tilt) - y * math.sin(tilt)
                tilted_y = x * math.sin(tilt) + y * math.cos(tilt)
                px, py, _ = project(tilted_x, tilted_y, 0)
                if step == 0:
                    path.moveTo(px, py)
                else:
                    path.lineTo(px, py)
            path.closeSubpath()
            painter.setPen(
                QPen(QColor(color.red(), color.green(), color.blue(), 34), 1.2)
            )
            painter.drawPath(path)

        projected_points = []
        for x, y, size, particle_phase, side, kind, z in self.points:
            flutter = math.sin(self.phase * speed * 10 + particle_phase + y * 0.025)
            if kind == "core":
                angle = self.phase * 0.35
                point_x = x * math.cos(angle) - y * math.sin(angle)
                point_y = x * math.sin(angle) + y * math.cos(angle)
            else:
                point_x = x + flutter * (2 if kind == "shell" else 4)
                point_y = y + math.cos(self.phase * speed * 5 + particle_phase) * 2.5
            px, py, depth = project(point_x, point_y, z)
            perspective = focal_length / (focal_length - depth)
            color = QColor(
                "#ffffff" if kind == "core" else accent if side < 0 else secondary
            )
            if kind == "halo":
                color.setAlpha(90)
            depth_shade = 0.78 + 0.22 * max(-1, min(1, depth / 150))
            color.setAlpha(int(color.alpha() * depth_shade))
            projected_points.append((depth, px, py, size * perspective, color))

        for _, px, py, size, color in sorted(
            projected_points, key=lambda point: point[0]
        ):
            radius = max(0.55, size)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(px, py), radius, radius)

        glow = QRadialGradient(QPointF(0, 0), 34)
        glow.setColorAt(0, QColor(255, 255, 255, 220))
        glow.setColorAt(0.22, QColor(accent.red(), accent.green(), accent.blue(), 145))
        glow.setColorAt(1, QColor(accent.red(), accent.green(), accent.blue(), 0))
        painter.setBrush(glow)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(0, 0), 34, 34)


class MessageRow(QWidget):
    def __init__(self, role: str, content: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.role = role
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(0)

        self.role_label = QLabel({"ALICE": "ALICE", "TÚ": "TÚ", "SISTEMA": "AVISO"}.get(role, role))
        self.role_label.setObjectName("messageRole")
        self.text_label = QLabel(content.strip())
        self.text_label.setObjectName("messageText")
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        if role == "TÚ":
            self.bubble = QFrame()
            self.bubble.setObjectName("bubbleUser")
            self.bubble_layout = QVBoxLayout(self.bubble)
            self.bubble_layout.setContentsMargins(15, 11, 15, 12)
            self.bubble_layout.setSpacing(5)
            self.bubble_layout.addWidget(self.role_label)
            self.bubble_layout.addWidget(self.text_label)
            layout.addStretch(1)
            layout.addWidget(self.bubble)
        else:
            self.bubble = None
            message = QWidget()
            message.setMaximumWidth(900)
            message.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            message_layout = QVBoxLayout(message)
            message_layout.setContentsMargins(0, 3, 0, 6)
            message_layout.setSpacing(4)
            if role == "SISTEMA":
                self.role_label.setStyleSheet(f"color: {MUTED};")
                self.text_label.setStyleSheet(f"color: {MUTED};")
                layout.addStretch(1)
            message_layout.addWidget(self.role_label)
            message_layout.addWidget(self.text_label)
            if role == "SISTEMA":
                layout.addWidget(message)
                layout.addStretch(1)
            else:
                layout.addWidget(message, 1)

    def set_width_limit(self, width: int) -> None:
        if self.role == "TÚ" and self.bubble is not None:
            metrics = QFontMetrics(self.text_label.font())
            text_width = max(
                (metrics.horizontalAdvance(line) for line in self.text_label.text().splitlines()),
                default=0,
            )
            text_width = max(text_width, len(self.text_label.text()) * 7)
            bubble_width = min(width, max(260, text_width + 54))
            self.bubble.setFixedWidth(bubble_width)
        else:
            self.text_label.setMaximumWidth(width)

    def set_content(self, content: str) -> None:
        self.text_label.setText(content)


class AliceDesktop(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Alice Desktop")
        self.resize(1240, 820)
        self.setMinimumSize(700, 500)

        self.settings = load_settings()
        self.api_key_from_environment = bool(os.getenv("ALICE_API_KEY"))
        self.credential_error: str | None = None
        api_key = os.getenv("ALICE_API_KEY", "")
        if not api_key:
            try:
                api_key = load_api_key()
            except (OSError, ValueError) as error:
                self.credential_error = str(error)
        self.client = GatewayClient(
            base_url=os.getenv("ALICE_GATEWAY_URL") or self.settings.get("gateway_url"),
            api_key=api_key,
        )
        self.conversation_id = self.settings.get("conversation_id")
        self.chat_visible = bool(self.settings.get("chat_visible", False))
        self.conversation_action = "continue" if self.conversation_id else "create"
        if not self.conversation_id:
            self.conversation_id = self.client.new_conversation_id()

        self.pending_turn: PendingTurn | None = None
        self.waiting_work_turn: PendingTurn | None = None
        self.busy = False
        self.restoring = bool(self.settings.get("conversation_id"))
        self.closed = False
        self.events: queue.Queue = queue.Queue()
        self.record_stop: threading.Event | None = None
        self.recording = False
        self.record_cancelled = False
        self.voice_listener_stop: threading.Event | None = None
        self.voice_listener_thread: threading.Thread | None = None
        self.voice_listener_generation = 0
        self.voice_listener_active = False
        self.voice_listening_enabled = True
        self.voice_utterance_active = False
        self.voice_audio_queue: deque[bytes] = deque()
        self.voice_transcript_queue: deque[str] = deque()
        self.voice_stt_active = False
        self.speech_stop: threading.Event | None = None
        self.speaking = False
        self.chat_cancel: threading.Event | None = None
        self.stream_active = False
        self.streaming_row: MessageRow | None = None
        self.conversation_items: list[dict[str, object]] = []
        self.visible_progress_sequences: set[int] = set()
        self.visible_message_sequences: set[int] = set()
        self.visible_final_request_ids: set[str] = set()
        self.active_background_work: dict[str, PendingTurn] = {}
        self.progress_poll_interval_ms = 3000
        self.last_seen_sequence = 0
        self.progress_refresh_in_flight = False

        self._build_ui()
        self._set_topmost(bool(self.settings.get("topmost", False)))
        self._apply_accent()
        self._wire_shortcuts()

        if self.restoring:
            self.status.setText("Recuperando historial…")
            self.send_button.setEnabled(False)
            self.start_restore()
        else:
            self.append_message(
                "SISTEMA",
                "Alice está lista. En la vista de voz escucha automáticamente; también puedes escribir en el chat.",
            )

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll_events)
        self.timer.start(60)
        self.progress_refresh_timer = QTimer(self)
        self.progress_refresh_timer.timeout.connect(self.start_progress_refresh)
        self.progress_refresh_timer.setInterval(2500)
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)
        self.update_clock()
        self.refresh_conversations()
        if not self.restoring:
            QTimer.singleShot(0, self._sync_voice_listener)
        if self.credential_error:
            self.status.setText("No pude leer la API key protegida · revisa Ajustes")
        elif len(self.client.api_key) < 32:
            self.status.setText("Configura la URL y la API key en Ajustes")
            QTimer.singleShot(250, self.open_settings)

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(22, 16, 22, 18)
        root_layout.setSpacing(14)

        header = QWidget()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(2, 0, 2, 0)
        header_layout.setSpacing(12)
        brand_mark = QLabel("◈")
        brand_mark.setStyleSheet("color: #40d9df; font-size: 21pt;")
        self.brand = QLabel("ALICE")
        self.brand.setObjectName("brand")
        self.status = QLabel("Conectada al Gateway cuando envíes un mensaje")
        self.status.setObjectName("status")
        self.state_label = QLabel("●  EN ESPERA")
        self.state_label.setObjectName("state")
        self.clock = QLabel("--:--")
        self.clock.setObjectName("muted")
        self.new_chat_button = QPushButton("＋  Nueva conversación")
        self.new_chat_button.setObjectName("primary")
        self.new_chat_button.clicked.connect(self.new_chat)
        self.settings_button = QPushButton("Ajustes")
        self.settings_button.clicked.connect(self.open_settings)
        self.chat_toggle_button = QPushButton()
        self.chat_toggle_button.clicked.connect(self.toggle_chat_visibility)
        self.more_button = QPushButton("⋯")
        self.more_button.setFixedWidth(42)
        menu = self.more_button_menu = self.more_button.menu()
        if menu is None:
            from PySide6.QtWidgets import QMenu

            menu = QMenu(self)
            self.more_button.setMenu(menu)
        menu.addAction("Apariencia", self.open_appearance)
        menu.addAction("Actualizar conversaciones", self.refresh_conversations)
        menu.addAction("Acerca de Alice Desktop", self.show_about)
        menu.addSeparator()
        menu.addAction("Salir", self.close)

        header_layout.addWidget(brand_mark)
        header_layout.addWidget(self.brand)
        header_layout.addSpacing(10)
        header_layout.addWidget(self.state_label)
        header_layout.addWidget(self.status, 1)
        header_layout.addWidget(self.clock)
        header_layout.addWidget(self.chat_toggle_button)
        header_layout.addWidget(self.settings_button)
        header_layout.addWidget(self.new_chat_button)
        header_layout.addWidget(self.more_button)
        root_layout.addWidget(header)

        self.chat_content = QWidget()
        content = QHBoxLayout(self.chat_content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(15)

        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(258)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(13, 16, 13, 13)
        sidebar_layout.setSpacing(12)
        sidebar_title_row = QHBoxLayout()
        sidebar_title = QLabel("TUS CONVERSACIONES")
        sidebar_title.setObjectName("sectionTitle")
        refresh_button = QPushButton("↻")
        refresh_button.setFixedSize(34, 34)
        refresh_button.setToolTip("Actualizar desde Alice")
        refresh_button.clicked.connect(self.refresh_conversations)
        sidebar_title_row.addWidget(sidebar_title)
        sidebar_title_row.addStretch(1)
        sidebar_title_row.addWidget(refresh_button)
        sidebar_layout.addLayout(sidebar_title_row)

        self.conversation_list = QListWidget()
        self.conversation_list.setSpacing(2)
        self.conversation_list.currentItemChanged.connect(self.select_conversation)
        sidebar_layout.addWidget(self.conversation_list, 1)
        self.conversation_list_status = QLabel("Cargando conversaciones…")
        self.conversation_list_status.setObjectName("muted")
        self.conversation_list_status.setWordWrap(True)
        sidebar_layout.addWidget(self.conversation_list_status)
        content.addWidget(self.sidebar)

        chat_panel = QWidget()
        chat_panel.setObjectName("chatPanel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(10)

        chat_heading = QHBoxLayout()
        heading = QLabel("Conversación")
        heading.setObjectName("sectionTitle")
        self.restore_notice = QLabel(
            "El historial permanece en Alice y se recupera desde el Gateway."
        )
        self.restore_notice.setObjectName("muted")
        chat_heading.addWidget(heading)
        chat_heading.addStretch(1)
        chat_heading.addWidget(self.restore_notice)
        chat_layout.addLayout(chat_heading)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.messages_host = QWidget()
        self.messages_host.setObjectName("messagesHost")
        self.messages_host.setStyleSheet(f"background: {BG};")
        self.scroll.viewport().setStyleSheet(f"background: {BG};")
        self.messages_layout = QVBoxLayout(self.messages_host)
        self.messages_layout.setContentsMargins(4, 8, 8, 12)
        self.messages_layout.setSpacing(10)
        self.messages_layout.addStretch(1)
        self.scroll.setWidget(self.messages_host)
        chat_layout.addWidget(self.scroll, 1)
        self.chat_panel = chat_panel

        composer_frame = QFrame()
        composer_frame.setObjectName("sidebar")
        composer_layout = QVBoxLayout(composer_frame)
        composer_layout.setContentsMargins(12, 12, 12, 10)
        composer_layout.setSpacing(9)
        self.input = QPlainTextEdit()
        self.input.setObjectName("composer")
        self.input.setPlaceholderText("Escribe a Alice…")
        self.input.setFixedHeight(94)
        self.input.setTabChangesFocus(False)
        composer_layout.addWidget(self.input)
        actions = QHBoxLayout()
        self.mic_button = QPushButton("◉  Hablar con Alice")
        self.mic_button.setObjectName("record")
        self.mic_button.setToolTip(
            "Pulsa para empezar a hablar. Alice enviará el mensaje tras detectar una pausa."
        )
        self.mic_button.clicked.connect(self.toggle_voice_capture)
        self.retry_button = QPushButton("Reintentar")
        self.retry_button.setEnabled(False)
        self.retry_button.clicked.connect(self.retry)
        self.stop_audio_button = QPushButton("Interrumpir")
        self.stop_audio_button.setObjectName("interrupt")
        self.stop_audio_button.setEnabled(False)
        self.stop_audio_button.clicked.connect(self.stop_audio)
        self.send_button = QPushButton("Enviar  →")
        self.send_button.setObjectName("primary")
        self.send_button.clicked.connect(self.send)
        actions.addWidget(self.mic_button)
        actions.addWidget(self.retry_button)
        actions.addWidget(self.stop_audio_button)
        actions.addStretch(1)
        actions.addWidget(self.send_button)
        composer_layout.addLayout(actions)
        chat_layout.addWidget(composer_frame)
        content.addWidget(chat_panel, 1)

        self.voice_panel = QWidget()
        self.voice_panel.setObjectName("voicePanel")
        voice_layout = QVBoxLayout(self.voice_panel)
        voice_layout.setContentsMargins(0, 0, 0, 12)
        voice_layout.addStretch(1)
        voice_card = QWidget()
        voice_card.setMaximumWidth(620)
        voice_card_layout = QVBoxLayout(voice_card)
        voice_card_layout.setContentsMargins(24, 16, 24, 16)
        voice_card_layout.setSpacing(10)
        voice_title = QLabel("Alice")
        voice_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        voice_title.setStyleSheet("font-size: 23pt; font-weight: 700;")
        voice_subtitle = QLabel("Tu asistente personal")
        voice_subtitle.setObjectName("muted")
        voice_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_core = VoiceCore(self.settings.get("core_style", "resonancia"))
        self.voice_hint = QLabel("El micrófono se activa automáticamente en esta vista")
        self.voice_hint.setObjectName("muted")
        self.voice_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_state_label = QLabel("●  EN ESPERA")
        self.voice_state_label.setObjectName("state")
        self.voice_state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.voice_button = QPushButton("◉  Hablar con Alice")
        self.voice_button.setObjectName("voiceRecord")
        self.voice_button.setMinimumHeight(56)
        self.voice_button.setMinimumWidth(280)
        self.voice_button.setToolTip(
            "El micrófono permanece activo en esta vista. Pulsa para pausarlo."
        )
        self.voice_button.clicked.connect(self.toggle_voice_capture)
        self.voice_stop_button = QPushButton("Interrumpir")
        self.voice_stop_button.setObjectName("interrupt")
        self.voice_stop_button.setEnabled(False)
        self.voice_stop_button.clicked.connect(self.stop_audio)
        voice_card_layout.addWidget(voice_title)
        voice_card_layout.addWidget(voice_subtitle)
        voice_card_layout.addWidget(self.voice_core, 1, Qt.AlignmentFlag.AlignCenter)
        voice_card_layout.addWidget(self.voice_state_label, 0, Qt.AlignmentFlag.AlignCenter)
        voice_card_layout.addWidget(self.voice_hint)
        voice_card_layout.addWidget(self.voice_button, 0, Qt.AlignmentFlag.AlignCenter)
        voice_card_layout.addWidget(self.voice_stop_button, 0, Qt.AlignmentFlag.AlignCenter)
        voice_layout.addWidget(voice_card, 0, Qt.AlignmentFlag.AlignCenter)
        voice_layout.addStretch(1)

        root_layout.addWidget(self.chat_content, 1)
        root_layout.addWidget(self.voice_panel, 1)
        self.home_page = root
        self.tabs = QTabWidget()
        self.tabs.addTab(self.home_page, "Alice")
        self.settings_page = self._build_settings_tab()
        self.tabs.addTab(self.settings_page, "Ajustes")
        self.tabs.currentChanged.connect(self._main_tab_changed)
        self.setCentralWidget(self.tabs)
        self.setStyleSheet(stylesheet(self.settings.get("core_style", "resonancia")))
        self._apply_chat_visibility()

    def _wire_shortcuts(self) -> None:
        self.escape_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.escape_shortcut.activated.connect(self.stop_audio)
        self.send_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.input)
        self.send_shortcut.activated.connect(self.send)
        self.send_shortcut_alt = QShortcut(QKeySequence("Ctrl+Enter"), self.input)
        self.send_shortcut_alt.activated.connect(self.send)

    def _set_topmost(self, enabled: bool) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if was_visible:
            self.show()

    def _apply_accent(self) -> None:
        self.setStyleSheet(stylesheet(self.settings.get("core_style", "resonancia")))
        accent = COLORS.get(self.settings.get("core_style"), COLORS["resonancia"])
        self.state_label.setStyleSheet(f"color: {accent}; font-weight: 600;")
        if hasattr(self, "voice_state_label"):
            self.voice_state_label.setStyleSheet(f"color: {accent}; font-weight: 600;")
        if hasattr(self, "voice_core"):
            self.voice_core.set_style(self.settings.get("core_style", "resonancia"))

    def _apply_chat_visibility(self) -> None:
        self.chat_content.setVisible(self.chat_visible)
        self.voice_panel.setVisible(not self.chat_visible)
        self.chat_toggle_button.setText(
            "Ocultar chat" if self.chat_visible else "Mostrar chat"
        )
        self.voice_core.set_active(not self.chat_visible)

    def _set_stop_control(self, enabled: bool, text: str = "Interrumpir") -> None:
        self.stop_audio_button.setText(text)
        self.stop_audio_button.setEnabled(enabled)
        self.voice_stop_button.setText(text)
        self.voice_stop_button.setEnabled(enabled)

    def _main_tab_changed(self, _index: int) -> None:
        self._sync_voice_listener()

    def toggle_chat_visibility(self) -> None:
        visible = not self.chat_visible
        try:
            self.settings = save_settings(
                dict(self.settings, chat_visible=visible)
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(
                self,
                "Preferencia de vista",
                f"No pude guardar esta preferencia; se aplicará solo durante esta sesión. {error}",
            )
            self.settings["chat_visible"] = visible
        self.chat_visible = visible
        self._apply_chat_visibility()
        if visible and not self.busy and not self.speaking:
            self.status.setText("Chat abierto · micrófono pausado")
        self._sync_voice_listener()

    def _show_chat_for_review(self) -> None:
        self.chat_visible = True
        self._apply_chat_visibility()
        self._sync_voice_listener()

    def _message_width_limit(self) -> int:
        viewport_width = self.scroll.viewport().width()
        if viewport_width <= 0:
            return 760
        return max(300, min(900, int(viewport_width * 0.88)))

    def _resize_message_rows(self) -> None:
        if not hasattr(self, "messages_layout"):
            return
        width = self._message_width_limit()
        for index in range(self.messages_layout.count() - 1):
            widget = self.messages_layout.itemAt(index).widget()
            if isinstance(widget, MessageRow):
                widget.set_width_limit(width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "messages_layout"):
            QTimer.singleShot(0, self._resize_message_rows)

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            0,
            lambda: self.scroll.verticalScrollBar().setValue(
                self.scroll.verticalScrollBar().maximum()
            ),
        )

    def _add_message_row(self, role: str, content: str) -> MessageRow:
        row = MessageRow(role, content)
        row.set_width_limit(self._message_width_limit())
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, row)
        self._scroll_to_bottom()
        return row

    def append_message(self, role: str, content: str) -> None:
        self._add_message_row(role, content)

    def clear_transcript(self) -> None:
        self.visible_progress_sequences.clear()
        self.last_seen_sequence = 0
        self.progress_refresh_in_flight = False
        while self.messages_layout.count() > 1:
            item = self.messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def set_core_state(self, state: str) -> None:
        if state == "idle" and self.voice_listener_active and not self.chat_visible:
            state = "listening"
        labels = {
            "idle": "●  EN ESPERA",
            "thinking": "●  PENSANDO",
            "listening": "●  ESCUCHANDO",
            "speaking": "●  HABLANDO",
        }
        label = labels.get(state, labels["idle"])
        self.state_label.setText(label)
        if hasattr(self, "voice_state_label"):
            self.voice_state_label.setText(label)
            self.voice_hint.setText(
                {
                    "idle": "Micrófono pausado · pulsa para activarlo",
                    "thinking": "Alice está pensando…",
                    "listening": "Micrófono activo · habla cuando quieras",
                    "speaking": "Alice está hablando…",
                }.get(state, "Pulsa para hablar")
            )
        if hasattr(self, "voice_core"):
            self.voice_core.set_state(state)

    def _set_recording_presentation(self, text: str, recording: bool = False) -> None:
        for button in (self.mic_button, self.voice_button):
            button.setText(text)
            button.setProperty("recording", recording)
            button.style().unpolish(button)
            button.style().polish(button)

    def _update_microphone_buttons(self) -> None:
        if self.chat_visible:
            if self.recording:
                self._set_recording_presentation(
                    "Escuchando… (clic para cancelar)", True
                )
            else:
                self._set_recording_presentation("◉  Hablar con Alice")
            return
        if self.voice_listener_active:
            text = (
                "Te escucho…"
                if self.voice_utterance_active
                else "Micrófono activo · pausar"
            )
            self._set_recording_presentation(text, True)
            self.voice_button.setToolTip(
                "El micrófono está activo. Pulsa para pausarlo."
            )
        elif self.voice_listening_enabled:
            self._set_recording_presentation("Activando micrófono…")
            self.voice_button.setToolTip("Pulsa para volver a intentar activar el micrófono.")
        else:
            self._set_recording_presentation("Activar micrófono")
            self.voice_button.setToolTip("Pulsa para activar el micrófono.")

    def _has_voice_work_pending(self) -> bool:
        return bool(
            self.voice_utterance_active
            or self.voice_stt_active
            or self.voice_audio_queue
            or self.voice_transcript_queue
        )

    def _sync_voice_listener(self) -> None:
        should_run = (
            not self.closed
            and not self.chat_visible
            and self.voice_listening_enabled
            and not self.restoring
            and not self.recording
            and (not hasattr(self, "tabs") or self.tabs.currentWidget() is self.home_page)
            and len(self.client.api_key) >= 32
        )
        if not should_run:
            if self.voice_listener_stop is not None and self.voice_listener_active:
                self.voice_listener_active = False
                self.voice_utterance_active = False
                self.voice_listener_stop.set()
                self._update_microphone_buttons()
                if not self.busy and not self.speaking:
                    self.set_core_state("idle")
            return
        if (
            self.voice_listener_thread is not None
            and self.voice_listener_thread.is_alive()
        ):
            return

        self.voice_listener_generation += 1
        generation = self.voice_listener_generation
        stop_event = threading.Event()
        self.voice_listener_stop = stop_event
        self.voice_listener_active = True
        self._update_microphone_buttons()
        self.status.setText("Micrófono activo · habla cuando quieras")
        if not self.busy and not self.speaking:
            self.set_core_state("listening")

        def work() -> None:
            try:
                listen_for_utterances(
                    stop_event,
                    lambda: self.events.put(("voice_started", generation, None)),
                    lambda wav_bytes: self.events.put(
                        ("voice_utterance", generation, wav_bytes)
                    ),
                    device=self.settings.get("input_device"),
                )
            except DesktopAudioError as error:
                if not stop_event.is_set():
                    self.events.put(("voice_listener_error", generation, str(error)))
            finally:
                self.events.put(("voice_listener_stopped", generation, None))

        self.voice_listener_thread = threading.Thread(
            target=work, name="alice-continuous-listener", daemon=True
        )
        self.voice_listener_thread.start()

    def update_clock(self) -> None:
        if not self.closed:
            self.clock.setText(datetime.now().astimezone().strftime("%H:%M"))

    def open_appearance(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Apariencia de Alice")
        dialog.setMinimumWidth(450)
        layout = QVBoxLayout(dialog)
        title = QLabel("Elige el acento de Alice")
        title.setStyleSheet("font-size: 16pt; font-weight: 700;")
        layout.addWidget(title)
        subtitle = QLabel("Personaliza el color sin cambiar el contenido de tus conversaciones.")
        subtitle.setObjectName("muted")
        layout.addWidget(subtitle)
        choices = QComboBox()
        labels = {
            "resonancia": "Resonancia · cian",
            "canalla": "Canalla · ámbar",
            "umbral": "Umbral · rosa",
        }
        for key, label in labels.items():
            choices.addItem(label, key)
        index = choices.findData(self.settings.get("core_style", "resonancia"))
        choices.setCurrentIndex(max(0, index))
        layout.addWidget(choices)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(dialog.reject)
        apply = QPushButton("Aplicar")
        apply.setObjectName("primary")

        def save_appearance() -> None:
            try:
                self.settings = save_settings(
                    dict(self.settings, core_style=choices.currentData())
                )
            except (OSError, ValueError) as error:
                QMessageBox.critical(dialog, "Apariencia", str(error))
                return
            self._apply_accent()
            dialog.accept()

        apply.clicked.connect(save_appearance)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        layout.addLayout(buttons)
        dialog.exec()

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "Acerca de Alice Desktop",
            "Alice Desktop\nCliente local para el Gateway de Alice.",
        )

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(22, 18, 22, 18)
        page_layout.setSpacing(12)
        title = QLabel("Conexión y preferencias")
        title.setStyleSheet("font-size: 17pt; font-weight: 700;")
        page_layout.addWidget(title)
        description = QLabel(
            "La API key se guarda cifrada con Windows y solo se puede descifrar "
            "desde esta cuenta de usuario."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        page_layout.addWidget(description)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        url_label = QLabel("URL del Gateway")
        gateway_url = QLineEdit(self.client.base_url)
        gateway_url.setPlaceholderText("https://servidor:8000")
        layout.addWidget(url_label)
        layout.addWidget(gateway_url)

        api_label = QLabel("API key")
        api_key = QLineEdit()
        api_key.setEchoMode(QLineEdit.EchoMode.Password)
        api_key.setPlaceholderText(
            "Configurada por ALICE_API_KEY"
            if self.api_key_from_environment
            else (
                "Guardada con cifrado de Windows; déjala en blanco para conservarla"
                if self.client.api_key
                else "Pega aquí la clave Bearer"
            )
        )
        api_key.setEnabled(not self.api_key_from_environment)
        layout.addWidget(api_label)
        layout.addWidget(api_key)

        topmost = QCheckBox("Mantener Alice sobre otras ventanas")
        topmost.setChecked(bool(self.settings.get("topmost", False)))
        voice_enabled = QCheckBox("Leer las respuestas en voz alta")
        voice_enabled.setChecked(bool(self.settings.get("voice_enabled", True)))
        layout.addWidget(topmost)
        layout.addWidget(voice_enabled)

        voice_box = QComboBox()
        voice_box.addItems(list(TTS_VOICES))
        voice_labels = {voice_id: label for label, voice_id in TTS_VOICES.items()}
        voice_box.setCurrentText(
            voice_labels.get(self.settings.get("tts_voice"), next(iter(TTS_VOICES)))
        )
        layout.addWidget(QLabel("Voz"))
        layout.addWidget(voice_box)

        try:
            devices = list_audio_devices()
            audio_error = None
        except DesktopAudioError as error:
            devices = []
            audio_error = str(error)

        default_label = "Predeterminado de Windows"
        input_choices = [default_label] + [
            f'{device["index"]}: {device["name"]}'
            for device in devices
            if int(device["input_channels"]) > 0
        ]
        output_choices = [default_label] + [
            f'{device["index"]}: {device["name"]}'
            for device in devices
            if int(device["output_channels"]) > 0
        ]
        device_by_label = {
            f'{device["index"]}: {device["name"]}': device["index"]
            for device in devices
        }
        input_box = QComboBox()
        input_box.addItems(input_choices)
        output_box = QComboBox()
        output_box.addItems(output_choices)

        def select_device(combo: QComboBox, key: str) -> None:
            selected = self.settings.get(key)
            if selected is not None:
                for label, device_index in device_by_label.items():
                    if device_index == selected:
                        combo.setCurrentText(label)
                        break

        select_device(input_box, "input_device")
        select_device(output_box, "output_device")
        layout.addWidget(QLabel("Micrófono"))
        layout.addWidget(input_box)
        layout.addWidget(QLabel("Salida de audio"))
        layout.addWidget(output_box)
        audio_note = QLabel(
            audio_error or "El reconocimiento y la síntesis se ejecutan en el Gateway."
        )
        audio_note.setObjectName("muted")
        audio_note.setWordWrap(True)
        layout.addWidget(audio_note)

        connection_status = QLabel(
            "Introduce la URL y API key para conectar."
            if len(self.client.api_key) < 32
            else "Configuración lista para probar la conexión."
        )
        connection_status.setObjectName("muted")
        connection_status.setWordWrap(True)
        layout.addWidget(connection_status)
        self.connection_settings_status = connection_status
        scroll.setWidget(form)
        page_layout.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        test_button = QPushButton("Probar conexión")
        save_button = QPushButton("Guardar conexión")
        save_button.setObjectName("primary")
        return_page = QPushButton("Volver a Alice")
        return_page.clicked.connect(
            lambda: self.tabs.setCurrentWidget(self.home_page)
        )
        buttons.addWidget(test_button)
        buttons.addStretch(1)
        buttons.addWidget(return_page)
        buttons.addWidget(save_button)
        page_layout.addLayout(buttons)
        self.connection_settings_test_button = test_button

        def build_candidate() -> GatewayClient:
            secret = api_key.text().strip() or self.client.api_key
            if len(secret) < 32:
                raise GatewayError("Introduce una API key válida de al menos 32 caracteres.")
            return GatewayClient(base_url=gateway_url.text().strip(), api_key=secret)

        def test_connection(candidate: GatewayClient | None = None) -> None:
            try:
                target = candidate or build_candidate()
            except GatewayError as error:
                connection_status.setText(str(error))
                return
            connection_status.setText(
                "Probando URL, autenticación y almacenamiento de conversaciones…"
            )
            test_button.setEnabled(False)

            def work() -> None:
                try:
                    result = target.test_connection()
                    self.events.put(("connection_test_ok", target, result))
                except GatewayError as error:
                    self.events.put(("connection_test_error", target, str(error)))

            threading.Thread(
                target=work, name="alice-connection-test", daemon=True
            ).start()

        def resolve_device(combo: QComboBox) -> int | None:
            return device_by_label.get(combo.currentText())

        def save() -> None:
            try:
                candidate = build_candidate()
                updated = dict(
                    self.settings,
                    gateway_url=candidate.base_url,
                    topmost=topmost.isChecked(),
                    voice_enabled=voice_enabled.isChecked(),
                    tts_voice=TTS_VOICES.get(voice_box.currentText(), DEFAULTS["tts_voice"]),
                    input_device=resolve_device(input_box),
                    output_device=resolve_device(output_box),
                )
                if not self.api_key_from_environment:
                    save_api_key(candidate.api_key)
                saved = save_settings(updated)
            except (GatewayError, OSError, ValueError) as error:
                QMessageBox.critical(self, "Ajustes", str(error))
                return
            self.settings = saved
            self.client = candidate
            self.credential_error = None
            api_key.clear()
            api_key.setPlaceholderText(
                "Guardada con cifrado de Windows; déjala en blanco para conservarla"
            )
            self._set_topmost(bool(self.settings["topmost"]))
            connection_status.setText("Preferencias guardadas. Comprobando conexión…")
            test_connection(candidate)
            self._sync_voice_listener()

        test_button.clicked.connect(lambda: test_connection())
        save_button.clicked.connect(save)
        return page

    def open_settings(self) -> None:
        self.tabs.setCurrentWidget(self.settings_page)

    def refresh_conversations(self) -> None:
        self.conversation_list_status.setText("Actualizando…")

        def work() -> None:
            try:
                items = self.client.list_conversations()
                self.events.put(("conversation_list", None, items))
            except GatewayError as error:
                self.events.put(("conversation_list_error", None, str(error)))

        threading.Thread(
            target=work, name="alice-conversation-index", daemon=True
        ).start()

    def select_conversation(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None = None
    ) -> None:
        if (
            current is None
            or self.busy
            or self.restoring
            or self.recording
            or self._has_voice_work_pending()
        ):
            return
        index = self.conversation_list.row(current)
        if index < 0 or index >= len(self.conversation_items):
            return
        item = self.conversation_items[index]
        target_id = item["conversation_id"]
        if target_id == self.conversation_id:
            return
        if self.pending_turn is not None:
            answer = QMessageBox.question(
                self,
                "Turno pendiente",
                "Hay un turno sin respuesta confirmada. Si cambias de conversación, "
                "no podrás reintentarlo desde esta ventana. ¿Continuar?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self.speaking:
            self.stop_audio()
        self.pending_turn = None
        self.waiting_work_turn = None
        self.active_background_work.clear()
        self.last_seen_sequence = 0
        self.visible_message_sequences.clear()
        self.visible_final_request_ids.clear()
        self.visible_progress_sequences.clear()
        self.progress_refresh_timer.stop()
        self.retry_button.setEnabled(False)
        self.conversation_id = str(target_id)
        self.conversation_action = "continue"
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=self.conversation_id)
            )
        except (OSError, ValueError):
            self.append_message(
                "SISTEMA",
                "No pude guardar localmente la conversación seleccionada. "
                "El historial sigue intacto en el Gateway.",
            )
        self.clear_transcript()
        self.restoring = True
        self._sync_voice_listener()
        self.send_button.setEnabled(False)
        self.status.setText("Recuperando conversación…")
        self.start_restore()

    def start_restore(self) -> None:
        conversation_id = self.conversation_id

        def work() -> None:
            try:
                messages = self.client.get_transcript(conversation_id)
                self.events.put(("restored", None, messages))
            except ConversationMissing as error:
                self.events.put(("restore_missing", None, str(error)))
            except GatewayError as error:
                self.events.put(("restore_error", None, str(error)))

        threading.Thread(target=work, name="alice-transcript-restore", daemon=True).start()

    def start_progress_refresh(self) -> None:
        """Poll persisted work independently of the foreground chat request."""
        if (
            self.closed
            or (not self.busy and not self.active_background_work)
            or not self.conversation_id
            or self.progress_refresh_in_flight
        ):
            return
        self.progress_refresh_in_flight = True
        conversation_id = self.conversation_id

        def work() -> None:
            try:
                messages = self.client.get_transcript(
                    conversation_id,
                    after_sequence=self.last_seen_sequence,
                )
                self.events.put(("progress_refresh", conversation_id, messages))
            except GatewayError:
                self.events.put(("progress_refresh", conversation_id, []))

        threading.Thread(
            target=work,
            name="alice-work-progress-refresh",
            daemon=True,
        ).start()

    def toggle_voice_capture(self, _checked: bool = False) -> None:
        if not self.chat_visible:
            self.voice_listening_enabled = not (
                self.voice_listening_enabled and self.voice_listener_active
            )
            self._sync_voice_listener()
            if not self.voice_listening_enabled:
                self.status.setText("Micrófono pausado")
                self.set_core_state("idle")
            return
        if self.recording:
            self.cancel_voice_capture()
            return
        self.start_voice_capture()

    def start_voice_capture(self) -> None:
        if (
            not self.chat_visible
            or self.busy
            or self.restoring
            or self.recording
            or self.speaking
            or self.pending_turn is not None
        ):
            return
        self.record_stop = threading.Event()
        self.record_cancelled = False
        self.recording = True
        self._set_recording_presentation("Escuchando… (clic para cancelar)", True)
        self.status.setText(
            f"Escuchando · envío tras {SILENCE_TIMEOUT_LABEL} s de silencio"
        )
        self.set_core_state("listening")
        stop_event = self.record_stop

        def work() -> None:
            try:
                wav_bytes = record_wav(
                    stop_event,
                    device=self.settings.get("input_device"),
                    silence_timeout_seconds=SILENCE_TIMEOUT_SECONDS,
                )
                if wav_bytes and not self.record_cancelled:
                    self.events.put(("transcribing", None, None))
                    transcript = self.client.transcribe_audio(wav_bytes)
                    if self.record_cancelled:
                        self.events.put(("audio_cancelled", None, None))
                    elif not transcript:
                        raise DesktopAudioError(
                            "No pude reconocer palabras. Intenta otra vez."
                        )
                    else:
                        self.events.put(("transcribed", None, transcript))
                elif self.record_cancelled:
                    self.events.put(("audio_cancelled", None, None))
                else:
                    raise DesktopAudioError("No detecté voz en la grabación.")
            except (DesktopAudioError, GatewayError) as error:
                if self.record_cancelled:
                    self.events.put(("audio_cancelled", None, None))
                else:
                    self.events.put(("audio_error", None, str(error)))
            except Exception:
                if self.record_cancelled:
                    self.events.put(("audio_cancelled", None, None))
                else:
                    self.events.put(
                        (
                            "audio_error",
                            None,
                            "No pude completar la captura o el reconocimiento de voz.",
                        )
                    )

        threading.Thread(target=work, name="alice-voice-capture", daemon=True).start()

    def cancel_voice_capture(self) -> None:
        if not self.recording:
            return
        self.record_cancelled = True
        if self.record_stop is not None:
            self.record_stop.set()
        self._set_recording_presentation("Cancelando escucha…", True)
        self.status.setText("Cancelando escucha…")

    def stop_audio(self) -> None:
        if self.recording:
            self.record_cancelled = True
        if self.busy and self.chat_cancel is not None:
            self.chat_cancel.set()
            self.client.cancel_chat()
            self.status.setText("Interrumpiendo la respuesta de Alice…")
            self._set_stop_control(False, "Interrumpiendo…")
        if self.speech_stop is not None:
            self.speech_stop.set()
        if self.record_stop is not None:
            self.record_stop.set()
        if self.speaking:
            self.status.setText("Deteniendo reproducción…")
            self._set_stop_control(False, "Deteniendo…")

    def start_speech(self, text: str) -> None:
        if not self.settings.get("voice_enabled", True) or not text.strip():
            return
        self.stop_audio()
        stop_event = threading.Event()
        self.speech_stop = stop_event
        self.speaking = True
        self._set_stop_control(True, "Detener voz")
        self.status.setText("Alice está hablando…")
        self.set_core_state("speaking")

        def work() -> None:
            try:
                def pcm_chunks():
                    for part in split_speech_text(text):
                        if stop_event.is_set():
                            return
                        yield from self.client.stream_speech(
                            part,
                            stop_event,
                            voice=self.settings.get("tts_voice"),
                        )

                play_pcm(
                    pcm_chunks(),
                    stop_event,
                    device=self.settings.get("output_device"),
                )
                self.events.put(
                    (
                        "speech_stopped" if stop_event.is_set() else "speech_done",
                        None,
                        None,
                    )
                )
            except (DesktopAudioError, GatewayError) as error:
                self.events.put(("speech_error", None, str(error)))
            except Exception:
                self.events.put(
                    ("speech_error", None, "No pude reproducir la respuesta de Alice.")
                )

        threading.Thread(target=work, name="alice-phonon-playback", daemon=True).start()

    def _start_next_voice_transcription(self) -> None:
        if self.voice_stt_active or not self.voice_audio_queue:
            return
        wav_bytes = self.voice_audio_queue.popleft()
        self.voice_stt_active = True

        def work() -> None:
            try:
                transcript = self.client.transcribe_audio(wav_bytes)
                if not transcript:
                    raise DesktopAudioError(
                        "No pude reconocer palabras. Intenta hablar más cerca del micrófono."
                    )
                self.events.put(("voice_transcribed", None, transcript))
            except (DesktopAudioError, GatewayError) as error:
                self.events.put(("voice_transcription_error", None, str(error)))
            except Exception:
                self.events.put(
                    (
                        "voice_transcription_error",
                        None,
                        "No pude completar el reconocimiento de voz.",
                    )
                )

        threading.Thread(
            target=work, name="alice-continuous-transcription", daemon=True
        ).start()

    def _submit_next_voice_transcript(self) -> None:
        if (
            not self.voice_transcript_queue
            or self.busy
            or self.restoring
            or self.recording
            or self.voice_utterance_active
            or self.speaking
            or self.pending_turn is not None
        ):
            return
        transcript = self.voice_transcript_queue.popleft()
        if self._send_content(transcript, clear_input=False):
            return

        self._show_chat_for_review()
        if self.input.toPlainText().strip():
            message = (
                "No pude enviar automáticamente la transcripción sin alterar tu borrador. "
                "Transcripción reconocida:\n\n"
                f"{transcript}"
            )
        else:
            self.input.setPlainText(transcript)
            message = (
                "No pude enviar automáticamente la transcripción. "
                "Revísala y pulsa Enviar."
            )
        self.input.setFocus()
        self.append_message("SISTEMA", message)
        self.status.setText("Transcripción lista para enviar")
        self.set_core_state("idle")

    def send(self) -> None:
        self._send_content(self.input.toPlainText().strip(), clear_input=True)

    def _send_content(self, content: str, *, clear_input: bool) -> bool:
        if (
            self.busy
            or self.restoring
            or self.recording
            or self.voice_utterance_active
            or self.pending_turn is not None
        ):
            return False
        if self.speaking:
            self.stop_audio()
        if not content:
            return False
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=self.conversation_id)
            )
            self.pending_turn = self.client.prepare_turn(
                self.conversation_id, self.conversation_action, content
            )
        except (GatewayError, OSError, ValueError) as error:
            self.append_message(
                "SISTEMA", f"No pude preparar el envío de forma segura: {error}"
            )
            return False
        if clear_input:
            self.input.clear()
        self.append_message("TÚ", content)
        self.submit_pending()
        return True

    def retry(self) -> None:
        if not self.busy and self.pending_turn is not None:
            self.submit_pending()

    def submit_pending(self) -> None:
        turn = self.pending_turn
        if turn is None or self.busy:
            return
        self.busy = True
        self.send_button.setEnabled(False)
        self.retry_button.setEnabled(False)
        self.new_chat_button.setEnabled(False)
        self.status.setText("Alice está pensando…")
        self.set_core_state("thinking")
        self.chat_cancel = threading.Event()
        self.stream_active = False
        self._set_stop_control(True)

        def work() -> None:
            try:
                result = self.client.complete_stream(
                    turn,
                    lambda delta: self.events.put(("chat_delta", turn, delta)),
                    self.chat_cancel,
                )
                self.events.put((
                    "success", turn, (*result, self.client.last_work_request_id)
                ))
            except GatewayCancelled as error:
                self.events.put(("cancelled", turn, str(error)))
            except GatewayError as error:
                self.events.put(("error", turn, str(error)))
            except Exception:
                self.events.put(
                    (
                        "error",
                        turn,
                        "Ocurrió un error inesperado en el cliente. El turno queda "
                        "pendiente y conserva su identificador para reintentar.",
                    )
                )

        self.progress_refresh_timer.start()
        threading.Thread(target=work, name="alice-gateway", daemon=True).start()

    def append_stream_delta(self, delta: str) -> None:
        if not self.stream_active:
            self.streaming_row = self._add_message_row("ALICE", "")
            self.stream_active = True
        if self.streaming_row is not None:
            current = self.streaming_row.text_label.text()
            self.streaming_row.set_content(current + delta)
        self._scroll_to_bottom()

    def finish_stream(self, keep: bool) -> None:
        if not self.stream_active:
            return
        if not keep and self.streaming_row is not None:
            self.messages_layout.removeWidget(self.streaming_row)
            self.streaming_row.deleteLater()
        self.streaming_row = None
        self.stream_active = False

    def poll_events(self) -> None:
        if self.closed:
            return
        try:
            while True:
                event, turn, value = self.events.get_nowait()
                if event == "voice_started":
                    if turn != self.voice_listener_generation or not self.voice_listener_active:
                        continue
                    self.voice_utterance_active = True
                    self._update_microphone_buttons()
                    if self.speaking:
                        self.stop_audio()
                        self.status.setText("Interrumpiendo a Alice · te escucho…")
                    else:
                        self.status.setText("Escuchando…")
                    self.set_core_state("listening")
                    continue
                if event == "voice_utterance":
                    if turn > self.voice_listener_generation:
                        continue
                    self.voice_utterance_active = False
                    if len(self.voice_audio_queue) >= MAX_QUEUED_VOICE_MESSAGES:
                        self.append_message(
                            "SISTEMA",
                            "La cola de voz está llena. Espera a que Alice procese las frases anteriores.",
                        )
                        self.status.setText("Voz en espera · demasiadas frases seguidas")
                    else:
                        self.voice_audio_queue.append(value)
                        self.status.setText("Reconociendo voz en Alice…")
                        if self.busy:
                            self.set_core_state("thinking")
                        else:
                            self.set_core_state("listening")
                        self._start_next_voice_transcription()
                    self._update_microphone_buttons()
                    continue
                if event == "voice_listener_error":
                    if turn != self.voice_listener_generation:
                        continue
                    self.voice_listener_active = False
                    self.voice_listening_enabled = False
                    self.voice_utterance_active = False
                    if self.voice_listener_stop is not None:
                        self.voice_listener_stop.set()
                    self.append_message("SISTEMA", value)
                    self.status.setText("Micrófono no disponible")
                    self.set_core_state("idle")
                    self._update_microphone_buttons()
                    continue
                if event == "voice_listener_stopped":
                    if turn != self.voice_listener_generation:
                        continue
                    self.voice_listener_active = False
                    self.voice_utterance_active = False
                    self.voice_listener_stop = None
                    self.voice_listener_thread = None
                    self._update_microphone_buttons()
                    if not self.busy and not self.speaking:
                        self.set_core_state("idle")
                    self._start_next_voice_transcription()
                    self._submit_next_voice_transcript()
                    if (
                        not self.closed
                        and not self.chat_visible
                        and self.voice_listening_enabled
                    ):
                        QTimer.singleShot(50, self._sync_voice_listener)
                    continue
                if event == "voice_transcribed":
                    self.voice_stt_active = False
                    if len(self.voice_transcript_queue) >= MAX_QUEUED_VOICE_MESSAGES:
                        self.append_message(
                            "SISTEMA",
                            "La cola de transcripciones está llena; no añadí esta frase.",
                        )
                    else:
                        self.voice_transcript_queue.append(value)
                    self._start_next_voice_transcription()
                    self._submit_next_voice_transcript()
                    continue
                if event == "voice_transcription_error":
                    self.voice_stt_active = False
                    self.append_message("SISTEMA", value)
                    self.status.setText("No pude reconocer una frase")
                    self._start_next_voice_transcription()
                    self._submit_next_voice_transcript()
                    continue
                if event in ("connection_test_ok", "connection_test_error"):
                    self.connection_settings_status.setText(value)
                    self.connection_settings_test_button.setEnabled(True)
                    if event == "connection_test_ok":
                        self.client = turn
                        self.status.setText("Conexión con Alice correcta")
                        self.refresh_conversations()
                        if self.settings.get("conversation_id"):
                            self.restoring = True
                            self._sync_voice_listener()
                            self.send_button.setEnabled(False)
                            self.start_restore()
                        else:
                            self._sync_voice_listener()
                    else:
                        self.status.setText("No se pudo conectar con Alice")
                    continue
                if event == "conversation_list":
                    self.conversation_items = value
                    self.conversation_list.blockSignals(True)
                    self.conversation_list.clear()
                    for item in value:
                        title = " ".join(item["title"].split()) or "Conversación"
                        row = QListWidgetItem(title)
                        row.setData(Qt.ItemDataRole.UserRole, item["conversation_id"])
                        preview = " ".join(str(item.get("preview", "")).split())
                        row.setToolTip(preview or title)
                        self.conversation_list.addItem(row)
                    self.conversation_list.blockSignals(False)
                    self.conversation_list_status.setText(
                        f"{len(value)} conversaciones"
                        if value
                        else "Aún no hay conversaciones"
                    )
                    for index, item in enumerate(value):
                        if item["conversation_id"] == self.conversation_id:
                            self.conversation_list.setCurrentRow(index)
                            break
                    continue
                if event == "conversation_list_error":
                    self.conversation_list_status.setText(
                        "No se pudo cargar la lista"
                    )
                    self.status.setText(value)
                    continue
                if event in ("restored", "restore_missing", "restore_error"):
                    self.restoring = False
                    if event == "restored":
                        for message in value:
                            role = "TÚ" if message["role"] == "user" else "ALICE"
                            self.append_message(role, message["content"])
                            self.last_seen_sequence = max(
                                self.last_seen_sequence, message["sequence"]
                            )
                            self.visible_message_sequences.add(message["sequence"])
                            if message.get("role") == "assistant" and message.get("message_type") == "assistant_final":
                                self.visible_final_request_ids.add(message["request_id"])
                            if message.get("message_type") == "assistant_progress":
                                self.visible_progress_sequences.add(message["sequence"])
                        waiting = next(
                            (
                                message
                                for message in reversed(value)
                                if message["role"] == "user"
                                and message["request_status"] == "waiting"
                            ),
                            None,
                        )
                        active_work_messages = [
                            message
                            for message in value
                            if message["role"] == "user"
                            and message["request_has_work"]
                            and message["request_status"] == "processing"
                            and message["request_lease_active"]
                        ]
                        self.active_background_work = {
                            message["request_id"]: PendingTurn(
                                self.conversation_id,
                                message["request_id"],
                                "continue",
                                message["content"],
                            )
                            for message in active_work_messages
                        }
                        active = next(
                            (
                                message
                                for message in reversed(value)
                                if message["role"] == "user"
                                and message["request_status"] == "processing"
                                and message["request_lease_active"]
                                and not message["request_has_work"]
                            ),
                            None,
                        )
                        failed_work = next(
                            (
                                message for message in reversed(value)
                                if message["role"] == "user"
                                and message["request_has_work"]
                                and (
                                    message["request_status"] == "failed"
                                    or (
                                        message["request_status"] == "processing"
                                        and not message["request_lease_active"]
                                    )
                                )
                            ),
                            None,
                        )
                        incomplete = next(
                            (
                                message
                                for message in reversed(value)
                                if message["role"] == "user"
                                and not message["request_has_work"]
                                and (
                                    message["request_status"] == "failed"
                                    or (
                                        message["request_status"] == "processing"
                                        and not message["request_lease_active"]
                                    )
                                )
                            ),
                            None,
                        )
                        if waiting is not None:
                            self.waiting_work_turn = PendingTurn(
                                self.conversation_id,
                                waiting["request_id"],
                                "continue",
                                waiting["content"],
                            )
                            self.pending_turn = None
                            self.retry_button.setEnabled(False)
                            self.send_button.setEnabled(True)
                            self.status.setText("Alice espera tu aclaración")
                            if self.active_background_work:
                                self.progress_poll_interval_ms = 3000
                                self.progress_refresh_timer.setInterval(3000)
                                self.progress_refresh_timer.start()
                            self.append_message(
                                "SISTEMA",
                                "Alice está esperando una aclaración. Responde aquí y "
                                "el trabajo se reanudará automáticamente.",
                            )
                            self._show_chat_for_review()
                        elif self.active_background_work:
                            self.waiting_work_turn = None
                            self.pending_turn = None
                            self.retry_button.setEnabled(False)
                            self.send_button.setEnabled(True)
                            self.status.setText("Alice sigue trabajando · puedes continuar conversando")
                            self.progress_poll_interval_ms = 3000
                            self.progress_refresh_timer.setInterval(3000)
                            self.progress_refresh_timer.start()
                            self.append_message(
                                "SISTEMA",
                                "He retomado el seguimiento del trabajo en segundo plano. "
                                "Puedes seguir conversando mientras Alice lo termina.",
                            )
                            self._show_chat_for_review()
                        elif active is not None:
                            self.waiting_work_turn = None
                            self.pending_turn = None
                            self.retry_button.setEnabled(False)
                            self.send_button.setEnabled(False)
                            self.status.setText("Alice sigue procesando este turno")
                            self.append_message(
                                "SISTEMA",
                                "Este turno normal sigue activo en Alice. Espera a que termine "
                                "antes de enviar otro mensaje.",
                            )
                            self._show_chat_for_review()
                        elif failed_work is not None:
                            self.waiting_work_turn = None
                            self.pending_turn = None
                            self.retry_button.setEnabled(False)
                            self.send_button.setEnabled(True)
                            self.status.setText("El trabajo anterior terminó o perdió su lease")
                            self.append_message(
                                "SISTEMA",
                                "El trabajo no está activo. Los checkpoints y el error "
                                "permanecen en el historial; puedes continuar conversando.",
                            )
                            self._show_chat_for_review()
                        elif incomplete is not None:
                            self.waiting_work_turn = None
                            self.pending_turn = PendingTurn(
                                self.conversation_id,
                                incomplete["request_id"],
                                "continue",
                                incomplete["content"],
                            )
                            self.retry_button.setEnabled(True)
                            self.send_button.setEnabled(False)
                            self.status.setText(
                                "Turno pendiente · puedes reintentar"
                            )
                            self.append_message(
                                "SISTEMA",
                                "Encontré un turno sin respuesta confirmada. "
                                "Puedes reintentarlo con su request_id original.",
                            )
                            self._show_chat_for_review()
                        else:
                            self.status.setText("Historial recuperado")
                        self.restore_notice.setText(
                            "Historial restaurado desde el Gateway."
                        )
                    elif event == "restore_missing":
                        self.conversation_action = "create"
                        self.append_message(
                            "SISTEMA",
                            value
                            + " Se conservará el UUID y se creará el historial al enviar.",
                        )
                        self.restore_notice.setText(
                            "No se encontró historial previo para este UUID."
                        )
                        self.status.setText("Lista para iniciar conversación")
                    else:
                        self.append_message("SISTEMA", value)
                        self.restore_notice.setText(
                            "No se pudo recuperar el historial; la conversación sigue seleccionada."
                        )
                        self.status.setText("Historial no disponible")
                    self.send_button.setEnabled(self.pending_turn is None)
                    self._sync_voice_listener()
                    continue
                if event == "chat_delta":
                    if self.pending_turn is turn:
                        self.append_stream_delta(value)
                    continue
                if event == "transcribing":
                    self._set_recording_presentation(
                        "Reconociendo voz… (clic para cancelar)", True
                    )
                    self.status.setText("Reconociendo voz en Alice…")
                    self.set_core_state("thinking")
                    continue
                if event == "transcribed":
                    self.recording = False
                    self.record_stop = None
                    self._reset_mic_button()
                    if self.record_cancelled:
                        self.record_cancelled = False
                        self.status.setText("Escucha cancelada")
                        self.set_core_state("idle")
                        self._sync_voice_listener()
                        continue
                    if not self._send_content(value, clear_input=False):
                        self._show_chat_for_review()
                        if self.input.toPlainText().strip():
                            message = (
                                "No pude enviar automáticamente la transcripción sin "
                                "alterar tu borrador. Transcripción reconocida:\n\n"
                                f"{value}"
                            )
                        else:
                            self.input.setPlainText(value)
                            message = (
                                "No pude enviar automáticamente la transcripción. "
                                "Revísala y pulsa Enviar."
                            )
                        self.input.setFocus()
                        self.append_message("SISTEMA", message)
                        self.status.setText("Transcripción lista para enviar")
                        self.set_core_state("idle")
                    self._sync_voice_listener()
                    continue
                if event == "audio_cancelled":
                    self.recording = False
                    self.record_cancelled = False
                    self.record_stop = None
                    self._reset_mic_button()
                    self.status.setText("Grabación cancelada")
                    self.set_core_state("idle")
                    self._sync_voice_listener()
                    continue
                if event == "audio_error":
                    self.recording = False
                    self.record_stop = None
                    self._reset_mic_button()
                    self.append_message("SISTEMA", value)
                    self.status.setText("Audio no disponible")
                    self.set_core_state("idle")
                    self._sync_voice_listener()
                    continue
                if event in ("speech_done", "speech_stopped", "speech_error"):
                    self.speaking = False
                    self.speech_stop = None
                    self._set_stop_control(False)
                    if event == "speech_error":
                        self.append_message("SISTEMA", value)
                        self.status.setText("Respuesta disponible en el chat · audio fallido")
                    elif event == "speech_stopped":
                        self.status.setText("Reproducción detenida")
                    else:
                        self.status.setText("Respuesta recibida")
                    self.set_core_state("idle")
                    self._start_next_voice_transcription()
                    self._submit_next_voice_transcript()
                    continue
                if event == "progress_refresh":
                    self.progress_refresh_in_flight = False
                    if turn != self.conversation_id:
                        continue
                    received_new_message = False
                    for message in value:
                        sequence = message.get("sequence")
                        if isinstance(sequence, int):
                            self.last_seen_sequence = max(self.last_seen_sequence, sequence)
                        if (
                            message.get("role") == "user"
                            and message.get("request_has_work")
                            and message.get("request_status") == "processing"
                        ):
                            self.active_background_work[message["request_id"]] = PendingTurn(
                                self.conversation_id,
                                message["request_id"],
                                "continue",
                                message["content"],
                            )
                        if (
                            message.get("message_type") in ("assistant_progress", "assistant_final")
                            and isinstance(sequence, int)
                            and sequence not in self.visible_message_sequences
                        ):
                            self.visible_message_sequences.add(sequence)
                            if message.get("message_type") == "assistant_progress":
                                self.visible_progress_sequences.add(sequence)
                            request_id = message.get("request_id")
                            status = message.get("request_status")
                            already_shown = (
                                message.get("message_type") == "assistant_final"
                                and (
                                    request_id in self.visible_final_request_ids
                                    or (
                                        self.pending_turn is not None
                                        and self.pending_turn.request_id == request_id
                                    )
                                )
                            )
                            if message.get("message_type") == "assistant_final":
                                self.visible_final_request_ids.add(request_id)
                            if not already_shown:
                                self.append_message("ALICE", message["content"])
                                received_new_message = True
                            if status == "waiting":
                                self.waiting_work_turn = self.active_background_work.pop(
                                    request_id, self.waiting_work_turn
                                )
                                self.status.setText("Alice espera tu aclaración")
                            elif status == "completed":
                                self.active_background_work.pop(request_id, None)
                                if (
                                    self.waiting_work_turn is not None
                                    and self.waiting_work_turn.request_id == request_id
                                ):
                                    self.waiting_work_turn = None
                                self.status.setText("Trabajo terminado · resultado recibido")
                            elif status == "failed":
                                self.active_background_work.pop(request_id, None)
                                self.status.setText("El trabajo terminó con un error")
                            else:
                                self.status.setText("Alice está trabajando…")
                    if self.active_background_work:
                        self.progress_poll_interval_ms = (
                            3000 if received_new_message
                            else min(15000, int(self.progress_poll_interval_ms * 1.5))
                        )
                        self.progress_refresh_timer.setInterval(self.progress_poll_interval_ms)
                        if not self.progress_refresh_timer.isActive():
                            self.progress_refresh_timer.start()
                    elif not self.busy:
                        self.progress_refresh_timer.stop()
                    continue
                if self.pending_turn is not turn:
                    continue
                if (
                    not self.active_background_work
                    and (event != "success" or value[1] != "processing")
                ):
                    self.progress_refresh_timer.stop()
                self.progress_refresh_in_flight = False
                self.busy = False
                self.chat_cancel = None
                if event == "success":
                    answer, request_status, work_request_id = value
                    had_stream = self.stream_active
                    self.finish_stream(True)
                    if not had_stream:
                        self.append_message("ALICE", answer)
                    if work_request_id is None or work_request_id != turn.request_id:
                        self.visible_final_request_ids.add(turn.request_id)
                    if work_request_id is not None:
                        work_turn = PendingTurn(
                            self.conversation_id,
                            work_request_id,
                            "continue",
                            turn.content,
                        )
                        self.active_background_work[work_request_id] = work_turn
                        self.progress_poll_interval_ms = 3000
                        self.progress_refresh_timer.setInterval(3000)
                        self.progress_refresh_timer.start()
                        self.pending_turn = None
                        self.conversation_action = "continue"
                        self.retry_button.setEnabled(False)
                        self.status.setText(
                            "Alice espera tu aclaración" if request_status == "waiting"
                            else "El trabajo terminó; recuperando el resultado"
                            if request_status in ("completed", "failed")
                            else "Alice está trabajando · puedes seguir conversando"
                        )
                    elif request_status == "failed":
                        retry_turn = self.waiting_work_turn
                        if retry_turn is None or retry_turn.request_id == turn.request_id:
                            retry_turn = turn
                        self.pending_turn = retry_turn
                        self.waiting_work_turn = None
                        self.retry_button.setEnabled(True)
                        self.status.setText(
                            "Turno detenido · puedes reintentar"
                        )
                    else:
                        self.pending_turn = None
                        self.conversation_action = "continue"
                        self.retry_button.setEnabled(False)
                        self.status.setText("Respuesta recibida")
                    try:
                        self.settings = save_settings(
                            dict(self.settings, conversation_id=self.conversation_id)
                        )
                    except (OSError, ValueError):
                        self.append_message(
                            "SISTEMA",
                            "La respuesta quedó guardada en Alice, pero no pude "
                            "guardar localmente el identificador de conversación.",
                        )
                    self.set_core_state("idle")
                    self._set_stop_control(False)
                    self.refresh_conversations()
                    if self._has_voice_work_pending():
                        self.status.setText("Procesando la siguiente frase…")
                        self._submit_next_voice_transcript()
                    else:
                        self.start_speech(answer)
                else:
                    self.finish_stream(False)
                    self.append_message("SISTEMA", value)
                    self.status.setText("Turno pendiente · puedes reintentar")
                    self.set_core_state("idle")
                    self.retry_button.setEnabled(True)
                    self._set_stop_control(False, "Detener voz")
                    self._show_chat_for_review()
                self.send_button.setEnabled(self.pending_turn is None)
                self.new_chat_button.setEnabled(not self.busy)
        except queue.Empty:
            pass

    def _reset_mic_button(self) -> None:
        self._update_microphone_buttons()

    def new_chat(self) -> None:
        if (
            self.busy
            or self.restoring
            or self.recording
            or self._has_voice_work_pending()
        ):
            return
        if self.speaking:
            self.stop_audio()
        if self.pending_turn is not None:
            answer = QMessageBox.question(
                self,
                "Turno pendiente",
                "Hay un turno que no recibió respuesta. Si empiezas otra conversación, "
                "ya no podrás reintentarlo desde esta ventana. ¿Continuar?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.conversation_id = self.client.new_conversation_id()
        self.conversation_action = "create"
        self.pending_turn = None
        self.waiting_work_turn = None
        self.active_background_work.clear()
        self.last_seen_sequence = 0
        self.visible_message_sequences.clear()
        self.visible_progress_sequences.clear()
        self.progress_refresh_timer.stop()
        self.conversation_list.clearSelection()
        self.retry_button.setEnabled(False)
        try:
            self.settings = save_settings(
                dict(self.settings, conversation_id=None)
            )
        except (OSError, ValueError):
            self.append_message(
                "SISTEMA",
                "No pude actualizar la preferencia local. La nueva conversación "
                "se iniciará en esta sesión.",
            )
        self.clear_transcript()
        self.append_message(
            "SISTEMA",
            "Conversación nueva. Alice creará el historial en el Gateway al enviar el primer mensaje.",
        )

    def _reset_stream_state(self) -> None:
        self.finish_stream(False)

    def closeEvent(self, event) -> None:
        if self.busy or self._has_voice_work_pending():
            warning = (
                "Hay una solicitud en curso. Al cerrar, no podrás reintentarla "
                "desde esta sesión."
                if self.busy
                else "Hay una frase de voz pendiente de procesar. Al cerrar, se perderá."
            )
            answer = QMessageBox.question(
                self,
                "Cerrar Alice",
                f"{warning} ¿Cerrar de todos modos?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.stop_audio()
        self.closed = True
        if self.voice_listener_stop is not None:
            self.voice_listener_stop.set()
        event.accept()


def main() -> None:
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Alice Desktop")
    app.setStyle("Fusion")
    window = AliceDesktop()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
