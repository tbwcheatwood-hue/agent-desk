from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QPushButton  # noqa: E402

import agent_desk.ui.dialogs.setup as setup_mod  # noqa: E402
import agent_desk.ui.main_window as main_window_mod  # noqa: E402
from agent_desk.contracts import (  # noqa: E402
    CODING,
    PERSONAL,
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    RunEvent,
)
from agent_desk.release_notes import notes_for  # noqa: E402
from agent_desk.ui import dialogs as dialogs_mod  # noqa: E402
from agent_desk.ui.dialogs.shortcuts import SHORTCUTS, ShortcutsDialog  # noqa: E402
from agent_desk.ui.dialogs.updates import ReleaseNotesDialog  # noqa: E402
from agent_desk.ui.main_window import MainWindow  # noqa: E402
from agent_desk.ui.theme import QSS  # noqa: E402
from agent_desk.ui.views.changes import format_diff_file_lines, parse_unified_diff  # noqa: E402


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


def test_startup_recovery_prefills_composer_and_reports_errors(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    monkeypatch.setattr(
        desk,
        "recover_interrupted_runs",
        lambda: [
            {
                "id": "run-recovered",
                "session_id": "s1",
                "workspace": PERSONAL,
                "status": "unknown",
                "previous_status": "running",
                "error": "stopped before final status",
                "retry_text": "please continue",
            }
        ],
    )
    window._recovery_started = False
    window._recover_interrupted_runs()
    assert window.composer.toPlainText() == "please continue"
    assert "Recovered 1 interrupted run" in window.run_status_label.text()
    assert "review it before sending" in window.run_status_label.text()
    assert len(window._last_recovered) == 1

    window.run_status_label.setText("")
    window._recovery_started = False
    monkeypatch.setattr(desk, "recover_interrupted_runs", lambda: [])
    window._recover_interrupted_runs()
    assert "Recovered" not in window.run_status_label.text()
    window._on_recovery_error("Hermes offline")
    assert "Startup recovery check failed" in window.run_status_label.text()
    window.close()


def test_startup_recovery_retry_restores_when_switching_workspace(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    monkeypatch.setattr(
        desk,
        "recover_interrupted_runs",
        lambda: [
            {
                "id": "run-coding",
                "session_id": "s-coding",
                "workspace": CODING,
                "status": "unknown",
                "previous_status": "running",
                "error": "lost",
                "retry_text": "fix the failing test",
            }
        ],
    )
    window._recover_interrupted_runs()
    assert window.workspace == PERSONAL
    assert window.composer.toPlainText() == ""
    assert "review before starting new work" in window.run_status_label.text()
    assert window._recovery_retry == {CODING: "fix the failing test"}

    window._request_workspace(CODING)
    assert window.composer.toPlainText() == "fix the failing test"
    assert "Restored the last message" in window.run_status_label.text()
    assert window._recovery_retry == {}
    window.close()


def test_conversation_search_all_rows_rename_archive_export_delete(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    convs = [desk.new_conversation(PERSONAL, f"Conversation {i:02d}") for i in range(35)]
    needle = desk.new_conversation(PERSONAL, "Needle project plan")
    desk.store.add_message(needle.session_id, "user", "body with keyword haystack")
    window._refresh_conversations()
    buttons = window.conv_host.findChildren(QPushButton, "convItem")
    assert len(buttons) == 36
    window.conv_search.setText("Needle")
    QApplication.processEvents()
    buttons = window.conv_host.findChildren(QPushButton, "convItem")
    assert [b.text() for b in buttons] == ["Needle project plan"]
    window.conv_search.setText("haystack")
    QApplication.processEvents()
    assert len(window.conv_host.findChildren(QPushButton, "convItem")) == 1
    window.conv_search.setText("")
    QApplication.processEvents()

    monkeypatch.setattr(main_window_mod.QInputDialog, "getText", lambda *a, **k: ("Renamed plan", True))
    window._rename_conversation(needle.session_id)
    assert desk.conversation(needle.session_id).title == "Renamed plan"
    assert "Renamed conversation" in window.run_status_label.text()

    window._open_conversation(needle.session_id)
    window._toggle_archive(needle.session_id)
    assert desk.conversation(needle.session_id).archived is True
    assert window._current_session() is None
    assert all(b.text() != "Renamed plan" for b in window.conv_host.findChildren(QPushButton, "convItem"))
    window.show_archived_chk.setChecked(True)
    QApplication.processEvents()
    archived_buttons = [b for b in window.conv_host.findChildren(QPushButton, "convItem") if b.text() == "Renamed plan"]
    assert len(archived_buttons) == 1
    assert "Archived" in archived_buttons[0].toolTip()
    window._toggle_archive(needle.session_id)
    assert desk.conversation(needle.session_id).archived is False
    window.show_archived_chk.setChecked(False)

    infos = []
    monkeypatch.setattr(main_window_mod.QMessageBox, "information", lambda *a, **k: infos.append(a))
    window._export_conversation(needle.session_id)
    exported = list((desk.paths.exports_dir / "conversations").glob(f"{needle.session_id}.md"))
    assert len(exported) == 1 and len(infos) == 1
    text = exported[0].read_text(encoding="utf-8")
    assert "Renamed plan" in text and "haystack" in text
    assert "Conversation exported" in window.run_status_label.text()

    window._open_conversation(needle.session_id)
    monkeypatch.setattr(main_window_mod.QMessageBox, "question", lambda *a, **k: main_window_mod.QMessageBox.StandardButton.Yes)
    window._delete_conversation(needle.session_id)
    assert desk.conversation(needle.session_id) is None
    assert window._current_session() is None
    assert "Deleted conversation" in window.run_status_label.text()
    assert len(convs) == 35
    window.close()


def test_provider_top_bar_buttons_and_status(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    assert window.test_provider_btn.isEnabled() is True
    assert window.refresh_models_btn.isEnabled() is True
    assert "Test" in window.test_provider_btn.accessibleName()
    assert "Refresh models" in window.refresh_models_btn.accessibleName()
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    monkeypatch.setattr(
        desk,
        "check_provider",
        lambda ws, pid, model, completion=True: SimpleNamespace(
            live=True, completion_ok=True, detail="Live completion passed", models=["m1"], configured=True
        ),
    )
    window._test_selected_provider()
    assert "test passed" in window.run_status_label.text()
    assert window.test_provider_btn.isEnabled() is True

    monkeypatch.setattr(
        desk,
        "refresh_provider_route",
        lambda ws, pid: SimpleNamespace(models=["alpha", "beta"], detail="Live: 2 models"),
    )
    window._refresh_models()
    assert "2 model(s)" in window.run_status_label.text()
    assert window.refresh_models_btn.isEnabled() is True

    window.running = True
    window._test_selected_provider()
    assert "before testing" in window.run_status_label.text()
    window._refresh_models()
    assert "before refreshing" in window.run_status_label.text()
    window.running = False
    window.close()


def test_unified_diff_parser_and_changes_view_line_numbers(desk):
    multi = (
        "diff --git a/src/a.js b/src/a.js\n"
        "--- a/src/a.js\n"
        "+++ b/src/a.js\n"
        "@@ -1,2 +1,2 @@\n"
        "-old line\n"
        "+new line\n"
        " same\n"
        "diff --git a/src/b.js b/src/b.js\n"
        "--- a/src/b.js\n"
        "+++ b/src/b.js\n"
        "@@ -10 +10 @@\n"
        "-before\n"
        "+after\n"
    )
    parsed = parse_unified_diff(multi)
    assert [f["path"] for f in parsed] == ["src/a.js", "src/b.js"]
    a_lines = parsed[0]["lines"]
    assert any(line["kind"] == "-" and line["old"] == 1 and line["text"] == "old line" for line in a_lines)
    assert any(line["kind"] == "+" and line["new"] == 1 and line["text"] == "new line" for line in a_lines)
    assert any(line["kind"] == " " and line["old"] == 2 and line["new"] == 2 for line in a_lines)
    b_lines = parsed[1]["lines"]
    assert any(line["kind"] == "-" and line["old"] == 10 and line["text"] == "before" for line in b_lines)
    assert any(line["kind"] == "+" and line["new"] == 10 and line["text"] == "after" for line in b_lines)
    numbered = format_diff_file_lines(parsed[0])
    assert "old   new" in numbered
    assert "1 | +new line" in numbered
    assert "1       | -old line" in numbered
    assert "2     2 |  same" in numbered
    assert parse_unified_diff("") == []
    assert parse_unified_diff("plain unparsed text")[0]["lines"][0]["text"] == "plain unparsed text"

    edge = (
        "diff --git a/a.txt b/a.txt\n"
        "--- a/a.txt\n"
        "+++ b/a.txt\n"
        "@@ -1,2 +1,2 @@\n"
        "--- removed starts with two dashes\n"
        "+++ added starts with two pluses\n"
        " context\n"
        "--- a/b.txt\n"
        "+++ b/b.txt\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )
    edge_parsed = parse_unified_diff(edge)
    assert [f["path"] for f in edge_parsed] == ["a.txt", "b.txt"]
    edge_a = edge_parsed[0]["lines"]
    assert any(line["kind"] == "-" and line["old"] == 1 and line["text"] == "-- removed starts with two dashes" for line in edge_a)
    assert any(line["kind"] == "+" and line["new"] == 1 and line["text"] == "++ added starts with two pluses" for line in edge_a)
    assert any(line["kind"] == " " and line["old"] == 2 and line["new"] == 2 for line in edge_a)
    assert any(line["kind"] == "-" and line["old"] == 1 and line["text"] == "old" for line in edge_parsed[1]["lines"])
    assert any(line["kind"] == "+" and line["new"] == 1 and line["text"] == "new" for line in edge_parsed[1]["lines"])

    desk.demo_project()
    desk.set_enabled_checks(CODING, ["test"])
    desk.set_mode(CODING, "build")
    conv = desk.new_conversation(CODING, "Multi diff")
    desk.store.add_change(
        ChangeRef(
            id="chg-multi",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            patch_id="patch-multi",
            diff=multi,
            files=["src/a.js", "src/b.js"],
            status="undone",
            created_at=100.0,
        )
    )
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    window._open_conversation(conv.session_id)
    window._refresh_changes()
    labels = [label.text() for label in window.changes_host.findChildren(QLabel)]
    assert "File: src/a.js" in labels and "File: src/b.js" in labels
    assert any("Undone by Tim's MCP Bridge" in text for text in labels)
    diff_views = window.changes_host.findChildren(QPlainTextEdit)
    assert any("1 | +new line" in view.toPlainText() for view in diff_views)
    assert any("10       | -before" in view.toPlainText() for view in diff_views)
    window.close()


def test_artifacts_rerun_check_is_gated_by_approved_build_check(desk):
    desk.demo_project()
    desk.set_enabled_checks(CODING, ["test"])
    desk.set_mode(CODING, "build")
    conv = desk.new_conversation(CODING, "Rerun check")
    desk.store.add_artifact(
        ArtifactRef(
            id="check-test",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="check_result",
            title="test check — ok (exit 0)",
            content="{}",
            verified=True,
            meta={"operation": "test", "exit_code": 0},
            created_at=100.0,
        )
    )
    desk.store.add_artifact(
        ArtifactRef(
            id="diff-a",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-1",
            kind="diff",
            title="Diff",
            content="",
            verified=False,
            created_at=90.0,
        )
    )
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    window._open_conversation(conv.session_id)
    window._refresh_artifacts()
    check_row = next(i for i in range(window.artifacts_list.count()) if "test check" in window.artifacts_list.item(i).text())
    window.artifacts_list.setCurrentRow(check_row)
    QApplication.processEvents()
    assert window.artifact_rerun_btn.isEnabled() is True
    window.artifact_rerun_btn.click()
    QApplication.processEvents()
    assert window.tabs.currentIndex() == 0
    assert "Run the approved 'test' check" in window.composer.toPlainText()
    assert window.running is False
    assert "Check request placed in the composer" in window.run_status_label.text()

    diff_row = next(i for i in range(window.artifacts_list.count()) if "DIFF" in window.artifacts_list.item(i).text())
    window.artifacts_list.setCurrentRow(diff_row)
    QApplication.processEvents()
    assert window.artifact_rerun_btn.isEnabled() is False

    desk.set_enabled_checks(CODING, [])
    window._refresh_artifacts()
    check_row = next(i for i in range(window.artifacts_list.count()) if "test check" in window.artifacts_list.item(i).text())
    window.artifacts_list.setCurrentRow(check_row)
    QApplication.processEvents()
    assert window.artifact_rerun_btn.isEnabled() is False
    window._ask_rerun_check("test")
    assert "Only an approved Build-mode check" in window.run_status_label.text()
    window.close()


def test_setup_maintenance_diagnostics_updates_and_release_notes(desk, monkeypatch):
    dlg = dialogs_mod.SetupDialog(desk, auto_run=False)
    assert "Clear old activity" in dlg.clear_old_activity_btn.accessibleName()
    assert dlg.storage_days_spin.value() == 30
    assert "redacted diagnostics" in dlg.export_diagnostics_btn.accessibleName()
    assert "environment summary" in dlg.copy_env_btn.accessibleName()
    assert "release notes" in dlg.whats_new_btn.accessibleName()
    assert "newer release" in dlg.check_updates_btn.accessibleName()

    old = time.time() - 40 * 86400
    conv = desk.new_conversation(CODING, "Old cleanup chat")
    desk.store.add_event(
        RunEvent(
            run_id="old-run",
            session_id=conv.session_id,
            workspace=CODING,
            kind="runtime_event",
            summary="old event",
            timestamp=old,
        )
    )
    desk.store.add_artifact(
        ArtifactRef(
            id="old-art",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="old-run",
            kind="final_answer",
            title="old artifact",
            content="old",
            created_at=old,
        )
    )
    desk.store.add_change(
        ChangeRef(
            id="old-change",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="old-run",
            patch_id="old-patch",
            files=["a.js"],
            status="proposed",
            created_at=old,
        )
    )
    monkeypatch.setattr(setup_mod.QMessageBox, "question", lambda *a, **k: setup_mod.QMessageBox.StandardButton.Yes)
    dlg.storage_workspace_combo.setCurrentIndex(dlg.storage_workspace_combo.findData(CODING))
    dlg.storage_days_spin.setValue(30)
    dlg._clear_old_activity()
    assert "Cleared 1 event(s), 1 artifact(s), and 1 change record(s)" in dlg.maintenance_status.text()
    assert desk.store.list_artifacts(CODING) == []
    assert desk.store.list_changes(CODING) == []

    dlg._export_diagnostics()
    exported = list((desk.paths.exports_dir / "diagnostics").glob("*"))
    assert exported and "Diagnostics saved" in dlg.diagnostics_status.text()
    dlg._copy_environment_summary()
    assert "Environment summary copied" in dlg.diagnostics_status.text()
    assert "Agent Desk" in QApplication.clipboard().text()

    dlg._after_update_check(
        {
            "ok": True,
            "current": "0.2.0",
            "latest": "0.3.0",
            "update_available": True,
            "url": "https://example.test/releases/v0.3.0",
            "name": "v0.3.0",
            "notes": "New things",
        }
    )
    assert "Update available: 0.3.0" in dlg.update_status.text()
    assert dlg.open_update_btn.isEnabled() is True
    dlg._after_update_check({"ok": True, "current": "0.2.0", "latest": "0.2.0", "update_available": False})
    assert "Up to date" in dlg.update_status.text()
    assert dlg.open_update_btn.isEnabled() is False
    dlg._after_update_check({"ok": False, "current": "0.2.0", "error": "network down"})
    assert "Update check failed: network down" in dlg.update_status.text()
    dlg._update_error("timeout")
    assert "Update check failed: timeout" in dlg.update_status.text()
    assert dlg.check_updates_btn.isEnabled() is True

    monkeypatch.setattr(
        setup_mod,
        "_spawn",
        lambda dialog, fn, on_ok, on_err=None: on_ok(fn()),
    )
    monkeypatch.setattr(
        desk,
        "check_for_update",
        lambda: {"ok": True, "current": "0.2.0", "latest": "0.4.0", "update_available": True, "url": "https://example.test/v0.4.0"},
    )
    dlg._check_updates()
    assert "Update available: 0.4.0" in dlg.update_status.text()
    assert dlg.check_updates_btn.isEnabled() is True

    opened = []

    class FakeReleaseDialog:
        def __init__(self, version, parent=None):
            opened.append(version)

        def exec(self):
            return 0

    monkeypatch.setattr(setup_mod, "ReleaseNotesDialog", FakeReleaseDialog)
    dlg._open_release_notes()
    assert opened == ["0.3.0"]
    dlg.close()


def test_permissions_dialog_lists_revokes_and_exports(desk, monkeypatch):
    perm = desk.store.add_tool_permission(CODING, "ide_read_file", "session", "sess-1234567890")
    desk.store.create_approval(
        ApprovalRequest(
            id="a-perm-1",
            run_id="run-1",
            session_id="sess-1234567890",
            workspace=CODING,
            tool="ide_read_file",
            status="approved",
            decision="session",
            created_at=100.0,
            decided_at=101.0,
        )
    )
    dlg = dialogs_mod.PermissionsDialog(desk, CODING)
    labels = [label.text() for label in dlg.findChildren(QLabel)]
    assert any("ide_read_file" in text and "session" in text and "sess-1234567890"[-10:] in text for text in labels)
    buttons = [b for b in dlg.findChildren(QPushButton) if b.text() == "Revoke"]
    assert len(buttons) == 1
    assert "Revoke permission for ide_read_file" in buttons[0].accessibleName()
    assert dlg.history_list.count() == 1 and "ide_read_file" in dlg.history_list.item(0).text()

    buttons[0].click()
    QApplication.processEvents()
    assert desk.list_tool_permissions(CODING) == []
    assert "Permission revoked" in dlg.status_label.text()
    assert any("No saved tool permissions" in label.text() for label in dlg.findChildren(QLabel))

    infos = []
    monkeypatch.setattr(dialogs_mod.permissions.QMessageBox, "information", lambda *a, **k: infos.append(a))
    dlg._export_history()
    files = list((desk.paths.exports_dir / "approvals").glob("*.md"))
    assert files and len(infos) == 1
    assert "Approval history exported to:" in dlg.status_label.text()
    dlg.close()
    assert perm["id"] > 0


def test_shortcuts_accessibility_and_focus_styles(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    assert window.shortcut_new.key().toString() == "Ctrl+N"
    assert window.shortcut_search.key().toString() == "Ctrl+F"
    assert window.shortcut_shortcuts.key().toString() == "F1"
    assert window.shortcut_setup.key().toString() == "Ctrl+,"
    assert [sc.key().toString() for sc in window.tab_shortcuts] == ["Ctrl+1", "Ctrl+2", "Ctrl+3", "Ctrl+4", "Ctrl+5"]
    window._focus_conversation_search()
    QApplication.processEvents()
    assert window.conv_search.hasFocus() is True or QApplication.focusWidget() is window.conv_search
    window.shortcut_search.activated.emit()
    QApplication.processEvents()
    assert QApplication.focusWidget() is window.conv_search or window.conv_search.hasFocus()

    for widget in (
        window.ws_buttons[PERSONAL],
        window.ws_buttons[CODING],
        window.new_conv_btn,
        window.conv_search,
        window.show_archived_chk,
        window.tool_buttons["Setup & live checks"],
        window.tool_buttons["Approvals & permissions"],
        window.mode_buttons["build"],
        window.provider_combo,
        window.model_combo,
        window.test_provider_btn,
        window.refresh_models_btn,
        window.tabs,
        window.composer,
        window.send_btn,
        window.stop_btn,
        window.artifact_rerun_btn,
        window.shortcuts_btn,
    ):
        assert widget.accessibleName().strip() != "", widget
    assert "Ctrl+1" in window.tabs.tabToolTip(0) and "Ctrl+4" in window.tabs.tabToolTip(3)
    assert ":focus" in QSS
    keys = {key for key, _desc in SHORTCUTS}
    assert {"Ctrl+N", "Ctrl+F", "F1", "Ctrl+,", "Enter", "Shift+Enter"} <= keys
    dlg = ShortcutsDialog(parent=window)
    texts = [label.text() for label in dlg.findChildren(QLabel)]
    assert any("Ctrl+N" in text for text in texts) and any("F1" in text for text in texts)
    dlg.close()

    opened = []

    class FakePermissionsDialog:
        def __init__(self, service, workspace, parent=None):
            opened.append((service, workspace))

        def exec(self):
            return 0

    monkeypatch.setattr(main_window_mod, "PermissionsDialog", FakePermissionsDialog)
    window._request_workspace(CODING)
    window._open_permissions()
    assert opened and opened[0][1] == CODING
    window.close()


def test_release_notes_dialog_and_startup_whats_new(desk, monkeypatch):
    dlg = ReleaseNotesDialog("0.2.0")
    text = dlg.notes_view.toPlainText()
    assert "0.2.0" in text
    assert "Recovered interrupted runs" in text or "recovery" in text.lower() or notes_for("0.2.0").splitlines()[0] in text
    assert "Run recovery" in notes_for("0.2.0") or "recovery" in notes_for("0.2.0").lower()
    dlg.close()

    assert hasattr(dialogs_mod, "PermissionsDialog")
    assert hasattr(dialogs_mod, "ShortcutsDialog")
    assert hasattr(dialogs_mod, "ReleaseNotesDialog")

    window = MainWindow(desk, auto_start=False)
    shown = []

    class FakeDialog:
        def __init__(self, version, parent=None):
            shown.append(version)

        def show(self):
            pass

    monkeypatch.setattr(main_window_mod, "ReleaseNotesDialog", FakeDialog)
    desk.settings.set("last_seen_version", "0.1.0")
    window._maybe_show_whats_new()
    assert shown == []  # auto_start=False stays quiet
    window._auto_start = True
    window._maybe_show_whats_new()
    assert shown == [desk.current_version()]
    assert desk.settings.get("last_seen_version") == desk.current_version()
    window._maybe_show_whats_new()
    assert shown == [desk.current_version()]
    window.close()
