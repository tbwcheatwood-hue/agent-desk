"""Reusable Qt widgets for Agent Desk."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..contracts import PERSONAL
from .theme import PALETTE, badge_style, mono_font


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        else:
            child = item.layout()
            if child is not None:
                clear_layout(child)


def _mono_edit(text: str = "", *, readonly: bool = True, object_name: str = "code") -> QPlainTextEdit:
    edit = QPlainTextEdit()
    edit.setObjectName(object_name)
    edit.setFont(mono_font(9.5))
    edit.setPlainText(text)
    edit.setReadOnly(readonly)
    edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap if object_name == "code" else QPlainTextEdit.LineWrapMode.WidgetWidth)
    return edit


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


def find_app_icon_path() -> Path | None:
    """Locate the Agent Desk app icon across checkout, AppImage, and system installs."""
    repo_assets = Path(__file__).resolve().parents[3] / "assets"
    candidates: list[Path] = [
        repo_assets / "agent-desk.svg",
        repo_assets / "agent-desk.png",
    ]
    appdir = os.environ.get("APPDIR", "").strip()
    if appdir:
        base = Path(appdir)
        candidates.extend([base / "agent-desk.svg", base / "agent-desk.png"])
    candidates.extend(
        [
            Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "agent-desk.svg",
            Path("/usr/share/icons/hicolor/scalable/apps/agent-desk.svg"),
        ]
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


class LogoMark(QWidget):
    """Agent Desk workstation emblem rendered from the shared SVG icon."""

    def __init__(self, size: int = 34, parent: QWidget | None = None):
        super().__init__(parent)
        self._size = size
        self._icon_path = find_app_icon_path()
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(self.width())
        rendered = False
        if self._icon_path is not None and self._icon_path.suffix.lower() == ".svg":
            try:
                from PySide6.QtSvg import QSvgRenderer

                renderer = QSvgRenderer(str(self._icon_path))
                if renderer.isValid():
                    renderer.render(p, QRectF(0, 0, s, s))
                    rendered = True
            except Exception:  # noqa: BLE001 - fall back to QPainter emblem
                rendered = False
        if not rendered:
            rect = QRectF(1, 1, s - 2, s - 2)
            path = QPainterPath()
            path.addRoundedRect(rect, s * 0.22, s * 0.22)
            grad = QLinearGradient(0, 0, s, s)
            grad.setColorAt(0.0, QColor("#192434"))
            grad.setColorAt(1.0, QColor("#090e15"))
            p.fillPath(path, QBrush(grad))
            p.setPen(QPen(QColor("#c9784a"), max(1.5, s * 0.05)))
            p.drawRoundedRect(QRectF(s * 0.16, s * 0.21, s * 0.68, s * 0.45), s * 0.08, s * 0.08)
            p.setPen(
                QPen(
                    QColor("#f2ad7e"),
                    max(1.5, s * 0.045),
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            p.drawPolyline([QPointF(s * 0.25, s * 0.36), QPointF(s * 0.33, s * 0.44), QPointF(s * 0.25, s * 0.52)])
            p.setPen(QPen(QColor("#5fc2a2"), max(1.5, s * 0.045), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s * 0.53, s * 0.36), QPointF(s * 0.74, s * 0.36))
            p.setPen(QPen(QColor("#e8edf4"), max(1.5, s * 0.04), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s * 0.53, s * 0.47), QPointF(s * 0.70, s * 0.47))
            p.setPen(QPen(QColor("#c9784a"), max(2.0, s * 0.06), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(s * 0.14, s * 0.72), QPointF(s * 0.86, s * 0.72))
        p.end()


_LEADING_STATE_SYMBOLS = ("✓", "▶", "⏸", "↻", "■", "✕", "⊘", "?", "!", "—")

STATE_PREFIXES: dict[str, str] = {
    "verified": "✓",
    "completed": "✓",
    "live": "✓",
    "ok": "✓",
    "applied": "✓",
    "approved": "✓",
    "finished": "✓",
    "delivered": "✓",
    "local_verified": "✓",
    "running": "▶",
    "started": "▶",
    "active": "▶",
    "submitting": "▶",
    "queued": "▶",
    "waiting_for_approval": "⏸",
    "waiting_approval": "⏸",
    "approval_pending": "⏸",
    "pending": "⏸",
    "proposed": "⏸",
    "reconnecting": "↻",
    "stop_requested": "■",
    "failed": "✕",
    "denied": "✕",
    "rejected": "✕",
    "stale": "✕",
    "delivery_failed": "✕",
    "sandbox_unavailable": "✕",
    "blocked_local_only": "✕",
    "incompatible_schema": "✕",
    "interrupted": "✕",
    "cancelled": "⊘",
    "remote_cloud": "⊘",
    "undone": "⊘",
    "reverted": "⊘",
    "forgotten": "⊘",
    "unknown": "?",
    "outcome_unknown": "?",
    "acceptance_unknown": "?",
    "unverified": "?",
    "not_checked": "?",
    "out_of_date": "!",
    "delivery_unverified": "!",
    "fixture": "!",
}


class Badge(QLabel):
    def __init__(self, text: str = "", state: str = "not checked", parent: QWidget | None = None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.set_state(state, text)

    def set_state(self, state: str, text: str | None = None) -> None:
        self._state = state
        if text is not None:
            self._text = text
        raw = (self._text or state).upper()
        key = (state or "").lower().replace(" ", "_")
        prefix = STATE_PREFIXES.get(key, "")
        stripped = raw.lstrip()
        if prefix and stripped and not stripped.startswith(_LEADING_STATE_SYMBOLS):
            display = f"{prefix} {raw}"
        else:
            display = raw
        self.setText(display)
        self.setStyleSheet(badge_style(state))


class Dot(QWidget):
    def __init__(self, color: str = PALETTE["faint"], size: int = 8, parent: QWidget | None = None):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(1, 1, self.width() - 2, self.height() - 2)
        p.end()


class Divider(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("divider")
        self.setFixedHeight(1)


class SectionLabel(QLabel):
    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text.upper(), parent)
        self.setObjectName("sectionLabel")


class FunctionWorker(QThread):
    """Run one function off the UI thread and report its result or error."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: QWidget | None = None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - shown to the user, not swallowed
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.succeeded.emit(result)


