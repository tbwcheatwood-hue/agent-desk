from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QPushButton  # noqa: E402

import agent_desk.ui.controllers.runs as run_mod  # noqa: E402
import agent_desk.ui.main_window as main_window_mod  # noqa: E402
from agent_desk.contracts import (  # noqa: E402
    CODING,
    PERSONAL,
    ApprovalRequest,
    ReadGrant,
    RunEvent,
    WorkspaceScope,
)
from agent_desk.ui.dialogs import ApprovalDialog, PermissionsDialog, SetupDialog  # noqa: E402
from agent_desk.ui.main_window import MainWindow  # noqa: E402
from agent_desk.ui.theme import QSS, STATE_COLORS  # noqa: E402
from agent_desk.ui.views.run_deck import RunDeckView  # noqa: E402
from agent_desk.ui.views.timeline import TimelineView  # noqa: E402
from agent_desk.ui.widgets import Badge, MessageBubble  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(QSS)
    return app


def _immediate_async(fn, on_ok, on_err=None):
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        if on_err is not None:
            on_err(str(exc))
        return None
    if on_ok is not None:
        on_ok(result)
    return None


class _FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, value):
        for slot in list(self.slots):
            slot(value)


class _FakeThreadWorker(QObject):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.args = args
        self.event = _FakeSignal()
        self.delta = _FakeSignal()
        self.approval = _FakeSignal()
        self.done = _FakeSignal()
        self.failed = _FakeSignal()
        self.started = False

    def start(self):
        self.started = True

    def wait(self, _timeout):
        return True


def test_badge_non_color_prefixes_and_new_theme_states():
    expected_states = {
        "reconnecting": "↻",
        "stop_requested": "■",
        "acceptance_unknown": "?",
        "outcome_unknown": "?",
        "stale": "✕",
        "out_of_date": "!",
        "fixture": "!",
        "delivery_failed": "✕",
        "delivery_unverified": "!",
        "blocked_local_only": "✕",
        "sandbox_unavailable": "✕",
        "unverified": "?",
        "local_verified": "✓",
        "remote_cloud": "⊘",
        "waiting_for_approval": "⏸",
    }
    for state, symbol in expected_states.items():
        assert state in STATE_COLORS
        b = Badge(state, state)
        assert b.text().startswith(f"{symbol} "), (state, b.text())

    # Already-prefixed text must not receive a duplicate symbol.
    already = Badge("✓ COMPLETED", "completed")
    assert already.text() == "✓ COMPLETED"
    unver = Badge("! DELIVERY UNVERIFIED", "pending")
    assert unver.text() == "! DELIVERY UNVERIFIED"
    dash = Badge("—", "not checked")
    assert dash.text() == "—"


