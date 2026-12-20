"""Artifacts view: reports, previews, verified check results, outputs, and answers."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..widgets import Badge, SectionLabel, _mono_edit


class ArtifactsView(QWidget):
    """Primary Artifacts tab with artifact list and detail viewer."""

    def __init__(
        self,
        on_refresh: Callable[[], None],
        on_select: Callable[[int], None],
        on_open_file: Callable[[], None],
        on_export: Callable[[], None],
        parent: QWidget | None = None,
        *,
        on_rerun_check: Callable[[str], None] | None = None,
    ):
        super().__init__(parent)
        self._artifacts: list[dict[str, Any]] = []
        self._scope: Any = None
        self._on_rerun_check = on_rerun_check
        self._selected_operation = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.artifacts_hint = QLabel("Reports, previews, check results, build outputs, and final answers from real runs.")
        self.artifacts_hint.setObjectName("tabHint")
        self.artifacts_hint.setWordWrap(True)
        bl.addWidget(self.artifacts_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.setAccessibleName("Refresh artifacts")
        refresh.clicked.connect(lambda checked=False: on_refresh())
        bl.addWidget(refresh)
        lay.addWidget(bar)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 8, 12)
        ll.setSpacing(6)
        ll.addWidget(SectionLabel("ARTIFACTS"))
        self.artifacts_list = QListWidget()
        self.artifacts_list.setAccessibleName("Artifacts list")
        self.artifacts_list.currentRowChanged.connect(lambda row: on_select(row))
        ll.addWidget(self.artifacts_list, 1)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 18, 12)
        rl.setSpacing(8)
        head = QHBoxLayout()
        self.artifact_title = QLabel("Select an artifact")
        self.artifact_title.setObjectName("h3")
        self.artifact_title.setWordWrap(True)
        head.addWidget(self.artifact_title, 1)
        self.artifact_verified_badge = Badge("", "not checked")
        self.artifact_verified_badge.setVisible(False)
        head.addWidget(self.artifact_verified_badge)
        rl.addLayout(head)
        self.artifact_meta = QLabel("")
        self.artifact_meta.setObjectName("faint")
        self.artifact_meta.setWordWrap(True)
        self.artifact_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(self.artifact_meta)
        self.artifact_view = _mono_edit("", object_name="codeMuted")
        self.artifact_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        rl.addWidget(self.artifact_view, 1)
        arow = QHBoxLayout()
        self.artifact_open_btn = QPushButton("Open file in default app")
        self.artifact_open_btn.setObjectName("ghost")
        self.artifact_open_btn.setAccessibleName("Open artifact file in default app")
        self.artifact_open_btn.clicked.connect(lambda checked=False: on_open_file())
        self.artifact_open_btn.setEnabled(False)
        arow.addWidget(self.artifact_open_btn)
        self.artifact_export_btn = QPushButton("Export copy")
        self.artifact_export_btn.setObjectName("ghost")
        self.artifact_export_btn.setAccessibleName("Export artifact copy")
        self.artifact_export_btn.clicked.connect(lambda checked=False: on_export())
        self.artifact_export_btn.setEnabled(False)
        arow.addWidget(self.artifact_export_btn)
        self.artifact_rerun_btn = QPushButton("Ask Hermes to re-run check")
        self.artifact_rerun_btn.setObjectName("ghost")
        self.artifact_rerun_btn.setAccessibleName("Ask Hermes to re-run the approved check")
        self.artifact_rerun_btn.setToolTip("Available for check results whose operation is enabled in this Build workspace.")
        self.artifact_rerun_btn.clicked.connect(self._rerun_clicked)
        self.artifact_rerun_btn.setEnabled(False)
        arow.addWidget(self.artifact_rerun_btn)
        arow.addStretch(1)
        rl.addLayout(arow)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)

    def show_artifacts(
        self,
        artifacts: list[dict[str, Any]],
        workspace: str,
        session_id: str | None,
        scope: Any = None,
    ) -> None:
        self._artifacts = list(artifacts)
        self._scope = scope
        self._selected_operation = ""
        self.artifacts_list.blockSignals(True)
        self.artifacts_list.clear()
        for a in self._artifacts:
            flags = []
            if a.get("verified"):
                flags.append("VERIFIED")
            kind = str(a.get("kind") or "artifact")
            label = f"{a.get('title') or kind}\n{kind.replace('_', ' ').upper()}" + (f"  ·  {', '.join(flags)}" if flags else "")
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, a.get("id"))
            self.artifacts_list.addItem(item)
        self.artifacts_list.blockSignals(False)
        self.artifacts_hint.setText(
            f"{len(self._artifacts)} artifact(s) for this {workspace.title()} conversation. "
            "VERIFIED marks only come from a real successful check."
            if session_id
            else f"{len(self._artifacts)} recent artifact(s) in {workspace.title()}. Open a conversation to see its own artifacts."
        )
        if self._artifacts:
            self.artifacts_list.setCurrentRow(0)
        else:
            self.artifact_title.setText("No artifacts yet")
            self.artifact_meta.setText(
                "Diffs, check results, build outputs, and final answers appear after real runs. "
                "Diffs and answers are not marked verified unless a real check passed."
            )
            self.artifact_view.setPlainText("")
            self.artifact_verified_badge.setVisible(False)
            self.artifact_open_btn.setEnabled(False)
            self.artifact_export_btn.setEnabled(False)
            self.artifact_rerun_btn.setEnabled(False)

    def select(self, row: int) -> None:
        if row < 0 or row >= len(self._artifacts):
            return
        a = self._artifacts[row]
        self.artifact_title.setText(str(a.get("title") or "Artifact"))
        if a.get("verified"):
            self.artifact_verified_badge.set_state("verified", "VERIFIED")
            self.artifact_verified_badge.setVisible(True)
        else:
            self.artifact_verified_badge.set_state(
                "not checked",
                "NOT VERIFIED" if a.get("kind") in ("diff", "final_answer", "report", "build_output") else "UNVERIFIED",
            )
            self.artifact_verified_badge.setVisible(True)
        meta_bits = [
            f"kind: {a.get('kind')}",
            f"run: {str(a.get('run_id') or '')[-10:]}",
            time.strftime("%b %d, %H:%M", time.localtime(a.get("created_at") or time.time())),
        ]
        if a.get("path"):
            meta_bits.append(f"file: {a['path']}")
        raw_meta = a.get("meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        if meta.get("exit_code") is not None:
            meta_bits.append(f"exit code: {meta['exit_code']}")
        if meta.get("operation"):
            meta_bits.append(f"operation: {meta['operation']}")
        self.artifact_meta.setText("  ·  ".join(meta_bits))
        content = str(a.get("content") or "")
        if not content and a.get("path"):
            content = (
                f"Build output stored at:\n{a['path']}\n\n"
                "(Content is on disk and was produced by the approved check inside Tim's MCP Bridge sandbox.)"
            )
        self.artifact_view.setPlainText(content or "(empty artifact)")
        path = str(a.get("path") or "")
        self.artifact_open_btn.setEnabled(bool(path and Path(path).exists()))
        self.artifact_export_btn.setEnabled(True)
        self._update_rerun_state(a, meta)

    def _update_rerun_state(self, artifact: dict[str, Any], meta: dict[str, Any]) -> None:
        operation = str(meta.get("operation") or "")
        self._selected_operation = operation
        scope = self._scope
        enabled_checks = list(getattr(scope, "enabled_checks", []) or []) if scope is not None else []
        mode = str(getattr(scope, "mode", "") or "")
        allowed = bool(
            self._on_rerun_check is not None
            and artifact.get("kind") == "check_result"
            and operation
            and mode == "build"
            and operation in enabled_checks
        )
        self.artifact_rerun_btn.setEnabled(allowed)
        if allowed:
            self.artifact_rerun_btn.setToolTip(f"Place a request for the approved '{operation}' check in the composer.")
        elif artifact.get("kind") == "check_result":
            self.artifact_rerun_btn.setToolTip("Only approved Build-mode check operations can be requested again.")
        else:
            self.artifact_rerun_btn.setToolTip("Select a check result to request a re-run.")

    def _rerun_clicked(self, checked: bool = False) -> None:
        if self.artifact_rerun_btn.isEnabled() and self._selected_operation and self._on_rerun_check is not None:
            self._on_rerun_check(self._selected_operation)

    def rerun_requested_operation(self) -> str:
        return self._selected_operation if self.artifact_rerun_btn.isEnabled() else ""