class MessageBubble(QFrame):
    """One chat message. User bubbles are slate cards, assistant bubbles get a copper rail."""

    def __init__(self, role: str, content: str = "", meta: str = "", *, streaming: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.role = role
        self._streaming = streaming
        self.setObjectName("cardRaised" if role == "assistant" else "card")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if role == "assistant":
            rail = QFrame()
            rail.setFixedWidth(3)
            rail.setStyleSheet(f"background: {PALETTE['copper']}; border-top-left-radius: 12px; border-bottom-left-radius: 12px;")
            outer.addWidget(rail)
        body = QVBoxLayout()
        body.setContentsMargins(16, 12, 16, 12)
        body.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.role_label = QLabel("HERMES" if role == "assistant" else "YOU")
        self.role_label.setObjectName("messageRoleAssistant" if role == "assistant" else "messageRole")
        header.addWidget(self.role_label)
        if role == "assistant":
            self.live_label = QLabel("")
            self.live_label.setObjectName("copper")
            self.live_label.setStyleSheet("font-size: 10px; font-weight: 600;")
            header.addWidget(self.live_label)
        header.addStretch(1)
        self.meta_label = QLabel(meta)
        self.meta_label.setObjectName("faint")
        self.meta_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.meta_label)
        body.addLayout(header)
        self.text_label = QLabel(content)
        self.text_label.setObjectName("messageAssistant" if role == "assistant" else "messageUser")
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self.text_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.text_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        body.addWidget(self.text_label)
        outer.addLayout(body, 1)
        if streaming:
            self.set_streaming("Hermes is thinking…")

    def set_streaming(self, text: str) -> None:
        self._streaming = True
        self.text_label.setText(text or "…")
        self.live_label.setText("● LIVE")

    def append_delta(self, delta: str) -> None:
        if not delta:
            return
        if not self._streaming:
            self._streaming = True
            self.live_label.setText("● LIVE")
            self.text_label.setText("")
        current = self.text_label.text()
        self.text_label.setText((current + delta) if current not in ("", "…", "Hermes is thinking…") else delta)

    def finish(self, content: str, meta: str = "") -> None:
        self._streaming = False
        self.live_label.setText("")
        self.text_label.setText(content)
        if meta:
            self.meta_label.setText(meta)