def test_run_deck_stages_shortcuts_callbacks_and_deferred_payloads(desk):
    calls: list[tuple[str, object]] = []
    deck = RunDeckView(
        on_refresh=lambda: calls.append(("refresh", None)),
        on_open_conversation=lambda: calls.append(("conv", None)),
        on_open_timeline=lambda: calls.append(("timeline", None)),
        on_open_changes=lambda: calls.append(("changes", None)),
        on_open_artifacts=lambda: calls.append(("artifacts", None)),
        on_review_approval=lambda a: calls.append(("review", a.id)),
        on_refresh_stale_diff=lambda a: calls.append(("stale_diff", a.id)),
        on_export_patch=lambda cid: calls.append(("export_patch", cid)),
        on_revoke_grant=lambda gid: calls.append(("revoke_grant", gid)),
        on_undo_change=lambda cid, _ch: calls.append(("undo", cid)),
    )
    assert [sc.key().toString() for sc in deck.stage_shortcuts] == ["Alt+1", "Alt+2", "Alt+3", "Alt+4"]
    deck.stage_shortcuts[2].activated.emit()
    assert deck.current_stage() == 2
    deck.set_stage(0)
    assert deck.current_stage() == 0

    scope = SimpleNamespace(
        mode="build",
        canonical_project_root="/tmp/repo",
        project_root="/tmp/repo",
        worktree_root="/tmp/wt-1",
        worktree_base_commit="abcdef1234567890",
    )
    latest_run = {
        "id": "deskrun-abc123",
        "remote_run_id": "rem-123",
        "prompt": "Fix the failing unit test",
        "requested_provider": "borg",
        "requested_model": "qwen-local",
        "served_model": "",
        "worker": "",
        "status": "waiting_for_approval",
    }
    events = [
        {"kind": "reasoning.delta", "summary": "HIDDEN PRIVATE THOUGHT", "timestamp": time.time(), "data": {}},
        {
            "kind": "tool_completed",
            "tool": "ide_read_file",
            "summary": "Read src/app.py",
            "timestamp": time.time(),
            "data": {"path": "src/app.py"},
        },
    ]
    pending_app = ApprovalRequest(
        id="ap-pending",
        run_id="deskrun-abc123",
        session_id="s1",
        workspace=CODING,
        tool="ide_patch_apply",
        status="pending",
        scope_summary="Apply patch in worktree",
    )
    stale_app = ApprovalRequest(
        id="ap-stale",
        run_id="deskrun-abc123",
        session_id="s1",
        workspace=CODING,
        tool="ide_patch_apply",
        status="stale",
        error="Base file changed since preview.",
    )
    large_diff = "--- a/big.py\n+++ b/big.py\n@@ -1,450 +1,450 @@\n" + "\n".join(f"+line {i}" for i in range(450))
    changes = [
        {
            "id": "chg-applied",
            "patch_id": "p-1",
            "run_id": "deskrun-abc123",
            "files": ["src/app.py"],
            "status": "applied",
            "diff": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-a\n+b\n",
            "meta": {"worktree_root": "/tmp/wt-1"},
        },
        {
            "id": "chg-large",
            "patch_id": "p-2",
            "run_id": "deskrun-abc123",
            "files": ["big.py"],
            "status": "proposed",
            "diff": large_diff,
            "meta": {},
        },
        {
            "id": "chg-stale",
            "patch_id": "p-3",
            "run_id": "deskrun-abc123",
            "files": ["conflict.py"],
            "status": "stale",
            "diff": "",
            "meta": {"stale_paths": ["conflict.py"]},
        },
        {
            "id": "chg-undone",
            "patch_id": "p-4",
            "run_id": "deskrun-abc123",
            "files": ["old.py"],
            "status": "undone",
            "diff": "",
            "meta": {},
        },
    ]
    large_log = "x" * 5000
    artifacts = [
        {
            "id": "chk-ok",
            "kind": "check_result",
            "title": "unit tests ok",
            "verified": True,
            "content": "all passed",
            "meta": {"operation": "test", "passed": True, "exit_code": 0, "duration_ms": 120, "snapshot_id": "snap-1"},
        },
        {
            "id": "chk-ood",
            "kind": "check_result",
            "title": "old lint check",
            "verified": True,
            "content": large_log,
            "meta": {"operation": "lint", "passed": True, "exit_code": 0, "snapshot_id": "snap-OLD"},
        },
        {
            "id": "chk-fixture",
            "kind": "check_result",
            "title": "fixture check",
            "verified": True,
            "content": "synthetic",
            "meta": {"operation": "fixture_test", "passed": True, "exit_code": 0, "source": "fixture"},
        },
    ]
    grant = ReadGrant(
        id="rg-1",
        workspace=CODING,
        run_id="deskrun-abc123",
        session_id="s1",
        canonical_project_root="/tmp/repo",
        worktree_root="/tmp/wt-1",
        allowed_paths=["src"],
        tools=["ide_read_file"],
        expires_at=time.time() + 1800,
    )
    deck.show_run_deck(
        CODING,
        scope,
        "s1",
        latest_run,
        events,
        [pending_app, stale_app],
        changes,
        artifacts,
        [grant],
        current_snapshot_id="snap-1",
        running=False,
    )

    assert "WAITING FOR APPROVAL" in deck.status_badge.text()

    goal_labels = [lbl.text() for lbl in deck.goal_host.findChildren(QLabel)]
    assert any("not a security boundary" in t.lower() for t in goal_labels)
    assert any(t == "Not reported" for t in goal_labels)
    revoke_btn = next(b for b in deck.goal_host.findChildren(QPushButton) if b.accessibleName() == "Revoke read grant rg-1")
    revoke_btn.click()
    assert ("revoke_grant", "rg-1") in calls

    ev_labels = [lbl.text() for lbl in deck.evidence_host.findChildren(QLabel)]
    assert any("private model reasoning is never shown" in t.lower() for t in ev_labels)
    assert all("HIDDEN PRIVATE THOUGHT" not in t for t in ev_labels)
    assert any("Read src/app.py" in t for t in ev_labels)
    assert any("src/app.py" in t for t in ev_labels)

    chg_badges = [b.text() for b in deck.changes_host.findChildren(Badge)]
    assert any("PROPOSED" in t for t in chg_badges)
    assert any("APPLIED IN WORKTREE (NOT IN YOUR CHECKOUT)" in t for t in chg_badges)
    assert any("UNDONE" in t for t in chg_badges)
    assert any("STALE" in t for t in chg_badges)
    assert deck.changes_host.findChildren(QPlainTextEdit)  # small diff rendered
    assert all("+line 449" not in e.toPlainText() for e in deck.changes_host.findChildren(QPlainTextEdit))
    load_diff_btn = next(b for b in deck.changes_host.findChildren(QPushButton) if b.text() == "Load full diff")
    load_diff_btn.click()
    assert any("+line 449" in e.toPlainText() for e in deck.changes_host.findChildren(QPlainTextEdit))
    next(b for b in deck.changes_host.findChildren(QPushButton) if b.text() == "Review approval").click()
    next(b for b in deck.changes_host.findChildren(QPushButton) if b.text() == "Refresh stale diff").click()
    next(b for b in deck.changes_host.findChildren(QPushButton) if b.accessibleName() == "Export patch chg-applied").click()
    assert ("review", "ap-pending") in calls
    assert ("stale_diff", "ap-stale") in calls
    assert ("export_patch", "chg-applied") in calls

    chk_badges = [b.text() for b in deck.checks_host.findChildren(Badge)]
    assert "✓ VERIFIED" in chk_badges
    assert "! OUT OF DATE" in chk_badges
    assert "! FIXTURE" in chk_badges
    # Fixture must never produce a second VERIFIED badge.
    assert chk_badges.count("✓ VERIFIED") == 1
    log_edits = deck.checks_host.findChildren(QPlainTextEdit)
    assert any("preview of first" in e.toPlainText() for e in log_edits)
    next(b for b in deck.checks_host.findChildren(QPushButton) if b.text() == "Load full output").click()
    assert any(len(e.toPlainText()) == 5000 for e in deck.checks_host.findChildren(QPlainTextEdit))

    # Deep-link buttons
    next(b for b in deck.goal_host.findChildren(QPushButton) if b.text() == "Open in Conversation").click()
    next(b for b in deck.evidence_host.findChildren(QPushButton) if b.text() == "Open in Run Timeline").click()
    next(b for b in deck.changes_host.findChildren(QPushButton) if b.text() == "Open in Changes").click()
    next(b for b in deck.checks_host.findChildren(QPushButton) if b.text() == "Open in Artifacts").click()
    assert {("conv", None), ("timeline", None), ("changes", None), ("artifacts", None)} <= set(calls)


