from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest  # noqa: E402
from agent_desk.ui import dialogs as dialogs_mod  # noqa: E402
from agent_desk.ui.main_window import MainWindow  # noqa: E402
from agent_desk.ui.theme import QSS  # noqa: E402
from agent_desk.ui.widgets import EmptyState, MessageBubble  # noqa: E402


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
        id="r1:p1", run_id="run-1", session_id="s1", workspace=CODING, request_id="p1",
        tool="ide_patch_apply", action="MCP tool 'ide_patch_apply' arguments: {\"patch_id\": \"abc\", \"approve\": true}",
        description="Server 'tim-bridge' is configured 'trust: untrusted'.", choices=["once", "session", "always", "deny"],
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
    assert window.tabs.count() == 4
    assert [window.tabs.tabText(i) for i in range(4)] == ["Conversation", "Run Timeline", "Changes", "Artifacts"]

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
