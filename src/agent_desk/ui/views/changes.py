"""Changes view: diffs proposed and applied through Tim's MCP Bridge."""

from __future__ import annotations

import re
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

from ..widgets import Badge, _mono_edit, _scroll, clear_layout

_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def parse_unified_diff(diff: str) -> list[dict[str, Any]]:
    """Split a unified diff into per-file numbered lines.

    Each returned file has a ``path`` and ``lines``. Each line carries
    ``kind`` (``+``, ``-``, `` `` or ``hunk``), optional ``old`` and ``new``
    line numbers, and the text. Unknown text is kept in a fallback file so a
    non-standard Bridge payload is still shown honestly.
    """
    files: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    pending_old = ""
    old_line: int | None = None
    new_line: int | None = None
    in_hunk = False
    old_remaining = new_remaining = 0
    raw_lines = str(diff or "").splitlines()
    if not any(line.strip() for line in raw_lines):
        return []

    def consume(old_consumed: bool, new_consumed: bool) -> None:
        nonlocal in_hunk, old_remaining, new_remaining
        if old_consumed:
            old_remaining = max(0, old_remaining - 1)
        if new_consumed:
            new_remaining = max(0, new_remaining - 1)
        in_hunk = old_remaining > 0 or new_remaining > 0

    for raw in raw_lines:
        if raw.startswith("diff --git "):
            parts = raw.split()
            name = parts[-1][2:] if len(parts) >= 4 and parts[-1].startswith("b/") else (parts[-1] if parts else "file")
            current = {"path": name, "lines": []}
            files.append(current)
            old_line = new_line = None
            in_hunk = False
            old_remaining = new_remaining = 0
            continue
        # Inside a hunk a removed line whose content starts with "-- " looks
        # like "--- " and an added line starting with "++ " looks like "+++ ".
        # Only treat those prefixes as file headers outside an active hunk.
        if not in_hunk and raw.startswith("--- "):
            pending_old = raw[4:].split("\t", 1)[0].strip()
            continue
        if not in_hunk and raw.startswith("+++ "):
            path = raw[4:].split("\t", 1)[0].strip()
            path = path[2:] if path.startswith("b/") else path
            if current is None or current["lines"]:
                fallback = pending_old[2:] if pending_old.startswith("a/") else pending_old
                current = {"path": path or fallback or "file", "lines": []}
                files.append(current)
            elif not current.get("path"):
                current["path"] = path
            old_line = new_line = None
            in_hunk = False
            continue
        match = _HUNK_RE.match(raw)
        if match:
            if current is None:
                current = {"path": "diff", "lines": []}
                files.append(current)
            old_line = int(match.group(1))
            new_line = int(match.group(3))
            old_remaining = int(match.group(2)) if match.group(2) is not None else 1
            new_remaining = int(match.group(4)) if match.group(4) is not None else 1
            in_hunk = True
            current["lines"].append({"kind": "hunk", "old": None, "new": None, "text": raw})
            continue
        if raw.startswith("\\"):
            if current is None:
                current = {"path": "diff", "lines": []}
                files.append(current)
            current["lines"].append({"kind": "hunk", "old": None, "new": None, "text": raw})
            continue
        if current is None or not in_hunk or old_line is None or new_line is None:
            # Headers and non-hunk metadata are preserved in a fallback section.
            if raw.strip():
                if current is None:
                    current = {"path": "diff", "lines": []}
                    files.append(current)
                current["lines"].append({"kind": "meta", "old": None, "new": None, "text": raw})
            continue
        if raw.startswith("+"):
            current["lines"].append({"kind": "+", "old": None, "new": new_line, "text": raw[1:]})
            new_line += 1
            consume(False, True)
        elif raw.startswith("-"):
            current["lines"].append({"kind": "-", "old": old_line, "new": None, "text": raw[1:]})
            old_line += 1
            consume(True, False)
        elif raw.startswith(" "):
            current["lines"].append({"kind": " ", "old": old_line, "new": new_line, "text": raw[1:]})
            old_line += 1
            new_line += 1
            consume(True, True)
        else:
            current["lines"].append({"kind": " ", "old": old_line, "new": new_line, "text": raw})
            old_line += 1
            new_line += 1
            consume(True, True)
    return files


def format_diff_file_lines(file_entry: dict[str, Any]) -> str:
    """Format one parsed file as monospaced text with old/new line numbers."""
    out = ["   old   new | change"]
    for line in file_entry.get("lines", []):
        kind = line.get("kind")
        if kind in ("hunk", "meta"):
            out.append(str(line.get("text") or ""))
            continue
        old = "" if line.get("old") is None else str(line["old"])
        new = "" if line.get("new") is None else str(line["new"])
        sign = "+" if kind == "+" else "-" if kind == "-" else " "
        out.append(f"{old:>6} {new:>5} | {sign}{line.get('text') or ''}")
    return "\n".join(out)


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
        refresh.setAccessibleName("Refresh changes")
        refresh.clicked.connect(lambda checked=False: on_refresh())
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.changes_host = QWidget()
        self.changes_layout = QVBoxLayout(self.changes_host)
        self.changes_layout.setContentsMargins(22, 16, 22, 18)
        self.changes_layout.setSpacing(12)
        lay.addWidget(_scroll(self.changes_host), 1)

    def show_changes(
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
            state_note = QLabel(
                {
                    "proposed": "Proposed diff — not applied to the project yet.",
                    "applied": "Applied by Tim's MCP Bridge after approval. Undo is available in Build mode.",
                    "undone": "Undone by Tim's MCP Bridge. The file is restored to its state before this patch.",
                }.get(status, f"Patch state: {status}.")
            )
            state_note.setObjectName("faint")
            state_note.setWordWrap(True)
            state_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(state_note)
            diff = str(ch.get("diff") or "")
            if diff:
                parsed = parse_unified_diff(diff)
                if parsed:
                    for file_entry in parsed:
                        file_head = QLabel(f"File: {file_entry.get('path') or 'file'}")
                        file_head.setObjectName("h3")
                        file_head.setWordWrap(True)
                        cl.addWidget(file_head)
                        view = _mono_edit(format_diff_file_lines(file_entry), object_name="codeMuted")
                        view.setMaximumHeight(230)
                        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                        view.setAccessibleName(f"Diff for {file_entry.get('path') or 'file'}")
                        cl.addWidget(view)
                else:
                    view = _mono_edit(diff, object_name="codeMuted")
                    view.setMaximumHeight(230)
                    view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                    cl.addWidget(view)
            actions = QHBoxLayout()
            actions.addStretch(1)
            if status == "applied" and ch.get("patch_id"):
                undo = QPushButton("Undo patch (Bridge)" if (scope and scope.mode == "build") else "Undo requires Build mode")
                undo.setObjectName("ghost")
                undo.setAccessibleName("Undo patch through Tim's MCP Bridge")
                undo.setEnabled(bool(scope and scope.mode == "build" and not running))
                undo.clicked.connect(lambda checked=False, cid=ch["id"], c=ch: on_undo(cid, c))
                actions.addWidget(undo)
            cl.addLayout(actions)
            self.changes_layout.addWidget(card)
        self.changes_layout.addStretch(1)