def test_workspace_switching_during_active_coding_run(desk, monkeypatch):
    monkeypatch.setattr(run_mod, "RunWorker", _FakeThreadWorker)
    window = MainWindow(desk, auto_start=False)
    window.show()
    coding_conv = desk.new_conversation(CODING, "Active coding run")
    window._request_workspace(CODING)
    window._open_conversation(coding_conv.session_id)
    window.run_controller.start(window, CODING, coding_conv.session_id, "Run checks")
    assert window.run_controller.is_running(CODING) is True
    assert window.ws_buttons[PERSONAL].isEnabled() is True

    # Emit event and delta for Coding while viewing Coding, then switch to Personal
    window.run_controller.on_event(
        window,
        RunEvent(run_id="deskrun-coding-1", session_id=coding_conv.session_id, workspace=CODING, kind="approval_pending", tool="build_run"),
        workspace=CODING,
    )
    window.run_controller.on_delta(window, "Working on tests...", workspace=CODING)

    window._request_workspace(PERSONAL)
    assert window.workspace == PERSONAL
    assert window.running is False  # Personal itself is idle
    assert window.run_controller.is_running(CODING) is True
    assert window.strip_other_ws_btn.isHidden() is False
    assert "Coding:" in window.strip_other_ws_btn.text()
    assert "Waiting for approval" in window.strip_other_ws_btn.text()

    # Clicking the background pill returns cleanly to Coding with live text restored
    window.strip_other_ws_btn.click()
    assert window.workspace == CODING
    assert window.running is True
    assert window.strip_other_ws_btn.isHidden() is True
    bubbles = window.msg_host.findChildren(MessageBubble)
    assert any("Working on tests..." in b.text_label.text() for b in bubbles)

    window.run_controller.finalize(window, "completed", {"status": "completed", "output": "Done"}, workspace=CODING)
    window.close()


