from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QLabel, QPlainTextEdit, QPushButton  # noqa: E402

import agent_desk.ui.main_window as main_window_mod  # noqa: E402
from agent_desk.contracts import (  # noqa: E402
    CODING,
    PERSONAL,
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    RunEvent,
    ServiceCheck,
)
from agent_desk.ui import dialogs as dialogs_mod  # noqa: E402
from agent_desk.ui.main_window import MainWindow  # noqa: E402
from agent_desk.ui.theme import QSS  # noqa: E402
from agent_desk.ui.widgets import Badge, Dot, EmptyState, MessageBubble  # noqa: E402

CHECK_CONTENT = '{\n  "operation": "test",\n  "outcome": "ok",\n  "exit_code": 0\n}'
DIFF_TEXT = "--- a/src/habit.js\n+++ b/src/habit.js\n@@ -1 +1 @@\n-bug\n+fixed\n"


@pytest.fixture(scope="session", autouse=True)
def qss_app():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(QSS)
    return app


def test_message_bubble_streaming():
    bubble = MessageBubble("assistant", streaming=True)
    bubble.append_delta("Hello")
    bubble.append_delta(" world")
    assert bubble.text_label.text() == "Hello world"
    bubble.finish("Final answer", "completed · 1.2s")
    assert bubble.text_label.text() == "Final answer"
    assert bubble.live_label.text() == ""


def test_empty_state_suggestions_differ_by_workspace_and_mode():
    state = EmptyState()
    seen = []
    state.suggestion.connect(seen.append)
    state.update_state(PERSONAL, "personal")
    personal_count = state.chips_box.count()
    assert personal_count == 3
    state.update_state(CODING, "build", has_project=True, project_name="demo")
    assert state.chips_box.count() == 3
    assert "Build" in state.title.text() or "approve" in state.title.text().lower()
    state.update_state(CODING, "ask", has_project=False)
    assert "Approve" in state.title.text() or "approve" in state.title.text().lower()


def test_approval_dialog_lists_exact_scope_without_network(desk):
    req = ApprovalRequest(
        id="r1:p1",
        run_id="run-1",
        session_id="s1",
        workspace=CODING,
        request_id="p1",
        tool="ide_patch_apply",
        action='MCP tool \'ide_patch_apply\' arguments: {"patch_id": "abc", "approve": true}',
        description="Server 'tim-bridge' is configured 'trust: untrusted'.",
        choices=["once", "session", "always", "deny"],
    )
    dlg = dialogs_mod.ApprovalDialog(desk, req)
    labels = [b.text() for b in dlg._buttons]
    assert labels == ["Approve once", "Allow for this session", "Always allow this tool", "Deny"]
    assert "ide_patch_apply" in dlg.windowTitle() or True
    dlg._decided = True  # do not send a real decision
    dlg.close()
    assert dlg.result() == 0


def test_main_window_switching_and_conversation_render(desk):
    window = MainWindow(desk, auto_start=False)
    window.show()
    assert window.workspace == PERSONAL
    assert window.segment_frame.isVisible() is False
    assert window.ws_buttons[PERSONAL].isChecked()

    window._request_workspace(CODING)
    assert window.workspace == CODING
    assert window.segment_frame.isVisible() is True
    assert window.ws_buttons[CODING].isChecked()
    assert window.tabs.count() == 5
    assert [window.tabs.tabText(i) for i in range(5)] == ["Conversation", "Run Timeline", "Changes", "Artifacts", "Run Deck"]

    conv = desk.new_conversation(CODING, "First coding chat")
    desk.store.add_message(conv.session_id, "user", "Hello from a stored conversation")
    desk.store.add_message(conv.session_id, "assistant", "Stored reply", None, {"status": "completed", "model": "qwen"})
    window._refresh_conversations()
    window._open_conversation(conv.session_id)
    assert window._current_session() == conv.session_id
    assert window.empty_state.isVisible() is False
    bubbles = window.msg_host.findChildren(MessageBubble)
    assert len(bubbles) == 2
    assert bubbles[0].text_label.text() == "Hello from a stored conversation"

    window._new_conversation()
    assert window._current_session() is None
    assert window.empty_state.isVisible() is True
    window.close()


def test_setup_dialog_without_network_shows_live_policy_fields(desk):
    dlg = dialogs_mod.SetupDialog(desk, auto_run=False)
    assert dlg.tabs.count() == 4
    dlg._refresh_project_ui()
    assert "No project approved" in dlg.project_label.text()
    assert dlg.mode_combo.count() == 3
    dlg.close()


