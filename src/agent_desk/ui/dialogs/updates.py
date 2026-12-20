"""Release notes / changelog dialog."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QPushButton, QWidget

from ...release_notes import RELEASE_NOTES, notes_for
from ..theme import mono_font
from .common import _header, _scroll


class ReleaseNotesDialog(QDialog):
    """Show the changelog for a release version."""

    def __init__(self, version: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.version = str(version or "").strip()
        self.setWindowTitle(f"What's new in Agent Desk {self.version or ''}".strip())
        self.setMinimumSize(640, 520)
        root = _header(
            self,
            f"What's new in Agent Desk {self.version}",
            "Release notes are local. Agent Desk never downloads or installs an update without your action.",
        )
        self.notes_view = QPlainTextEdit()
        self.notes_view.setObjectName("codeMuted")
        self.notes_view.setReadOnly(True)
        self.notes_view.setFont(mono_font(9.5))
        self.notes_view.setPlainText(self._changelog_text())
        self.notes_view.setAccessibleName("Release notes")
        root.addWidget(_scroll(self.notes_view), 1)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        root.addLayout(row)

    def _changelog_text(self) -> str:
        current = notes_for(self.version)
        parts = [current.strip()]
        for version in sorted(RELEASE_NOTES, key=self._version_key, reverse=True):
            if version == self.version:
                continue
            parts.append(f"---\n\n## Version {version}\n\n{RELEASE_NOTES[version].strip()}")
        return "\n\n".join(part for part in parts if part).strip() + "\n"

    @staticmethod
    def _version_key(version: str) -> tuple[int, ...]:
        out: list[int] = []
        for piece in str(version).split("."):
            digits = "".join(ch for ch in piece if ch.isdigit())
            out.append(int(digits) if digits else 0)
        return tuple(out)
