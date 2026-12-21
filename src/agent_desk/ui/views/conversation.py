"""Conversation view: chat scroll, message bubbles, empty state, and composer."""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...contracts import ServiceCheck
from ..widgets import EmptyState, MessageBubble, clear_layout


class ComposerEdit(QPlainTextEdit):
    """Enter sends, Shift+Enter inserts a newline."""

    submitted = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            event.accept()
            self.submitted.emit()
            return
        super().keyPressEvent(event)


class ConversationView(QWidget):
    """Primary conversation tab. Owns the chat area, empty state, and composer widgets."""

    def __init__(
        self,
        on_send: Callable[[], None],
        on_stop: Callable[[], None],
        on_suggestion: Callable[[str], None],
        on_setup: Callable[[], None],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._on_send = on_send
        self._on_suggestion = on_suggestion
        self._on_setup = on_setup
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setObjectName("chatScroll")
        self.msg_host = QWidget()
        self.msg_layout = QVBoxLayout(self.msg_host)
        self.msg_layout.setContentsMargins(26, 22, 26, 18)
        self.msg_layout.setSpacing(12)
        self.empty_state = EmptyState(self.msg_host)
        self.empty_state.suggestion.connect(self._suggestion)
        self.empty_state.setup_requested.connect(self._setup_requested)
        self.msg_layout.addWidget(self.empty_state, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.msg_layout.addStretch(1)
        self.chat_scroll.setWidget(self.msg_host)
        lay.addWidget(self.chat_scroll, 1)
        # composer
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(20, 8, 20, 12)
        wl.setSpacing(6)
        self.pending_banner = QLabel("")
        self.pending_banner.setObjectName("pendingApprovalBanner")
        self.pending_banner.setWordWrap(True)
        self.pending_banner.setVisible(False)
        wl.addWidget(self.pending_banner)
        self.composer_frame = QFrame()
        self.composer_frame.setObjectName("composerFrame")
        cl = QVBoxLayout(self.composer_frame)
        cl.setContentsMargins(14, 10, 12, 10)
        cl.setSpacing(6)
        self.composer = ComposerEdit()
        self.composer.setObjectName("composer")
        self.composer.setPlaceholderText("Message Hermes in Personal…")
        self.composer.setFixedHeight(64)
        self.composer.setTabChangesFocus(True)
        self.composer.submitted.connect(self._submitted)
        cl.addWidget(self.composer)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.composer_hint = QLabel("Enter to send · Shift+Enter for a new line")
        self.composer_hint.setObjectName("composerHint")
        row.addWidget(self.composer_hint, 1)
        self.run_status_label = QLabel("")
        self.run_status_label.setObjectName("faint")
        row.addWidget(self.run_status_label)
        self.stop_btn = QPushButton("■ Stop run")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(lambda checked=False: on_stop())
        self.stop_btn.setVisible(False)
        row.addWidget(self.stop_btn)
        self.send_btn = QPushButton("Send  ⏎")
        self.send_btn.setObjectName("primary")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(lambda checked=False: on_send())
        row.addWidget(self.send_btn)
        cl.addLayout(row)
        wl.addWidget(self.composer_frame)
        hint2 = QLabel(
            "Runs are executed by the real installed Hermes runtime in this workspace's own profile home. "
            "Every tool call in Coding Build asks for your approval first."
        )
        hint2.setObjectName("composerHint")
        hint2.setWordWrap(True)
        wl.addWidget(hint2)
        lay.addWidget(wrap)

    def _suggestion(self, text: str) -> None:
        self._on_suggestion(text)

    def _setup_requested(self) -> None:
        self._on_setup()

    def _submitted(self) -> None:
        self._on_send()

    def show_conversation(
        self,
        workspace: str,
        scope: Any,
        session_id: str | None,
        service: Any,
        checks: list[ServiceCheck],
    ) -> None:
        """Rebuild the conversation from stored messages and workspace state."""
        clear_layout(self.msg_layout)
        self.empty_state = EmptyState(self.msg_host)
        self.empty_state.suggestion.connect(self._suggestion)
        self.empty_state.setup_requested.connect(self._setup_requested)
        self.empty_state.update_state(
            workspace,
            scope.mode,
            has_project=bool(scope.project_root),
            project_name=scope.project_name or "",
            runtime_live=any(c.ok for c in checks if c.service == "hermes"),
        )
        self.msg_layout.addWidget(self.empty_state, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        messages: list[dict[str, Any]] = []
        if session_id:
            try:
                service.ensure_messages_loaded(session_id)
            except Exception:  # noqa: BLE001
                pass
            messages = [m for m in service.messages(session_id) if m.get("role") in ("user", "assistant")]
        self.empty_state.setVisible(not messages)
        if messages:
            for m in messages:
                role = m["role"]
                meta = ""
                stamp = time.strftime("%H:%M", time.localtime(m.get("created_at") or time.time()))
                if role == "assistant":
                    status = str(m.get("status") or "")
                    bits = []
                    if status:
                        bits.append(status)
                    if m.get("model"):
                        bits.append(str(m["model"]))
                    if m.get("partial"):
                        bits.append("partial")
                    meta = " · ".join(bits + [stamp])
                else:
                    meta = stamp
                bubble = MessageBubble(role, str(m.get("content") or ""), meta, parent=self.msg_host)
                self.msg_layout.addWidget(bubble)
        self.msg_layout.addStretch(1)
        QTimer.singleShot(0, self, lambda: self.scroll_to_bottom(force=True))

    def is_near_bottom(self, threshold: int = 40) -> bool:
        bar = self.chat_scroll.verticalScrollBar()
        return (bar.maximum() - bar.value()) <= threshold

    def scroll_to_bottom(self, *, force: bool = False) -> None:
        if force or self.is_near_bottom():
            bar = self.chat_scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

    def append_message_bubble(self, role: str, content: str, meta: str = "", *, streaming: bool = False) -> MessageBubble:
        was_near_bottom = self.is_near_bottom()
        if self.empty_state.isVisible():
            self.empty_state.setVisible(False)
        count = self.msg_layout.count()
        last_item = self.msg_layout.itemAt(count - 1) if count else None
        if last_item is not None and last_item.spacerItem() is not None:
            self.msg_layout.takeAt(count - 1)
        bubble = MessageBubble(role, content, meta, streaming=streaming, parent=self.msg_host)
        self.msg_layout.addWidget(bubble)
        self.msg_layout.addStretch(1)
        if was_near_bottom:
            QTimer.singleShot(0, self, lambda: self.scroll_to_bottom(force=True))
        return bubble