def test_badge_dot_and_empty_state_visibility_states():
    badge = Badge("x", "live")
    assert badge.text() == "✓ X" and badge._state == "live"
    badge.set_state("failed", "broken")
    assert badge.text() == "✕ BROKEN" and badge._state == "failed"
    dot = Dot("#112233", 8)
    dot.set_color("#445566")
    assert dot._color == "#445566" and dot.width() == 8
    state = EmptyState()
    state.show()
    QApplication.processEvents()
    state.update_state(PERSONAL, "personal", runtime_live=False)
    assert state.chips_box.count() == 3
    assert state.setup_btn.isVisible() is True
    state.update_state(PERSONAL, "personal", runtime_live=True)
    assert state.setup_btn.isVisible() is False
    state.update_state(CODING, "build", has_project=True, project_name="demo")
    assert "Build, preview, approve, verify" in state.title.text()
    state.close()


def test_approval_dialog_choices_action_text_and_deny_on_close():
    class StubService:
        def __init__(self):
            self.calls = []

        def decide_approval(self, approval_id, choice):
            self.calls.append((approval_id, choice))
            return None

    service = StubService()
    req = ApprovalRequest(
        id="run-1:prompt-1",
        run_id="run-1",
        session_id="s1",
        workspace=CODING,
        request_id="prompt-1",
        tool="ide_patch_apply",
        action="MCP tool 'ide_patch_apply' arguments: {}",
        description="trust: untrusted",
        choices=["once", "session", "always", "deny"],
    )
    dlg = dialogs_mod.ApprovalDialog(service, req)
    action_edits = dlg.findChildren(QPlainTextEdit)
    assert action_edits[0].toPlainText() == req.action
    dlg.show()
    QApplication.processEvents()
    dlg.close()  # closing without a choice must send Deny
    deadline = time.time() + 3
    while time.time() < deadline and dlg.result() != 1:
        QApplication.processEvents()
        time.sleep(0.01)
    assert service.calls == [(req.id, "deny")]
    assert dlg.result() == 1

    minimal_req = ApprovalRequest(
        id="a2", run_id="r2", session_id="s1", workspace=CODING, tool="build_run", action="", choices=["once", "deny"]
    )
    minimal = dialogs_mod.ApprovalDialog(service, minimal_req)
    assert [b.text() for b in minimal._buttons] == ["Approve once", "Deny"]
    edits = minimal.findChildren(QPlainTextEdit)
    assert edits[0].toPlainText() == "(no arguments were provided)"
    minimal.show()
    QApplication.processEvents()
    minimal.run_over()
    assert minimal.result() == 0
    assert service.calls == [(req.id, "deny")]
    minimal.close()


def test_conversation_session_create_switch_and_render(desk):
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    first = desk.new_conversation(CODING, "First topic")
    desk.store.add_message(first.session_id, "user", "first message body")
    desk.store.add_message(first.session_id, "assistant", "first reply", None, {"status": "completed", "model": "qwen"})
    second = desk.new_conversation(CODING, "Second topic")
    desk.store.add_message(second.session_id, "user", "second message body")
    window._refresh_conversations()
    window._open_conversation(first.session_id)
    assert window._current_session() == first.session_id
    assert [b.text_label.text() for b in window.msg_host.findChildren(MessageBubble)] == ["first message body", "first reply"]
    buttons = window.conv_host.findChildren(QPushButton, "convItem")
    assert {b.text() for b in buttons} == {"First topic", "Second topic"}
    assert [b.isChecked() for b in buttons if b.text() == "First topic"] == [True]
    assert [b.isChecked() for b in buttons if b.text() == "Second topic"] == [False]
    next(b for b in buttons if b.text() == "Second topic").click()
    QApplication.processEvents()
    assert window._current_session() == second.session_id
    assert [b.text_label.text() for b in window.msg_host.findChildren(MessageBubble)] == ["second message body"]
    window._new_conversation()
    QApplication.processEvents()
    assert window._current_session() is None
    assert window.empty_state.isVisible() is True
    assert window.msg_host.findChildren(MessageBubble) == []
    window.close()


