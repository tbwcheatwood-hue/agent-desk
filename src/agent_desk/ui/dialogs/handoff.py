"""Context handoff dialog."""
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


from .common import _header, _mono_edit, _scroll


class HandoffDialog(QDialog):
    def __init__(self, service: Service, source_workspace: str, source_session_id: str, on_created: Callable[[Any], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.source_workspace = source_workspace
        self.source_session_id = source_session_id
        self.target_workspace = CODING if source_workspace == PERSONAL else PERSONAL
        self.on_created = on_created or (lambda h: None)
        self._workers: set[FunctionWorker] = set()
        self.setWindowTitle("Context handoff · Agent Desk")
        self.setMinimumSize(820, 690)
        root = _header(
            self,
            "Context handoff",
            "Only the reviewed brief below is inserted into a new conversation in the other workspace. Raw history, tool outputs, credentials, "
            "and repository files are not copied. Edit the notes and review every section before sending.",
        )
        top = QFrame()
        top.setObjectName("inspectorCard")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)
        flow = QHBoxLayout()
        flow.addWidget(Badge(source_workspace.upper(), "installed"))
        arrow = QLabel("→")
        arrow.setObjectName("copper")
        flow.addWidget(arrow)
        flow.addWidget(Badge(self.target_workspace.upper(), "installed"))
        flow.addStretch(1)
        self.include_memory = QCheckBox("Include approved memory from the source workspace")
        self.include_memory.setChecked(True)
        self.include_memory.toggled.connect(lambda _c: self._rebuild())
        flow.addWidget(self.include_memory)
        tl.addLayout(flow)
        root.addWidget(top)
        self.body_host = QWidget()
        self.body_layout = QVBoxLayout(self.body_host)
        self.body_layout.setContentsMargins(0, 0, 4, 0)
        self.body_layout.setSpacing(8)
        self.goal_label = QLabel("")
        self.goal_label.setWordWrap(True)
        self.goal_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_view = _mono_edit("", object_name="codeMuted")
        self.result_view.setReadOnly(True)
        self.memory_label = QLabel("")
        self.memory_label.setWordWrap(True)
        self.memory_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("codeMuted")
        self.notes_edit.setFont(ui_font(10.0))
        self.notes_edit.setPlaceholderText("Add what the other workspace should know. This is the only editable free-text field that crosses the boundary.")
        self.notes_edit.setMinimumHeight(100)
        self._section("RECENT GOAL", self.goal_label)
        self._section("LATEST RESULT IN SOURCE CONVERSATION", self.result_view, stretch=1)
        self._section("APPROVED MEMORY INCLUDED", self.memory_label)
        self._section("YOUR NOTES", self.notes_edit, stretch=1)
        root.addWidget(_scroll(self.body_host), 1)
        self.footer_label = QLabel("")
        self.footer_label.setObjectName("faint")
        self.footer_label.setWordWrap(True)
        root.addWidget(self.footer_label)
        btns = QHBoxLayout()
        btns.addStretch(1)
        draft_btn = QPushButton("Save as draft")
        draft_btn.clicked.connect(lambda: self._save(False))
        self.send_btn = QPushButton(f"Create {self.target_workspace.title()} conversation")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(lambda: self._save(True))
        btns.addWidget(draft_btn)
        btns.addWidget(self.send_btn)
        root.addLayout(btns)
        self.notes_edit.setPlainText(self.service.notes_for_handoff(source_workspace, self.target_workspace))
        self._draft: dict[str, Any] = {}
        self._rebuild()

    def _section(self, title: str, widget: QWidget, *, stretch: int = 0) -> None:
        self.body_layout.addWidget(SectionLabel(title))
        self.body_layout.addWidget(widget, stretch)

    def _rebuild(self) -> None:
        try:
            draft = self.service.build_handoff(self.source_workspace, self.source_session_id, to_workspace=self.target_workspace)
        except Exception as exc:  # noqa: BLE001
            self.goal_label.setText(f"Could not build the handoff: {exc}")
            self.send_btn.setEnabled(False)
            return
        if not self.include_memory.isChecked():
            draft["approved_memory"] = []
        self._draft = draft
        self.goal_label.setText(draft.get("recent_goal") or "(No user message in this conversation yet.)")
        self.result_view.setPlainText(draft.get("latest_result") or "(No assistant reply yet.)")
        mem = draft.get("approved_memory") or []
        if mem:
            self.memory_label.setText("\n".join(f"• {m}" for m in mem))
        else:
            self.memory_label.setText("None. Only approved entries from the source workspace would be included, and you can turn them off above.")
        self.footer_label.setText(
            f"Source: {self.source_workspace.title()} conversation {self.source_session_id[-10:]}  ·  "
            f"Target: a new conversation in {self.target_workspace.title()}. {draft.get('coding_context') or ''}"
        )

    def _save(self, send: bool) -> None:
        self._rebuild()
        notes = self.notes_edit.toPlainText().strip()
        draft = self._draft
        if not draft:
            return
        try:
            handoff = self.service.save_handoff(draft, notes, send=send)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.on_created(handoff)
        self.accept()
