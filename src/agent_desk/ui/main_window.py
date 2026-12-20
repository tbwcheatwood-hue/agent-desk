"""Main window: rail, conversation + tabs, inspector, composer, and run orchestration."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..contracts import CODING, PERSONAL, WORKSPACES, ApprovalRequest, RunEvent, ServiceCheck
from ..providers import PROVIDER_LABELS
from ..service import Service
from .dialogs import (
    ApprovalDialog,
    HandoffDialog,
    MemoryDialog,
    SchedulesDialog,
    SetupDialog,
    SkillsDialog,
)
from .theme import PALETTE
from .views import ArtifactsView, ChangesView, ComposerEdit, ConversationView, InspectorView, TimelineView
from .widgets import FunctionWorker, LogoMark, MessageBubble, SectionLabel, clear_layout

__all__ = ["EXTRA_QSS", "RunWorker", "ComposerEdit", "MainWindow"]

EXTRA_QSS = f"""
QFrame#centerPane {{ background: {PALETTE["ink"]}; }}
QTabWidget#centerTabs::pane {{ background: {PALETTE["ink"]}; border: none; }}
QTabWidget#centerTabs > QTabBar {{ background: {PALETTE["ink"]}; padding-left: 14px; border-bottom: 1px solid {PALETTE["border_soft"]}; }}
QLabel#railFooter {{ color: {PALETTE["faint"]}; font-size: 10px; }}
QLabel#composerHint {{ color: {PALETTE["faint"]}; font-size: 10px; }}
QLabel#tabHint {{ color: {PALETTE["muted"]}; font-size: 11px; }}
QPushButton#convItem {{ background: transparent; border: none; border-radius: 8px; color: {PALETTE["text_2"]}; text-align: left; padding: 7px 9px; font-weight: 500; font-size: 12px; }}
QPushButton#convItem:hover {{ background: {PALETTE["panel_2"]}; color: {PALETTE["text"]}; }}
QPushButton#convItem:checked {{ background: {PALETTE["panel_2"]}; color: {PALETTE["text"]}; border-left: 2px solid {PALETTE["copper"]}; }}
QPushButton#convItem:disabled {{ color: {PALETTE["faint"]}; }}
QFrame#tabToolbar {{ background: {PALETTE["ink_2"]}; border-bottom: 1px solid {PALETTE["border_soft"]}; }}
QFrame#eventCard {{ background: {PALETTE["panel"]}; border: 1px solid {PALETTE["border_soft"]}; border-left: 3px solid {PALETTE["border"]}; border-radius: 8px; }}
QFrame#eventCard[kind="approval"] {{ border-left-color: {PALETTE["amber"]}; }}
QFrame#eventCard[kind="good"] {{ border-left-color: {PALETTE["green"]}; }}
QFrame#eventCard[kind="bad"] {{ border-left-color: {PALETTE["red"]}; }}
QFrame#eventCard[kind="active"] {{ border-left-color: {PALETTE["copper"]}; }}
QLabel#pendingApprovalBanner {{ background: {PALETTE["amber_soft"]}; color: {PALETTE["amber"]}; border: 1px solid {PALETTE["amber"]}55; border-radius: 8px; padding: 7px 10px; font-weight: 700; font-size: 11px; }}
"""


class RunWorker(QThread):
    """Runs one real Hermes run on a background thread and relays events."""

    event: Any = Signal(object)  # type: ignore[assignment]
    delta = Signal(str)
    approval = Signal(object)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, service: Service, workspace: str, session_id: str, text: str, parent: QWidget | None = None):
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


class MainWindow(QMainWindow):
    def __init__(self, service: Service, *, auto_start: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = PERSONAL
        self.session_by_workspace: dict[str, str | None] = {PERSONAL: None, CODING: None}
        self.running = False
        self._run_worker: RunWorker | None = None
        self._active_run_id: str | None = None
        self._stop_requested = False
        self._live_text = ""
        self._live_bubble: MessageBubble | None = None
        self._worker_refs: set[FunctionWorker] = set()
        self._approval_dialogs: dict[str, ApprovalDialog] = {}
        self._last_checks: dict[str, list[ServiceCheck]] = {}
        self._checks_running = False
        self._loaded_messages_for: str | None = None
        self.setWindowTitle("Agent Desk")
        self.setMinimumSize(1180, 740)
        self.resize(1480, 940)
        self._build_ui()
        self._apply_state()
        QTimer.singleShot(60, self._startup)
        if auto_start and os.environ.get("AGENT_DESK_AUTOSTART", "1") != "0":
            QTimer.singleShot(250, self._startup_checks)

    # ------------------------------------------------------------------ build UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("appRoot")
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_rail())
        outer.addWidget(self._build_center(), 1)
        outer.addWidget(self._build_inspector())
        self.setCentralWidget(root)

    def _build_rail(self) -> QFrame:
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(250)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(14, 16, 14, 12)
        lay.setSpacing(8)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.addWidget(LogoMark(36))
        bcol = QVBoxLayout()
        bcol.setSpacing(0)
        btitle = QLabel("Agent Desk")
        btitle.setObjectName("brand")
        bsub = QLabel("Personal + Coding")
        bsub.setObjectName("brandSub")
        bcol.addWidget(btitle)
        bcol.addWidget(bsub)
        brand.addLayout(bcol, 1)
        lay.addLayout(brand)
        lay.addSpacing(8)
        lay.addWidget(SectionLabel("WORKSPACES"))
        self.ws_buttons: dict[str, QPushButton] = {}
        for ws, desc in ((PERSONAL, "Assistant · private"), (CODING, "Repo · one project")):
            btn = QPushButton(f"{ws.title()}\n{desc}")
            btn.setObjectName("workspaceCard")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(52)
            btn.clicked.connect(lambda checked=False, w=ws: self._request_workspace(w))
            self.ws_buttons[ws] = btn
            lay.addWidget(btn)
        lay.addSpacing(6)
        conv_head = QHBoxLayout()
        conv_head.addWidget(SectionLabel("CONVERSATIONS"))
        conv_head.addStretch(1)
        self.new_conv_btn = QPushButton("＋ New")
        self.new_conv_btn.setObjectName("link")
        self.new_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_conv_btn.clicked.connect(self._new_conversation)
        conv_head.addWidget(self.new_conv_btn)
        lay.addLayout(conv_head)
        conv_scroll = QScrollArea()
        conv_scroll.setWidgetResizable(True)
        conv_scroll.setFrameShape(QFrame.Shape.NoFrame)
        conv_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.conv_host = QWidget()
        self.conv_layout = QVBoxLayout(self.conv_host)
        self.conv_layout.setContentsMargins(0, 0, 2, 0)
        self.conv_layout.setSpacing(2)
        conv_scroll.setWidget(self.conv_host)
        conv_scroll.setMinimumHeight(120)
        lay.addWidget(conv_scroll, 1)
        lay.addWidget(SectionLabel("WORKSPACE TOOLS"))
        tools = [
            ("Setup & live checks", self._open_setup),
            ("Memory", self._open_memory),
            ("Skills", self._open_skills),
            ("Schedules", self._open_schedules),
            ("Context handoff  ⇄", self._open_handoff),
        ]
        for label, handler in tools:
            b = QPushButton(label)
            b.setObjectName("navItem")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(handler)
            lay.addWidget(b)
        lay.addSpacing(4)
        foot = QLabel("Hermes runtime v1.0.7 · local-first\nNo silent cloud fallback · no fake tool use")
        foot.setObjectName("railFooter")
        foot.setWordWrap(True)
        lay.addWidget(foot)
        return rail

    def _build_center(self) -> QFrame:
        center = QFrame()
        center.setObjectName("centerPane")
        lay = QVBoxLayout(center)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # top bar
        top = QFrame()
        top.setObjectName("topBar")
        top.setFixedHeight(62)
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 8, 16, 8)
        tl.setSpacing(10)
        wcol = QVBoxLayout()
        wcol.setSpacing(0)
        self.top_title = QLabel("Personal")
        self.top_title.setObjectName("h2")
        self.top_scope = QLabel("")
        self.top_scope.setObjectName("scopeline")
        wcol.addWidget(self.top_title)
        wcol.addWidget(self.top_scope)
        tl.addLayout(wcol, 1)
        # mode segment
        self.segment_frame = QFrame()
        self.segment_frame.setObjectName("segmentFrame")
        sl = QHBoxLayout(self.segment_frame)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self.mode_buttons: dict[str, QPushButton] = {}
        self._mode_group_guard = False
        for mode, label in (("ask", "Ask"), ("plan", "Plan"), ("build", "Build")):
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(
                {
                    "ask": "Ask — read-only. Inspect files and answer. No writes, patches, builds, or tests.",
                    "plan": "Plan — read-only. Inspect and produce an implementation plan. No writes or checks.",
                    "build": "Build — preview diffs, approve every Bridge call, apply patch, run only approved named checks.",
                }[mode]
            )
            b.clicked.connect(lambda checked=False, m=mode: self._mode_clicked(m))
            self.mode_buttons[mode] = b
            sl.addWidget(b)
        tl.addWidget(self.segment_frame)
        # provider + model
        self.provider_combo = QComboBox()
        for pid, label in PROVIDER_LABELS.items():
            self.provider_combo.addItem(label, pid)
        self.provider_combo.setMinimumWidth(150)
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        tl.addWidget(self.provider_combo)
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(200)
        self.model_combo.setMaximumWidth(280)
        self.model_combo.currentTextChanged.connect(self._model_changed)
        tl.addWidget(self.model_combo)
        lay.addWidget(top)
        # tabs
        self.tabs = QTabWidget()
        self.tabs.setObjectName("centerTabs")
        self.tabs.addTab(self._build_conversation_tab(), "Conversation")
        self.tabs.addTab(self._build_timeline_tab(), "Run Timeline")
        self.tabs.addTab(self._build_changes_tab(), "Changes")
        self.tabs.addTab(self._build_artifacts_tab(), "Artifacts")
        self.tabs.currentChanged.connect(lambda _i: self._tab_changed())
        lay.addWidget(self.tabs, 1)
        return center

    def _build_conversation_tab(self) -> QWidget:
        self.conversation_view = ConversationView(self._send_current, self._stop_run, self._send_suggestion, self._open_setup)
        self.chat_scroll = self.conversation_view.chat_scroll
        self.msg_host = self.conversation_view.msg_host
        self.msg_layout = self.conversation_view.msg_layout
        self.empty_state = self.conversation_view.empty_state
        self.pending_banner = self.conversation_view.pending_banner
        self.composer_frame = self.conversation_view.composer_frame
        self.composer = self.conversation_view.composer
        self.composer_hint = self.conversation_view.composer_hint
        self.run_status_label = self.conversation_view.run_status_label
        self.stop_btn = self.conversation_view.stop_btn
        self.send_btn = self.conversation_view.send_btn
        self.composer.installEventFilter(self)
        return self.conversation_view

    def _build_timeline_tab(self) -> QWidget:
        self.timeline_view = TimelineView(self._refresh_timeline)
        self.timeline_hint = self.timeline_view.timeline_hint
        self.timeline_host = self.timeline_view.timeline_host
        self.timeline_layout = self.timeline_view.timeline_layout
        self.timeline_scroll = self.timeline_view.timeline_scroll
        return self.timeline_view

    def _build_changes_tab(self) -> QWidget:
        self.changes_view = ChangesView(self._refresh_changes)
        self.changes_hint = self.changes_view.changes_hint
        self.changes_host = self.changes_view.changes_host
        self.changes_layout = self.changes_view.changes_layout
        return self.changes_view

    def _build_artifacts_tab(self) -> QWidget:
        self.artifacts_view = ArtifactsView(self._refresh_artifacts, self._select_artifact, self._open_artifact_file, self._export_artifact)
        self.artifacts_hint = self.artifacts_view.artifacts_hint
        self.artifacts_list = self.artifacts_view.artifacts_list
        self.artifact_title = self.artifacts_view.artifact_title
        self.artifact_verified_badge = self.artifacts_view.artifact_verified_badge
        self.artifact_meta = self.artifacts_view.artifact_meta
        self.artifact_view = self.artifacts_view.artifact_view
        self.artifact_open_btn = self.artifacts_view.artifact_open_btn
        self.artifact_export_btn = self.artifacts_view.artifact_export_btn
        self._artifacts = self.artifacts_view._artifacts
        return self.artifacts_view

    def _build_inspector(self) -> QFrame:
        self.inspector_view = InspectorView(self._startup_checks)
        self.inspector_live = self.inspector_view.inspector_live
        self.inspector_host = self.inspector_view.inspector_host
        self.inspector_layout = self.inspector_view.inspector_layout
        self.inspector_foot = self.inspector_view.inspector_foot
        return self.inspector_view

    # ------------------------------------------------------------------ startup
    def _startup(self) -> None:
        self._load_provider_controls()
        self._refresh_conversations()
        self._refresh_inspector()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self.composer.setFocus()

    def _run_async(self, fn, on_ok, on_err=None) -> FunctionWorker:
        worker = FunctionWorker(fn, self)
        self._worker_refs.add(worker)

        def cleanup() -> None:
            self._worker_refs.discard(worker)
            worker.deleteLater()

        def ok(result: Any) -> None:
            cleanup()
            on_ok(result)

        def err(message: str) -> None:
            cleanup()
            if on_err is not None:
                on_err(message)
            else:
                self.run_status_label.setText(f"Failed: {message}")

        worker.succeeded.connect(ok)
        worker.failed.connect(err)
        worker.start()
        return worker

    def _startup_checks(self) -> None:
        """Run quick live checks for both workspaces to fill runtime/provider/Bridge status."""
        if self._checks_running:
            return
        self._checks_running = True
        self.inspector_foot.setText("Checking…")
        QTimer.singleShot(140, self._startup_checks_worker)

    def _startup_checks_worker(self) -> None:
        def task() -> dict[str, list[ServiceCheck]]:
            out: dict[str, list[ServiceCheck]] = {}
            for ws in WORKSPACES:
                out[ws] = self.service.setup_check(ws, provider_completion=False)
            return out

        def ok(result: dict[str, list[ServiceCheck]]) -> None:
            self._checks_running = False
            self._last_checks = result
            self.inspector_foot.setText("live")
            self._apply_state()

        def err(message: str) -> None:
            self._checks_running = False
            self.inspector_foot.setText("check failed")
            self.run_status_label.setText(f"Live checks failed: {message}")

        self._run_async(task, ok, err)

    # ------------------------------------------------------------------ workspace UI state
    def _scope(self):
        return self.service.scope(self.workspace)

    def _apply_state(self) -> None:
        scope = self._scope()
        self.top_title.setText("Personal workspace" if scope.workspace == PERSONAL else "Coding workspace")
        self.top_scope.setText(scope.scope_label)
        for ws, btn in self.ws_buttons.items():
            btn.setChecked(ws == self.workspace)
        if self.workspace == PERSONAL:
            btn = self.ws_buttons[PERSONAL]
            btn.setText("Personal\nAssistant · private")
        else:
            btn = self.ws_buttons[CODING]
            name = scope.project_name or ""
            if len(name) > 20:
                name = name[:18] + "…"
            suffix = "no project approved" if not scope.project_root else f"{scope.mode.title()} · {name}"
            btn.setText(f"Coding\n{suffix}")
        self.segment_frame.setVisible(self.workspace == CODING)
        for mode, b in self.mode_buttons.items():
            b.setChecked(scope.mode == mode)
            b.setEnabled(not self.running)
        self._load_provider_controls()
        self.composer.setPlaceholderText(
            "Message Hermes in Personal…"
            if self.workspace == PERSONAL
            else {
                "ask": "Ask about the approved project (read-only)…",
                "plan": "Describe what you want planned (read-only)…",
                "build": "Describe the change to build. You will approve each Bridge call…",
            }.get(scope.mode, "Message Hermes in Coding…")
        )
        self.empty_state.update_state(
            self.workspace,
            scope.mode,
            has_project=bool(scope.project_root),
            project_name=scope.project_name or "",
            runtime_live=any(c.ok for c in self._last_checks.get(self.workspace, []) if c.service == "hermes"),
        )
        self._refresh_inspector()

    def _request_workspace(self, workspace: str) -> None:
        if self.running:
            QMessageBox.information(
                self,
                "Agent Desk",
                "A run is active. Stop it or let it finish before switching workspaces. Workspace boundaries stay enforced.",
            )
            self._apply_state()
            return
        if workspace == self.workspace:
            self._apply_state()
            return
        self.session_by_workspace[self.workspace] = self.session_by_workspace.get(self.workspace)
        self.workspace = workspace
        self._loaded_messages_for = None
        self._apply_state()
        self._refresh_conversations()
        self._render_conversation()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self.tabs.setCurrentIndex(0)

    def _mode_clicked(self, mode: str) -> None:
        if self.running:
            self._apply_state()
            return
        scope = self._scope()
        if scope.mode == mode:
            self._apply_state()
            return
        try:
            self.service.set_mode(CODING, mode)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
        self._apply_state()
        self._refresh_inspector()
        self._loaded_messages_for = None
        self._render_conversation()
        self.run_status_label.setText(
            {
                "ask": "Ask mode: read-only. Writes and checks are off.",
                "plan": "Plan mode: read-only. Writes and checks are off.",
                "build": "Build mode: Bridge calls need approval; only approved named checks can run.",
            }[mode]
        )

    def _load_provider_controls(self) -> None:
        ws = self.workspace
        routes = self.service.routes(ws)
        self.provider_combo.blockSignals(True)
        self.model_combo.blockSignals(True)
        idx = self.provider_combo.findData(self.service.settings.provider(ws))
        self.provider_combo.setCurrentIndex(max(0, idx))
        pid = self.provider_combo.currentData()
        route = next((r for r in routes if r.id == pid), None)
        current_model = self.service.settings.model(ws)
        models = list(route.models) if route else []
        if current_model and current_model not in models:
            models.insert(0, current_model)
        if not models:
            models = [current_model] if current_model else []
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if current_model:
            self.model_combo.setCurrentText(current_model)
        elif models:
            self.model_combo.setCurrentText(models[0])
        self.model_combo.blockSignals(False)
        self.provider_combo.blockSignals(False)

    def _provider_changed(self) -> None:
        ws = self.workspace
        pid = self.provider_combo.currentData()
        if not pid:
            return
        route = self.service.registry.route(ws, pid)
        models = list(route.models) if route else []
        if not models:
            fallback = self.service.settings.model(ws)
            if fallback:
                models = [fallback]
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if models:
            self.model_combo.setCurrentText(models[0])
        self.model_combo.blockSignals(False)
        model = self.model_combo.currentText().strip()
        if model:
            self.service.select_provider(ws, pid, model)
            self.run_status_label.setText(
                f"Provider for {ws.title()} set to {PROVIDER_LABELS.get(pid, pid)} · {model}. Existing conversations stay in this workspace."
            )
        if not route or not route.configured:
            self.run_status_label.setText(
                f"{PROVIDER_LABELS.get(pid, pid)} is not configured. Open Setup → Keys & providers. There is no silent fallback."
            )
        self._refresh_inspector()

    def _model_changed(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        ws = self.workspace
        pid = self.service.settings.provider(ws)
        if self.service.settings.model(ws) == text:
            return
        self.service.select_provider(ws, pid, text)
        self.run_status_label.setText(
            f"Model for {ws.title()} set to {text}. This does not import any conversation from another model or workspace."
        )
        self._refresh_inspector()

    # ------------------------------------------------------------------ conversations
    def _refresh_conversations(self) -> None:
        clear_layout(self.conv_layout)
        conversations = self.service.list_conversations(self.workspace)
        current = self.session_by_workspace.get(self.workspace)
        if not conversations:
            empty = QLabel("No conversations yet in this workspace.")
            empty.setObjectName("faint")
            empty.setWordWrap(True)
            self.conv_layout.addWidget(empty)
        for conv in conversations[:30]:
            title = conv.title if len(conv.title) <= 34 else conv.title[:32] + "…"
            btn = QPushButton(title)
            btn.setObjectName("convItem")
            btn.setCheckable(True)
            btn.setChecked(conv.session_id == current)
            btn.setEnabled(not self.running)
            btn.setToolTip(f"{conv.title}\n{time.strftime('%b %d, %H:%M', time.localtime(conv.updated_at))}")
            btn.clicked.connect(lambda checked=False, sid=conv.session_id: self._open_conversation(sid))
            self.conv_layout.addWidget(btn)
        self.conv_layout.addStretch(1)

    def _new_conversation(self) -> None:
        if self.running:
            QMessageBox.information(self, "Agent Desk", "Stop or finish the active run before starting a new conversation.")
            return
        self.session_by_workspace[self.workspace] = None
        self._loaded_messages_for = None
        self._refresh_conversations()
        self._render_conversation()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_inspector()
        self.tabs.setCurrentIndex(0)
        self.composer.setFocus()

    def _open_conversation(self, session_id: str) -> None:
        if self.running:
            QMessageBox.information(self, "Agent Desk", "Stop or finish the active run before switching conversations.")
            self._refresh_conversations()
            return
        self.session_by_workspace[self.workspace] = session_id
        self._refresh_conversations()
        self._render_conversation()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_inspector()
        self.tabs.setCurrentIndex(0)

    def _ensure_session(self) -> str:
        sid = self.session_by_workspace.get(self.workspace)
        if sid:
            return sid
        conv = self.service.new_conversation(self.workspace)
        self.session_by_workspace[self.workspace] = conv.session_id
        return conv.session_id

    def _render_conversation(self) -> None:
        if self._live_bubble is not None:
            return
        scope = self._scope()
        sid = self.session_by_workspace.get(self.workspace)
        self.conversation_view.render(self.workspace, scope, sid, self.service, self._last_checks.get(self.workspace, []))
        self.empty_state = self.conversation_view.empty_state
        self._loaded_messages_for = sid

    def _scroll_to_bottom(self) -> None:
        self.conversation_view.scroll_to_bottom()

    def _append_message_bubble(self, role: str, content: str, meta: str = "", *, streaming: bool = False) -> MessageBubble:
        return self.conversation_view.append_message_bubble(role, content, meta, streaming=streaming)

    # ------------------------------------------------------------------ sending / run lifecycle
    def _send_suggestion(self, text: str) -> None:
        if self.running:
            return
        self.composer.setPlainText(text)
        self._send_current()

    def _send_current(self) -> None:
        if self.running:
            return
        text = self.composer.toPlainText().strip()
        if not text:
            return
        scope = self._scope()
        if self.workspace == CODING and not scope.project_root:
            answer = QMessageBox.question(
                self,
                "No approved project yet",
                "No project is approved for Coding, so Hermes has no repository or Bridge tools. Send this message anyway, or open Setup to approve one project first?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._open_setup()
                return
        sid = self._ensure_session()
        self.composer.clear()
        self._live_text = ""
        self._stop_requested = False
        self._active_run_id = None
        self._append_message_bubble("user", text, time.strftime("%H:%M"))
        self._live_bubble = self._append_message_bubble("assistant", "Hermes is starting a real run…", "", streaming=True)
        self.running = True
        self._set_running_ui(True)
        self.pending_banner.setVisible(False)
        self.inspector_live.set_state("running", "RUNNING")
        self.run_status_label.setText(f"Starting run in {self.workspace.title()}…")
        self._refresh_conversations()
        self._refresh_inspector()
        worker = RunWorker(self.service, self.workspace, sid, text, self)
        self._run_worker = worker
        worker.event.connect(self._on_run_event)
        worker.delta.connect(self._on_run_delta)
        worker.approval.connect(self._on_approval_request)
        worker.done.connect(self._on_run_done)
        worker.failed.connect(self._on_run_failed)
        worker.start()

    def _set_running_ui(self, running: bool) -> None:
        self.send_btn.setEnabled(not running)
        self.composer.setEnabled(not running)
        self.stop_btn.setVisible(running)
        self.stop_btn.setEnabled(running)
        self.stop_btn.setText("■ Stop run")
        self.provider_combo.setEnabled(not running)
        self.model_combo.setEnabled(not running)
        for b in self.mode_buttons.values():
            b.setEnabled(not running)
        self.new_conv_btn.setEnabled(not running)
        for w in self.ws_buttons.values():
            w.setEnabled(not running)

    def _on_run_event(self, ev: RunEvent) -> None:
        if ev.run_id and not str(ev.run_id).startswith("local-"):
            if self._active_run_id is None:
                self._active_run_id = ev.run_id
                if self._stop_requested:
                    self._request_stop_remote()
        if self._live_bubble is not None and ev.kind == "approval_pending":
            self._live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
        elif self._live_bubble is not None and ev.kind in ("running", "tool_proposed"):
            if not self._live_text:
                self._live_bubble.set_streaming(ev.summary or "Hermes is working…")
        if self.tabs.currentIndex() == 1:
            self._refresh_timeline()

    def _on_run_delta(self, delta: str) -> None:
        self._live_text += delta
        if self._live_bubble is not None:
            self._live_bubble.append_delta(delta)
            QTimer.singleShot(0, self._scroll_to_bottom)

    def _on_approval_request(self, req: ApprovalRequest) -> None:
        dlg = ApprovalDialog(self.service, req, parent=self)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self._approval_dialogs[req.id] = dlg
        dlg.finished.connect(lambda _result, d=dlg, aid=req.id: self._approval_closed(aid))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        self.pending_banner.setText(
            f"Approval needed: {req.tool} — review the exact action in the dialog. Run {str(req.run_id)[-8:]} is waiting."
        )
        self.pending_banner.setVisible(True)
        QApplication.alert(self)
        if self._live_bubble is not None:
            self._live_bubble.set_streaming("Hermes is waiting for your approval. Use the approval dialog to allow or deny this tool call.")
        self.run_status_label.setText(f"Waiting for approval: {req.tool}")
        self._refresh_inspector()

    def _approval_closed(self, approval_id: str) -> None:
        dlg = self._approval_dialogs.pop(approval_id, None)
        if dlg is not None:
            dlg.deleteLater()
        pending = [d for d in self._approval_dialogs.values() if d.isVisible()]
        if not pending:
            self.pending_banner.setVisible(False)
        if self.running:
            self.run_status_label.setText("Run continues after your decision…")
            if self._live_bubble is not None:
                self._live_bubble.set_streaming("Hermes is continuing the run…")
        self._refresh_inspector()

    def _stop_run(self) -> None:
        if not self.running:
            return
        self._stop_requested = True
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("Stopping…")
        self.run_status_label.setText("Stop requested. Waiting for Hermes to cancel the run…")
        for dlg in list(self._approval_dialogs.values()):
            dlg.run_over()
        self._approval_dialogs.clear()
        self.pending_banner.setVisible(False)
        if self._active_run_id:
            self._request_stop_remote()

    def _request_stop_remote(self) -> None:
        run_id = self._active_run_id
        workspace = self.workspace
        if not run_id:
            return
        self._run_async(
            lambda: self.service.stop_run(run_id, workspace),
            lambda _res: self.run_status_label.setText("Hermes is cancelling the run. Pending approvals were denied."),
            lambda message: self.run_status_label.setText(f"Stop request problem: {message}"),
        )

    def _on_run_done(self, run: dict[str, Any]) -> None:
        status = str(run.get("status") or "unknown")
        output = str(run.get("output") or "")
        latency = run.get("latency_ms") or 0
        model = str(run.get("served_model") or run.get("model") or "")
        if not output:
            if status == "completed":
                output = "Hermes completed the run but returned no final text."
            elif status == "cancelled":
                output = "The run was cancelled."
            elif status == "failed":
                output = f"The run failed: {run.get('error') or 'Hermes reported a failure.'}"
            else:
                output = f"The run ended with status '{status}'." + (f" {run.get('error')}" if run.get("error") else "")
        meta_bits = [status]
        if model:
            meta_bits.append(model)
        if latency:
            meta_bits.append(f"{latency / 1000:.1f}s")
        if self._live_bubble is not None:
            self._live_bubble.setObjectName("card" if status in ("failed", "cancelled", "unknown") else "cardRaised")
            self._live_bubble.finish(output, " · ".join(meta_bits))
            if status in ("failed", "cancelled", "unknown"):
                self._live_bubble.role_label.setText(f"HERMES · {status.upper()}")
                self._live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self._finalize_run_ui(status, run)

    def _on_run_failed(self, message: str) -> None:
        if self._live_bubble is not None:
            self._live_bubble.finish(f"Agent Desk could not complete the run.\n\n{message}", "client error")
            self._live_bubble.role_label.setText("AGENT DESK · ERROR")
            self._live_bubble.role_label.setStyleSheet(f"color: {PALETTE['red']};")
        self._finalize_run_ui("failed", {"status": "failed", "error": message})

    def _finalize_run_ui(self, status: str, run: dict[str, Any]) -> None:
        self.running = False
        self._live_bubble = None
        self._live_text = ""
        self._run_worker = None
        self._active_run_id = None
        self._stop_requested = False
        self._set_running_ui(False)
        self.pending_banner.setVisible(False)
        self.run_status_label.setText(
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
        self._loaded_messages_for = None
        self._render_conversation()
        self._refresh_conversations()
        self._refresh_inspector()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self.composer.setFocus()

    # ------------------------------------------------------------------ inspector
    def _inspector_card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        return self.inspector_view.card(title)

    @staticmethod
    @staticmethod
    def _kv(label: str, value: str, *, color: str = "") -> QWidget:
        return InspectorView.kv(label, value, color=color)

    def _check_for(self, workspace: str, prefix: str) -> ServiceCheck | None:
        return InspectorView.check_for(self._last_checks.get(workspace, []), prefix)

    def _refresh_inspector(self) -> None:
        if not hasattr(self, "inspector_view"):
            return
        scope = self._scope()
        sid = self.session_by_workspace.get(self.workspace)
        latest = self.service.store.latest_run(sid) if sid else None
        pending = [
            a
            for a in self.service.store.list_approvals(workspace=self.workspace, pending_only=True)
            if latest is None or a.run_id == latest.get("id")
        ]
        checks = self._last_checks.get(self.workspace, [])
        self.inspector_view.render(scope, self.workspace, sid, latest, pending, self.running, checks, self.service.settings)

    # ------------------------------------------------------------------ tabs refresh
    def _tab_changed(self) -> None:
        i = self.tabs.currentIndex()
        if i == 1:
            self._refresh_timeline()
        elif i == 2:
            self._refresh_changes()
        elif i == 3:
            self._refresh_artifacts()

    def _current_session(self) -> str | None:
        return self.session_by_workspace.get(self.workspace)

    def _refresh_timeline(self) -> None:
        sid = self._current_session()
        events = self.service.store.list_events_for_conversation(sid) if sid else []
        self.timeline_view.render(events, self.workspace, bool(sid))

    def _refresh_changes(self) -> None:
        sid = self._current_session()
        changes = self.service.changes(self.workspace, sid) if self.workspace == CODING else []
        scope = self._scope() if self.workspace == CODING else None
        self.changes_view.render(changes, self.workspace, scope, self.running, self._undo_change)

    def _undo_change(self, change_id: str, change: dict[str, Any]) -> None:
        answer = QMessageBox.question(
            self,
            "Undo patch",
            f"Ask Tim's MCP Bridge to undo patch {str(change.get('patch_id') or '')[:12]} on {', '.join(change.get('files') or ['the project'])}?\n\nThis is a real write, outside the agent loop and without a Hermes approval step; only available in Build mode.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.run_status_label.setText("Asking Tim's MCP Bridge to undo the patch…")
        self._run_async(
            lambda: self.service.undo_change(change_id),
            lambda res: self._after_undo(res),
            lambda message: QMessageBox.warning(self, "Undo failed", message),
        )

    def _after_undo(self, result: dict[str, Any]) -> None:
        ok = bool(result.get("ok"))
        self.run_status_label.setText("Patch undone by Tim's MCP Bridge." if ok else f"Undo did not succeed: {result.get('error')}")
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_inspector()

    def _refresh_artifacts(self) -> None:
        sid = self._current_session()
        artifacts = self.service.artifacts(self.workspace, sid)
        self.artifacts_view.render(artifacts, self.workspace, sid)
        self._artifacts = self.artifacts_view._artifacts

    def _select_artifact(self, row: int) -> None:
        self.artifacts_view.select(row)

    def _open_artifact_file(self) -> None:
        row = self.artifacts_list.currentRow()
        if 0 <= row < len(self._artifacts):
            path = str(self._artifacts[row].get("path") or "")
            if path and Path(path).exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _export_artifact(self) -> None:
        row = self.artifacts_list.currentRow()
        if not (0 <= row < len(self._artifacts)):
            return
        a = self._artifacts[row]
        export_dir = self.service.paths.exports_dir / "artifacts"
        export_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(a.get("kind") or "artifact"))
        target = export_dir / f"{safe}-{str(a.get('id') or 'artifact')[:40]}.md"
        title = str(a.get("title") or "Artifact")
        body = [
            f"# {title}",
            "",
            f"- workspace: {a.get('workspace')}",
            f"- kind: {a.get('kind')}",
            f"- verified: {'yes — real successful check' if a.get('verified') else 'no'}",
            f"- run: {a.get('run_id')}",
            f"- created: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(a.get('created_at') or time.time()))}",
            f"- file: {a.get('path') or '—'}",
            "",
            "## Content",
            "",
            str(a.get("content") or "(no inline content; see file path above)"),
            "",
        ]
        target.write_text("\n".join(body), encoding="utf-8")
        QMessageBox.information(self, "Artifact exported", f"Saved a copy to:\n{target}")

    # ------------------------------------------------------------------ feature dialogs
    def _after_dialog_changed(self) -> None:
        self._apply_state()
        self._refresh_conversations()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()

    def _open_setup(self) -> None:
        dlg = SetupDialog(self.service, on_changed=self._after_setup_changed, parent=self)
        dlg.exec()
        self._after_setup_changed()

    def _after_setup_changed(self) -> None:
        self._last_checks = {}
        self._apply_state()
        self._refresh_inspector()
        if not self.running:
            self._startup_checks()

    def _open_memory(self) -> None:
        dlg = MemoryDialog(self.service, self.workspace, on_changed=self._after_dialog_changed, parent=self)
        dlg.exec()
        self._after_dialog_changed()

    def _open_skills(self) -> None:
        dlg = SkillsDialog(self.service, self.workspace, on_changed=self._after_dialog_changed, parent=self)
        dlg.exec()
        self._after_dialog_changed()

    def _open_schedules(self) -> None:
        dlg = SchedulesDialog(self.service, self.workspace, on_changed=self._after_dialog_changed, parent=self)
        dlg.exec()
        self._after_dialog_changed()

    def _open_handoff(self) -> None:
        if self.running:
            QMessageBox.information(self, "Agent Desk", "Stop or finish the active run before creating a handoff.")
            return
        sid = self._current_session()
        if not sid:
            QMessageBox.information(
                self,
                "Agent Desk",
                "Start or open a conversation first. Handoff builds a reviewable brief from the current conversation only.",
            )
            return
        target = CODING if self.workspace == PERSONAL else PERSONAL

        def created(handoff: Any) -> None:
            self.session_by_workspace[target] = handoff.target_conversation_id
            self._switch_after_handoff(target, handoff)

        dlg = HandoffDialog(self.service, self.workspace, sid, on_created=created, parent=self)
        dlg.exec()

    def _switch_after_handoff(self, target: str, handoff: Any) -> None:
        self.workspace = target
        self._loaded_messages_for = None
        self._apply_state()
        self._refresh_conversations()
        self._render_conversation()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self.tabs.setCurrentIndex(0)
        self.run_status_label.setText(
            f"Handoff saved. You are now viewing the new {target.title()} conversation ({handoff.target_conversation_id[-10:]}). Review it, then send when ready."
        )

    # ------------------------------------------------------------------ events / close
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.composer:
            if event.type() == QEvent.Type.FocusIn:
                self.composer_frame.setProperty("focused", "true")
                self.composer_frame.style().unpolish(self.composer_frame)
                self.composer_frame.style().polish(self.composer_frame)
            elif event.type() == QEvent.Type.FocusOut:
                self.composer_frame.setProperty("focused", "false")
                self.composer_frame.style().unpolish(self.composer_frame)
                self.composer_frame.style().polish(self.composer_frame)
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.running and self._active_run_id:
            answer = QMessageBox.question(
                self,
                "Run still active",
                "A run is still active. Stop it and quit Agent Desk?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            for dlg in list(self._approval_dialogs.values()):
                dlg.run_over()
            self._approval_dialogs.clear()
            try:
                self.service.stop_run(self._active_run_id, self.workspace)
            except Exception:  # noqa: BLE001
                pass
            if self._run_worker is not None:
                self._run_worker.wait(3000)
        try:
            self.service.close()
        except Exception:  # noqa: BLE001
            pass
        event.accept()
