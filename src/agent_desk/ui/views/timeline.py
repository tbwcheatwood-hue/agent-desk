"""Run Timeline view: real Hermes run events for the current conversation."""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..dialogs import _scroll
from ..theme import mono_font
from ..widgets import Badge, clear_layout


class TimelineView(QWidget):
    """Primary Run Timeline tab with toolbar, event host, and rendering."""

    def __init__(self, on_refresh: Callable[[], None], parent: QWidget | None = None):
        super().__init__(parent)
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
        refresh.clicked.connect(lambda checked=False: on_refresh())
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.timeline_host = QWidget()
        self.timeline_layout = QVBoxLayout(self.timeline_host)
        self.timeline_layout.setContentsMargins(22, 16, 22, 18)
        self.timeline_layout.setSpacing(8)
        self.timeline_scroll = _scroll(self.timeline_host)
        lay.addWidget(self.timeline_scroll, 1)

    def render(self, events: list[dict[str, Any]], workspace: str, has_session: bool) -> None:  # type: ignore[override]
        clear_layout(self.timeline_layout)
        self.timeline_hint.setText(
            f"{len(events)} event(s) from real Hermes runs in this {workspace.title()} conversation. "
            "Events are recorded from the runtime stream, never invented."
            if has_session
            else "Select or start a conversation to see its real run timeline. No events are fabricated when nothing has run."
        )
        if not events:
            empty = QLabel("Nothing has run in this conversation yet. Start one in the Conversation tab.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.timeline_layout.addWidget(empty)
            self.timeline_layout.addStretch(1)
            return
        for ev in events[-120:]:
            kind = str(ev.get("kind") or "runtime_event")
            accent = (
                "active"
                if kind in ("submitted", "running", "tool_proposed")
                else "approval"
                if kind in ("approval_pending", "approval_decided")
                else "good"
                if kind in ("finished", "tool_completed", "change.proposed", "change.applied", "change.reverted", "check.completed")
                else "bad"
                if kind in ("failed", "cancelled", "check.failed", "change.apply_failed", "connection_lost", "outcome_unknown")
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
            state = {
                "approval_pending": "pending",
                "approval_decided": "approved" if (ev.get("data") or {}).get("choice") != "deny" else "denied",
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
            summary.setWordWrap(True)
            summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            col.addWidget(summary)
            sub_bits = []
            if ev.get("tool"):
                sub_bits.append(f"tool: {ev['tool']}")
            if ev.get("run_id"):
                sub_bits.append(f"run: {str(ev['run_id'])[-10:]}")
            raw_data = ev.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            if kind == "approval_decided" and data.get("choice"):
                sub_bits.append(f"choice: {data['choice']}")
            if data.get("error"):
                sub_bits.append(f"error: {str(data['error'])[:220]}")
            if sub_bits:
                sub = QLabel("  ·  ".join(sub_bits))
                sub.setObjectName("faint")
                sub.setWordWrap(True)
                sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                col.addWidget(sub)
            cl.addLayout(col, 1)
            self.timeline_layout.addWidget(card)
        self.timeline_layout.addStretch(1)
