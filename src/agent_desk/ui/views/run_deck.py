"""Run Deck view: 4-stage Goal → Evidence → Changes → Checks cockpit."""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...contracts import CODING
from ...services.common import NOT_REPORTED
from ..theme import PALETTE, mono_font
from ..widgets import Badge, SectionLabel, _mono_edit, _scroll, clear_layout
from .changes import format_diff_file_lines, parse_unified_diff

DIFF_DEFER_LINES = 400
DIFF_DEFER_BYTES = 20_480
LOG_DEFER_BYTES = 4_096
LOG_PREVIEW_CHARS = 1_024

RUN_STATUS_DISPLAY: dict[str, tuple[str, str]] = {
    "idle": ("not checked", "Idle"),
    "intent": ("queued", "Submitting"),
    "submitting": ("submitting", "Submitting"),
    "queued": ("queued", "Queued"),
    "running": ("running", "Running"),
    "waiting_for_approval": ("waiting_for_approval", "Waiting for approval"),
    "reconnecting": ("reconnecting", "Reconnecting"),
    "stop_requested": ("stop_requested", "Stop requested"),
    "cancelled": ("cancelled", "Cancelled"),
    "outcome_unknown": ("outcome_unknown", "Outcome unknown"),
    "acceptance_unknown": ("acceptance_unknown", "Acceptance unknown"),
    "completed": ("completed", "Completed"),
    "failed": ("failed", "Failed"),
    "unknown": ("unknown", "Unknown"),
}

_WORKTREE_NOTE = "Disposable Git worktree isolates edits from your main checkout; it is not a security boundary."
_EVIDENCE_NOTE = "Observed actions and sources only — private model reasoning is never shown."


def run_status_display(status: str | None, *, running: bool = False) -> tuple[str, str]:
    key = (status or "").strip().lower()
    if not key:
        return RUN_STATUS_DISPLAY["running"] if running else RUN_STATUS_DISPLAY["idle"]
    return RUN_STATUS_DISPLAY.get(key, ("unknown", key.replace("_", " ").title()))


def extract_artifact_snapshot_id(meta: dict[str, Any]) -> str:
    direct = meta.get("snapshot_id") or meta.get("checked_snapshot_id")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    ws_snap = meta.get("worktree_snapshot")
    if isinstance(ws_snap, dict):
        snap_id = ws_snap.get("snapshot_id")
        if isinstance(snap_id, str) and snap_id.strip():
            return snap_id.strip()
    elif isinstance(ws_snap, str) and ws_snap.strip():
        return ws_snap.strip()
    return ""


