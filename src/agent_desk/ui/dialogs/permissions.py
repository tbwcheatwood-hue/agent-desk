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

from ..theme import PALETTE
from ..widgets import SectionLabel, clear_layout
from .common import _header, _scroll


class PermissionsDialog(QDialog):
    """Review task-scoped read grants, legacy backups, local tool grants, and approval history."""

    def __init__(self, service: Any, workspace: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self._permission_ids: dict[int, int] = {}
        self.setWindowTitle("Approvals & permissions · Agent Desk")
        self.setMinimumSize(780, 680)
        root = _header(
            self,
            "Approvals & permissions",
            "Task-scoped read grants and saved local tool permissions can be revoked here. "
            "Write and check actions require explicit per-action approval. Approval history comes from the local database.",
        )
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(4, 4, 12, 4)
        lay.setSpacing(10)

        # Legacy 0.2 backup notice (hidden when empty)
        self.legacy_backup_frame = QFrame()
        self.legacy_backup_frame.setObjectName("bannerApproval")
        lb_lay = QVBoxLayout(self.legacy_backup_frame)
        lb_lay.setContentsMargins(12, 8, 12, 8)
        lb_lay.setSpacing(4)
        lb_title = QLabel("LEGACY 0.2 PERMISSIONS BACKUP")
        lb_title.setObjectName("sectionLabel")
        lb_lay.addWidget(lb_title)
        self.legacy_backup_label = QLabel("")
        self.legacy_backup_label.setTextFormat(Qt.TextFormat.PlainText)
        self.legacy_backup_label.setWordWrap(True)
        self.legacy_backup_label.setStyleSheet(f"color: {PALETTE['amber']}; font-size: 12px;")
        lb_lay.addWidget(self.legacy_backup_label)
        self.legacy_backup_frame.setVisible(False)
        lay.addWidget(self.legacy_backup_frame)

        # Task-scoped Read Grants
        lay.addWidget(SectionLabel("TASK-SCOPED READ GRANTS"))
        self.read_grants_status = QLabel("")
        self.read_grants_status.setObjectName("faint")
        self.read_grants_status.setWordWrap(True)
        lay.addWidget(self.read_grants_status)
        self.read_grants_layout = QVBoxLayout()
        self.read_grants_layout.setSpacing(6)
        lay.addLayout(self.read_grants_layout)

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
        # Legacy 0.2 backup notice
        try:
            legacy = list(self.service.legacy_permissions_backup(self.workspace) or [])
        except (AttributeError, NotImplementedError):
            legacy = []
        except Exception:  # noqa: BLE001
            legacy = []
        if legacy:
            tools = sorted({str(row.get("tool") or "tool") for row in legacy if isinstance(row, dict)})
            self.legacy_backup_label.setText(
                f"{len(legacy)} broad 0.2 permission grant(s) ({', '.join(tools)}) were backed up and cleared "
                "during the 0.3 upgrade. They were never silently promoted into active permissions."
            )
            self.legacy_backup_frame.setVisible(True)
        else:
            self.legacy_backup_frame.setVisible(False)

        # Task-scoped Read Grants
        clear_layout(self.read_grants_layout)
        try:
            grants = list(self.service.list_read_grants(self.workspace, active_only=True) or [])
        except (AttributeError, NotImplementedError):
            grants = []
        except Exception as exc:  # noqa: BLE001
            grants = []
            self.read_grants_status.setText(f"Could not read task-scoped read grants: {exc}")
        else:
            self.read_grants_status.setText(
                f"{len(grants)} active task-scoped read grant(s) in {self.workspace.title()}." if grants else ""
            )
        if not grants:
            empty_g = QLabel("No active task-scoped read grants for this workspace.")
            empty_g.setObjectName("muted")
            empty_g.setWordWrap(True)
            self.read_grants_layout.addWidget(empty_g)
        for grant in grants:
            gid = str(getattr(grant, "id", "") if not isinstance(grant, dict) else grant.get("id") or "")
            root = str(
                (getattr(grant, "worktree_root", "") or getattr(grant, "canonical_project_root", ""))
                if not isinstance(grant, dict)
                else (grant.get("worktree_root") or grant.get("canonical_project_root") or "")
            )
            paths = list(getattr(grant, "allowed_paths", []) if not isinstance(grant, dict) else grant.get("allowed_paths") or [])
            tools = list(getattr(grant, "tools", []) if not isinstance(grant, dict) else grant.get("tools") or [])
            expires = getattr(grant, "expires_at", None) if not isinstance(grant, dict) else grant.get("expires_at")
            try:
                exp_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(expires))) if expires else "unknown expiry"
            except (TypeError, ValueError, OSError):
                exp_text = "unknown expiry"
            card = QFrame()
            card.setObjectName("inspectorCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 8, 10, 8)
            row.setSpacing(8)
            info = QLabel(
                f"Root: {root or '—'}\n"
                f"Paths: {', '.join(str(p) for p in paths) or '(none)'}  ·  "
                f"Tools: {', '.join(str(t) for t in tools) or '(none)'}  ·  Expires: {exp_text}"
            )
            info.setTextFormat(Qt.TextFormat.PlainText)
            info.setObjectName("inspectorValue")
            info.setWordWrap(True)
            row.addWidget(info, 1)
            rbtn = QPushButton("Revoke")
            rbtn.setObjectName("danger")
            rbtn.setAccessibleName(f"Revoke read grant {gid}")
            rbtn.clicked.connect(lambda checked=False, grant_id=gid: self._revoke_read_grant(grant_id))
            row.addWidget(rbtn)
            self.read_grants_layout.addWidget(card)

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
            decision_state = str(getattr(req, "decision_state", "") or "pending")
            ack_state = str(getattr(req, "ack_state", "") or "not_sent")
            execution_state = str(getattr(req, "execution_state", "") or "not_run")
            tool = str(getattr(req, "tool", "") or "tool")
            created = getattr(req, "created_at", None)
            try:
                stamp = time.strftime("%b %d, %H:%M", time.localtime(float(created))) if created else "unknown time"
            except (TypeError, ValueError, OSError):
                stamp = "unknown time"
            item = QListWidgetItem(
                f"{tool}  ·  {status}  ·  decision: {decision} ({decision_state})  ·  "
                f"ack: {ack_state}  ·  exec: {execution_state}  ·  {stamp}"
            )
            item.setToolTip(str(getattr(req, "action", "") or ""))
            self.history_list.addItem(item)

    def _revoke_read_grant(self, grant_id: str) -> None:
        try:
            changed = bool(self.service.revoke_read_grant(grant_id))
        except Exception as exc:  # noqa: BLE001
            self.status_label.setText(f"Could not revoke read grant: {exc}")
            return
        self.status_label.setText(
            "Read grant revoked. The next matching read call will ask again." if changed else "Read grant was already gone."
        )
        self.refresh()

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
