"""Changes view: diffs proposed and applied through Tim's MCP Bridge."""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs import _mono_edit, _scroll
from ..widgets import Badge, clear_layout


class ChangesView(QWidget):
    """Primary Changes tab with toolbar and diff cards."""

    def __init__(self, on_refresh: Callable[[], None], parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.changes_hint = QLabel("Diffs proposed and applied through Tim's MCP Bridge. Undo is available in Build mode.")
        self.changes_hint.setObjectName("tabHint")
        self.changes_hint.setWordWrap(True)
        bl.addWidget(self.changes_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.clicked.connect(lambda checked=False: on_refresh())
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.changes_host = QWidget()
        self.changes_layout = QVBoxLayout(self.changes_host)
        self.changes_layout.setContentsMargins(22, 16, 22, 18)
        self.changes_layout.setSpacing(12)
        lay.addWidget(_scroll(self.changes_host), 1)

    def render(  # type: ignore[override]
        self,
        changes: list[dict[str, Any]],
        workspace: str,
        scope: Any,
        running: bool,
        on_undo: Callable[[str, dict[str, Any]], None],
    ) -> None:
        clear_layout(self.changes_layout)
        self.changes_hint.setText(
            "Diffs proposed and applied through Tim's MCP Bridge. Undo calls ide_patch_undo in Build mode only."
            if workspace == "coding"
            else "Personal workspace has no repository and cannot make code changes. Changes appear only in Coding."
        )
        if not changes:
            empty = QLabel(
                "No changes yet. In Coding Build mode, Hermes calls ide_patch_preview first; the diff appears here, "
                "then ide_patch_apply changes the real file after your approval."
                if workspace == "coding"
                else "Nothing to show here."
            )
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.changes_layout.addWidget(empty)
            self.changes_layout.addStretch(1)
            return
        for ch in changes:
            status = str(ch.get("status") or "proposed")
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(8)
            head = QHBoxLayout()
            head.addWidget(Badge(status.upper(), status))
            files = ch.get("files") or []
            title = QLabel(", ".join(files) if files else f"Patch {str(ch.get('patch_id') or '')[:12]}")
            title.setObjectName("h3")
            title.setWordWrap(True)
            head.addWidget(title, 1)
            stamp = time.strftime("%b %d, %H:%M", time.localtime(ch.get("created_at") or time.time()))
            sl = QLabel(stamp)
            sl.setObjectName("faint")
            head.addWidget(sl)
            cl.addLayout(head)
            meta = QLabel(
                f"patch_id: {ch.get('patch_id') or '—'}  ·  run: {str(ch.get('run_id') or '')[-10:]}  ·  "
                f"session: {str(ch.get('session_id') or '')[-10:]}"
            )
            meta.setObjectName("faint")
            meta.setWordWrap(True)
            meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(meta)
            diff = str(ch.get("diff") or "")
            if diff:
                view = _mono_edit(diff, object_name="codeMuted")
                view.setMaximumHeight(230)
                view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                cl.addWidget(view)
            actions = QHBoxLayout()
            actions.addStretch(1)
            if status == "applied" and ch.get("patch_id"):
                undo = QPushButton("Undo patch (Bridge)" if (scope and scope.mode == "build") else "Undo requires Build mode")
                undo.setObjectName("ghost")
                undo.setEnabled(bool(scope and scope.mode == "build" and not running))
                undo.clicked.connect(lambda checked=False, cid=ch["id"], c=ch: on_undo(cid, c))
                actions.addWidget(undo)
            cl.addLayout(actions)
            self.changes_layout.addWidget(card)
        self.changes_layout.addStretch(1)
