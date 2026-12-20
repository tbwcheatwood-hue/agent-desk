"""Memory review dialog."""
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


from .common import _header, _scroll


class MemoryDialog(QDialog):
    def __init__(self, service: Service, workspace: str, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self.setWindowTitle(f"Memory · {workspace.title()} · Agent Desk")
        self.setMinimumSize(760, 640)
        root = _header(
            self,
            f"Memory — {workspace.title()}",
            "The agent may propose durable facts; only you can approve them. Approved entries are written to this workspace's "
            "Hermes memories/MEMORY.md and injected at session start. Rejected and forgotten entries never load.",
        )
        top = QFrame()
        top.setObjectName("inspectorCard")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)
        share_row = QHBoxLayout()
        self.share_cb = QCheckBox("Also load approved Personal entries marked shared in the Coding workspace")
        self.share_cb.setChecked(bool(self.service.settings.get("memory_shared_with_coding", False)))
        self.share_cb.toggled.connect(self._toggle_sharing)
        share_row.addWidget(self.share_cb)
        tl.addLayout(share_row)
        add_row = QHBoxLayout()
        self.content_edit = QLineEdit()
        self.content_edit.setPlaceholderText("A durable preference or fact worth remembering…")
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Why it matters (optional)")
        self.shared_cb = QCheckBox("Shared")
        self.shared_cb.setToolTip("Coding loads this Personal entry only when cross-workspace sharing is enabled.")
        self.shared_cb.setVisible(workspace == PERSONAL)
        add = QPushButton("Propose entry")
        add.setObjectName("primary")
        add.clicked.connect(self._propose)
        add_row.addWidget(self.content_edit, 2)
        add_row.addWidget(self.reason_edit, 1)
        add_row.addWidget(self.shared_cb)
        add_row.addWidget(add)
        tl.addLayout(add_row)
        root.addWidget(top)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(8)
        root.addWidget(_scroll(self.list_host), 1)
        footer = QHBoxLayout()
        self.footer = QLabel("Memory stays separate per workspace unless you explicitly share approved Personal entries.")
        self.footer.setObjectName("faint")
        self.footer.setWordWrap(True)
        footer.addWidget(self.footer, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        root.addLayout(footer)
        self.refresh()

    def _toggle_sharing(self, checked: bool) -> None:
        self.service.set_memory_sharing(checked)
        self.footer.setText("Shared Personal memory is now available to Coding." if checked else "Cross-workspace memory sharing is off.")
        self.on_changed()

    def _propose(self) -> None:
        content = self.content_edit.text().strip()
        if not content:
            QMessageBox.information(self, "Agent Desk", "Write the memory entry first.")
            return
        try:
            self.service.propose_memory(self.workspace, content, self.reason_edit.text().strip(), shared=self.shared_cb.isChecked())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.content_edit.clear()
        self.reason_edit.clear()
        self.refresh()
        self.on_changed()

    def refresh(self) -> None:
        clear_layout(self.list_layout)
        entries = [e for e in self.service.list_memory(self.workspace) if e.status in ("pending", "approved", "rejected")]
        order = {"pending": 0, "approved": 1, "rejected": 2}
        entries.sort(key=lambda e: (order.get(e.status, 3), -(e.created_at or 0)))
        if not entries:
            empty = QLabel("No memory entries yet. Proposals from the agent and entries you add appear here for review.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.list_layout.addWidget(empty)
        for entry in entries:
            card = QFrame()
            card.setObjectName("inspectorCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(5)
            head = QHBoxLayout()
            badge_text = {"pending": "PENDING APPROVAL", "approved": "APPROVED", "rejected": "REJECTED"}[entry.status]
            head.addWidget(Badge(badge_text, entry.status))
            if entry.shared:
                head.addWidget(Badge("SHARED WITH CODING", "installed"))
            head.addStretch(1)
            stamp = time.strftime("%b %d, %H:%M", time.localtime(entry.created_at))
            sl = QLabel(stamp)
            sl.setObjectName("faint")
            head.addWidget(sl)
            cl.addLayout(head)
            content = QLabel(entry.content)
            content.setWordWrap(True)
            content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(content)
            if entry.reason or entry.source:
                meta = " · ".join(x for x in (entry.reason, f"source: {entry.source}" if entry.source else "") if x)
                ml = QLabel(meta)
                ml.setObjectName("faint")
                ml.setWordWrap(True)
                cl.addWidget(ml)
            actions = QHBoxLayout()
            actions.addStretch(1)
            if entry.status == "pending":
                approve = QPushButton("Approve and write")
                approve.setObjectName("approve")
                approve.clicked.connect(lambda checked=False, mid=entry.id: self._act("approve", mid))
                reject = QPushButton("Reject")
                reject.setObjectName("danger")
                reject.clicked.connect(lambda checked=False, mid=entry.id: self._act("reject", mid))
                actions.addWidget(approve)
                actions.addWidget(reject)
            else:
                forget = QPushButton("Forget entry")
                forget.setObjectName("ghost")
                forget.clicked.connect(lambda checked=False, mid=entry.id: self._act("forget", mid))
                actions.addWidget(forget)
            cl.addLayout(actions)
            self.list_layout.addWidget(card)
        self.list_layout.addStretch(1)

    def _act(self, action: str, memory_id: str) -> None:
        try:
            if action == "approve":
                self.service.approve_memory(memory_id)
            elif action == "reject":
                self.service.reject_memory(memory_id)
            else:
                self.service.delete_memory(memory_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.refresh()
        self.on_changed()
