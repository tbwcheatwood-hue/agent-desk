"""Saved tool permissions and approval history dialog."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets import SectionLabel, clear_layout
from .common import _header, _scroll


class PermissionsDialog(QDialog):
    """Review revocable local tool grants and the workspace approval history."""

    def __init__(self, service: Any, workspace: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self._permission_ids: dict[int, int] = {}
        self.setWindowTitle("Approvals & permissions · Agent Desk")
        self.setMinimumSize(760, 640)
        root = _header(
            self,
            "Approvals & permissions",
            "Session and always grants are stored locally by Agent Desk. Revoking a grant makes the next matching "
            "tool call ask for approval again. Hermes approval history comes from the local database.",
        )
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(4, 4, 12, 4)
        lay.setSpacing(10)
        lay.addWidget(SectionLabel("SAVED TOOL PERMISSIONS"))
        self.permissions_status = QLabel("")
        self.permissions_status.setObjectName("faint")
        self.permissions_status.setWordWrap(True)
        lay.addWidget(self.permissions_status)
        self.permissions_layout = QVBoxLayout()
        self.permissions_layout.setSpacing(6)
        lay.addLayout(self.permissions_layout)
        lay.addWidget(SectionLabel("APPROVAL HISTORY"))
        self.history_list = QListWidget()
        self.history_list.setObjectName("plainList")
        self.history_list.setAccessibleName("Approval history")
        self.history_list.setMinimumHeight(220)
        lay.addWidget(self.history_list, 1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("faint")
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status_label)
        root.addWidget(_scroll(content), 1)

        buttons = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setObjectName("ghost")
        self.refresh_btn.setAccessibleName("Refresh permissions and approval history")
        self.refresh_btn.clicked.connect(self.refresh)
        buttons.addWidget(self.refresh_btn)
        self.export_btn = QPushButton("Export history")
        self.export_btn.setObjectName("ghost")
        self.export_btn.setAccessibleName("Export approval history")
        self.export_btn.clicked.connect(self._export_history)
        buttons.addWidget(self.export_btn)
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        root.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        clear_layout(self.permissions_layout)
        self._permission_ids.clear()
        try:
            permissions = self.service.list_tool_permissions(self.workspace)
        except Exception as exc:  # noqa: BLE001 - keep the dialog usable
            permissions = []
            self.permissions_status.setText(f"Could not read saved permissions: {exc}")
        else:
            self.permissions_status.setText(
                f"{len(permissions)} saved grant(s) in the {self.workspace.title()} workspace." if permissions else ""
            )
        if not permissions:
            empty = QLabel("No saved tool permissions for this workspace. Session and always grants appear here.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.permissions_layout.addWidget(empty)
        for perm in permissions:
            rid = int(perm.get("id") or 0)
            card = QFrame()
            card.setObjectName("inspectorCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 8, 10, 8)
            row.setSpacing(8)
            scope = str(perm.get("scope") or "session")
            sid = str(perm.get("session_id") or "")
            session_note = f"  ·  session {sid[-10:]}" if sid else "  ·  all sessions"
            created = str(perm.get("created_at") or "")
            try:
                stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(created)))
            except (TypeError, ValueError, OSError):
                stamp = created or "unknown time"
            label = QLabel(f"{perm.get('tool') or 'tool'}  ·  {scope}{session_note}  ·  {stamp}")
            label.setObjectName("h3")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            btn = QPushButton("Revoke")
            btn.setObjectName("danger")
            btn.setAccessibleName(f"Revoke permission for {perm.get('tool') or 'tool'}")
            btn.clicked.connect(lambda checked=False, pid=rid: self._revoke(pid))
            row.addWidget(btn)
            self.permissions_layout.addWidget(card)
            self._permission_ids[rid] = rid
        self.history_list.clear()
        try:
            history = self.service.approval_history(self.workspace, limit=200)
        except Exception as exc:  # noqa: BLE001
            self.history_list.addItem(QListWidgetItem(f"Could not read approval history: {exc}"))
            return
        if not history:
            self.history_list.addItem(QListWidgetItem("No approval requests recorded for this workspace yet."))
            return
        for req in history:
            status = str(getattr(req, "status", "") or "")
            decision = str(getattr(req, "decision", "") or "—")
            tool = str(getattr(req, "tool", "") or "tool")
            created = getattr(req, "created_at", None)
            try:
                stamp = time.strftime("%b %d, %H:%M", time.localtime(float(created))) if created else "unknown time"
            except (TypeError, ValueError, OSError):
                stamp = "unknown time"
            item = QListWidgetItem(f"{tool}  ·  {status}  ·  decision: {decision}  ·  {stamp}")
            item.setToolTip(str(getattr(req, "action", "") or ""))
            self.history_list.addItem(item)

    def _revoke(self, permission_id: int) -> None:
        try:
            changed = bool(self.service.revoke_tool_permission(permission_id))
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"Could not revoke permission: {exc}")
            return
        self.status_label.setText(
            "Permission revoked. The next matching tool call will ask again." if changed else "Permission was already gone."
        )
        self.refresh()

    def _export_history(self) -> None:
        try:
            path = self.service.export_approval_history(self.workspace)
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"Could not export approval history: {exc}")
            return
        self.status_label.setText(f"Approval history exported to: {path}")
        QMessageBox.information(self, "Approval history exported", f"Saved a copy to:\n{path}")