def test_walkaway_close_event_supported_and_unsupported(desk, monkeypatch):
    monkeypatch.setattr(run_mod, "RunWorker", _FakeThreadWorker)
    window = MainWindow(desk, auto_start=False)
    window.show()
    conv = desk.new_conversation(CODING, "Walkaway run")
    window._request_workspace(CODING)
    window.run_controller.start(window, CODING, conv.session_id, "Keep going")
    window.run_controller.slot(CODING).active_run_id = "deskrun-walk"

    class FakeApproval:
        def __init__(self):
            self.ran_over = False

        def run_over(self):
            self.ran_over = True

    fake_dlg = FakeApproval()
    window.run_controller.slot(CODING).approval_dialogs = {"ap1": fake_dlg}

    handoffs: list[tuple[str, str]] = []
    close_calls: list[object] = []
    monkeypatch.setattr(desk, "can_keep_running_without_ui", lambda ws, rid=None: (True, "supported"))
    monkeypatch.setattr(desk, "handoff_to_supervisor", lambda ws, rid: handoffs.append((ws, rid)) or {"ok": True})
    monkeypatch.setattr(desk, "close", lambda *, keep_workspaces=None: close_calls.append(keep_workspaces))

    prompts: list[tuple[list[str], bool, list[str]]] = []
    monkeypatch.setattr(window, "_prompt_close_active_runs", lambda a, k, r: prompts.append((a, k, r)) or "keep_running")
    ev = QCloseEvent()
    window.closeEvent(ev)
    assert ev.isAccepted() is True
    assert prompts[-1][1] is True
    assert handoffs == [(CODING, "deskrun-walk")]
    assert fake_dlg.ran_over is True
    assert close_calls[-1] == {CODING}

    # Unsupported runtime MUST NOT offer keep_running (can_keep=False)
    monkeypatch.setattr(desk, "can_keep_running_without_ui", lambda ws, rid=None: (False, "No detached Runs API"))
    monkeypatch.setattr(window, "_prompt_close_active_runs", lambda a, k, r: prompts.append((a, k, r)) or "cancel")
    ev2 = QCloseEvent()
    window.closeEvent(ev2)
    assert ev2.isAccepted() is False
    assert prompts[-1][1] is False
    assert "No detached Runs API" in prompts[-1][2]

    window.run_controller.slot(CODING).running = False
    window.run_controller.slot(CODING).active_run_id = None
    window.close()


def test_startup_auto_reattach_for_reattachable_run(desk, monkeypatch):
    monkeypatch.setattr(run_mod, "ReattachWorker", _FakeThreadWorker)
    window = MainWindow(desk, auto_start=False)
    window.show()
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    monkeypatch.setattr(
        desk,
        "recover_interrupted_runs",
        lambda: [
            {
                "id": "deskrun-reattach-1",
                "session_id": "s-reattach",
                "workspace": CODING,
                "status": "reconnecting",
                "reattachable": True,
                "retry_text": "",
            }
        ],
    )
    window._recovery_started = False
    window._recover_interrupted_runs()
    assert window.session_by_workspace[CODING] == "s-reattach"
    slot = window.run_controller.slot(CODING)
    assert slot.running is True
    assert slot.active_run_id == "deskrun-reattach-1"
    assert slot.run_state == "reconnecting"
    assert slot.worker is not None and slot.worker.started is True
    assert "Reconnecting" in window.strip_other_ws_btn.text()

    slot.running = False
    slot.active_run_id = None
    window.close()


