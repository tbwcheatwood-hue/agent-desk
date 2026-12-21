"""Keyboard shortcut reference dialog."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QWidget

from ..widgets import SectionLabel
from .common import _header

SHORTCUTS: list[tuple[str, str]] = [
    ("Ctrl+N", "Start a new conversation"),
    ("Ctrl+F", "Focus conversation search"),
    ("Ctrl+1 … Ctrl+4", "Switch between Conversation, Run Timeline, Changes, and Artifacts"),
    ("Ctrl+5", "Switch to Run Deck"),
    ("Alt+1 – Alt+4", "Jump between Run Deck stages (Goal, Evidence, Changes, Checks)"),
    ("Ctrl+,", "Open Setup and live checks"),
    ("F1", "Show this keyboard shortcut list"),
    ("Enter", "Send the composer message"),
    ("Shift+Enter", "Insert a new line in the composer"),
    ("Tab", "Move focus between controls"),
]


class ShortcutsDialog(QDialog):
    """Read-only list of the main window keyboard shortcuts."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts · Agent Desk")
        self.setMinimumWidth(520)
        root = _header(self, "Keyboard shortcuts", "Primary actions also show accessible names and focus outlines.")
        root.addWidget(SectionLabel("SHORTCUTS"))
        for keys, description in SHORTCUTS:
            row = QHBoxLayout()
            key_label = QLabel(keys)
            key_label.setObjectName("h3")
            key_label.setMinimumWidth(150)
            row.addWidget(key_label)
            desc = QLabel(description)
            desc.setObjectName("muted")
            desc.setWordWrap(True)
            row.addWidget(desc, 1)
            root.addLayout(row)
        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close = QPushButton("Close")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        close_row.addWidget(close)
        root.addLayout(close_row)
