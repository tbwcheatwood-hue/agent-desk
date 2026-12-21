from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import agent_desk.ui.controllers.runs as run_mod  # noqa: E402
from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest, RunEvent  # noqa: E402
from agent_desk.ui.controllers import (  # noqa: E402
    HandoffController,
    ProviderController,
    RunController,
    artifact_export_markdown,
    export_artifact,
    format_run_meta,
    format_run_output,
)
from agent_desk.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _qapp():
    return QApplication.instance() or QApplication([])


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


class _FakeWorker(QObject):
    instances: list["_FakeWorker"] = []

    def __init__(self, service, workspace, session_id, text, parent=None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.session_id = session_id
        self.text = text
        self.event = _FakeSignal()
        self.delta = _FakeSignal()
        self.approval = _FakeSignal()
        self.done = _FakeSignal()
        self.failed = _FakeSignal()
        self.started = False
        self.waited = 0
        _FakeWorker.instances.append(self)

    def start(self):
        self.started = True

    def wait(self, _timeout):
        self.waited += 1
        return True


def test_format_helpers_and_run_controller_start_event_delta_stop(desk, monkeypatch):
    assert format_run_output({"status": "completed", "output": ""}) == "Hermes completed the run but returned no final text."
    assert format_run_output({"status": "failed", "error": "boom"}) == "The run failed: boom"
    assert format_run_output({"status": "cancelled"}) == "The run was cancelled."
    assert format_run_output({"status": "unknown", "error": "lost"}) == "The run ended with status 'unknown'. lost"
    assert format_run_meta({"status": "completed", "model": "qwen", "latency_ms": 1500}) == "completed · qwen · 1.5s"

    _FakeWorker.instances.clear()
    monkeypatch.setattr(run_mod, "RunWorker", _FakeWorker)
    window = MainWindow(desk, auto_start=False)
    window.show()
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    stopped = []

    def fake_stop(run_id, workspace=None):
        stopped.append((run_id, workspace))
        return {"ok": True}

    monkeypatch.setattr(desk, "stop_run", fake_stop)
    conv = desk.new_conversation(PERSONAL, "Run controller")
    controller = window.run_controller
    worker = controller.start(window, PERSONAL, conv.session_id, "hello")
    assert isinstance(worker, _FakeWorker) and worker.started is True
    assert window.running is True
    assert window.composer.toPlainText() == ""
    assert window._live_bubble is not None
    assert window.stop_btn.isVisible() is True

    controller.on_event(
        window, RunEvent(run_id="run-9", session_id=conv.session_id, workspace=PERSONAL, kind="running", summary="Hermes is working")
    )
    assert window._active_run_id == "run-9"
    controller.on_delta(window, "partial ")
    controller.on_delta(window, "text")
    assert controller._live_text == "partial text"
    assert "partial text" in window._live_bubble.text_label.text()

    controller.stop(window)
    assert stopped == [("run-9", PERSONAL)]
    assert controller._stop_requested is True
    assert window.stop_btn.text() == "Stopping…"

    controller.finalize(window, "completed", {"status": "completed", "output": "done", "model": "qwen"})
    assert window.running is False
    assert controller._active_run_id is None
    assert "Run completed by Hermes" in window.run_status_label.text()
    window.close()


def test_run_controller_approval_auto_and_dialog_fallback(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    controller: RunController = window.run_controller
    decisions = []

    def fake_decide(approval_id, choice, *, why=""):
        decisions.append((approval_id, choice, why))
        return None

    monkeypatch.setattr(desk, "decide_approval", fake_decide)
    req = ApprovalRequest(
        id="run-1:p1",
        run_id="run-1",
        session_id="s1",
        workspace=CODING,
        tool="ide_read_file",
        action="read file",
        choices=["once", "session", "always", "deny"],
    )
    monkeypatch.setattr(desk, "find_tool_permission", lambda workspace, tool, session_id="": {"id": 1, "scope": "always"})
    controller.running = True
    controller.on_approval_request(window, req)
    assert decisions == [("run-1:p1", "once", "Auto-approved by saved tool permission.")]
    assert "Auto-approved" in window.run_status_label.text()
    assert controller._approval_dialogs == {}

    shown = []

    class FakeDialog:
        def __init__(self, service, request, parent=None):
            self.request = request
            self.finished = SimpleNamespace(connect=lambda slot: None)
            shown.append(self)

        def setAttribute(self, *args):
            pass

        def show(self):
            pass

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def deleteLater(self):
            pass

        def isVisible(self):
            return True

        def run_over(self):
            pass

    monkeypatch.setattr(desk, "find_tool_permission", lambda workspace, tool, session_id="": None)
    monkeypatch.setattr(run_mod, "ApprovalDialog", FakeDialog)
    controller.on_approval_request(window, req)
    assert len(shown) == 1
    assert req.id in controller._approval_dialogs
    assert window.pending_banner.isVisible() is True
    assert "Waiting for approval" in window.run_status_label.text()
    controller._approval_dialogs.clear()
    controller.running = False
    window.close()


def test_run_controller_failure_and_close_shutdown(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    controller: RunController = window.run_controller
    controller.running = True
    controller._active_run_id = "run-close"
    controller.on_run_failed(window, "client exploded")
    assert window.running is False
    assert "Run failed" in window.run_status_label.text() or "Run ended" in window.run_status_label.text()

    closed = []

    class FakeDialog:
        def run_over(self):
            closed.append(True)

    controller._approval_dialogs = {"a": FakeDialog()}
    worker = SimpleNamespace(waited=0, wait=lambda timeout: setattr(worker, "waited", 1))
    controller._run_worker = worker  # type: ignore[assignment]
    controller._active_run_id = "run-close-2"
    stopped = []
    monkeypatch.setattr(desk, "stop_run", lambda run_id, workspace=None: stopped.append((run_id, workspace)))
    controller.shutdown_for_close(window)
    assert closed == [True]
    assert stopped == [("run-close-2", PERSONAL)]
    assert worker.waited == 1
    controller._approval_dialogs = {}
    controller._run_worker = None
    controller._active_run_id = None
    window.close()


def test_provider_controller_load_change_test_refresh(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    controller: ProviderController = window._provider_controller
    controller.load(PERSONAL)
    assert window.provider_combo.currentData() == desk.settings.provider(PERSONAL)
    controller.model_changed(PERSONAL, "custom-model")
    assert desk.settings.model(PERSONAL) == "custom-model"
    assert "custom-model" in window.run_status_label.text()
    controller.refresh_inspector = lambda: None
    controller.set_status = lambda text: window.run_status_label.setText(text)
    calls = []
    monkeypatch.setattr(
        desk,
        "check_provider",
        lambda ws, pid, model, completion=True: (
            calls.append(("test", ws, pid, model, completion))
            or SimpleNamespace(live=True, completion_ok=True, detail="Live completion passed")
        ),
    )
    monkeypatch.setattr(
        desk,
        "refresh_provider_route",
        lambda ws, pid: calls.append(("refresh", ws, pid)) or SimpleNamespace(models=["m1", "m2"], detail="Live: 2 models"),
    )
    controller.test_selected(PERSONAL, _immediate_async, lambda busy: setattr(window, "_provider_busy", busy))
    assert calls[0][0] == "test" and window._provider_busy is False
    assert "test passed" in window.run_status_label.text()
    controller.refresh_selected(PERSONAL, _immediate_async, lambda busy: setattr(window, "_provider_busy", busy))
    assert calls[1][0] == "refresh"
    assert "2 model(s)" in window.run_status_label.text()
    assert window.test_provider_btn.isEnabled() is True
    window.close()


def test_run_controller_with_fake_service_permission_lookup(desk, monkeypatch):
    window = MainWindow(desk, auto_start=False)
    window.show()
    window._request_workspace(CODING)
    monkeypatch.setattr(window, "_run_async", _immediate_async)
    controller: RunController = window.run_controller

    class FakeService:
        def __init__(self):
            self.grant = {"id": 1, "scope": "always"}
            self.decisions = []

        def find_tool_permission(self, workspace, tool, session_id=""):
            return self.grant

        def decide_approval(self, approval_id, choice, *, why=""):
            self.decisions.append((approval_id, choice, why))
            return None

    fake = FakeService()
    controller.service = fake
    read_req = ApprovalRequest(
        id="run-fake:p1",
        run_id="run-fake",
        session_id="s-fake",
        workspace=CODING,
        tool="ide_read_file",
        action="read file",
        choices=["once", "always", "deny"],
    )
    controller.running = True
    controller.on_approval_request(window, read_req)
    assert fake.decisions == [("run-fake:p1", "once", "Auto-approved by saved tool permission.")]
    assert controller._approval_dialogs == {}

    shown = []

    class FakeDialog:
        def __init__(self, service, request, parent=None):
            self.finished = SimpleNamespace(connect=lambda slot: None)
            shown.append(request)

        def setAttribute(self, *args):
            pass

        def show(self):
            pass

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def deleteLater(self):
            pass

        def isVisible(self):
            return True

    monkeypatch.setattr(run_mod, "ApprovalDialog", FakeDialog)
    # Write and check tools MUST NEVER be auto-approved even when a standing grant exists.
    for guarded_tool in ("build_run", "ide_patch_apply"):
        guarded_req = ApprovalRequest(
            id=f"run-fake:{guarded_tool}",
            run_id="run-fake",
            session_id="s-fake",
            workspace=CODING,
            tool=guarded_tool,
            action="guarded action",
            choices=["once", "deny"],
        )
        controller.on_approval_request(window, guarded_req)
        assert shown[-1] is guarded_req
    assert len(fake.decisions) == 1

    fake.grant = None
    controller.on_approval_request(window, read_req)
    assert shown[-1] is read_req
    controller._approval_dialogs.clear()
    controller.running = False
    window.close()


def test_export_and_handoff_controllers(desk, tmp_path):
    artifact = {
        "id": "check-123",
        "workspace": CODING,
        "kind": "check_result",
        "title": "test check — ok",
        "verified": True,
        "run_id": "run-1",
        "created_at": 100.0,
        "path": "/tmp/out.txt",
        "content": '{"outcome": "ok"}',
    }
    markdown = artifact_export_markdown(artifact)
    assert "# test check — ok" in markdown and "verified: yes" in markdown and '{"outcome": "ok"}' in markdown
    target = export_artifact(artifact, tmp_path / "exports")
    assert target.parent == tmp_path / "exports" / "artifacts"
    assert target.name == "check_result-check-123.md"
    assert target.read_text(encoding="utf-8") == markdown

    assert HandoffController.target_for(PERSONAL) == CODING
    assert HandoffController.target_for(CODING) == PERSONAL
    assert "active run" in (HandoffController.block_reason(True, "s1") or "")
    assert "conversation" in (HandoffController.block_reason(False, None) or "")
    assert HandoffController.block_reason(False, "s1") is None
    sessions: dict[str, str | None] = {PERSONAL: "p1", CODING: None}
    handoff = SimpleNamespace(target_conversation_id="desk-coding-1234567890")
    HandoffController.register_target(sessions, CODING, handoff)
    assert sessions[CODING] == handoff.target_conversation_id
    assert "desk-coding" not in HandoffController.status_message(CODING, handoff) or "Coding" in HandoffController.status_message(
        CODING, handoff
    )
