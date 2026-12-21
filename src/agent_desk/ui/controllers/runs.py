"""Per-workspace run lifecycle, reattachment, approvals, cancellation, and walk-away controller."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication

from ...contracts import CODING, PERSONAL, ApprovalRequest, RunEvent
from ...services.common import CHECK_BRIDGE_TOOLS, READ_ONLY_BRIDGE_TOOLS, WRITE_BRIDGE_TOOLS, _strip_mcp_prefix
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


class ReattachWorker(QThread):
    """Reattaches to an active Hermes run on a background thread without resubmitting."""

    event: Any = Signal(object)  # type: ignore[assignment]
    delta = Signal(str)
    approval = Signal(object)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, service: Any, run_id: str, parent: Any = None):
        super().__init__(parent)
        self.service = service
        self.run_id = run_id

    def run(self) -> None:  # noqa: D401
        try:
            result = self.service.attach_run(
                self.run_id,
                on_event=self.event.emit,
                on_delta=self.delta.emit,
                approval_precheck=self.approval.emit,
            )
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.done.emit(result or {})


@dataclass
class WorkspaceRunSlot:
    """Isolated runtime state for a single workspace (Personal or Coding)."""

    workspace: str
    running: bool = False
    worker: Any | None = None
    active_run_id: str | None = None
    session_id: str | None = None
    stop_requested: bool = False
    live_text: str = ""
    live_bubble: Any | None = None
    approval_dialogs: dict[str, Any] = field(default_factory=dict)
    status_text: str = ""
    run_state: str = "idle"
    reattaching: bool = False


class _WorkspaceSignalRelay(QObject):
    """QObject living on the UI thread so worker QThread signals queue safely per workspace."""

    def __init__(self, controller: RunController, workspace: str, parent: QObject | None = None):
        super().__init__(parent)
        self._controller = controller
        self._workspace = workspace

    @Slot(object)
    def handle_event(self, ev: RunEvent) -> None:
        self._controller._handle_event_for(self._workspace, ev)

    @Slot(str)
    def handle_delta(self, delta: str) -> None:
        self._controller._handle_delta_for(self._workspace, delta)

    @Slot(object)
    def handle_approval(self, req: ApprovalRequest) -> None:
        self._controller._handle_approval_for(self._workspace, req)

    @Slot(dict)
    def handle_done(self, run: dict[str, Any]) -> None:
        self._controller._handle_done_for(self._workspace, run)

    @Slot(str)
    def handle_failed(self, message: str) -> None:
        self._controller._handle_failed_for(self._workspace, message)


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
    """Owns per-workspace run state machines, approvals, reattachment, and stop handling."""

    def __init__(self, service: Any, parent: Any = None):
        super().__init__(parent)
        self.service = service
        self._slots: dict[str, WorkspaceRunSlot] = {
            PERSONAL: WorkspaceRunSlot(PERSONAL),
            CODING: WorkspaceRunSlot(CODING),
        }
        self._relays: dict[str, _WorkspaceSignalRelay] = {
            PERSONAL: _WorkspaceSignalRelay(self, PERSONAL, self),
            CODING: _WorkspaceSignalRelay(self, CODING, self),
        }
        self._current_workspace: str = PERSONAL
        self._ui: Any | None = None

    # -- slot management & backwards-compatible properties ------------------------
    def slot(self, workspace: str) -> WorkspaceRunSlot:
        if workspace not in self._slots:
            self._slots[workspace] = WorkspaceRunSlot(workspace)
            self._relays[workspace] = _WorkspaceSignalRelay(self, workspace, self)
        return self._slots[workspace]

    def _relay(self, workspace: str) -> _WorkspaceSignalRelay:
        self.slot(workspace)
        return self._relays[workspace]

    def set_current_workspace(self, workspace: str) -> None:
        self.slot(workspace)
        self._current_workspace = workspace

    def any_running(self) -> bool:
        return any(s.running for s in self._slots.values())

    def active_workspaces(self) -> list[str]:
        return [ws for ws, s in self._slots.items() if s.running]

    def is_running(self, workspace: str) -> bool:
        return self.slot(workspace).running

    def active_run_id(self, workspace: str) -> str | None:
        return self.slot(workspace).active_run_id

    def status_for(self, workspace: str) -> tuple[str, str]:
        s = self.slot(workspace)
        return s.run_state, s.status_text

    @property
    def running(self) -> bool:
        return self.slot(self._current_workspace).running

    @running.setter
    def running(self, value: bool) -> None:
        s = self.slot(self._current_workspace)
        s.running = value
        if value and s.run_state == "idle":
            s.run_state = "running"
        elif not value and s.run_state in ("running", "reconnecting", "waiting_for_approval", "stop_requested"):
            s.run_state = "idle"

    @property
    def _run_worker(self) -> Any | None:
        return self.slot(self._current_workspace).worker

    @_run_worker.setter
    def _run_worker(self, value: Any | None) -> None:
        self.slot(self._current_workspace).worker = value

    @property
    def _active_run_id(self) -> str | None:
        return self.slot(self._current_workspace).active_run_id

    @_active_run_id.setter
    def _active_run_id(self, value: str | None) -> None:
        self.slot(self._current_workspace).active_run_id = value

    @property
    def _stop_requested(self) -> bool:
        return self.slot(self._current_workspace).stop_requested

    @_stop_requested.setter
    def _stop_requested(self, value: bool) -> None:
        self.slot(self._current_workspace).stop_requested = value

    @property
    def _live_text(self) -> str:
        return self.slot(self._current_workspace).live_text

    @_live_text.setter
    def _live_text(self, value: str) -> None:
        self.slot(self._current_workspace).live_text = value

    @property
    def _live_bubble(self) -> Any | None:
        return self.slot(self._current_workspace).live_bubble

    @_live_bubble.setter
    def _live_bubble(self, value: Any | None) -> None:
        self.slot(self._current_workspace).live_bubble = value

    @property
    def _approval_dialogs(self) -> dict[str, Any]:
        return self.slot(self._current_workspace).approval_dialogs

    @_approval_dialogs.setter
    def _approval_dialogs(self, value: dict[str, Any]) -> None:
        self.slot(self._current_workspace).approval_dialogs = value

    # -- helpers ------------------------------------------------------------------
    @staticmethod
    def _refresh_strip(ui: Any) -> None:
        fn = getattr(ui, "_refresh_status_strip", None)
        if callable(fn):
            fn()

    @staticmethod
    def _refresh_deck_if_open(ui: Any) -> None:
        if hasattr(ui, "tabs") and ui.tabs.currentIndex() == 4:
            fn = getattr(ui, "_refresh_run_deck", None)
            if callable(fn):
                fn()

    # -- run start / reattach -----------------------------------------------------
    def start(self, ui: Any, workspace: str, session_id: str, text: str) -> RunWorker:
        self._ui = ui
        s = self.slot(workspace)
        s.live_text = ""
        s.stop_requested = False
        s.active_run_id = None
        s.session_id = session_id
        s.running = True
        s.reattaching = False
        s.run_state = "running"
        s.status_text = f"Starting run in {workspace.title()}…"
        if ui.workspace == workspace:
            ui.composer.clear()
            ui._append_message_bubble("user", text, time.strftime("%H:%M"))
            s.live_bubble = ui._append_message_bubble("assistant", "Hermes is starting a real run…", "", streaming=True)
            ui._set_running_ui(True)
            ui.pending_banner.setVisible(False)
            ui.inspector_live.set_state("running", "RUNNING")
            ui.run_status_label.setText(s.status_text)
            ui._refresh_conversations()
            ui._refresh_inspector()
            self._refresh_deck_if_open(ui)
        self._refresh_strip(ui)
        worker = RunWorker(self.service, workspace, session_id, text, ui)
        s.worker = worker
        relay = self._relay(workspace)
        worker.event.connect(relay.handle_event)
        worker.delta.connect(relay.handle_delta)
        worker.approval.connect(relay.handle_approval)
        worker.done.connect(relay.handle_done)
        worker.failed.connect(relay.handle_failed)
        worker.start()
        return worker

    def reattach(self, ui: Any, workspace: str, session_id: str, run_id: str) -> ReattachWorker:
        self._ui = ui
        s = self.slot(workspace)
        s.running = True
        s.active_run_id = run_id
        s.session_id = session_id
        s.stop_requested = False
        s.live_text = ""
        s.run_state = "reconnecting"
        s.reattaching = True
        s.status_text = f"Reconnecting to run {run_id[-12:]}…"
        if ui.workspace == workspace:
            ui._set_running_ui(True)
            ui.inspector_live.set_state("reconnecting", "RECONNECTING")
            ui.run_status_label.setText(s.status_text)
            ui._refresh_inspector()
            self._refresh_deck_if_open(ui)
        self._refresh_strip(ui)
        worker = ReattachWorker(self.service, run_id, ui)
        s.worker = worker
        relay = self._relay(workspace)
        worker.event.connect(relay.handle_event)
        worker.delta.connect(relay.handle_delta)
        worker.approval.connect(relay.handle_approval)
        worker.done.connect(relay.handle_done)
        worker.failed.connect(relay.handle_failed)
        worker.start()
        return worker

    # -- signal dispatch ----------------------------------------------------------
    def _handle_event_for(self, workspace: str, ev: RunEvent) -> None:
        if self._ui is not None:
            self.on_event(self._ui, ev, workspace=workspace)

    def _handle_delta_for(self, workspace: str, delta: str) -> None:
        if self._ui is not None:
            self.on_delta(self._ui, delta, workspace=workspace)

    def _handle_approval_for(self, workspace: str, req: ApprovalRequest) -> None:
        if self._ui is not None:
            self.on_approval_request(self._ui, req, workspace=workspace)

    def _handle_done_for(self, workspace: str, run: dict[str, Any]) -> None:
        if self._ui is not None:
            self.on_run_done(self._ui, run, workspace=workspace)

    def _handle_failed_for(self, workspace: str, message: str) -> None:
        if self._ui is not None:
            self.on_run_failed(self._ui, message, workspace=workspace)

    @Slot(object)
    def _handle_event(self, ev: RunEvent) -> None:
        self._handle_event_for(self._current_workspace, ev)

    @Slot(str)
    def _handle_delta(self, delta: str) -> None:
        self._handle_delta_for(self._current_workspace, delta)

    @Slot(object)
    def _handle_approval(self, req: ApprovalRequest) -> None:
        self._handle_approval_for(self._current_workspace, req)

    @Slot(dict)
    def _handle_done(self, run: dict[str, Any]) -> None:
        self._handle_done_for(self._current_workspace, run)

    @Slot(str)
    def _handle_failed(self, message: str) -> None:
        self._handle_failed_for(self._current_workspace, message)

    # -- event handlers -----------------------------------------------------------
    def on_event(self, ui: Any, ev: RunEvent, *, workspace: str | None = None) -> None:
        ws = workspace or ev.workspace or self._current_workspace
        s = self.slot(ws)
        if ev.run_id and not str(ev.run_id).startswith("local-"):
            if s.active_run_id is None:
                s.active_run_id = ev.run_id
                if s.stop_requested:
                    self.request_stop_remote(ui, ws)

        kind = ev.kind
        if kind == "reconnecting":
            s.run_state = "reconnecting"
            s.reattaching = True
            s.status_text = ev.summary or "Reconnecting to Hermes…"
        elif kind in ("reattached", "running", "tool_proposed", "tool_completed"):
            s.reattaching = False
            if not s.stop_requested:
                s.run_state = "running"
            if ev.summary:
                s.status_text = ev.summary
        elif kind == "approval_pending":
            s.reattaching = False
            s.run_state = "waiting_for_approval"
            s.status_text = f"Waiting for approval: {ev.tool}" if ev.tool else "Waiting for approval"
        elif kind in ("approval_decided", "approval_acknowledged"):
            if not s.stop_requested:
                s.run_state = "running"
        elif kind == "stop_requested":
            s.run_state = "stop_requested"
            s.status_text = ev.summary or "Stop requested."
        elif kind in ("acceptance_unknown", "outcome_unknown", "failed", "cancelled"):
            s.run_state = kind
            s.status_text = ev.summary or kind.replace("_", " ").title()
        elif kind == "finished":
            s.run_state = "completed"
            s.status_text = ev.summary or "Run completed."

        if ui.workspace == ws:
            if s.live_bubble is not None and kind == "approval_pending":
                s.live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
            elif s.live_bubble is not None and kind in ("running", "tool_proposed", "reconnecting"):
                if not s.live_text:
                    s.live_bubble.set_streaming(ev.summary or "Hermes is working…")
            if ui.tabs.currentIndex() == 1:
                ui._refresh_timeline()
            self._refresh_deck_if_open(ui)
        self._refresh_strip(ui)

    def on_delta(self, ui: Any, delta: str, *, workspace: str | None = None) -> None:
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        s.live_text += delta
        s.reattaching = False
        if s.run_state == "reconnecting":
            s.run_state = "running"
            self._refresh_strip(ui)
        if ui.workspace == ws and s.live_bubble is not None:
            conv_view = getattr(ui, "conversation_view", None)
            was_near_bottom = conv_view.is_near_bottom() if conv_view is not None and hasattr(conv_view, "is_near_bottom") else True
            s.live_bubble.append_delta(delta)
            if was_near_bottom:
                if conv_view is not None and hasattr(conv_view, "scroll_to_bottom"):
                    QTimer.singleShot(0, lambda cv=conv_view: cv.scroll_to_bottom(force=True))
                else:
                    ui._scroll_to_bottom_deferred()

    def _show_approval_dialog(self, ui: Any, req: ApprovalRequest, *, workspace: str) -> None:
        s = self.slot(workspace)
        dlg = ApprovalDialog(self.service, req, parent=ui)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        s.approval_dialogs[req.id] = dlg
        s.run_state = "waiting_for_approval"
        s.status_text = f"Waiting for approval: {req.tool}"
        dlg.finished.connect(lambda _result, d=dlg, aid=req.id, ws=workspace: self.approval_closed(ui, aid, workspace=ws))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        QApplication.alert(ui)
        if ui.workspace == workspace:
            ui.pending_banner.setText(
                f"Approval needed: {req.tool} — review the exact action in the dialog. Run {str(req.run_id)[-8:]} is waiting."
            )
            ui.pending_banner.setVisible(True)
            if s.live_bubble is not None:
                s.live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
            ui.run_status_label.setText(s.status_text)
            ui._refresh_inspector()
            self._refresh_deck_if_open(ui)
        self._refresh_strip(ui)

    def on_approval_request(self, ui: Any, req: ApprovalRequest, *, workspace: str | None = None) -> None:
        self._ui = ui
        ws = workspace or req.workspace or self._current_workspace
        logical_tool = _strip_mcp_prefix(req.tool)

        # NEVER auto-approve any write or check tool, even if a legacy standing permission exists.
        if logical_tool in READ_ONLY_BRIDGE_TOOLS and logical_tool not in WRITE_BRIDGE_TOOLS and logical_tool not in CHECK_BRIDGE_TOOLS:
            grant: Any | None = None
            try:
                grant = self.service.match_read_grant(req)
            except (AttributeError, NotImplementedError):
                grant = None
            if grant is not None:
                self._auto_approve(
                    ui,
                    req,
                    {"scope": "task-scoped read grant", "id": getattr(grant, "id", "")},
                    workspace=ws,
                    why="Auto-approved by task-scoped read grant.",
                )
                return

            permission: dict[str, Any] | None = None
            try:
                permission = self.service.find_tool_permission(req.workspace, req.tool, req.session_id)
            except Exception:  # noqa: BLE001 - policy lookup must not block the dialog
                permission = None
            if permission:
                self._auto_approve(
                    ui,
                    req,
                    permission,
                    workspace=ws,
                    why="Auto-approved by saved tool permission.",
                )
                return

        self._show_approval_dialog(ui, req, workspace=ws)

    def _auto_approve(
        self,
        ui: Any,
        req: ApprovalRequest,
        permission: dict[str, Any],
        *,
        workspace: str,
        why: str = "Auto-approved by saved tool permission.",
    ) -> None:
        s = self.slot(workspace)
        scope = str(permission.get("scope") or "saved")
        s.status_text = f"Auto-approved {req.tool} by {scope}."
        if ui.workspace == workspace:
            ui.pending_banner.setVisible(False)
            ui.run_status_label.setText(s.status_text)
            if s.live_bubble is not None:
                s.live_bubble.set_streaming(f"Auto-approved {req.tool} by {scope}. Hermes is continuing…")
            ui._refresh_inspector()
        self._refresh_strip(ui)

        def ok(_res: Any) -> None:
            s.status_text = f"Auto-approved {req.tool}. Hermes is continuing the run…"
            if ui.workspace == workspace:
                ui.run_status_label.setText(s.status_text)
                ui._refresh_inspector()
                ui._refresh_timeline()
                self._refresh_deck_if_open(ui)
            self._refresh_strip(ui)

        def err(message: str) -> None:
            if s.stop_requested or not s.running:
                return
            s.status_text = f"Auto-approval failed for {req.tool}: {message}. Showing the approval dialog."
            if ui.workspace == workspace:
                ui.run_status_label.setText(s.status_text)
            self._show_approval_dialog(ui, req, workspace=workspace)

        ui._run_async(
            lambda: self.service.decide_approval(req.id, "once", why=why),
            ok,
            err,
        )

    def approval_closed(self, ui: Any, approval_id: str, *, workspace: str | None = None) -> None:
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        dlg = s.approval_dialogs.pop(approval_id, None)
        if dlg is not None:
            dlg.deleteLater()
        pending = [d for d in s.approval_dialogs.values() if d.isVisible()]
        if not pending and s.running:
            s.run_state = "stop_requested" if s.stop_requested else "running"
            s.status_text = "Run continues after your decision…"
        if ui.workspace == ws:
            if not pending:
                ui.pending_banner.setVisible(False)
            if s.running:
                ui.run_status_label.setText(s.status_text)
                if s.live_bubble is not None:
                    s.live_bubble.set_streaming("Hermes is continuing the run…")
            ui._refresh_inspector()
            self._refresh_deck_if_open(ui)
        self._refresh_strip(ui)

    def stop(self, ui: Any, workspace: str | None = None) -> None:
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        if not s.running:
            return
        s.stop_requested = True
        s.run_state = "stop_requested"
        s.status_text = "Stop requested. Waiting for Hermes to cancel the run…"
        for dlg in list(s.approval_dialogs.values()):
            dlg.run_over()
        s.approval_dialogs.clear()
        if ui.workspace == ws:
            ui.stop_btn.setEnabled(False)
            ui.stop_btn.setText("Stopping…")
            ui.run_status_label.setText(s.status_text)
            ui.pending_banner.setVisible(False)
        self._refresh_strip(ui)
        if s.active_run_id:
            self.request_stop_remote(ui, ws)

    def request_stop_remote(self, ui: Any, workspace: str | None = None) -> None:
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        run_id = s.active_run_id
        if not run_id:
            return
        ui._run_async(
            lambda: self.service.stop_run(run_id, ws),
            lambda _res: self._after_stop_sent(ui, ws),
            lambda message: self._after_stop_error(ui, ws, message),
        )

    def _after_stop_sent(self, ui: Any, workspace: str) -> None:
        s = self.slot(workspace)
        s.status_text = "Hermes is cancelling the run. Pending approvals were denied."
        if ui.workspace == workspace:
            ui.run_status_label.setText(s.status_text)
        self._refresh_strip(ui)

    def _after_stop_error(self, ui: Any, workspace: str, message: str) -> None:
        s = self.slot(workspace)
        s.status_text = f"Stop request problem: {message}"
        if ui.workspace == workspace:
            ui.run_status_label.setText(s.status_text)
        self._refresh_strip(ui)

    def on_run_done(self, ui: Any, run: dict[str, Any], *, workspace: str | None = None) -> None:
        self._ui = ui
        ws = workspace or str(run.get("workspace") or self._current_workspace)
        s = self.slot(ws)
        status = str(run.get("status") or "unknown")
        output = format_run_output(run)
        if ui.workspace == ws and s.live_bubble is not None:
            s.live_bubble.setObjectName("card" if status in ("failed", "cancelled", "unknown", "outcome_unknown") else "cardRaised")
            s.live_bubble.finish(output, format_run_meta(run))
            if status in ("failed", "cancelled", "unknown", "outcome_unknown"):
                s.live_bubble.role_label.setText(f"HERMES · {status.upper()}")
                s.live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self.finalize(ui, status, run, workspace=ws)

    def on_run_failed(self, ui: Any, message: str, *, workspace: str | None = None) -> None:
        self._ui = ui
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        if ui.workspace == ws and s.live_bubble is not None:
            s.live_bubble.finish(f"Agent Desk could not complete the run.\n\n{message}", "client error")
            s.live_bubble.role_label.setText("AGENT DESK · ERROR")
            s.live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self.finalize(ui, "failed", {"status": "failed", "error": message}, workspace=ws)

    def finalize(self, ui: Any, status: str, run: dict[str, Any], *, workspace: str | None = None) -> None:
        ws = workspace or self._current_workspace
        s = self.slot(ws)
        s.running = False
        s.live_bubble = None
        s.live_text = ""
        s.worker = None
        s.active_run_id = None
        s.stop_requested = False
        s.reattaching = False
        s.run_state = status
        s.status_text = {
            "completed": "Run completed by Hermes. Artifacts and timeline are refreshed.",
            "cancelled": "Run cancelled. No further tool calls will run.",
            "failed": f"Run failed: {run.get('error') or 'Hermes reported a failure.'}",
            "outcome_unknown": "Run outcome unknown. Check the Run Deck and timeline before retrying.",
            "acceptance_unknown": "Submission acceptance unknown. Check the timeline before retrying.",
        }.get(status, f"Run ended: {status}.") + " Press New for a fresh conversation."
        for dlg in list(s.approval_dialogs.values()):
            dlg.run_over()
        s.approval_dialogs.clear()
        if ui.workspace == ws:
            ui._set_running_ui(False)
            ui.pending_banner.setVisible(False)
            ui.run_status_label.setText(s.status_text)
            ui._loaded_messages_for = None
            ui._render_conversation()
            ui._refresh_conversations()
            ui._refresh_inspector()
            ui._refresh_timeline()
            ui._refresh_changes()
            ui._refresh_artifacts()
            self._refresh_deck_if_open(ui)
            ui.composer.setFocus()
        self._refresh_strip(ui)

    def detach_for_walkaway(self, ui: Any) -> list[str]:
        """Close open approval dialogs without denying so Hermes keeps pending approvals paused."""
        detached: list[str] = []
        for s in self._slots.values():
            if not (s.running or s.active_run_id):
                continue
            for dlg in list(s.approval_dialogs.values()):
                dlg.run_over()
            s.approval_dialogs.clear()
            if s.active_run_id:
                detached.append(s.active_run_id)
        return detached

    def shutdown_for_close(self, ui: Any) -> None:
        for s in self._slots.values():
            for dlg in list(s.approval_dialogs.values()):
                dlg.run_over()
            s.approval_dialogs.clear()
            if s.active_run_id:
                try:
                    self.service.stop_run(s.active_run_id, s.workspace)
                except Exception:  # noqa: BLE001
                    pass
            if s.worker is not None:
                s.worker.wait(3000)
