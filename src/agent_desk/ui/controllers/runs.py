"""Run lifecycle, approvals, cancellation, and result formatting controller."""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication

from ...contracts import ApprovalRequest, RunEvent
from ..dialogs.approval import ApprovalDialog
from ..theme import PALETTE


class RunWorker(QThread):
    """Runs one real Hermes run on a background thread and relays events."""

    event: Any = Signal(object)  # type: ignore[assignment]
    delta = Signal(str)
    approval = Signal(object)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, service: Any, workspace: str, session_id: str, text: str, parent: Any = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.session_id = session_id
        self.text = text

    def run(self) -> None:  # noqa: D401
        try:
            result = self.service.start_run(
                self.workspace,
                self.session_id,
                self.text,
                on_event=self.event.emit,
                on_delta=self.delta.emit,
                approval_precheck=self.approval.emit,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced in the conversation
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.done.emit(result or {})


def format_run_output(run: dict[str, Any]) -> str:
    status = str(run.get("status") or "unknown")
    output = str(run.get("output") or "")
    if output:
        return output
    if status == "completed":
        return "Hermes completed the run but returned no final text."
    if status == "cancelled":
        return "The run was cancelled."
    if status == "failed":
        return f"The run failed: {run.get('error') or 'Hermes reported a failure.'}"
    return f"The run ended with status '{status}'." + (f" {run.get('error')}" if run.get("error") else "")


def format_run_meta(run: dict[str, Any]) -> str:
    status = str(run.get("status") or "unknown")
    latency = run.get("latency_ms") or 0
    model = str(run.get("served_model") or run.get("model") or "")
    meta_bits = [status]
    if model:
        meta_bits.append(model)
    if latency:
        meta_bits.append(f"{latency / 1000:.1f}s")
    return " · ".join(meta_bits)


class RunController(QObject):
    """Owns the active run state machine, approvals, and stop handling."""

    def __init__(self, service: Any, parent: Any = None):
        super().__init__(parent)
        self.service = service
        self.running = False
        self._run_worker: RunWorker | None = None
        self._active_run_id: str | None = None
        self._stop_requested = False
        self._live_text = ""
        self._live_bubble: Any | None = None
        self._approval_dialogs: dict[str, Any] = {}
        self._ui: Any | None = None

    def start(self, ui: Any, workspace: str, session_id: str, text: str) -> RunWorker:
        self._ui = ui
        self._live_text = ""
        self._stop_requested = False
        self._active_run_id = None
        ui.composer.clear()
        ui._append_message_bubble("user", text, time.strftime("%H:%M"))
        self._live_bubble = ui._append_message_bubble("assistant", "Hermes is starting a real run…", "", streaming=True)
        self.running = True
        ui._set_running_ui(True)
        ui.pending_banner.setVisible(False)
        ui.inspector_live.set_state("running", "RUNNING")
        ui.run_status_label.setText(f"Starting run in {workspace.title()}…")
        ui._refresh_conversations()
        ui._refresh_inspector()
        worker = RunWorker(self.service, workspace, session_id, text, ui)
        self._run_worker = worker
        worker.event.connect(self._handle_event)
        worker.delta.connect(self._handle_delta)
        worker.approval.connect(self._handle_approval)
        worker.done.connect(self._handle_done)
        worker.failed.connect(self._handle_failed)
        worker.start()
        return worker

    @Slot(object)
    def _handle_event(self, ev: RunEvent) -> None:
        if self._ui is not None:
            self.on_event(self._ui, ev)

    @Slot(str)
    def _handle_delta(self, delta: str) -> None:
        if self._ui is not None:
            self.on_delta(self._ui, delta)

    @Slot(object)
    def _handle_approval(self, req: ApprovalRequest) -> None:
        if self._ui is not None:
            self.on_approval_request(self._ui, req)

    @Slot(dict)
    def _handle_done(self, run: dict[str, Any]) -> None:
        if self._ui is not None:
            self.on_run_done(self._ui, run)

    @Slot(str)
    def _handle_failed(self, message: str) -> None:
        if self._ui is not None:
            self.on_run_failed(self._ui, message)

    def on_event(self, ui: Any, ev: RunEvent) -> None:
        if ev.run_id and not str(ev.run_id).startswith("local-"):
            if self._active_run_id is None:
                self._active_run_id = ev.run_id
                if self._stop_requested:
                    self.request_stop_remote(ui)
        if self._live_bubble is not None and ev.kind == "approval_pending":
            self._live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
        elif self._live_bubble is not None and ev.kind in ("running", "tool_proposed"):
            if not self._live_text:
                self._live_bubble.set_streaming(ev.summary or "Hermes is working…")
        if ui.tabs.currentIndex() == 1:
            ui._refresh_timeline()

    def on_delta(self, ui: Any, delta: str) -> None:
        self._live_text += delta
        if self._live_bubble is not None:
            self._live_bubble.append_delta(delta)
            ui._scroll_to_bottom_deferred()

    def _show_approval_dialog(self, ui: Any, req: ApprovalRequest) -> None:
        dlg = ApprovalDialog(self.service, req, parent=ui)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self._approval_dialogs[req.id] = dlg
        dlg.finished.connect(lambda _result, d=dlg, aid=req.id: self.approval_closed(ui, aid))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        ui.pending_banner.setText(
            f"Approval needed: {req.tool} — review the exact action in the dialog. Run {str(req.run_id)[-8:]} is waiting."
        )
        ui.pending_banner.setVisible(True)
        QApplication.alert(ui)
        if self._live_bubble is not None:
            self._live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
        ui.run_status_label.setText(f"Waiting for approval: {req.tool}")
        ui._refresh_inspector()

    def on_approval_request(self, ui: Any, req: ApprovalRequest) -> None:
        self._ui = ui
        permission: dict[str, Any] | None = None
        try:
            permission = self.service.find_tool_permission(req.workspace, req.tool, req.session_id)
        except Exception:  # noqa: BLE001 - policy lookup must not block the dialog
            permission = None
        if permission:
            self._auto_approve(ui, req, permission)
            return
        self._show_approval_dialog(ui, req)

    def _auto_approve(self, ui: Any, req: ApprovalRequest, permission: dict[str, Any]) -> None:
        scope = str(permission.get("scope") or "saved")
        ui.pending_banner.setVisible(False)
        ui.run_status_label.setText(f"Auto-approved {req.tool} by saved {scope} tool permission.")
        if self._live_bubble is not None:
            self._live_bubble.set_streaming(f"Auto-approved {req.tool} by a saved tool permission. Hermes is continuing…")
        ui._refresh_inspector()

        def ok(_res: Any) -> None:
            ui.run_status_label.setText(f"Auto-approved {req.tool}. Hermes is continuing the run…")
            ui._refresh_inspector()
            ui._refresh_timeline()

        def err(message: str) -> None:
            if self._stop_requested or not ui.running:
                return
            ui.run_status_label.setText(f"Auto-approval failed for {req.tool}: {message}. Showing the approval dialog.")
            self._show_approval_dialog(ui, req)

        ui._run_async(
            lambda: self.service.decide_approval(req.id, "once", why="Auto-approved by saved tool permission."),
            ok,
            err,
        )

    def approval_closed(self, ui: Any, approval_id: str) -> None:
        dlg = self._approval_dialogs.pop(approval_id, None)
        if dlg is not None:
            dlg.deleteLater()
        pending = [d for d in self._approval_dialogs.values() if d.isVisible()]
        if not pending:
            ui.pending_banner.setVisible(False)
        if self.running:
            ui.run_status_label.setText("Run continues after your decision…")
            if self._live_bubble is not None:
                self._live_bubble.set_streaming("Hermes is continuing the run…")
        ui._refresh_inspector()

    def stop(self, ui: Any) -> None:
        if not self.running:
            return
        self._stop_requested = True
        ui.stop_btn.setEnabled(False)
        ui.stop_btn.setText("Stopping…")
        ui.run_status_label.setText("Stop requested. Waiting for Hermes to cancel the run…")
        for dlg in list(self._approval_dialogs.values()):
            dlg.run_over()
        self._approval_dialogs.clear()
        ui.pending_banner.setVisible(False)
        if self._active_run_id:
            self.request_stop_remote(ui)

    def request_stop_remote(self, ui: Any) -> None:
        run_id = self._active_run_id
        if not run_id:
            return
        workspace = ui.workspace
        ui._run_async(
            lambda: self.service.stop_run(run_id, workspace),
            lambda _res: ui.run_status_label.setText("Hermes is cancelling the run. Pending approvals were denied."),
            lambda message: ui.run_status_label.setText(f"Stop request problem: {message}"),
        )

    def on_run_done(self, ui: Any, run: dict[str, Any]) -> None:
        self._ui = ui
        status = str(run.get("status") or "unknown")
        output = format_run_output(run)
        if self._live_bubble is not None:
            self._live_bubble.setObjectName("card" if status in ("failed", "cancelled", "unknown") else "cardRaised")
            self._live_bubble.finish(output, format_run_meta(run))
            if status in ("failed", "cancelled", "unknown"):
                self._live_bubble.role_label.setText(f"HERMES · {status.upper()}")
                self._live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self.finalize(ui, status, run)

    def on_run_failed(self, ui: Any, message: str) -> None:
        self._ui = ui
        if self._live_bubble is not None:
            self._live_bubble.finish(f"Agent Desk could not complete the run.\n\n{message}", "client error")
            self._live_bubble.role_label.setText("AGENT DESK · ERROR")
            self._live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self.finalize(ui, "failed", {"status": "failed", "error": message})

    def finalize(self, ui: Any, status: str, run: dict[str, Any]) -> None:
        self.running = False
        self._live_bubble = None
        self._live_text = ""
        self._run_worker = None
        self._active_run_id = None
        self._stop_requested = False
        ui._set_running_ui(False)
        ui.pending_banner.setVisible(False)
        ui.run_status_label.setText(
            {
                "completed": "Run completed by Hermes. Artifacts and timeline are refreshed.",
                "cancelled": "Run cancelled. No further tool calls will run.",
                "failed": f"Run failed: {run.get('error') or 'Hermes reported a failure.'}",
            }.get(status, f"Run ended: {status}.")
            + " Press New for a fresh conversation."
        )
        for dlg in list(self._approval_dialogs.values()):
            dlg.run_over()
        self._approval_dialogs.clear()
        ui._loaded_messages_for = None
        ui._render_conversation()
        ui._refresh_conversations()
        ui._refresh_inspector()
        ui._refresh_timeline()
        ui._refresh_changes()
        ui._refresh_artifacts()
        ui.composer.setFocus()

    def shutdown_for_close(self, ui: Any) -> None:
        for dlg in list(self._approval_dialogs.values()):
            dlg.run_over()
        self._approval_dialogs.clear()
        if self._active_run_id:
            try:
                self.service.stop_run(self._active_run_id, ui.workspace)
            except Exception:  # noqa: BLE001
                pass
        if self._run_worker is not None:
            self._run_worker.wait(3000)
