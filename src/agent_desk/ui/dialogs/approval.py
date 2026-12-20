"""Approval dialog for Hermes / Bridge tool calls."""
from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...contracts import CODING, PERSONAL, WORKSPACES, ApprovalRequest, ServiceCheck, WorkspaceScope
from ...providers import PROVIDER_LABELS
from ...service import Service
from ...workspace import ProjectProfile
from ..theme import PALETTE, badge_style, mono_font, ui_font
from ..widgets import Badge, Dot, FunctionWorker, SectionLabel, clear_layout


from .common import _spawn


class ApprovalDialog(QDialog):
    """Exact, scoped approval prompt for one Hermes / Bridge tool call."""

    def __init__(self, service: Service, req: ApprovalRequest, on_finished: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.req = req
        self.on_finished = on_finished
        self._decided = False
        self._run_over = False
        self.setWindowTitle("Approval required · Agent Desk")
        self.setModal(True)
        self.setMinimumWidth(620)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        badge = Badge("APPROVAL REQUIRED", "approval_pending")
        head.addWidget(badge)
        head.addStretch(1)
        run_short = (req.run_id or "")[-10:]
        rl = QLabel(f"run {run_short}  ·  {req.workspace.upper()}")
        rl.setObjectName("faint")
        head.addWidget(rl)
        root.addLayout(head)
        title = QLabel(f"Allow {req.tool}?")
        title.setObjectName("approvalTitle")
        root.addWidget(title)
        desc = QLabel(req.description or "Hermes requested approval for a workspace action.")
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        root.addWidget(desc)
        SectionLabel("EXACT ACTION AND ARGUMENTS").setParent(self)
        root.addWidget(SectionLabel("EXACT ACTION AND ARGUMENTS"))
        action = QPlainTextEdit()
        action.setObjectName("code")
        action.setFont(mono_font(9.5))
        action.setReadOnly(True)
        action.setPlainText(req.action or "(no arguments were provided)")
        action.setMaximumHeight(190)
        root.addWidget(action)
        note = QLabel(
            "Scope: this choice applies only to this request. Agent Desk still enforces workspace boundaries, "
            "read-only modes, write scope, and the approved check list. The agent never receives your credentials."
        )
        note.setObjectName("faint")
        note.setWordWrap(True)
        root.addWidget(note)
        self.error_label = QLabel("")
        self.error_label.setObjectName("error")
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._buttons: list[QPushButton] = []
        labels = {"once": "Approve once", "session": "Allow for this session", "always": "Always allow this tool", "deny": "Deny"}
        for choice in req.choices:
            if choice == "deny":
                continue
            b = QPushButton(labels.get(choice, choice.title()))
            b.setObjectName("approve" if choice == "once" else "primary" if choice == "session" else "ghost")
            b.clicked.connect(lambda checked=False, c=choice: self._decide(c))
            self._buttons.append(b)
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.deny_btn = QPushButton("Deny")
        self.deny_btn.setObjectName("danger")
        self.deny_btn.clicked.connect(lambda: self._decide("deny"))
        self._buttons.append(self.deny_btn)
        buttons.addWidget(self.deny_btn)
        root.addLayout(buttons)

    def _decide(self, choice: str) -> None:
        if self._decided:
            return
        self._decided = True
        for b in self._buttons:
            b.setEnabled(False)
        self.error_label.setText("Sending your decision to Hermes…")

        def ok(_res: Any) -> None:
            self._decided = True
            self.accept()

        def err(message: str) -> None:
            self._decided = False
            self.error_label.setText(f"Decision was not accepted: {message}")
            for b in self._buttons:
                b.setEnabled(True)

        _spawn(self, lambda: self.service.decide_approval(self.req.id, choice), ok, err)

    def run_over(self) -> None:
        """The run ended (for example it was stopped); close without sending a choice."""
        self._run_over = True
        if not self._decided:
            self._decided = True
            self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._decided and not self._run_over:
            self._decide("deny")
            event.ignore()
            return
        if self.on_finished is not None:
            self.on_finished()
        super().closeEvent(event)