def classify_check_artifact(
    artifact: dict[str, Any],
    current_snapshot_id: str = "",
) -> tuple[str, str, list[tuple[str, str]], bool]:
    """Return ``(primary_state, primary_label, extra_badges, is_out_of_date)`` honestly."""
    raw_meta = artifact.get("meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    is_fixture = meta.get("source") == "fixture" or bool(meta.get("fixture"))
    art_snapshot = extract_artifact_snapshot_id(meta)
    snapshot_mismatch = bool(current_snapshot_id and art_snapshot and current_snapshot_id != art_snapshot)
    is_out_of_date = bool(meta.get("out_of_date")) or snapshot_mismatch
    exit_code = meta.get("exit_code")
    exit_is_zero = (exit_code == 0) and not isinstance(exit_code, bool)
    passed_flag = bool(meta.get("passed")) if "passed" in meta else bool(artifact.get("verified"))
    is_verified = bool(passed_flag and artifact.get("verified") is not False and exit_is_zero and not is_out_of_date and not is_fixture)
    extras: list[tuple[str, str]] = []
    if is_fixture:
        if is_out_of_date:
            extras.append(("out_of_date", "OUT OF DATE"))
        return "fixture", "FIXTURE", extras, is_out_of_date
    if is_out_of_date:
        return "out_of_date", "OUT OF DATE", extras, True
    if is_verified:
        return "verified", "VERIFIED", extras, False
    if (exit_code is not None and not exit_is_zero) or meta.get("passed") is False:
        return "failed", "FAILED", extras, False
    return "unverified", "UNVERIFIED", extras, False


def should_defer_diff(diff: str) -> tuple[bool, int, int]:
    text = str(diff or "")
    line_count = len(text.splitlines())
    byte_count = len(text.encode("utf-8"))
    return (line_count > DIFF_DEFER_LINES or byte_count > DIFF_DEFER_BYTES), line_count, byte_count


def should_defer_log(content: str) -> tuple[bool, int]:
    byte_count = len(str(content or "").encode("utf-8"))
    return byte_count > LOG_DEFER_BYTES, byte_count


def _format_timestamp(ts: Any) -> str:
    if not ts:
        return NOT_REPORTED
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return str(ts)


def _attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _sandbox_summary(artifact: dict[str, Any], meta: dict[str, Any]) -> str:
    raw = meta.get("sandbox_policy") or meta.get("sandbox")
    if raw is None:
        content = str(artifact.get("content") or "")
        if content.startswith("{"):
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    raw = parsed.get("sandbox_policy") or parsed.get("sandbox")
            except ValueError:
                raw = None
    if isinstance(raw, dict):
        parts = [f"{k}: {v}" for k, v in raw.items() if v is not None and v != ""]
        return ", ".join(parts) if parts else NOT_REPORTED
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return NOT_REPORTED


def _plain_label(text: str, object_name: str = "") -> QLabel:
    lbl = QLabel(text)
    if object_name:
        lbl.setObjectName(object_name)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


def _kv_row(label: str, value: str, *, color: str = "") -> QWidget:
    row = QWidget()
    rl = QVBoxLayout(row)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.setSpacing(1)
    k = QLabel(label.upper())
    k.setObjectName("inspectorLabel")
    v = _plain_label(value, "inspectorValue")
    if color:
        v.setStyleSheet(f"color: {color};")
    rl.addWidget(k)
    rl.addWidget(v)
    return row


def _make_card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(8)
    if title:
        lay.addWidget(SectionLabel(title))
    return card, lay


def _build_diff_widgets(diff: str, parent_layout: QVBoxLayout, label_prefix: str = "") -> None:
    parsed = parse_unified_diff(diff)
    if parsed:
        for file_entry in parsed:
            fpath = str(file_entry.get("path") or "file")
            file_head = _plain_label(f"File: {fpath}", "h3")
            parent_layout.addWidget(file_head)
            view = _mono_edit(format_diff_file_lines(file_entry), object_name="codeMuted")
            view.setMaximumHeight(240)
            view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            view.setAccessibleName(f"Diff for {label_prefix or fpath}")
            parent_layout.addWidget(view)
    else:
        view = _mono_edit(diff, object_name="codeMuted")
        view.setMaximumHeight(240)
        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        view.setAccessibleName(f"Diff for {label_prefix or 'patch'}")
        parent_layout.addWidget(view)


def _is_reasoning_event(ev: dict[str, Any]) -> bool:
    kind = str(ev.get("kind") or "").strip().lower()
    return kind == "reasoning" or kind.startswith("reasoning.")


class RunDeckView(QWidget):
    """Central slate-and-copper Run Deck organized into Goal, Evidence, Changes, and Checks."""

    def __init__(
        self,
        on_refresh: Callable[[], None] | None = None,
        *,
        on_open_conversation: Callable[[], None] | None = None,
        on_open_timeline: Callable[[], None] | None = None,
        on_open_changes: Callable[[], None] | None = None,
        on_open_artifacts: Callable[[], None] | None = None,
        on_review_approval: Callable[[Any], None] | None = None,
        on_refresh_stale_diff: Callable[[Any], None] | None = None,
        on_export_patch: Callable[[str], None] | None = None,
        on_revoke_grant: Callable[[str], None] | None = None,
        on_undo_change: Callable[[str, dict[str, Any]], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._on_refresh = on_refresh or (lambda: None)
        self._on_open_conversation = on_open_conversation or (lambda: None)
        self._on_open_timeline = on_open_timeline or (lambda: None)
        self._on_open_changes = on_open_changes or (lambda: None)
        self._on_open_artifacts = on_open_artifacts or (lambda: None)
        self._on_review_approval = on_review_approval
        self._on_refresh_stale_diff = on_refresh_stale_diff
        self._on_export_patch = on_export_patch
        self._on_revoke_grant = on_revoke_grant
        self._on_undo_change = on_undo_change

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Persistent run status header
        header = QFrame()
        header.setObjectName("tabToolbar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 8, 18, 8)
        hl.setSpacing(10)
        self.status_badge = Badge("Idle", "not checked")
        self.status_badge.setAccessibleName("Run Deck status badge")
        hl.addWidget(self.status_badge)
        self.workspace_label = _plain_label("Personal · personal", "h3")
        self.workspace_label.setWordWrap(False)
        hl.addWidget(self.workspace_label)
        self.run_meta_label = _plain_label("No active run in this conversation.", "tabHint")
        hl.addWidget(self.run_meta_label, 1)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setObjectName("ghost")
        self.refresh_btn.setAccessibleName("Refresh Run Deck")
        self.refresh_btn.setAccessibleDescription("Reload Run Deck goal, evidence, changes, and checks")
        self.refresh_btn.clicked.connect(lambda checked=False: self._on_refresh())
        hl.addWidget(self.refresh_btn)
        outer.addWidget(header)

        # 4-stage keyboard-navigable tabs
        self.stage_tabs = QTabWidget()
        self.stage_tabs.setObjectName("runDeckTabs")
        self.stage_tabs.setAccessibleName("Run Deck stages")
        self.goal_host, self.goal_layout = self._make_stage_tab("1. Goal", "Goal stage (Alt+1)")
        self.evidence_host, self.evidence_layout = self._make_stage_tab("2. Evidence", "Evidence stage (Alt+2)")
        self.changes_host, self.changes_layout = self._make_stage_tab("3. Changes", "Changes stage (Alt+3)")
        self.checks_host, self.checks_layout = self._make_stage_tab("4. Checks", "Checks stage (Alt+4)")
        outer.addWidget(self.stage_tabs, 1)

        # Stage jump shortcuts Alt+1 .. Alt+4
        self.stage_shortcuts: list[QShortcut] = []
        for idx in range(4):
            sc = QShortcut(QKeySequence(f"Alt+{idx + 1}"), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda i=idx: self.set_stage(i))
            self.stage_shortcuts.append(sc)

    def _make_stage_tab(self, title: str, tooltip: str) -> tuple[QWidget, QVBoxLayout]:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(22, 16, 22, 18)
        lay.setSpacing(12)
        idx = self.stage_tabs.addTab(_scroll(host), title)
        self.stage_tabs.setTabToolTip(idx, tooltip)
        return host, lay

    def set_stage(self, index: int) -> None:
        if 0 <= index < self.stage_tabs.count():
            self.stage_tabs.setCurrentIndex(index)

    def current_stage(self) -> int:
        return self.stage_tabs.currentIndex()

    def show_run_deck(
        self,
        workspace: str,
        scope: Any,
        session_id: str | None,
        latest_run: dict[str, Any] | None,
        events: list[dict[str, Any]],
        approvals: list[Any],
        changes: list[dict[str, Any]],
        artifacts: list[dict[str, Any]],
        read_grants: list[Any],
        *,
        current_snapshot_id: str = "",
        running: bool = False,
    ) -> None:
        mode = str(getattr(scope, "mode", workspace) or workspace)
        run_status = str(latest_run.get("status") or "") if isinstance(latest_run, dict) else ""
        badge_state, badge_label = run_status_display(run_status, running=running)
        self.status_badge.set_state(badge_state, badge_label)
        self.workspace_label.setText(f"{workspace.title()} · {mode.title()}")
        if isinstance(latest_run, dict) and latest_run.get("id"):
            rid = str(latest_run.get("id") or "")
            self.run_meta_label.setText(f"run {rid[-12:]}  ·  session {(session_id or '—')[-10:]}")
        elif session_id:
            self.run_meta_label.setText(f"No runs yet in session {session_id[-10:]}.")
        else:
            self.run_meta_label.setText("No conversation selected.")

        self._render_goal(workspace, scope, latest_run, read_grants, badge_label)
        self._render_evidence(events, changes)
        self._render_changes(workspace, scope, approvals, changes, running=running)
        self._render_checks(artifacts, current_snapshot_id=current_snapshot_id)

    # -- Stage 1: Goal -----------------------------------------------------------
    def _render_goal(
        self,
        workspace: str,
        scope: Any,
        latest_run: dict[str, Any] | None,
        read_grants: list[Any],
        status_label: str,
    ) -> None:
        clear_layout(self.goal_layout)
        top_row = QHBoxLayout()
        top_row.addStretch(1)
        open_conv = QPushButton("Open in Conversation")
        open_conv.setObjectName("ghost")
        open_conv.setAccessibleName("Open in Conversation")
        open_conv.setAccessibleDescription("Jump to the Conversation tab")
        open_conv.clicked.connect(lambda checked=False: self._on_open_conversation())
        top_row.addWidget(open_conv)
        self.goal_layout.addLayout(top_row)

        run = latest_run if isinstance(latest_run, dict) else {}
        raw_snap = run.get("scope_snapshot")
        snap: dict[str, Any] = raw_snap if isinstance(raw_snap, dict) else {}
        mode = str(run.get("mode") or getattr(scope, "mode", workspace) or workspace)

        goal_card, gl = _make_card("TASK & EXECUTION SCOPE")
        self.goal_layout.addWidget(goal_card)
        prompt_text = str(run.get("prompt") or "").strip() or "(no run prompt recorded in this conversation yet)"
        gl.addWidget(_kv_row("Task prompt", prompt_text))
        gl.addWidget(_kv_row("Workspace & mode", f"{workspace.title()} · {mode.title()}"))

        canonical_root = str(
            getattr(scope, "canonical_project_root", None)
            or snap.get("canonical_project_root")
            or getattr(scope, "project_root", None)
            or snap.get("project_root")
            or ""
        )
        wt_root = str(getattr(scope, "worktree_root", None) or snap.get("worktree_root") or "")
        wt_base = str(getattr(scope, "worktree_base_commit", None) or snap.get("worktree_base_commit") or "")
        if workspace == CODING:
            gl.addWidget(_kv_row("Canonical repo", canonical_root or NOT_REPORTED))
            wt_value = wt_root or "None (no active disposable worktree)"
            if wt_base:
                wt_value += f"  ·  base commit {wt_base[:12]}"
            gl.addWidget(_kv_row("Disposable worktree", wt_value))
            wt_note = _plain_label(_WORKTREE_NOTE, "faint")
            wt_note.setStyleSheet(f"color: {PALETTE['amber']};")
            gl.addWidget(wt_note)
        else:
            gl.addWidget(_kv_row("Boundary", "Personal workspace — no repository, no worktree, no Bridge tools."))

        req_provider = str(run.get("requested_provider") or snap.get("provider") or NOT_REPORTED)
        req_model = str(run.get("requested_model") or snap.get("model") or NOT_REPORTED)
        served_model = str(run.get("served_model") or "").strip() or NOT_REPORTED
        worker = str(run.get("worker") or "").strip() or NOT_REPORTED
        gl.addWidget(_kv_row("Requested provider / model", f"{req_provider} · {req_model}"))
        gl.addWidget(_kv_row("Served model", served_model))
        gl.addWidget(_kv_row("Worker", worker))

        run_id = str(run.get("id") or "")
        remote_id = str(run.get("remote_run_id") or "")
        sub_status = status_label
        if run_id:
            sub_status += f"  ·  local id {run_id}"
        if remote_id:
            sub_status += f"  ·  remote id {remote_id}"
        gl.addWidget(_kv_row("Immutable run ID / submission status", sub_status))

        # Active task-scoped Read Grants
        grant_card, grl = _make_card("ACTIVE TASK-SCOPED READ GRANTS")
        self.goal_layout.addWidget(grant_card)
        active_grants = [g for g in read_grants if str(_attr_or_key(g, "status", "active")) == "active"]
        if not active_grants:
            grl.addWidget(_plain_label("No active task-scoped read grants for this conversation.", "muted"))
        for g in active_grants:
            gid = str(_attr_or_key(g, "id", ""))
            root = str(_attr_or_key(g, "worktree_root", "") or _attr_or_key(g, "canonical_project_root", "") or NOT_REPORTED)
            paths = list(_attr_or_key(g, "allowed_paths", []) or [])
            tools = list(_attr_or_key(g, "tools", []) or [])
            expires = _format_timestamp(_attr_or_key(g, "expires_at", None))
            row_frame = QFrame()
            row_frame.setObjectName("inspectorCard")
            row_lay = QHBoxLayout(row_frame)
            row_lay.setContentsMargins(10, 8, 10, 8)
            row_lay.setSpacing(10)
            info = QVBoxLayout()
            info.setSpacing(2)
            info.addWidget(_plain_label(f"Root: {root}", "h3"))
            info.addWidget(_plain_label(f"Allowed paths: {', '.join(str(p) for p in paths) or '(none)'}", "inspectorValue"))
            info.addWidget(_plain_label(f"Tools: {', '.join(str(t) for t in tools) or '(none)'}  ·  expires: {expires}", "faint"))
            row_lay.addLayout(info, 1)
            revoke_cb = self._on_revoke_grant
            if revoke_cb is not None and gid:
                revoke_btn = QPushButton("Revoke")
                revoke_btn.setObjectName("danger")
                revoke_btn.setAccessibleName(f"Revoke read grant {gid}")
                revoke_btn.setAccessibleDescription("Immediately revoke this task-scoped read grant")
                revoke_btn.clicked.connect(lambda checked=False, grant_id=gid, cb=revoke_cb: cb(grant_id))
                row_lay.addWidget(revoke_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            grl.addWidget(row_frame)

        self.goal_layout.addStretch(1)

    # -- Stage 2: Evidence -------------------------------------------------------
    def _render_evidence(self, events: list[dict[str, Any]], changes: list[dict[str, Any]]) -> None:
        clear_layout(self.evidence_layout)
        top_row = QHBoxLayout()
        note = _plain_label(_EVIDENCE_NOTE, "muted")
        note.setStyleSheet(f"color: {PALETTE['blue']}; font-weight: 600;")
        top_row.addWidget(note, 1)
        open_tl = QPushButton("Open in Run Timeline")
        open_tl.setObjectName("ghost")
        open_tl.setAccessibleName("Open in Run Timeline")
        open_tl.setAccessibleDescription("Jump to the Run Timeline tab")
        open_tl.clicked.connect(lambda checked=False: self._on_open_timeline())
        top_row.addWidget(open_tl)
        self.evidence_layout.addLayout(top_row)

        visible_events = [ev for ev in events if not _is_reasoning_event(ev)]

        observed_files: list[str] = []
        seen_files: set[str] = set()
        for ch in changes:
            for f in ch.get("files") or []:
                fs = str(f).strip()
                if fs and fs not in seen_files:
                    seen_files.add(fs)
                    observed_files.append(fs)
        for ev in visible_events:
            raw_data = ev.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            for key in ("path", "file"):
                val = data.get(key)
                if isinstance(val, str) and val.strip() and val.strip() not in seen_files:
                    seen_files.add(val.strip())
                    observed_files.append(val.strip())
            for key in ("files", "affected_files", "stale_paths"):
                val = data.get(key)
                if isinstance(val, list):
                    for item in val:
                        s = str(item).strip()
                        if s and s not in seen_files:
                            seen_files.add(s)
                            observed_files.append(s)

        files_card, fl = _make_card("OBSERVED FILES")
        self.evidence_layout.addWidget(files_card)
        if observed_files:
            fl.addWidget(_plain_label("\n".join(observed_files), "inspectorValue"))
        else:
            fl.addWidget(_plain_label("No observed files recorded yet.", "muted"))

        ev_card, el = _make_card(f"OBSERVED TOOL CALLS, OUTCOMES & EVENTS ({len(visible_events)})")
        self.evidence_layout.addWidget(ev_card)
        if not visible_events:
            el.addWidget(_plain_label("No observed runtime events recorded yet.", "muted"))
        for ev in visible_events[-120:]:
            kind = str(ev.get("kind") or "runtime_event")
            raw_data = ev.get("data")
            data = raw_data if isinstance(raw_data, dict) else {}
            row = QFrame()
            row.setObjectName("inspectorCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)
            stamp = QLabel(time.strftime("%H:%M:%S", time.localtime(ev.get("timestamp") or time.time())))
            stamp.setObjectName("faint")
            stamp.setFont(mono_font(8.5))
            rl.addWidget(stamp, 0, Qt.AlignmentFlag.AlignTop)
            bstate = {
                "approval_pending": "pending",
                "approval_decided": "approved" if data.get("choice") != "deny" else "denied",
                "approval_acknowledged": "ok",
                "approval_stale": "stale",
                "reconnecting": "reconnecting",
                "stop_requested": "stop_requested",
                "acceptance_unknown": "acceptance_unknown",
                "outcome_unknown": "outcome_unknown",
                "connection_lost": "failed",
                "check_out_of_date": "out_of_date",
                "finished": "verified",
                "completed": "completed",
                "failed": "failed",
                "cancelled": "cancelled",
                "check.completed": "verified",
                "check.failed": "failed",
                "change.applied": "applied",
                "change.proposed": "proposed",
                "change.reverted": "undone",
                "running": "running",
                "submitted": "started",
                "tool_proposed": "pending",
                "tool_completed": "ok",
            }.get(kind, "draft")
            rl.addWidget(Badge(kind.upper().replace("_", " "), bstate), 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(_plain_label(str(ev.get("summary") or "")))
            bits = []
            if ev.get("tool"):
                bits.append(f"tool: {ev['tool']}")
            if data.get("outcome"):
                bits.append(f"outcome: {data['outcome']}")
            if data.get("choice"):
                bits.append(f"choice: {data['choice']}")
            if data.get("error"):
                bits.append(f"error: {str(data['error'])[:240]}")
            if bits:
                col.addWidget(_plain_label("  ·  ".join(bits), "faint"))
            rl.addLayout(col, 1)
            el.addWidget(row)

        self.evidence_layout.addStretch(1)

    # -- Stage 3: Changes --------------------------------------------------------
    def _render_changes(
        self,
        workspace: str,
        scope: Any,
        approvals: list[Any],
        changes: list[dict[str, Any]],
        *,
        running: bool,
    ) -> None:
        clear_layout(self.changes_layout)
        top_row = QHBoxLayout()
        top_row.addStretch(1)
        open_ch = QPushButton("Open in Changes")
        open_ch.setObjectName("ghost")
        open_ch.setAccessibleName("Open in Changes")
        open_ch.setAccessibleDescription("Jump to the Changes tab")
        open_ch.clicked.connect(lambda checked=False: self._on_open_changes())
        top_row.addWidget(open_ch)
        self.changes_layout.addLayout(top_row)

        actionable = [a for a in approvals if str(_attr_or_key(a, "status", "")) in ("pending", "stale")]
        if actionable:
            acard, al = _make_card(f"PENDING & STALE APPROVALS ({len(actionable)})")
            self.changes_layout.addWidget(acard)
            for a in actionable:
                aid = str(_attr_or_key(a, "id", ""))
                astatus = str(_attr_or_key(a, "status", "pending"))
                tool = str(_attr_or_key(a, "tool", "tool"))
                summary = str(_attr_or_key(a, "scope_summary", "") or _attr_or_key(a, "description", ""))
                err = str(_attr_or_key(a, "error", ""))
                row = QFrame()
                row.setObjectName("inspectorCard")
                rl = QVBoxLayout(row)
                rl.setContentsMargins(10, 8, 10, 8)
                rl.setSpacing(6)
                head = QHBoxLayout()
                if astatus == "stale":
                    head.addWidget(Badge("STALE", "stale"))
                else:
                    head.addWidget(Badge("WAITING FOR APPROVAL", "waiting_for_approval"))
                head.addWidget(_plain_label(tool, "h3"), 1)
                rl.addLayout(head)
                if summary:
                    rl.addWidget(_plain_label(summary, "muted"))
                if astatus == "stale":
                    stale_msg = _plain_label(err or "Worktree changed after preview; refresh the diff before approving.", "error")
                    rl.addWidget(stale_msg)
                btns = QHBoxLayout()
                btns.addStretch(1)
                refresh_stale_cb = self._on_refresh_stale_diff
                review_cb = self._on_review_approval
                if astatus == "stale" and refresh_stale_cb is not None:
                    rbtn = QPushButton("Refresh stale diff")
                    rbtn.setAccessibleName(f"Refresh stale diff {aid}")
                    rbtn.clicked.connect(lambda checked=False, req=a, cb=refresh_stale_cb: cb(req))
                    btns.addWidget(rbtn)
                elif astatus == "pending" and review_cb is not None:
                    pbtn = QPushButton("Review approval")
                    pbtn.setObjectName("primary")
                    pbtn.setAccessibleName(f"Review approval {aid}")
                    pbtn.clicked.connect(lambda checked=False, req=a, cb=review_cb: cb(req))
                    btns.addWidget(pbtn)
                rl.addLayout(btns)
                al.addWidget(row)

        if not changes:
            empty_msg = (
                "No changes recorded yet for this conversation."
                if workspace == CODING
                else "Personal workspace has no repository and produces no code changes."
            )
            self.changes_layout.addWidget(_plain_label(empty_msg, "muted"))
            self.changes_layout.addStretch(1)
            return

        mode = str(getattr(scope, "mode", "") or "")
        for ch in changes:
            cid = str(ch.get("id") or "")
            status = str(ch.get("status") or "proposed")
            raw_meta = ch.get("meta")
            meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
            files = [str(f) for f in (ch.get("files") or []) if f]
            card, cl = _make_card()
            self.changes_layout.addWidget(card)
            head = QHBoxLayout()
            badge_label = {
                "proposed": "PROPOSED",
                "applied": "APPLIED IN WORKTREE (NOT IN YOUR CHECKOUT)",
                "undone": "UNDONE",
                "stale": "STALE",
                "rejected": "REJECTED",
                "failed": "FAILED",
            }.get(status, status.upper())
            head.addWidget(Badge(badge_label, status))
            title_text = ", ".join(files) if files else f"Patch {str(ch.get('patch_id') or cid)[:12]}"
            head.addWidget(_plain_label(title_text, "h3"), 1)
            head.addWidget(QLabel(time.strftime("%b %d, %H:%M", time.localtime(ch.get("created_at") or time.time()))))
            cl.addLayout(head)

            cl.addWidget(
                _plain_label(
                    f"patch_id: {ch.get('patch_id') or '—'}  ·  run: {str(ch.get('run_id') or '')[-10:]}",
                    "faint",
                )
            )
            stale_paths = meta.get("stale_paths")
            if status == "stale" or stale_paths or meta.get("conflict"):
                conflict_detail = (
                    f"Conflict / stale paths: {', '.join(str(p) for p in stale_paths)}."
                    if isinstance(stale_paths, list) and stale_paths
                    else "Worktree changed after preview; refresh the diff before approving."
                )
                cl.addWidget(_plain_label(conflict_detail, "error"))
            elif status == "applied":
                cl.addWidget(_plain_label("Applied in disposable worktree — not applied to your main checkout.", "faint"))
            elif status == "undone":
                cl.addWidget(_plain_label("Undone in worktree. Changes are reverted to before this patch.", "faint"))
            elif status == "proposed":
                cl.addWidget(_plain_label("Proposed diff — not applied yet.", "faint"))

            diff = str(ch.get("diff") or "")
            if diff:
                deferred, line_count, byte_count = should_defer_diff(diff)
                if deferred:
                    diff_box = QVBoxLayout()
                    summary = _plain_label(
                        f"Large diff deferred ({line_count:,} lines, {byte_count:,} bytes) to keep Run Deck responsive.",
                        "muted",
                    )
                    load_btn = QPushButton("Load full diff")
                    load_btn.setObjectName("ghost")
                    load_btn.setAccessibleName(f"Load full diff for {title_text}")
                    load_btn.setAccessibleDescription(f"Render {line_count} lines ({byte_count} bytes) of diff")
                    loaded = {"done": False}

                    def _expand(
                        checked: bool = False,
                        d: str = diff,
                        box: QVBoxLayout = diff_box,
                        btn: QPushButton = load_btn,
                        lbl: str = title_text,
                        st: dict[str, bool] = loaded,
                    ) -> None:
                        if st["done"]:
                            return
                        st["done"] = True
                        _build_diff_widgets(d, box, lbl)
                        btn.setVisible(False)

                    load_btn.clicked.connect(_expand)
                    cl.addWidget(summary)
                    cl.addWidget(load_btn, 0, Qt.AlignmentFlag.AlignLeft)
                    cl.addLayout(diff_box)
                else:
                    _build_diff_widgets(diff, cl, title_text)

            actions = QHBoxLayout()
            actions.addStretch(1)
            export_cb = self._on_export_patch
            undo_cb = self._on_undo_change
            if export_cb is not None:
                export_btn = QPushButton("Export patch (.diff)")
                export_btn.setObjectName("ghost")
                export_btn.setAccessibleName(f"Export patch {cid}")
                export_btn.setAccessibleDescription("Save this change as a local .diff patch file")
                export_btn.clicked.connect(lambda checked=False, change_id=cid, cb=export_cb: cb(change_id))
                actions.addWidget(export_btn)
            if status == "applied" and ch.get("patch_id") and undo_cb is not None:
                undo_btn = QPushButton("Undo patch (Bridge)" if mode == "build" else "Undo requires Build mode")
                undo_btn.setObjectName("ghost")
                undo_btn.setAccessibleName(f"Undo patch {cid}")
                undo_btn.setEnabled(mode == "build" and not running)
                undo_btn.clicked.connect(lambda checked=False, change_id=cid, c=ch, cb=undo_cb: cb(change_id, c))
                actions.addWidget(undo_btn)
            cl.addLayout(actions)

        self.changes_layout.addStretch(1)

    # -- Stage 4: Checks ---------------------------------------------------------
    def _render_checks(self, artifacts: list[dict[str, Any]], *, current_snapshot_id: str) -> None:
        clear_layout(self.checks_layout)
        top_row = QHBoxLayout()
        top_row.addStretch(1)
        open_art = QPushButton("Open in Artifacts")
        open_art.setObjectName("ghost")
        open_art.setAccessibleName("Open in Artifacts")
        open_art.setAccessibleDescription("Jump to the Artifacts tab")
        open_art.clicked.connect(lambda checked=False: self._on_open_artifacts())
        top_row.addWidget(open_art)
        self.checks_layout.addLayout(top_row)

        check_artifacts = [a for a in artifacts if str(a.get("kind") or "") in ("check_result", "check")]
        if not check_artifacts:
            self.checks_layout.addWidget(
                _plain_label("No check results recorded yet. Only real named checks run in Build mode can be marked VERIFIED.", "muted")
            )
            self.checks_layout.addStretch(1)
            return

        for art in check_artifacts:
            raw_meta = art.get("meta")
            meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
            op_name = str(meta.get("operation") or art.get("title") or "check")
            exit_code = meta.get("exit_code")
            duration_ms = meta.get("duration_ms")
            art_snap = extract_artifact_snapshot_id(meta)
            sandbox_text = _sandbox_summary(art, meta)
            primary_state, primary_label, extras, is_out_of_date = classify_check_artifact(
                art,
                current_snapshot_id=current_snapshot_id,
            )

            card, cl = _make_card()
            self.checks_layout.addWidget(card)
            head = QHBoxLayout()
            head.addWidget(Badge(primary_label, primary_state))
            for estate, elabel in extras:
                head.addWidget(Badge(elabel, estate))
            head.addWidget(_plain_label(str(art.get("title") or op_name), "h3"), 1)
            cl.addLayout(head)

            exit_text = str(exit_code) if exit_code is not None else NOT_REPORTED
            dur_text = f"{float(duration_ms):.0f} ms" if isinstance(duration_ms, (int, float)) else NOT_REPORTED
            snap_text = art_snap or NOT_REPORTED
            if current_snapshot_id and art_snap and current_snapshot_id != art_snap:
                snap_text += f" (current: {current_snapshot_id})"
            cl.addWidget(_plain_label(f"Operation: {op_name}  ·  Exit code: {exit_text}  ·  Duration: {dur_text}", "inspectorValue"))
            cl.addWidget(_plain_label(f"Checked snapshot: {snap_text}  ·  Sandbox: {sandbox_text}", "faint"))

            if is_out_of_date:
                reason = str(meta.get("out_of_date_reason") or "Working tree changed after this check ran; re-run to verify.")
                cl.addWidget(_plain_label(f"Out of date: {reason}", "faint"))

            output = str(art.get("content") or "")
            if output:
                deferred, byte_count = should_defer_log(output)
                if deferred:
                    preview = output[:LOG_PREVIEW_CHARS]
                    view = _mono_edit(
                        f"{preview}\n\n… (preview of first {LOG_PREVIEW_CHARS:,} chars; {byte_count:,} bytes total)",
                        object_name="codeMuted",
                    )
                    view.setMaximumHeight(200)
                    view.setAccessibleName(f"Output preview for {op_name}")
                    load_btn = QPushButton("Load full output")
                    load_btn.setObjectName("ghost")
                    load_btn.setAccessibleName(f"Load full output for {op_name}")
                    load_btn.setAccessibleDescription(f"Load all {byte_count} bytes of check output")

                    def _expand_log(
                        checked: bool = False,
                        full_text: str = output,
                        edit: QPlainTextEdit = view,
                        btn: QPushButton = load_btn,
                    ) -> None:
                        edit.setPlainText(full_text)
                        btn.setVisible(False)

                    load_btn.clicked.connect(_expand_log)
                    cl.addWidget(view)
                    cl.addWidget(load_btn, 0, Qt.AlignmentFlag.AlignLeft)
                else:
                    view = _mono_edit(output, object_name="codeMuted")
                    view.setMaximumHeight(200)
                    view.setAccessibleName(f"Output for {op_name}")
                    cl.addWidget(view)

        self.checks_layout.addStretch(1)
