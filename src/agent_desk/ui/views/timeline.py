"""Run Timeline view: real Hermes run events for the current conversation."""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..theme import mono_font
from ..widgets import Badge, _mono_edit, _scroll, clear_layout

PAYLOAD_DEFER_CHARS = 400


def _event_key(ev: dict[str, Any]) -> tuple[Any, ...]:
    return (
        ev.get("id"),
        ev.get("seq"),
        ev.get("kind"),
        ev.get("timestamp"),
        ev.get("tool"),
        ev.get("summary"),
    )


class TimelineView(QWidget):
    """Primary Run Timeline tab with toolbar, incremental event appends, and deferred payloads."""

    def __init__(self, on_refresh: Callable[[], None], parent: QWidget | None = None):
        super().__init__(parent)
        self._rendered_session_id: str | None = None
        self._rendered_event_keys: list[tuple[Any, ...]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.timeline_hint = QLabel("Timeline events come from real Hermes runs in this workspace.")
        self.timeline_hint.setObjectName("tabHint")
        self.timeline_hint.setWordWrap(True)
        bl.addWidget(self.timeline_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.setAccessibleName("Refresh run timeline")
        refresh.clicked.connect(lambda checked=False: on_refresh())
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.timeline_host = QWidget()
        self.timeline_layout = QVBoxLayout(self.timeline_host)
        self.timeline_layout.setContentsMargins(22, 16, 22, 18)
        self.timeline_layout.setSpacing(8)
        self.timeline_scroll = _scroll(self.timeline_host)
        lay.addWidget(self.timeline_scroll, 1)

    def _build_event_card(self, ev: dict[str, Any]) -> QFrame:
        kind = str(ev.get("kind") or "runtime_event")
        accent = (
            "active"
            if kind in ("submitted", "running", "tool_proposed", "reconnecting", "reattached", "worktree_created")
            else "approval"
            if kind in ("approval_pending", "approval_decided", "approval_acknowledged", "stop_requested", "check_out_of_date")
            else "good"
            if kind in ("finished", "tool_completed", "change.proposed", "change.applied", "change.reverted", "check.completed")
            else "bad"
            if kind
            in (
                "failed",
                "cancelled",
                "check.failed",
                "change.apply_failed",
                "connection_lost",
                "outcome_unknown",
                "acceptance_unknown",
                "approval_stale",
            )
            else ""
        )
        card = QFrame()
        card.setObjectName("eventCard")
        card.setProperty("kind", accent)
        cl = QHBoxLayout(card)
        cl.setContentsMargins(12, 8, 12, 8)
        cl.setSpacing(10)
        stamp = QLabel(time.strftime("%H:%M:%S", time.localtime(ev.get("timestamp") or time.time())))
        stamp.setObjectName("faint")
        stamp.setFont(mono_font(8.5))
        cl.addWidget(stamp, 0, Qt.AlignmentFlag.AlignTop)
        raw_data = ev.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        state = {
            "approval_pending": "pending",
            "approval_decided": "approved" if data.get("choice") != "deny" else "denied",
            "approval_acknowledged": "ok",
            "approval_stale": "stale",
            "reconnecting": "reconnecting",
            "reattached": "running",
            "stop_requested": "stop_requested",
            "acceptance_unknown": "acceptance_unknown",
            "outcome_unknown": "outcome_unknown",
            "connection_lost": "failed",
            "check_out_of_date": "out_of_date",
            "finished": "verified",
            "failed": "failed",
            "cancelled": "cancelled",
            "check.completed": "verified",
            "check.failed": "failed",
            "change.applied": "applied",
            "change.proposed": "proposed",
            "change.reverted": "undone",
            "running": "running",
            "submitted": "started",
            "tool_proposed": "pending",
            "tool_completed": "ok",
        }.get(kind, "draft")
        b = Badge(kind.upper().replace("_", " "), state)
        cl.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        summary = QLabel(str(ev.get("summary") or ""))
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(summary)
        sub_bits = []
        if ev.get("tool"):
            sub_bits.append(f"tool: {ev['tool']}")
        if ev.get("run_id"):
            sub_bits.append(f"run: {str(ev['run_id'])[-10:]}")
        if kind == "approval_decided" and data.get("choice"):
            sub_bits.append(f"choice: {data['choice']}")
        if data.get("error"):
            sub_bits.append(f"error: {str(data['error'])[:220]}")
        if sub_bits:
            sub = QLabel("  ·  ".join(sub_bits))
            sub.setTextFormat(Qt.TextFormat.PlainText)
            sub.setObjectName("faint")
            sub.setWordWrap(True)
            sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            col.addWidget(sub)
        if data:
            payload_text = json.dumps(data, indent=2, ensure_ascii=False, default=str)
            if len(payload_text) > PAYLOAD_DEFER_CHARS:
                toggle_btn = QPushButton("Show details")
                toggle_btn.setObjectName("link")
                toggle_btn.setAccessibleName(f"Show details for {kind} event")
                detail_holder: dict[str, QWidget | None] = {"widget": None}

                def _toggle(
                    checked: bool = False,
                    btn: QPushButton = toggle_btn,
                    container: QVBoxLayout = col,
                    holder: dict[str, QWidget | None] = detail_holder,
                    text: str = payload_text,
                ) -> None:
                    widget = holder["widget"]
                    if widget is None:
                        edit = _mono_edit(text, object_name="codeMuted")
                        edit.setMaximumHeight(180)
                        edit.setAccessibleName("Event payload details")
                        container.addWidget(edit)
                        holder["widget"] = edit
                        btn.setText("Hide details")
                    else:
                        visible = not widget.isVisible()
                        widget.setVisible(visible)
                        btn.setText("Hide details" if visible else "Show details")

                toggle_btn.clicked.connect(_toggle)
                col.addWidget(toggle_btn, 0, Qt.AlignmentFlag.AlignLeft)
        cl.addLayout(col, 1)
        return card

    def show_events(
        self,
        events: list[dict[str, Any]],
        workspace: str,
        has_session: bool,
        *,
        session_id: str | None = None,
    ) -> None:
        bar = self.timeline_scroll.verticalScrollBar()
        old_value = bar.value()
        was_near_bottom = (bar.maximum() - old_value) <= 40

        self.timeline_hint.setText(
            f"{len(events)} event(s) from real Hermes runs in this {workspace.title()} conversation. "
            "Events are recorded from the runtime stream, never invented."
            if has_session
            else "Select or start a conversation to see its real run timeline. No events are fabricated when nothing has run."
        )
        window_events = events[-120:]
        new_keys = [_event_key(ev) for ev in window_events]

        if not window_events:
            clear_layout(self.timeline_layout)
            empty = QLabel("Nothing has run in this conversation yet. Start one in the Conversation tab.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.timeline_layout.addWidget(empty)
            self.timeline_layout.addStretch(1)
            self._rendered_session_id = session_id
            self._rendered_event_keys = []
            return

        can_append = (
            session_id is not None
            and session_id == self._rendered_session_id
            and bool(self._rendered_event_keys)
            and len(new_keys) >= len(self._rendered_event_keys)
            and new_keys[: len(self._rendered_event_keys)] == self._rendered_event_keys
        )

        if can_append:
            new_slice = window_events[len(self._rendered_event_keys) :]
            if new_slice:
                count = self.timeline_layout.count()
                if count:
                    last_item = self.timeline_layout.itemAt(count - 1)
                    if last_item is not None and last_item.spacerItem() is not None:
                        self.timeline_layout.takeAt(count - 1)
                for ev in new_slice:
                    self.timeline_layout.addWidget(self._build_event_card(ev))
                self.timeline_layout.addStretch(1)
                self._rendered_event_keys = new_keys
                if was_near_bottom:
                    QTimer.singleShot(
                        0,
                        self,
                        lambda: self.timeline_scroll.verticalScrollBar().setValue(self.timeline_scroll.verticalScrollBar().maximum()),
                    )
                else:
                    QTimer.singleShot(0, self, lambda v=old_value: self.timeline_scroll.verticalScrollBar().setValue(v))
            return

        clear_layout(self.timeline_layout)
        for ev in window_events:
            self.timeline_layout.addWidget(self._build_event_card(ev))
        self.timeline_layout.addStretch(1)
        self._rendered_session_id = session_id
        self._rendered_event_keys = new_keys
        if was_near_bottom and old_value > 0:
            QTimer.singleShot(
                0, self, lambda: self.timeline_scroll.verticalScrollBar().setValue(self.timeline_scroll.verticalScrollBar().maximum())
            )
        elif not was_near_bottom:
            QTimer.singleShot(0, self, lambda v=old_value: self.timeline_scroll.verticalScrollBar().setValue(v))