class EmptyState(QFrame):
    suggestion = Signal(str)
    setup_requested = Signal()

    SUGGESTIONS = {
        PERSONAL: [
            "Plan my week in five clear steps",
            "Draft a short reply to an invitation",
            "Summarize what I should focus on today",
        ],
        "coding:ask": [
            "Explain the structure of this project",
            "Where is the failing behavior implemented?",
            "Summarize the current git status and diff",
        ],
        "coding:plan": [
            "Make a plan to fix the failing test",
            "Plan a small refactor with checks",
            "Outline how to add a new feature safely",
        ],
        "coding:build": [
            "Fix the failing test in this project",
            "Add a small feature and verify it with the approved checks",
            "Diagnose the bug, preview a patch, and run the checks",
        ],
    }

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        self.setMinimumWidth(520)
        self.setMaximumWidth(740)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(38, 34, 38, 34)
        self._layout.setSpacing(12)
        self.kicker = QLabel("AGENT DESK")
        self.kicker.setObjectName("sectionLabel")
        self.title = QLabel("Start with a clear goal")
        self.title.setObjectName("emptyTitle")
        self.title.setWordWrap(True)
        self.title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.body = QLabel("")
        self.body.setObjectName("emptyBody")
        self.body.setWordWrap(True)
        self.body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._layout.addWidget(self.kicker)
        self._layout.addWidget(self.title)
        self._layout.addWidget(self.body)
        self._layout.addSpacing(4)
        self.chips_box = QVBoxLayout()
        self.chips_box.setSpacing(8)
        self._layout.addLayout(self.chips_box)
        self.setup_btn = QPushButton("Open Setup and run live checks")
        self.setup_btn.setObjectName("link")
        self.setup_btn.clicked.connect(self.setup_requested.emit)
        self._layout.addWidget(self.setup_btn, 0, Qt.AlignmentFlag.AlignLeft)

    def update_state(
        self, workspace: str, mode: str, *, has_project: bool = False, project_name: str = "", runtime_live: bool = False
    ) -> None:
        clear_layout(self.chips_box)
        self.setup_btn.setVisible(not runtime_live)
        if workspace == PERSONAL:
            self.kicker.setText("PERSONAL WORKSPACE")
            self.title.setText("A calm space for plans, drafts, and decisions")
            self.body.setText(
                "This workspace uses its own Hermes home, history, memory, and credentials. "
                "It has no repository and no Bridge tools. Nothing here can reach the Coding project."
            )
            key = PERSONAL
        else:
            self.kicker.setText("CODING WORKSPACE")
            mode_title = {"ask": "Ask", "plan": "Plan", "build": "Build"}.get(mode, mode.title())
            if not has_project:
                self.title.setText(f"{mode_title} mode — approve a project to begin")
                self.body.setText(
                    "No repository is authorized yet. Open Setup, choose one project folder (or create the disposable demo), "
                    "then review the tool policy. Agent Desk never points the Bridge at your home directory or JAWBS by default."
                )
            elif mode == "ask":
                self.title.setText("Ask about this project")
                self.body.setText(
                    f"Read-only exploration of {project_name}. Files, search, diagnostics, and git status are available. Writes, patches, and build tools are off in Ask mode."
                )
            elif mode == "plan":
                self.title.setText("Plan a change before touching code")
                self.body.setText(
                    f"Read-only planning for {project_name}. Inspect the code and produce a concrete plan. Patches and checks are off in Plan mode."
                )
            else:
                self.title.setText("Build, preview, approve, verify")
                self.body.setText(
                    f"Build mode for {project_name}. The agent previews diffs and asks for approval for every Bridge call, then runs only the named checks you approved. No commits, pushes, or deploys."
                )
            key = f"coding:{mode}"
        for suggestion in self.SUGGESTIONS.get(key, []):
            btn = QPushButton(suggestion)
            btn.setObjectName("suggestionChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(34)
            btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked=False, s=suggestion: self.suggestion.emit(s))
            self.chips_box.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._fit_labels()
        self.updateGeometry()
        self._layout.activate()

    def _fit_labels(self) -> None:
        """Give wrapped labels explicit heights so the card never clips its own text."""
        for label in (self.title, self.body):
            label.ensurePolished()
            width = 420
            rect = label.fontMetrics().boundingRect(0, 0, width, 10000, int(Qt.TextFlag.TextWordWrap), label.text())
            label.setFixedHeight(max(24, rect.height() + 6))