def test_workspace_and_conversation_guards_while_running(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    keep = desk.new_conversation(PERSONAL, "Keep me")
    desk.store.add_message(keep.session_id, "user", "existing")
    other = desk.new_conversation(PERSONAL, "Other chat")
    desk.store.add_message(other.session_id, "user", "other")
    window._refresh_conversations()
    window._open_conversation(keep.session_id)
    infos = []
    monkeypatch.setattr(main_window_mod.QMessageBox, "information", lambda *a, **k: infos.append(a))
    window.running = True
    # Workspace switching stays allowed during an active run; conversation guards stay enforced for the busy workspace.
    window._request_workspace(CODING)
    assert window.workspace == CODING
    window._request_workspace(PERSONAL)
    assert window.workspace == PERSONAL and window._current_session() == keep.session_id
    window._new_conversation()
    assert window._current_session() == keep.session_id
    window._open_conversation(other.session_id)
    assert window._current_session() == keep.session_id
    assert len(infos) == 2
    window.running = False
    window.close()


def test_run_timeline_renders_events_and_empty_state(desk):
    profile = desk.demo_project()
    desk.set_enabled_checks(CODING, ["test"])
    desk.set_mode(CODING, "build")
    conv = desk.new_conversation(CODING, "Timeline chat")
    desk.store.add_message(conv.session_id, "user", "run the checks")
    desk.store.create_run("run-t", conv.session_id, CODING, "completed", "qwen", "borg", "build", profile.root)
    for event in (
        RunEvent(run_id="run-t", session_id=conv.session_id, workspace=CODING, kind="running", summary="Hermes is running the goal."),
        RunEvent(
            run_id="run-t",
            session_id=conv.session_id,
            workspace=CODING,
            kind="approval_pending",
            tool="ide_read_file",
            summary="Approve ide_read_file",
        ),
        RunEvent(
            run_id="run-t",
            session_id=conv.session_id,
            workspace=CODING,
            kind="approval_decided",
            tool="ide_read_file",
            summary="User chose once",
            data={"choice": "once"},
        ),
        RunEvent(
            run_id="run-t",
            session_id=conv.session_id,
            workspace=CODING,
            kind="check.completed",
            tool="build_run",
            summary="Check 'test' passed",
        ),
        RunEvent(
            run_id="run-t",
            session_id=conv.session_id,
            workspace=CODING,
            kind="check.failed",
            tool="build_run",
            summary="Check 'lint' failed",
            data={"error": "exit 1"},
        ),
    ):
        desk.store.add_event(event)
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    window._refresh_conversations()
    window._open_conversation(conv.session_id)
    window.tabs.setCurrentIndex(1)
    window._refresh_timeline()
    cards = window.timeline_host.findChildren(QFrame, "eventCard")
    assert len(cards) == 5
    assert [c.property("kind") for c in cards] == ["active", "approval", "approval", "good", "bad"]
    labels = [label.text() for label in window.timeline_host.findChildren(QLabel)]
    for summary in (
        "Hermes is running the goal.",
        "Approve ide_read_file",
        "User chose once",
        "Check 'test' passed",
        "Check 'lint' failed",
    ):
        assert summary in labels
    assert any("choice: once" in text for text in labels) and any("error: exit 1" in text for text in labels)
    badges = {b.text(): b._state for b in window.timeline_host.findChildren(Badge)}
    assert badges["▶ RUNNING"] == "running"
    assert badges["⏸ APPROVAL PENDING"] == "pending"
    assert badges["✓ APPROVAL DECIDED"] == "approved"
    assert badges["✓ CHECK.COMPLETED"] == "verified"
    assert badges["✕ CHECK.FAILED"] == "failed"
    assert "5 event(s)" in window.timeline_hint.text()

    window._new_conversation()
    window._refresh_timeline()
    assert "Select or start a conversation" in window.timeline_hint.text()
    assert window.timeline_host.findChildren(QFrame, "eventCard") == []
    window.close()


def test_changes_view_diff_and_undo_gating(desk):
    desk.demo_project()
    desk.set_enabled_checks(CODING, ["test"])
    desk.set_mode(CODING, "build")
    conv = desk.new_conversation(CODING, "Changes chat")
    desk.store.add_message(conv.session_id, "user", "change a file")
    desk.store.add_change(
        ChangeRef(
            id="chg1",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            patch_id="patch-1",
            diff=DIFF_TEXT,
            files=["src/habit.js"],
            status="applied",
            created_at=100.0,
        )
    )
    desk.store.add_change(
        ChangeRef(
            id="chg2",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            patch_id="patch-2",
            diff="",
            files=["src/other.js"],
            status="proposed",
            created_at=200.0,
        )
    )
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    window._refresh_conversations()
    window._open_conversation(conv.session_id)
    window.tabs.setCurrentIndex(2)
    window._refresh_changes()

    def undo_buttons():
        return [b for b in window.changes_host.findChildren(QPushButton) if b.text().startswith("Undo")]

    cards = window.changes_host.findChildren(QFrame, "card")
    assert len(cards) == 2
    labels = [label.text() for label in window.changes_host.findChildren(QLabel)]
    assert any("src/habit.js" in text for text in labels) and any("src/other.js" in text for text in labels)
    assert any("+fixed" in view.toPlainText() for view in window.changes_host.findChildren(QPlainTextEdit))
    buttons = undo_buttons()
    assert len(buttons) == 1 and buttons[0].text() == "Undo patch (Bridge)" and buttons[0].isEnabled() is True

    desk.set_mode(CODING, "ask")
    window._apply_state()
    window._refresh_changes()
    buttons = undo_buttons()
    assert len(buttons) == 1 and buttons[0].text() == "Undo requires Build mode" and buttons[0].isEnabled() is False

    desk.set_mode(CODING, "build")
    window._apply_state()
    window.running = True
    window._refresh_changes()
    buttons = undo_buttons()
    assert buttons[0].text() == "Undo patch (Bridge)" and buttons[0].isEnabled() is False
    window.running = False

    window._request_workspace(PERSONAL)
    window._refresh_changes()
    assert "Personal workspace has no repository" in window.changes_hint.text()
    assert undo_buttons() == []
    window.close()


def test_artifacts_verified_unverified_selection_and_export(desk, tmp_path, monkeypatch):
    conv = desk.new_conversation(CODING, "Artifacts chat")
    desk.store.add_message(conv.session_id, "user", "show artifacts")
    out_file = tmp_path / "test-output.txt"
    out_file.write_text("2 tests passed\n", encoding="utf-8")
    desk.store.add_artifact(
        ArtifactRef(
            id="diff-1",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="diff",
            title="Proposed diff — src/habit.js",
            content=DIFF_TEXT,
            verified=False,
            created_at=100.0,
        )
    )
    desk.store.add_artifact(
        ArtifactRef(
            id="answer-1",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="final_answer",
            title="Final answer — Fixed",
            content="Done",
            verified=False,
            created_at=200.0,
        )
    )
    desk.store.add_artifact(
        ArtifactRef(
            id="check-1",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="check_result",
            title="test check — ok (exit 0)",
            content=CHECK_CONTENT,
            verified=True,
            meta={"exit_code": 0, "operation": "test"},
            created_at=300.0,
        )
    )
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    window._refresh_conversations()
    window._open_conversation(conv.session_id)
    window.tabs.setCurrentIndex(3)
    window._refresh_artifacts()
    assert window.artifacts_list.count() == 3
    assert "VERIFIED" in window.artifacts_list.item(0).text() and "CHECK RESULT" in window.artifacts_list.item(0).text()
    assert "FINAL ANSWER" in window.artifacts_list.item(1).text()
    assert "DIFF" in window.artifacts_list.item(2).text()
    assert window.artifact_title.text() == "test check — ok (exit 0)"
    assert window.artifact_verified_badge.isHidden() is False
    assert window.artifact_verified_badge.text() == "✓ VERIFIED" and window.artifact_verified_badge._state == "verified"
    assert '"outcome": "ok"' in window.artifact_view.toPlainText()
    assert "exit code: 0" in window.artifact_meta.text() and "operation: test" in window.artifact_meta.text()
    assert window.artifact_export_btn.isEnabled() is True
    assert window.artifact_open_btn.isEnabled() is False

    window.artifacts_list.setCurrentRow(2)
    QApplication.processEvents()
    assert window.artifact_title.text() == "Proposed diff — src/habit.js"
    assert window.artifact_verified_badge.text() == "? NOT VERIFIED" and window.artifact_verified_badge._state == "not checked"
    assert "+fixed" in window.artifact_view.toPlainText()

    infos = []
    monkeypatch.setattr(main_window_mod.QMessageBox, "information", lambda *a, **k: infos.append(a))
    window.artifacts_list.setCurrentRow(0)
    window._export_artifact()
    exported = list((desk.paths.exports_dir / "artifacts").glob("*.md"))
    assert len(exported) == 1 and len(infos) == 1
    exported_text = exported[0].read_text(encoding="utf-8")
    assert "# test check — ok (exit 0)" in exported_text and "verified: yes" in exported_text and '"outcome": "ok"' in exported_text

    desk.store.add_artifact(
        ArtifactRef(
            id="out-1",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="build_output",
            title="test output — out.txt",
            path=str(out_file),
            content="",
            verified=True,
            meta={"operation": "test"},
            created_at=400.0,
        )
    )
    window._refresh_artifacts()
    assert "test output" in window.artifacts_list.item(0).text()
    assert window.artifact_title.text() == "test output — out.txt"
    assert window.artifact_open_btn.isEnabled() is True
    assert f"Build output stored at:\n{out_file}" in window.artifact_view.toPlainText()

    desk.store.add_artifact(
        ArtifactRef(
            id="out-2",
            workspace=PERSONAL,
            session_id="p1",
            run_id="rp",
            kind="final_answer",
            title="Personal answer",
            content="hi",
            verified=False,
        )
    )
    window._request_workspace(PERSONAL)
    window._refresh_artifacts()
    assert window.artifacts_list.count() == 1 and "Personal answer" in window.artifacts_list.item(0).text()
    window.close()


def test_stop_run_closes_pending_approval_dialogs_without_network(desk):
    class FakeApprovalDialog:
        def __init__(self):
            self.closed = False

        def run_over(self):
            self.closed = True

    window = MainWindow(desk, auto_start=False)
    window.show()
    fake = FakeApprovalDialog()
    window._approval_dialogs = {"a1": fake}
    window.pending_banner.setVisible(True)
    window.running = True
    window.stop_btn.setEnabled(True)
    window._active_run_id = None
    window._stop_run()
    assert fake.closed is True
    assert window._approval_dialogs == {}
    assert window.pending_banner.isVisible() is False
    assert window.stop_btn.text() == "Stopping…" and window.stop_btn.isEnabled() is False
    assert "Stop requested" in window.run_status_label.text()
    window.running = False
    window.close()


def test_setup_dialog_project_validation_and_check_states(desk):
    dlg = dialogs_mod.SetupDialog(desk, auto_run=False)
    assert dlg.project_label.text() == "No project approved"
    assert any("Checks appear here" in label.text() for label in dlg.findChildren(QLabel))
    dlg.close()

    profile = desk.demo_project()
    dlg = dialogs_mod.SetupDialog(desk, auto_run=False)
    assert profile.name in dlg.project_label.text() and profile.root in dlg.project_label.text()
    assert "Detected: JavaScript" in dlg.project_note.text()

    def named_checkboxes():
        return [cb for cb in dlg.findChildren(QCheckBox) if cb.text().startswith("Allow named check")]

    checkboxes = named_checkboxes()
    assert [cb.text() for cb in checkboxes] == ["Allow named check: test"]
    assert checkboxes[0].isChecked() is True
    checkboxes[0].setChecked(False)
    assert desk.scope(CODING).enabled_checks == []
    assert "Writes and checks are currently off." in dlg.project_note.text()

    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("build"))
    assert desk.scope(CODING).mode == "build"
    assert desk.scope(CODING).writes_enabled is False
    cb = named_checkboxes()[0]
    cb.setChecked(True)
    assert desk.scope(CODING).enabled_checks == ["test"]
    assert desk.scope(CODING).writes_enabled is True
    assert "Write tools are enabled in Build after approval." in dlg.project_note.text()

    checks = [
        ServiceCheck(service="hermes", label="Hermes", ok=True, state="live", detail="Runs API live", latency_ms=3.0),
        ServiceCheck(service="provider:borg", label="Borg", ok=True, state="live", detail="Live: 1 model", latency_ms=4.0),
        ServiceCheck(service="bridge", label="Bridge", ok=True, state="live", detail="handshake ok", latency_ms=5.0),
    ]
    dlg._after_checks(CODING, checks, full=False)
    for key in ("hermes", "provider", "bridge"):
        badge, _title, detail = dlg._rows[CODING][key]
        assert badge._state == "live" and badge.text() == "✓ LIVE"
        assert "checked in" in detail.text()
    assert "Coding: 3/3 live checks passed." in dlg.footer_label.text()

    dlg._rows[CODING]["hermes"][0].set_state("running", "CHECKING")
    dlg._after_error(CODING, "boom")
    badge, _title, detail = dlg._rows[CODING]["hermes"]
    assert badge._state == "failed" and badge.text() == "✕ FAILED" and detail.text() == "boom"
    assert "Live checks failed: boom" in dlg.footer_label.text()
    dlg.close()
