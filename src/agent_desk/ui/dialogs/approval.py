"""Approval dialog for Hermes / Bridge tool calls with 4-stage lifecycle and stale diff guards."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...contracts import CODING, ApprovalRequest
from ...service import Service
from ...services.common import CHECK_BRIDGE_TOOLS, READ_ONLY_BRIDGE_TOOLS, WRITE_BRIDGE_TOOLS, _strip_mcp_prefix
from ..theme import PALETTE, mono_font
from ..widgets import Badge, SectionLabel
from .common import _spawn

_KIND_LABELS = {
    "read": "Read",
    "write": "Write (worktree)",
    "check": "Named check",
    "tool": "Tool",
}


def _lifecycle_badge_state(stage_val: str) -> str:
    val = (stage_val or "").strip().lower()
    if val in ("approved", "acknowledged", "executed", "recorded"):
        return "ok"
    if val in ("denied", "rejected", "stale_rejected", "failed"):
        return "failed"
    if val in ("stale",):
        return "stale"
    if val in ("unknown",):
        return "unknown"
    if val in ("pending", "not_sent", "not_run"):
        return "pending" if val == "pending" else "not checked"
    return "draft"


class ApprovalDialog(QDialog):
    """Exact, scoped approval prompt for one Hermes / Bridge tool call."""

    def __init__(
        self, service: Service, req: ApprovalRequest, on_finished: Callable[[], None] | None = None, parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.service = service
        self.req = req
        self.on_finished = on_finished
        self._decided = False
        self._run_over = False
        self.read_grant_btn: QPushButton | None = None
        self.refresh_diff_btn: QPushButton | None = None
        self.stale_banner: QFrame | None = None
        self.setWindowTitle(f"Approval required · {req.tool} · Agent Desk")
        self.setModal(True)
        self.setMinimumWidth(660)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(10)

        head = QHBoxLayout()
        is_stale = req.status == "stale"
        self.status_badge = Badge("STALE APPROVAL" if is_stale else "APPROVAL REQUIRED", "stale" if is_stale else "approval_pending")
        head.addWidget(self.status_badge)
        kind_val = str(getattr(req, "kind", "tool") or "tool")
        kind_label = _KIND_LABELS.get(kind_val, kind_val.title())
        head.addWidget(Badge(kind_label.upper(), "installed"))
        head.addStretch(1)
        run_short = (req.run_id or "")[-10:]
        rl = QLabel(f"run {run_short}  ·  {req.workspace.upper()}")
        rl.setObjectName("faint")
        head.addWidget(rl)
        root.addLayout(head)

        title = QLabel(f"Allow {req.tool}?")
        title.setObjectName("approvalTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(title)

        # Plain-language scope card
        scope_card = QFrame()
        scope_card.setObjectName("inspectorCard")
        sl = QVBoxLayout(scope_card)
        sl.setContentsMargins(12, 8, 12, 8)
        sl.setSpacing(4)
        summary_text = getattr(req, "scope_summary", "") or req.description or "Hermes requested approval for a workspace action."
        desc = QLabel(summary_text)
        desc.setObjectName("muted")
        desc.setTextFormat(Qt.TextFormat.PlainText)
        desc.setWordWrap(True)
        sl.addWidget(desc)

        details_bits = [f"Action kind: {kind_label}"]
        affected = list(getattr(req, "affected_files", []) or [])
        details_bits.append(f"Affected files: {', '.join(affected) if affected else 'None listed'}")
        canonical = str(getattr(req, "canonical_project_root", "") or "")
        worktree = str(getattr(req, "worktree_root", "") or "")
        if worktree:
            details_bits.append(f"Worktree scope: {worktree}" + (f" (canonical repo: {canonical})" if canonical else ""))
        elif canonical:
            details_bits.append(f"Project scope: {canonical}")
        patch_id = str(getattr(req, "patch_id", "") or "")
        if patch_id:
            details_bits.append(f"Patch ID: {patch_id}")
        check_op = str(getattr(req, "check_operation", "") or "")
        check_cmd = str(getattr(req, "check_command", "") or "")
        if check_op:
            details_bits.append(f"Check operation: {check_op}")
        if check_cmd:
            details_bits.append(f"Command: {check_cmd}")
        sandbox_policy = getattr(req, "sandbox_policy", None)
        if isinstance(sandbox_policy, dict) and sandbox_policy:
            sb_parts = [f"{k}={v}" for k, v in sandbox_policy.items() if v is not None]
            if sb_parts:
                details_bits.append(f"Sandbox policy: {', '.join(sb_parts)}")
        details_lbl = QLabel("\n".join(details_bits))
        details_lbl.setObjectName("inspectorValue")
        details_lbl.setTextFormat(Qt.TextFormat.PlainText)
        details_lbl.setWordWrap(True)
        details_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sl.addWidget(details_lbl)
        root.addWidget(scope_card)

        # 4-stage lifecycle strip
        life_card = QFrame()
        life_card.setObjectName("inspectorCard")
        ll = QVBoxLayout(life_card)
        ll.setContentsMargins(12, 8, 12, 8)
        ll.setSpacing(4)
        ll.addWidget(SectionLabel("APPROVAL LIFECYCLE"))
        life_row = QHBoxLayout()
        life_row.setSpacing(8)
        stages = [
            ("Requested", "recorded"),
            ("Decision", str(getattr(req, "decision_state", "pending") or "pending")),
            ("Runtime Ack", str(getattr(req, "ack_state", "not_sent") or "not_sent")),
            ("Execution", str(getattr(req, "execution_state", "not_run") or "not_run")),
        ]
        self.lifecycle_badges: dict[str, Badge] = {}
        for idx, (stage_name, stage_val) in enumerate(stages):
            if idx > 0:
                arrow = QLabel("→")
                arrow.setObjectName("faint")
                life_row.addWidget(arrow)
            col = QVBoxLayout()
            col.setSpacing(2)
            slbl = QLabel(stage_name.upper())
            slbl.setObjectName("inspectorLabel")
            badge = Badge(stage_val.upper().replace("_", " "), _lifecycle_badge_state(stage_val))
            self.lifecycle_badges[stage_name] = badge
            col.addWidget(slbl)
            col.addWidget(badge)
            life_row.addLayout(col)
        life_row.addStretch(1)
        ll.addLayout(life_row)
        life_note = QLabel("Approval alone does not mean execution happened.")
        life_note.setObjectName("faint")
        life_note.setWordWrap(True)
        ll.addWidget(life_note)
        root.addWidget(life_card)

        # Stale warning banner
        if is_stale:
            banner = QFrame()
            banner.setObjectName("bannerError")
            bl = QVBoxLayout(banner)
            bl.setContentsMargins(12, 8, 12, 8)
            warn = QLabel(
                req.error or "This approval is stale because the worktree changed after preview. Refresh the diff before approving."
            )
            warn.setStyleSheet(f"color: {PALETTE['red']}; font-weight: 600;")
            warn.setTextFormat(Qt.TextFormat.PlainText)
            warn.setWordWrap(True)
            bl.addWidget(warn)
            self.stale_banner = banner
            root.addWidget(banner)

        root.addWidget(SectionLabel("EXACT ACTION AND ARGUMENTS"))
        self.action_view = QPlainTextEdit()
        self.action_view.setObjectName("code")
        self.action_view.setFont(mono_font(9.5))
        self.action_view.setReadOnly(True)
        self.action_view.setPlainText(req.action or "(no arguments were provided)")
        self.action_view.setMaximumHeight(170)
        self.action_view.setAccessibleName("Exact action and arguments")
        root.addWidget(self.action_view)

        note = QLabel(
            "Scope: Agent Desk enforces workspace boundaries, read-only modes, worktree scope, and the approved check list. "
            "Write and check actions cannot be granted as standing permissions. The agent never receives your credentials."
        )
        note.setObjectName("faint")
        note.setWordWrap(True)
        root.addWidget(note)

        self.error_label = QLabel("")
        self.error_label.setObjectName("error")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._buttons: list[QPushButton] = []
        self._approve_buttons: list[QPushButton] = []
        labels = {"once": "Approve once", "session": "Allow for this session", "always": "Always allow this tool", "deny": "Deny"}
        for choice in req.choices:
            if choice == "deny":
                continue
            b = QPushButton(labels.get(choice, choice.title()))
            b.setObjectName("approve" if choice == "once" else "primary" if choice == "session" else "ghost")
            b.setAccessibleName(labels.get(choice, choice.title()))
            if is_stale:
                b.setEnabled(False)
            b.clicked.connect(lambda checked=False, c=choice: self._decide(c))
            self._buttons.append(b)
            self._approve_buttons.append(b)
            buttons.addWidget(b)

        # Task-scoped Read Grant button — ONLY for verified read-only tools in Build Coding with a scope root and files
        logical_tool = _strip_mcp_prefix(req.tool)
        can_offer_read_grant = (
            not is_stale
            and kind_val == "read"
            and logical_tool in READ_ONLY_BRIDGE_TOOLS
            and logical_tool not in WRITE_BRIDGE_TOOLS
            and logical_tool not in CHECK_BRIDGE_TOOLS
            and req.workspace == CODING
            and bool(worktree or canonical)
            and bool(affected)
        )
        if can_offer_read_grant:
            self.read_grant_btn = QPushButton("Allow reads in this task (30m)")
            self.read_grant_btn.setObjectName("primary")
            self.read_grant_btn.setAccessibleName("Allow reads in this task for 30 minutes")
            self.read_grant_btn.clicked.connect(self._grant_reads_and_approve)
            buttons.addWidget(self.read_grant_btn)

        if is_stale:
            self.refresh_diff_btn = QPushButton("Refresh diff")
            self.refresh_diff_btn.setObjectName("primary")
            self.refresh_diff_btn.setAccessibleName("Refresh stale diff")
            self.refresh_diff_btn.clicked.connect(self._refresh_diff)
            buttons.addWidget(self.refresh_diff_btn)

        buttons.addStretch(1)
        self.deny_btn = QPushButton("Deny")
        self.deny_btn.setObjectName("danger")
        self.deny_btn.setAccessibleName("Deny action")
        self.deny_btn.clicked.connect(lambda: self._decide("deny"))
        self._buttons.append(self.deny_btn)
        buttons.addWidget(self.deny_btn)
        root.addLayout(buttons)

    def _grant_reads_and_approve(self) -> None:
        if self._decided:
            return
        if self.read_grant_btn is not None:
            self.read_grant_btn.setEnabled(False)
        try:
            self.service.create_read_grant(
                self.req.workspace,
                self.req.run_id,
                self.req.session_id,
                list(getattr(self.req, "affected_files", []) or []),
                ttl_seconds=1800.0,
            )
        except Exception as exc:  # noqa: BLE001
            self.error_label.setText(f"Could not create read grant: {exc}")
            if self.read_grant_btn is not None:
                self.read_grant_btn.setEnabled(True)
            return
        self._decide("once")

    def _refresh_diff(self) -> None:
        try:
            fresh, detail, refreshed_change = self.service.validate_approval_freshness(self.req)
        except Exception as exc:  # noqa: BLE001
            self.error_label.setText(f"Could not refresh diff: {exc}")
            return
        if isinstance(refreshed_change, dict) and refreshed_change.get("diff"):
            self.action_view.setPlainText(str(refreshed_change["diff"]))
        if fresh:
            self.error_label.setText("Base files match. Re-request approval from Hermes before approving.")
        else:
            self.error_label.setText(detail or "Diff refreshed; approval remains stale until re-previewed.")

    def _decide(self, choice: str) -> None:
        if self._decided:
            return
        self._decided = True
        for b in self._buttons:
            b.setEnabled(False)
        if self.read_grant_btn is not None:
            self.read_grant_btn.setEnabled(False)
        self.error_label.setText("Sending your decision to Hermes…")

        def ok(_res: Any) -> None:
            self._decided = True
            self.accept()

        def err(message: str) -> None:
            self._decided = False
            self.error_label.setText(f"Decision was not accepted: {message}")
            for b in self._buttons:
                if b in self._approve_buttons and self.req.status == "stale":
                    continue
                b.setEnabled(True)
            if self.read_grant_btn is not None and self.req.status != "stale":
                self.read_grant_btn.setEnabled(True)

        _spawn(self, lambda: self.service.decide_approval(self.req.id, choice), ok, err)

    def run_over(self) -> None:
        """The run ended (or window detached for walk-away); close without sending a choice."""
        self._run_over = True
        if not self._decided:
            self._decided = True
            self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._decided and not self._run_over:
            self._decide("deny")
            event.ignore()
            return
        if self.on_finished is not None:
            self.on_finished()
        super().closeEvent(event)
