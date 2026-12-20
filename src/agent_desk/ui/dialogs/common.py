"""Shared helpers for Agent Desk dialogs."""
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


def _spawn(dialog: QDialog, fn: Callable[[], Any], on_ok: Callable[[Any], None], on_err: Callable[[str], None] | None = None) -> FunctionWorker:
    worker = FunctionWorker(fn, dialog)
    if not hasattr(dialog, "_workers"):
        dialog._workers = set()  # type: ignore[attr-defined]
    workers: set = dialog._workers  # type: ignore[attr-defined]
    workers.add(worker)

    def ok(result: Any) -> None:
        try:
            on_ok(result)
        finally:
            workers.discard(worker)
            worker.deleteLater()

    def err(message: str) -> None:
        try:
            if on_err is not None:
                on_err(message)
            else:
                QMessageBox.warning(dialog, "Agent Desk", message)
        finally:
            workers.discard(worker)
            worker.deleteLater()

    worker.succeeded.connect(ok)
    worker.failed.connect(err)
    worker.start()
    return worker

def _header(dialog: QDialog, title: str, subtitle: str) -> QVBoxLayout:
    root = QVBoxLayout(dialog)
    root.setContentsMargins(22, 18, 22, 18)
    root.setSpacing(12)
    top = QHBoxLayout()
    col = QVBoxLayout()
    col.setSpacing(3)
    t = QLabel(title)
    t.setObjectName("dialogTitle")
    s = QLabel(subtitle)
    s.setObjectName("muted")
    s.setWordWrap(True)
    col.addWidget(t)
    col.addWidget(s)
    top.addLayout(col, 1)
    close = QPushButton("✕")
    close.setObjectName("iconButton")
    close.setFixedSize(30, 30)
    close.clicked.connect(dialog.reject)
    top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
    root.addLayout(top)
    return root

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