def test_conversation_menu_hide_and_remote_delete(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    conv = desk.new_conversation(PERSONAL, "Hide me")
    window._refresh_conversations()

    class CapturingMenu:
        last_actions: list[str] = []

        def __init__(self, parent=None):
            self.actions: list[tuple[str, object]] = []
            CapturingMenu.last_actions = []

        def addAction(self, text):
            act = SimpleNamespace(triggered=SimpleNamespace(connect=lambda fn: None))
            self.actions.append((text, act))
            CapturingMenu.last_actions.append(text)
            return act

        def addSeparator(self):
            pass

        def exec(self, _pos):
            pass

    monkeypatch.setattr(main_window_mod, "QMenu", CapturingMenu)
    monkeypatch.setattr(desk, "can_delete_remote_sessions", lambda ws: False)
    window._conversation_menu(conv.session_id, None)
    assert any("Hide / remove from Agent Desk" in t for t in CapturingMenu.last_actions)
    assert all("Delete from Hermes" not in t for t in CapturingMenu.last_actions)

    monkeypatch.setattr(desk, "can_delete_remote_sessions", lambda ws: True)
    window._conversation_menu(conv.session_id, None)
    assert any("Delete from Hermes and Agent Desk" in t for t in CapturingMenu.last_actions)

    # Failed remote delete shows warning and preserves local copy
    warnings: list[tuple] = []
    monkeypatch.setattr(main_window_mod.QMessageBox, "question", lambda *a, **k: main_window_mod.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(main_window_mod.QMessageBox, "warning", lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(desk, "delete_conversation_remote", lambda sid: {"ok": False, "error": "Hermes returned 500"})
    window._delete_conversation_remote(conv.session_id)
    assert warnings and "Hermes returned 500" in warnings[0][2]
    assert desk.conversation(conv.session_id) is not None

    # Hide removes from Agent Desk
    window._hide_conversation(conv.session_id)
    assert desk.conversation(conv.session_id) is None
    assert desk.is_session_hidden(PERSONAL, conv.session_id) is True
    window.close()


def test_approval_dialog_lifecycle_stale_and_read_grant_only_for_reads(desk):
    read_req = ApprovalRequest(
        id="ap-read",
        run_id="r1",
        session_id="s1",
        workspace=CODING,
        tool="ide_read_file",
        kind="read",
        canonical_project_root="/tmp/repo",
        worktree_root="/tmp/wt-1",
        affected_files=["src/a.py"],
        scope_summary="Read src/a.py in worktree.",
        choices=["once", "deny"],
        decision_state="pending",
        ack_state="not_sent",
        execution_state="not_run",
    )
    dlg_read = ApprovalDialog(desk, read_req)
    assert dlg_read.read_grant_btn is not None
    assert "Allow reads in this task (30m)" in dlg_read.read_grant_btn.text()
    assert set(dlg_read.lifecycle_badges.keys()) == {"Requested", "Decision", "Runtime Ack", "Execution"}
    assert any("does not mean execution happened" in lbl.text().lower() for lbl in dlg_read.findChildren(QLabel))
    dlg_read._decided = True
    dlg_read.close()

    write_req = ApprovalRequest(
        id="ap-write",
        run_id="r1",
        session_id="s1",
        workspace=CODING,
        tool="ide_patch_apply",
        kind="write",
        status="stale",
        patch_id="patch-xyz",
        canonical_project_root="/tmp/repo",
        worktree_root="/tmp/wt-1",
        affected_files=["src/a.py"],
        error="Base file changed.",
        choices=["once", "deny"],
    )
    dlg_write = ApprovalDialog(desk, write_req)
    assert dlg_write.read_grant_btn is None
    assert dlg_write.stale_banner is not None
    assert dlg_write.refresh_diff_btn is not None
    assert all(not b.isEnabled() for b in dlg_write._approve_buttons)
    assert dlg_write.deny_btn.isEnabled() is True
    dlg_write._decided = True
    dlg_write.close()

    check_req = ApprovalRequest(
        id="ap-check",
        run_id="r1",
        session_id="s1",
        workspace=CODING,
        tool="build_run",
        kind="check",
        check_operation="test",
        check_command="pytest",
        sandbox_policy={"backend": "bwrap", "network": "disabled"},
        canonical_project_root="/tmp/repo",
        affected_files=["src/a.py"],
        choices=["once", "deny"],
    )
    dlg_check = ApprovalDialog(desk, check_req)
    assert dlg_check.read_grant_btn is None
    dlg_check._decided = True
    dlg_check.close()


def test_permissions_dialog_read_grants_legacy_backup_and_4stage_audit(desk):
    grant = ReadGrant(
        id="rg-perm-1",
        workspace=CODING,
        run_id="r1",
        session_id="s1",
        canonical_project_root="/tmp/repo",
        worktree_root="/tmp/wt",
        allowed_paths=["src"],
        tools=["ide_read_file"],
        expires_at=time.time() + 1800,
    )
    desk.store.add_read_grant(grant)
    with desk.store._connect() as conn:
        conn.execute(
            "INSERT INTO legacy_tool_permissions_backup(workspace, tool, scope, session_id, created_at, backed_up_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (CODING, "build_run", "always", "", time.time(), time.time()),
        )
    desk.store.create_approval(
        ApprovalRequest(
            id="ap-audit",
            run_id="r1",
            session_id="s1",
            workspace=CODING,
            tool="build_run",
            status="approved",
            decision="once",
            decision_state="approved",
            ack_state="acknowledged",
            execution_state="executed",
            created_at=time.time(),
        )
    )
    dlg = PermissionsDialog(desk, CODING)
    assert dlg.legacy_backup_frame.isHidden() is False
    assert "build_run" in dlg.legacy_backup_label.text()
    assert any(
        "ack: acknowledged" in dlg.history_list.item(i).text() and "exec: executed" in dlg.history_list.item(i).text()
        for i in range(dlg.history_list.count())
    )

    revoke_btn = next(b for b in dlg.findChildren(QPushButton) if b.accessibleName() == "Revoke read grant rg-perm-1")
    revoke_btn.click()
    assert desk.list_read_grants(CODING, active_only=True) == []
    dlg.close()


def test_conversation_and_timeline_scroll_stability_and_incremental_append(desk):
    window = MainWindow(desk, auto_start=False)
    window.show()
    conv_view = window.conversation_view
    # Simulate user scrolled away from bottom
    bar = conv_view.chat_scroll.verticalScrollBar()
    bar.setRange(0, 500)
    bar.setValue(100)
    assert conv_view.is_near_bottom() is False
    conv_view.scroll_to_bottom(force=False)
    assert bar.value() == 100
    conv_view.scroll_to_bottom(force=True)
    assert bar.value() == 500
    window.close()

    # Timeline incremental append + deferred large payload toggle
    tv = TimelineView(on_refresh=lambda: None)
    large_payload = {"detail": "x" * 600}
    ev1 = {"id": 1, "seq": 1, "kind": "running", "timestamp": time.time(), "summary": "First event", "data": large_payload}
    tv.show_events([ev1], CODING, True, session_id="s-inc")
    first_card = tv.timeline_host.findChildren(QPushButton)[0]
    assert first_card.text() == "Show details"
    first_card.click()
    assert first_card.text() == "Hide details"

    ev2 = {"id": 2, "seq": 2, "kind": "tool_completed", "timestamp": time.time(), "summary": "Second event", "data": {}}
    tv.show_events([ev1, ev2], CODING, True, session_id="s-inc")
    # First card widget was NOT recreated — toggle button remains "Hide details"
    assert first_card.text() == "Hide details"
    assert len([lbl for lbl in tv.timeline_host.findChildren(QLabel) if lbl.text() == "Second event"]) == 1


def test_main_window_route_inspector_and_setup_local_only_and_sandbox(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    assert "Route Inspector" in window.tool_buttons
    assert "Inbox & Schedules" in window.tool_buttons
    assert window.inspector_view.route_inspector_btn is not None
    opened: list[str] = []

    class FakeRouteInspector:
        def __init__(self, service, workspace, on_changed=None, parent=None):
            opened.append(workspace)

        def exec(self):
            return 0

    monkeypatch.setattr(main_window_mod, "RouteInspectorDialog", FakeRouteInspector)
    window.tool_buttons["Route Inspector"].click()
    assert opened == [PERSONAL]
    window.close()

    setup = SetupDialog(desk, auto_run=False)
    chk = setup.local_only_checks[CODING]
    initial = chk.isChecked()
    chk.setChecked(not initial)
    assert desk.settings.local_only(CODING) is (not initial)
    assert "Route Inspector…" in setup.route_inspector_buttons[CODING].text()

    fake_scope = WorkspaceScope(
        workspace=CODING,
        label="Coding",
        scope_label="Coding · Ask",
        profile_home=str(desk.paths.profile_home(CODING)),
        port=8651,
        mode="ask",
        sandbox_available=False,
        sandbox_detail="bwrap missing",
    )
    monkeypatch.setattr(desk, "scope", lambda ws: fake_scope)
    setup._refresh_project_ui()
    assert setup.sandbox_blocker_label.isHidden() is False
    assert "bwrap missing" in setup.sandbox_blocker_label.text()
    setup.close()
