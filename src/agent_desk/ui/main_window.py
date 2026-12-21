"""Main window: rail, conversation + tabs, inspector, composer, and run orchestration."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..contracts import CODING, PERSONAL, WORKSPACES, ApprovalRequest, RunEvent, ServiceCheck
from ..hermes import redact_text
from ..providers import NO_LMSTUDIO_MODEL_LABEL, PROVIDER_LABELS
from ..service import Service
from ..worktrees import worktree_snapshot
from .controllers import HandoffController, ProviderController, RunController, RunWorker, export_artifact
from .dialogs import (
    ApprovalDialog,
    HandoffDialog,
    MemoryDialog,
    PermissionsDialog,
    ReleaseNotesDialog,
    RouteInspectorDialog,
    SchedulesDialog,
    SetupDialog,
    ShortcutsDialog,
    SkillsDialog,
)
from .theme import PALETTE
from .views import ArtifactsView, ChangesView, ComposerEdit, ConversationView, InspectorView, RunDeckView, TimelineView
from .views.run_deck import extract_artifact_snapshot_id, run_status_display
from .widgets import STATE_PREFIXES, Badge, FunctionWorker, LogoMark, MessageBubble, SectionLabel, clear_layout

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
QFrame#runStatusStrip {{ background: {PALETTE["panel"]}; border-bottom: 1px solid {PALETTE["border_soft"]}; }}
QTabWidget#runDeckTabs::pane {{ background: {PALETTE["ink"]}; border: none; }}
QTabWidget#runDeckTabs > QTabBar {{ background: {PALETTE["ink_2"]}; padding-left: 14px; border-bottom: 1px solid {PALETTE["border_soft"]}; }}
QFrame#eventCard {{ background: {PALETTE["panel"]}; border: 1px solid {PALETTE["border_soft"]}; border-left: 3px solid {PALETTE["border"]}; border-radius: 8px; }}
QFrame#eventCard[kind="approval"] {{ border-left-color: {PALETTE["amber"]}; }}
QFrame#eventCard[kind="good"] {{ border-left-color: {PALETTE["green"]}; }}
QFrame#eventCard[kind="bad"] {{ border-left-color: {PALETTE["red"]}; }}
QFrame#eventCard[kind="active"] {{ border-left-color: {PALETTE["copper"]}; }}
QLabel#pendingApprovalBanner {{ background: {PALETTE["amber_soft"]}; color: {PALETTE["amber"]}; border: 1px solid {PALETTE["amber"]}55; border-radius: 8px; padding: 7px 10px; font-weight: 700; font-size: 11px; }}
"""


class MainWindow(QMainWindow):
    def __init__(self, service: Service, *, auto_start: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = PERSONAL
        self.session_by_workspace: dict[str, str | None] = {PERSONAL: None, CODING: None}
        self.run_controller = RunController(service)
        self._auto_start = auto_start
        self._closed = False
        self._recovery_started = False
        self._last_recovered: list[dict[str, Any]] = []
        self._recovery_retry: dict[str, str] = {}
        self._worker_refs: set[FunctionWorker] = set()
        self._last_checks: dict[str, list[ServiceCheck]] = {}
        self._checks_running = False
        self._loaded_messages_for: str | None = None
        self._other_active_workspace: str | None = None
        self._lmstudio_sync_busy = False
        self._lmstudio_poll_timer = QTimer(self)
        self._lmstudio_poll_timer.setInterval(4000)
        self._lmstudio_poll_timer.timeout.connect(self._poll_lmstudio_model)
        self.setWindowTitle("Agent Desk")
        self.setMinimumSize(1180, 740)
        self.resize(1480, 940)
        self._build_ui()
        self._apply_state()
        self._install_shortcuts()
        self._configure_tab_order()
        QTimer.singleShot(60, self._startup)
        if auto_start and os.environ.get("AGENT_DESK_AUTOSTART", "1") != "0":
            self._lmstudio_poll_timer.start()
            QTimer.singleShot(250, self._startup_checks)
            QTimer.singleShot(450, self._maybe_show_whats_new)

    # -- run state compatibility properties ---------------------------------------
    @property
    def running(self) -> bool:
        return self.run_controller.running

    @running.setter
    def running(self, value: bool) -> None:
        self.run_controller.running = value

    @property
    def _run_worker(self) -> RunWorker | None:
        return self.run_controller._run_worker

    @_run_worker.setter
    def _run_worker(self, value: RunWorker | None) -> None:
        self.run_controller._run_worker = value

    @property
    def _active_run_id(self) -> str | None:
        return self.run_controller._active_run_id

    @_active_run_id.setter
    def _active_run_id(self, value: str | None) -> None:
        self.run_controller._active_run_id = value

    @property
    def _stop_requested(self) -> bool:
        return self.run_controller._stop_requested

    @_stop_requested.setter
    def _stop_requested(self, value: bool) -> None:
        self.run_controller._stop_requested = value

    @property
    def _live_text(self) -> str:
        return self.run_controller._live_text

    @_live_text.setter
    def _live_text(self, value: str) -> None:
        self.run_controller._live_text = value

    @property
    def _live_bubble(self) -> MessageBubble | None:
        return self.run_controller._live_bubble

    @_live_bubble.setter
    def _live_bubble(self, value: MessageBubble | None) -> None:
        self.run_controller._live_bubble = value

    @property
    def _approval_dialogs(self) -> dict[str, Any]:
        return self.run_controller._approval_dialogs

    @_approval_dialogs.setter
    def _approval_dialogs(self, value: dict[str, Any]) -> None:
        self.run_controller._approval_dialogs = value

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
            btn.setAccessibleName(f"Switch to {ws.title()} workspace")
            btn.setAccessibleDescription(desc)
            self.ws_buttons[ws] = btn
            lay.addWidget(btn)
        lay.addSpacing(6)
        conv_head = QHBoxLayout()
        conv_head.addWidget(SectionLabel("CONVERSATIONS"))
        conv_head.addStretch(1)
        self.new_conv_btn = QPushButton("＋ New")
        self.new_conv_btn.setObjectName("link")
        self.new_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_conv_btn.setAccessibleName("Start a new conversation")
        self.new_conv_btn.setToolTip("Start a new conversation in this workspace (Ctrl+N)")
        self.new_conv_btn.clicked.connect(self._new_conversation)
        conv_head.addWidget(self.new_conv_btn)
        lay.addLayout(conv_head)
        self.conv_search = QLineEdit()
        self.conv_search.setObjectName("convSearch")
        self.conv_search.setPlaceholderText("Search conversations…")
        self.conv_search.setClearButtonEnabled(True)
        self.conv_search.setAccessibleName("Search conversations")
        self.conv_search.setAccessibleDescription("Search titles and message text in this workspace (Ctrl+F)")
        self.conv_search.textChanged.connect(lambda _text: self._refresh_conversations())
        lay.addWidget(self.conv_search)
        self.show_archived_chk = QCheckBox("Show archived")
        self.show_archived_chk.setAccessibleName("Show archived conversations")
        self.show_archived_chk.toggled.connect(lambda _checked: self._refresh_conversations())
        lay.addWidget(self.show_archived_chk)
        self.conv_scroll = QScrollArea()
        self.conv_scroll.setWidgetResizable(True)
        self.conv_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.conv_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.conv_host = QWidget()
        self.conv_layout = QVBoxLayout(self.conv_host)
        self.conv_layout.setContentsMargins(0, 0, 2, 0)
        self.conv_layout.setSpacing(2)
        self.conv_scroll.setWidget(self.conv_host)
        self.conv_scroll.setMinimumHeight(120)
        lay.addWidget(self.conv_scroll, 1)
        lay.addWidget(SectionLabel("WORKSPACE TOOLS"))
        tools = [
            ("Setup & live checks", self._open_setup),
            ("Route Inspector", self._open_route_inspector),
            ("Approvals & permissions", self._open_permissions),
            ("Memory", self._open_memory),
            ("Skills", self._open_skills),
            ("Inbox & Schedules", self._open_schedules),
            ("Context handoff  ⇄", self._open_handoff),
        ]
        self.tool_buttons: dict[str, QPushButton] = {}
        for label, handler in tools:
            b = QPushButton(label)
            b.setObjectName("navItem")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAccessibleName(label)
            b.clicked.connect(handler)
            self.tool_buttons[label] = b
            lay.addWidget(b)
        lay.addSpacing(4)
        self.shortcuts_btn = QPushButton("Keyboard shortcuts  F1")
        self.shortcuts_btn.setObjectName("link")
        self.shortcuts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shortcuts_btn.setAccessibleName("Show keyboard shortcuts")
        self.shortcuts_btn.clicked.connect(self._open_shortcuts)
        lay.addWidget(self.shortcuts_btn)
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
            tip = {
                "ask": "Ask — read-only. Inspect files and answer. No writes, patches, builds, or tests.",
                "plan": "Plan — read-only. Inspect and produce an implementation plan. No writes or checks.",
                "build": "Build — preview diffs, approve every Bridge call, apply patch, run only approved named checks.",
            }[mode]
            b.setToolTip(tip)
            b.setAccessibleName(f"{label} mode")
            b.setAccessibleDescription(tip)
            b.clicked.connect(lambda checked=False, m=mode: self._mode_clicked(m))
            self.mode_buttons[mode] = b
            sl.addWidget(b)
        tl.addWidget(self.segment_frame)
        # provider + model
        self.provider_combo = QComboBox()
        for pid, label in PROVIDER_LABELS.items():
            self.provider_combo.addItem(label, pid)
        self.provider_combo.setMinimumWidth(150)
        self.provider_combo.setAccessibleName("Model provider")
        tl.addWidget(self.provider_combo)
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(200)
        self.model_combo.setMaximumWidth(280)
        self.model_combo.setAccessibleName("Model name")
        tl.addWidget(self.model_combo)
        self.test_provider_btn = QPushButton("Test")
        self.test_provider_btn.setObjectName("ghost")
        self.test_provider_btn.setAccessibleName("Test selected provider with a real completion")
        self.test_provider_btn.setToolTip("Send a small real completion request to the selected provider")
        self.test_provider_btn.clicked.connect(self._test_selected_provider)
        tl.addWidget(self.test_provider_btn)
        self.refresh_models_btn = QPushButton("Refresh models")
        self.refresh_models_btn.setObjectName("ghost")
        self.refresh_models_btn.setAccessibleName("Refresh models from selected provider")
        self.refresh_models_btn.setToolTip("Ask the selected provider endpoint for its current model list")
        self.refresh_models_btn.clicked.connect(self._refresh_models)
        tl.addWidget(self.refresh_models_btn)
        self._provider_controller = ProviderController(
            self.service,
            self.provider_combo,
            self.model_combo,
            lambda text: self.run_status_label.setText(text),
            self._refresh_inspector,
        )
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        self.model_combo.currentTextChanged.connect(self._model_changed)
        self._provider_busy = False
        lay.addWidget(top)
        # persistent run status strip
        self.run_status_strip = QFrame()
        self.run_status_strip.setObjectName("runStatusStrip")
        ssl = QHBoxLayout(self.run_status_strip)
        ssl.setContentsMargins(18, 6, 16, 6)
        ssl.setSpacing(10)
        self.strip_status_badge = Badge("Idle", "not checked")
        self.strip_status_badge.setAccessibleName("Current workspace run status")
        ssl.addWidget(self.strip_status_badge)
        self.strip_status_label = QLabel("Idle")
        self.strip_status_label.setObjectName("faint")
        self.strip_status_label.setTextFormat(Qt.TextFormat.PlainText)
        ssl.addWidget(self.strip_status_label, 1)
        self.strip_other_ws_btn = QPushButton("")
        self.strip_other_ws_btn.setObjectName("suggestionChip")
        self.strip_other_ws_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.strip_other_ws_btn.setVisible(False)
        self.strip_other_ws_btn.clicked.connect(self._switch_to_other_active_workspace)
        ssl.addWidget(self.strip_other_ws_btn)
        self.strip_deck_btn = QPushButton("Open Run Deck")
        self.strip_deck_btn.setObjectName("ghost")
        self.strip_deck_btn.setAccessibleName("Open Run Deck")
        self.strip_deck_btn.setAccessibleDescription("Switch to the Run Deck tab (Ctrl+5)")
        ssl.addWidget(self.strip_deck_btn)
        lay.addWidget(self.run_status_strip)
        # tabs
        self.tabs = QTabWidget()
        self.tabs.setObjectName("centerTabs")
        self.tabs.setAccessibleName("Workspace tabs")
        self.strip_deck_btn.clicked.connect(lambda checked=False: self.tabs.setCurrentIndex(4))
        self.tabs.addTab(self._build_conversation_tab(), "Conversation")
        self.tabs.addTab(self._build_timeline_tab(), "Run Timeline")
        self.tabs.addTab(self._build_changes_tab(), "Changes")
        self.tabs.addTab(self._build_artifacts_tab(), "Artifacts")
        self.tabs.addTab(self._build_run_deck_tab(), "Run Deck")
        self.tabs.setTabToolTip(0, "Conversation (Ctrl+1)")
        self.tabs.setTabToolTip(1, "Run Timeline (Ctrl+2)")
        self.tabs.setTabToolTip(2, "Changes (Ctrl+3)")
        self.tabs.setTabToolTip(3, "Artifacts (Ctrl+4)")
        self.tabs.setTabToolTip(4, "Run Deck (Ctrl+5)")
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
        self.composer.setAccessibleName("Message composer")
        self.composer.setAccessibleDescription("Enter sends the message. Shift+Enter adds a new line.")
        self.send_btn.setAccessibleName("Send message")
        self.stop_btn.setAccessibleName("Stop active run")
        self.run_status_label.setAccessibleName("Run status")
        self.pending_banner.setAccessibleName("Pending approval notice")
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
        self.artifacts_view = ArtifactsView(
            self._refresh_artifacts,
            self._select_artifact,
            self._open_artifact_file,
            self._export_artifact,
            on_rerun_check=self._ask_rerun_check,
        )
        self.artifacts_hint = self.artifacts_view.artifacts_hint
        self.artifacts_list = self.artifacts_view.artifacts_list
        self.artifact_title = self.artifacts_view.artifact_title
        self.artifact_verified_badge = self.artifacts_view.artifact_verified_badge
        self.artifact_meta = self.artifacts_view.artifact_meta
        self.artifact_view = self.artifacts_view.artifact_view
        self.artifact_open_btn = self.artifacts_view.artifact_open_btn
        self.artifact_export_btn = self.artifacts_view.artifact_export_btn
        self.artifact_rerun_btn = self.artifacts_view.artifact_rerun_btn
        self._artifacts = self.artifacts_view._artifacts
        return self.artifacts_view

    def _build_run_deck_tab(self) -> QWidget:
        self.run_deck_view = RunDeckView(
            on_refresh=self._refresh_run_deck,
            on_open_conversation=lambda: self.tabs.setCurrentIndex(0),
            on_open_timeline=lambda: self.tabs.setCurrentIndex(1),
            on_open_changes=lambda: self.tabs.setCurrentIndex(2),
            on_open_artifacts=lambda: self.tabs.setCurrentIndex(3),
            on_review_approval=self._review_approval_from_deck,
            on_refresh_stale_diff=self._refresh_stale_diff_from_deck,
            on_export_patch=self._export_change_patch,
            on_revoke_grant=self._revoke_read_grant,
            on_undo_change=self._undo_change,
        )
        return self.run_deck_view

    def _build_inspector(self) -> QFrame:
        self.inspector_view = InspectorView(
            self._startup_checks,
            on_open_route_inspector=self._open_route_inspector,
        )
        self.inspector_live = self.inspector_view.inspector_live
        self.inspector_host = self.inspector_view.inspector_host
        self.inspector_layout = self.inspector_view.inspector_layout
        self.inspector_foot = self.inspector_view.inspector_foot
        return self.inspector_view

    # ------------------------------------------------------------------ startup
    def _startup(self) -> None:
        if self._closed:
            return
        self._load_provider_controls()
        self._refresh_conversations()
        self._refresh_inspector()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_run_deck()
        self._refresh_status_strip()
        self.composer.setFocus()
        self._recover_interrupted_runs()
        if self._auto_start and self.service.settings.provider(self.workspace) == "lmstudio":
            self._sync_lmstudio_async()

    def _recover_interrupted_runs(self) -> None:
        if self._recovery_started:
            return
        self._recovery_started = True
        try:
            self._run_async(
                lambda: self.service.recover_interrupted_runs(),
                self._on_recovered_runs,
                self._on_recovery_error,
            )
        except Exception as exc:  # noqa: BLE001 - keep startup non-blocking
            self._on_recovery_error(str(exc))

    def _on_recovered_runs(self, recovered: list[dict[str, Any]]) -> None:
        if self._closed:
            return
        self._last_recovered = list(recovered or [])
        self._recovery_retry = {}
        reattached: list[str] = []
        for entry in self._last_recovered:
            workspace = str(entry.get("workspace") or "")
            session_id = str(entry.get("session_id") or "")
            run_id = str(entry.get("id") or "")
            if entry.get("reattachable") is True and workspace and session_id and run_id:
                self.session_by_workspace[workspace] = session_id
                self.run_controller.reattach(self, workspace, session_id, run_id)
                reattached.append(workspace)
                continue
            retry_text = str(entry.get("retry_text") or "")
            if workspace and retry_text.strip():
                self._recovery_retry[workspace] = retry_text
        self._refresh_conversations()
        self._refresh_inspector()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_run_deck()
        self._refresh_status_strip()
        if not self._last_recovered:
            return
        count = len(self._last_recovered)
        if reattached:
            self.run_status_label.setText(f"Reattaching to {len(reattached)} active run(s): {', '.join(w.title() for w in reattached)}.")
        elif self._restore_recovery_retry():
            self.run_status_label.setText(
                f"Recovered {count} interrupted run(s). Restored your last message to the composer; review it before sending."
            )
        else:
            self.run_status_label.setText(
                f"Recovered {count} interrupted run(s). Their timeline state was updated; review before starting new work."
            )

    def _restore_recovery_retry(self) -> bool:
        retry_text = self._recovery_retry.get(self.workspace, "")
        if not retry_text or self.running:
            return False
        self._recovery_retry.pop(self.workspace, None)
        if not self.composer.toPlainText().strip():
            self.composer.setPlainText(retry_text)
        self.composer.setFocus()
        return True

    def _on_recovery_error(self, message: str) -> None:
        self.run_status_label.setText(f"Startup recovery check failed (non-blocking): {message}")

    def _maybe_show_whats_new(self) -> None:
        if self._closed or not self._auto_start:
            return
        try:
            current = str(self.service.current_version())
            last_seen = str(self.service.settings.get("last_seen_version", "") or "")
            if last_seen == current:
                return
            self.service.settings.set("last_seen_version", current)
            dlg = ReleaseNotesDialog(current, parent=self)
            self._release_notes_dialog = dlg
            dlg.show()
        except Exception as exc:  # noqa: BLE001 - release notes must never block startup
            self.run_status_label.setText(f"Could not show release notes: {exc}")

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
        if self._closed or self._checks_running:
            return
        self._checks_running = True
        self.inspector_foot.setText("Checking…")
        QTimer.singleShot(140, self._startup_checks_worker)

    def _startup_checks_worker(self) -> None:
        if self._closed:
            return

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
        self._refresh_status_strip()

    def _refresh_status_strip(self) -> None:
        if not hasattr(self, "run_status_strip"):
            return
        state, text = self.run_controller.status_for(self.workspace)
        badge_state, badge_label = run_status_display(state, running=self.running)
        self.strip_status_badge.set_state(badge_state, badge_label)
        self.strip_status_label.setText(text or f"{self.workspace.title()} · {badge_label}")
        other = CODING if self.workspace == PERSONAL else PERSONAL
        other_slot = self.run_controller.slot(other)
        if other_slot.running:
            o_state, o_label = run_status_display(other_slot.run_state, running=True)
            prefix = STATE_PREFIXES.get(o_state, "")
            tag = f"{prefix} {o_label}".strip()
            self.strip_other_ws_btn.setText(f"{other.title()}: {tag} — Return to {other.title()}")
            self.strip_other_ws_btn.setAccessibleName(f"Return to {other.title()} workspace ({o_label})")
            self.strip_other_ws_btn.setVisible(True)
            self._other_active_workspace = other
        else:
            self.strip_other_ws_btn.setVisible(False)
            self._other_active_workspace = None

    def _switch_to_other_active_workspace(self) -> None:
        target = getattr(self, "_other_active_workspace", None)
        if target in WORKSPACES:
            self._request_workspace(target)

    def _request_workspace(self, workspace: str) -> None:
        if workspace == self.workspace:
            self._apply_state()
            return
        # Clear previous workspace's live bubble ref before clearing msg_layout so Qt never leaves a dangling pointer.
        prev_slot = self.run_controller.slot(self.workspace)
        prev_slot.live_bubble = None
        self.session_by_workspace[self.workspace] = self.session_by_workspace.get(self.workspace)
        self.workspace = workspace
        self.run_controller.set_current_workspace(workspace)
        self._loaded_messages_for = None
        self._apply_state()
        self._refresh_conversations()
        self._render_conversation()
        target_slot = self.run_controller.slot(workspace)
        if target_slot.running:
            stream_text = target_slot.live_text or target_slot.status_text or "Hermes is running…"
            restored_bubble = self._append_message_bubble("assistant", "", "", streaming=True)
            restored_bubble.set_streaming(stream_text)
            target_slot.live_bubble = restored_bubble
            if target_slot.status_text:
                self.run_status_label.setText(target_slot.status_text)
            visible_approvals = [d for d in target_slot.approval_dialogs.values() if d.isVisible()]
            if visible_approvals:
                dlg = visible_approvals[-1]
                self.pending_banner.setText(
                    f"Approval needed: {dlg.req.tool} — review the exact action in the dialog. Run {str(dlg.req.run_id)[-8:]} is waiting."
                )
                self.pending_banner.setVisible(True)
                dlg.raise_()
                dlg.activateWindow()
            else:
                self.pending_banner.setVisible(False)
        else:
            self.pending_banner.setVisible(False)
        self._set_running_ui(target_slot.running)
        if target_slot.running and target_slot.stop_requested:
            self.stop_btn.setEnabled(False)
            self.stop_btn.setText("Stopping…")
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_run_deck()
        self._refresh_status_strip()
        if not target_slot.running and self._restore_recovery_retry():
            self.run_status_label.setText("Restored the last message from an interrupted run in this workspace; review it before sending.")
        if self._auto_start and self.service.settings.provider(self.workspace) == "lmstudio":
            self._sync_lmstudio_async()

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
        self._provider_controller.load(self.workspace)

    def _provider_changed(self) -> None:
        self._provider_controller.provider_changed(self.workspace)
        if self.provider_combo.currentData() == "lmstudio":
            self._sync_lmstudio_async(announce_unchanged=True)

    def _poll_lmstudio_model(self) -> None:
        self._sync_lmstudio_async(announce_unchanged=False)

    def _sync_lmstudio_async(self, *, announce_unchanged: bool = False) -> None:
        if self._closed or self.running or self._lmstudio_sync_busy:
            return
        ws = self.workspace
        if self.service.settings.provider(ws) != "lmstudio":
            return
        self._lmstudio_sync_busy = True

        def ok(info: Any) -> None:
            self._lmstudio_sync_busy = False
            if self._closed or ws != self.workspace or self.service.settings.provider(ws) != "lmstudio":
                return
            loaded = list((info or {}).get("models") or [])
            selected = str((info or {}).get("selected_model") or "")
            detail = redact_text(str((info or {}).get("detail") or "")).strip()
            existing_items = [self.model_combo.itemText(i) for i in range(self.model_combo.count())]
            existing_selected = self.model_combo.currentText().strip()
            expected_items = loaded if loaded else [NO_LMSTUDIO_MODEL_LABEL]
            expected_selected = selected or expected_items[0]
            changed = bool((info or {}).get("changed") or existing_items != expected_items or existing_selected != expected_selected)
            if changed or announce_unchanged:
                self._load_provider_controls()
                self._refresh_inspector()
                self._refresh_run_deck()
                if selected:
                    msg = f"LM Studio loaded model: {selected}."
                    if not (info or {}).get("server_reachable") and detail:
                        msg = detail
                    self.run_status_label.setText(msg)
                elif detail:
                    self.run_status_label.setText(detail)

        def err(_message: str) -> None:
            self._lmstudio_sync_busy = False

        self._run_async(lambda: self.service.sync_lmstudio_model(ws), ok, err)

    def _model_changed(self, text: str) -> None:
        self._provider_controller.model_changed(self.workspace, text)

    def _set_provider_busy(self, busy: bool) -> None:
        self._provider_busy = busy
        enabled = not busy and not self.running
        self.test_provider_btn.setEnabled(enabled)
        self.refresh_models_btn.setEnabled(enabled)

    def _test_selected_provider(self) -> None:
        if self.running:
            self.run_status_label.setText("Stop or finish the active run before testing the provider.")
            return
        self._provider_controller.test_selected(self.workspace, self._run_async, self._set_provider_busy)

    def _refresh_models(self) -> None:
        if self.running:
            self.run_status_label.setText("Stop or finish the active run before refreshing models.")
            return
        self._provider_controller.refresh_selected(self.workspace, self._run_async, self._set_provider_busy)

    # ------------------------------------------------------------------ conversations
    def _refresh_conversations(self) -> None:
        clear_layout(self.conv_layout)
        query = self.conv_search.text().strip() if hasattr(self, "conv_search") else ""
        include_archived = bool(self.show_archived_chk.isChecked()) if hasattr(self, "show_archived_chk") else False
        conversations = self.service.list_conversations(self.workspace, include_archived=include_archived, query=query)
        current = self.session_by_workspace.get(self.workspace)
        if not conversations:
            message = f"No conversations match '{query}' in this workspace." if query else "No conversations yet in this workspace."
            empty = QLabel(message)
            empty.setObjectName("faint")
            empty.setWordWrap(True)
            self.conv_layout.addWidget(empty)
        for conv in conversations:
            title = conv.title if len(conv.title) <= 34 else conv.title[:32] + "…"
            btn = QPushButton(title)
            btn.setObjectName("convItem")
            btn.setCheckable(True)
            btn.setChecked(conv.session_id == current)
            btn.setEnabled(not self.running)
            archived = bool(getattr(conv, "archived", False))
            tooltip = f"{conv.title}\n{time.strftime('%b %d, %H:%M', time.localtime(conv.updated_at))}"
            if archived:
                tooltip += "\nArchived — right-click to unarchive or delete"
            else:
                tooltip += "\nRight-click for rename, archive, export, or delete"
            btn.setToolTip(tooltip)
            btn.setAccessibleName(f"Conversation: {conv.title}")
            btn.setAccessibleDescription("Open conversation. Right-click for rename, archive, export, or delete.")
            btn.clicked.connect(lambda checked=False, sid=conv.session_id: self._open_conversation(sid))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(lambda pos, sid=conv.session_id, b=btn: self._conversation_menu(sid, b.mapToGlobal(pos)))
            self.conv_layout.addWidget(btn)
        self.conv_layout.addStretch(1)

    def _conversation_menu(self, session_id: str, global_pos: Any) -> None:
        conv = self.service.conversation(session_id)
        archived = bool(getattr(conv, "archived", False))
        menu = QMenu(self)
        rename_action = menu.addAction("Rename…")
        rename_action.triggered.connect(lambda checked=False, sid=session_id: self._rename_conversation(sid))
        archive_action = menu.addAction("Unarchive" if archived else "Archive")
        archive_action.triggered.connect(lambda checked=False, sid=session_id: self._toggle_archive(sid))
        export_action = menu.addAction("Export to Markdown")
        export_action.triggered.connect(lambda checked=False, sid=session_id: self._export_conversation(sid))
        menu.addSeparator()
        hide_action = menu.addAction("Hide / remove from Agent Desk…")
        hide_action.triggered.connect(lambda checked=False, sid=session_id: self._hide_conversation(sid))
        can_remote = bool(self.service.can_delete_remote_sessions(self.workspace))
        if can_remote:
            remote_del = menu.addAction("Delete from Hermes and Agent Desk…")
            remote_del.triggered.connect(lambda checked=False, sid=session_id: self._delete_conversation_remote(sid))
        menu.exec(global_pos)

    def _hide_conversation(self, session_id: str) -> None:
        conv = self.service.conversation(session_id)
        name = conv.title if conv is not None else session_id
        answer = QMessageBox.question(
            self,
            "Hide conversation",
            f"Hide '{name}' and remove it from Agent Desk?\n\n"
            "Your Hermes session data and any exported Markdown files stay untouched, "
            "and this session will stay hidden after future imports.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.service.hide_conversation(session_id)
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Hide failed: {exc}")
            return
        if self.session_by_workspace.get(self.workspace) == session_id:
            self.session_by_workspace[self.workspace] = None
            self._loaded_messages_for = None
            self._render_conversation()
            self._refresh_timeline()
            self._refresh_changes()
            self._refresh_artifacts()
            self._refresh_run_deck()
        self._refresh_conversations()
        self._refresh_inspector()
        self.run_status_label.setText(f"Hidden conversation '{name}' from Agent Desk (Hermes data untouched).")

    def _delete_conversation_remote(self, session_id: str) -> None:
        conv = self.service.conversation(session_id)
        name = conv.title if conv is not None else session_id
        answer = QMessageBox.question(
            self,
            "Delete from Hermes and Agent Desk",
            f"Permanently delete '{name}' from the Hermes runtime AND from Agent Desk?\n\n"
            "This removes the session on Hermes itself. If Hermes does not confirm deletion, "
            "Agent Desk keeps your local copy.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.service.delete_conversation_remote(session_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Remote delete failed", f"Could not delete '{name}' from Hermes: {exc}\n\nLocal copy kept.")
            self.run_status_label.setText(f"Remote delete failed: {exc}")
            return
        if not isinstance(res, dict) or not res.get("ok"):
            err = (res.get("error") if isinstance(res, dict) else None) or "Hermes did not confirm remote deletion."
            QMessageBox.warning(self, "Remote delete failed", f"{err}\n\nLocal copy of '{name}' was kept.")
            self.run_status_label.setText(f"Remote delete failed: {err}")
            return
        if self.session_by_workspace.get(self.workspace) == session_id:
            self.session_by_workspace[self.workspace] = None
            self._loaded_messages_for = None
            self._render_conversation()
            self._refresh_timeline()
            self._refresh_changes()
            self._refresh_artifacts()
            self._refresh_run_deck()
        self._refresh_conversations()
        self._refresh_inspector()
        self.run_status_label.setText(f"Deleted '{name}' from Hermes and Agent Desk.")

    def _rename_conversation(self, session_id: str) -> None:
        conv = self.service.conversation(session_id)
        current_title = conv.title if conv is not None else ""
        title, ok = QInputDialog.getText(self, "Rename conversation", "Conversation title:", text=current_title)
        if not ok or not title.strip():
            return
        try:
            updated = self.service.rename_conversation(session_id, title.strip())
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Rename failed: {exc}")
            return
        self._refresh_conversations()
        self.run_status_label.setText(f"Renamed conversation to '{updated.title}'.")

    def _toggle_archive(self, session_id: str) -> None:
        conv = self.service.conversation(session_id)
        if conv is None:
            return
        archived = not bool(getattr(conv, "archived", False))
        try:
            self.service.archive_conversation(session_id, archived)
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Archive change failed: {exc}")
            return
        if archived and self.session_by_workspace.get(self.workspace) == session_id:
            self.session_by_workspace[self.workspace] = None
            self._loaded_messages_for = None
            self._render_conversation()
            self._refresh_timeline()
            self._refresh_changes()
            self._refresh_artifacts()
        self._refresh_conversations()
        self._refresh_inspector()
        self.run_status_label.setText("Conversation archived." if archived else "Conversation unarchived.")

    def _export_conversation(self, session_id: str) -> None:
        try:
            path = self.service.export_conversation(session_id)
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Conversation export failed: {exc}")
            return
        self.run_status_label.setText(f"Conversation exported to: {path}")
        QMessageBox.information(self, "Conversation exported", f"Saved a Markdown copy to:\n{path}")

    def _delete_conversation(self, session_id: str) -> None:
        conv = self.service.conversation(session_id)
        name = conv.title if conv is not None else session_id
        answer = QMessageBox.question(
            self,
            "Delete conversation",
            f"Delete '{name}' and its messages, runs, approvals, artifacts, and changes? This cannot be undone.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.service.delete_conversation(session_id)
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Delete failed: {exc}")
            return
        if self.session_by_workspace.get(self.workspace) == session_id:
            self.session_by_workspace[self.workspace] = None
            self._loaded_messages_for = None
            self._render_conversation()
            self._refresh_timeline()
            self._refresh_changes()
            self._refresh_artifacts()
        self._refresh_conversations()
        self._refresh_inspector()
        self.run_status_label.setText(f"Deleted conversation '{name}'.")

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
        self._refresh_run_deck()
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
        self._refresh_run_deck()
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
        self.conversation_view.show_conversation(self.workspace, scope, sid, self.service, self._last_checks.get(self.workspace, []))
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
        self.run_controller.start(self, self.workspace, sid, text)

    def _set_running_ui(self, running: bool) -> None:
        self.send_btn.setEnabled(not running)
        self.composer.setEnabled(not running)
        self.stop_btn.setVisible(running)
        self.stop_btn.setEnabled(running)
        self.stop_btn.setText("■ Stop run")
        self.provider_combo.setEnabled(not running)
        self.model_combo.setEnabled(not running)
        if hasattr(self, "test_provider_btn"):
            enabled = not running and not getattr(self, "_provider_busy", False)
            self.test_provider_btn.setEnabled(enabled)
            self.refresh_models_btn.setEnabled(enabled)
        for b in self.mode_buttons.values():
            b.setEnabled(not running)
        self.new_conv_btn.setEnabled(not running)
        # Workspace switching remains allowed even while runs are active in either workspace.
        for w in self.ws_buttons.values():
            w.setEnabled(True)

    def _scroll_to_bottom_deferred(self) -> None:
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _on_run_event(self, ev: RunEvent) -> None:
        self.run_controller.on_event(self, ev)

    def _on_run_delta(self, delta: str) -> None:
        self.run_controller.on_delta(self, delta)

    def _on_approval_request(self, req: ApprovalRequest) -> None:
        self.run_controller.on_approval_request(self, req)

    def _approval_closed(self, approval_id: str) -> None:
        self.run_controller.approval_closed(self, approval_id)

    def _stop_run(self) -> None:
        self.run_controller.stop(self)

    def _request_stop_remote(self) -> None:
        self.run_controller.request_stop_remote(self)

    def _on_run_done(self, run: dict[str, Any]) -> None:
        self.run_controller.on_run_done(self, run)

    def _on_run_failed(self, message: str) -> None:
        self.run_controller.on_run_failed(self, message)

    def _finalize_run_ui(self, status: str, run: dict[str, Any]) -> None:
        self.run_controller.finalize(self, status, run)

    # ------------------------------------------------------------------ inspector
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
        self.inspector_view.show_inspector(scope, self.workspace, sid, latest, pending, self.running, checks, self.service.settings)

    # ------------------------------------------------------------------ tabs refresh
    def _tab_changed(self) -> None:
        i = self.tabs.currentIndex()
        if i == 1:
            self._refresh_timeline()
        elif i == 2:
            self._refresh_changes()
        elif i == 3:
            self._refresh_artifacts()
        elif i == 4:
            self._refresh_run_deck()

    def _current_session(self) -> str | None:
        return self.session_by_workspace.get(self.workspace)

    def _current_snapshot_id(self, scope: Any, artifacts: list[dict[str, Any]]) -> str:
        if self.workspace != CODING or scope is None:
            return ""
        has_snap = False
        for a in artifacts:
            raw_meta = a.get("meta")
            if isinstance(raw_meta, dict) and extract_artifact_snapshot_id(raw_meta):
                has_snap = True
                break
        if not has_snap:
            return ""
        root = str(getattr(scope, "worktree_root", None) or getattr(scope, "project_root", None) or "")
        if not root or not Path(root).is_dir():
            return ""
        try:
            snap = worktree_snapshot(root)
            return str(snap.get("snapshot_id") or "")
        except Exception:  # noqa: BLE001
            return ""

    def _refresh_timeline(self) -> None:
        sid = self._current_session()
        events = self.service.store.list_events_for_conversation(sid) if sid else []
        self.timeline_view.show_events(events, self.workspace, bool(sid), session_id=sid)

    def _refresh_changes(self) -> None:
        sid = self._current_session()
        changes = self.service.changes(self.workspace, sid) if self.workspace == CODING else []
        scope = self._scope() if self.workspace == CODING else None
        self.changes_view.show_changes(
            changes,
            self.workspace,
            scope,
            self.running,
            self._undo_change,
            on_export_patch=self._export_change_patch if self.workspace == CODING else None,
        )

    def _refresh_run_deck(self) -> None:
        if not hasattr(self, "run_deck_view"):
            return
        sid = self._current_session()
        scope = self._scope()
        latest = self.service.store.latest_run(sid) if sid else None
        events = self.service.store.list_events_for_conversation(sid) if sid else []
        all_approvals = self.service.store.list_approvals(workspace=self.workspace)
        approvals = [a for a in all_approvals if sid and a.session_id == sid]
        changes = self.service.changes(self.workspace, sid) if self.workspace == CODING else []
        artifacts = self.service.artifacts(self.workspace, sid)
        grants = list(self.service.list_read_grants(self.workspace, session_id=sid, active_only=True) or []) if sid else []
        snap_id = self._current_snapshot_id(scope, artifacts)
        self.run_deck_view.show_run_deck(
            self.workspace,
            scope,
            sid,
            latest,
            events,
            approvals,
            changes,
            artifacts,
            grants,
            current_snapshot_id=snap_id,
            running=self.running,
        )

    def _export_change_patch(self, change_id: str) -> None:
        try:
            path = self.service.export_change_patch(change_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export patch failed", str(exc))
            self.run_status_label.setText(f"Patch export failed: {exc}")
            return
        self.run_status_label.setText(f"Patch exported to: {path}")
        QMessageBox.information(self, "Patch exported", f"Saved patch diff to:\n{path}")

    def _revoke_read_grant(self, grant_id: str) -> None:
        try:
            changed = bool(self.service.revoke_read_grant(grant_id))
        except Exception as exc:  # noqa: BLE001
            self.run_status_label.setText(f"Could not revoke read grant: {exc}")
            return
        self.run_status_label.setText("Task-scoped read grant revoked." if changed else "Read grant was already inactive.")
        self._refresh_run_deck()
        self._refresh_inspector()

    def _review_approval_from_deck(self, approval: ApprovalRequest) -> None:
        dlg = ApprovalDialog(self.service, approval, parent=self)
        dlg.exec()
        self._refresh_run_deck()
        self._refresh_inspector()
        self._refresh_timeline()
        self._refresh_changes()

    def _refresh_stale_diff_from_deck(self, approval: ApprovalRequest) -> None:
        try:
            fresh, detail, _refreshed = self.service.validate_approval_freshness(approval)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Refresh stale diff failed", str(exc))
            return
        self.run_status_label.setText(detail or ("Base files match preview." if fresh else "Diff refreshed; approval remains stale."))
        self._refresh_run_deck()
        self._refresh_changes()
        self._refresh_timeline()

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
        self._refresh_timeline()
        self._refresh_run_deck()
        self._refresh_inspector()

    def _refresh_artifacts(self) -> None:
        sid = self._current_session()
        artifacts = self.service.artifacts(self.workspace, sid)
        scope = self._scope() if self.workspace == CODING else None
        snap_id = self._current_snapshot_id(scope, artifacts)
        self.artifacts_view.show_artifacts(artifacts, self.workspace, sid, scope, current_snapshot_id=snap_id)
        self._artifacts = self.artifacts_view._artifacts

    def _select_artifact(self, row: int) -> None:
        self.artifacts_view.select(row)

    def _ask_rerun_check(self, operation: str) -> None:
        operation = str(operation or "").strip()
        if self.running:
            self.run_status_label.setText("Stop or finish the active run before requesting a check.")
            return
        scope = self._scope() if self.workspace == CODING else None
        if not operation or scope is None or scope.mode != "build" or operation not in scope.enabled_checks:
            self.run_status_label.setText("Only an approved Build-mode check can be requested again.")
            return
        self.tabs.setCurrentIndex(0)
        self.composer.setPlainText(f"Run the approved '{operation}' check for this project and report the result.")
        self.composer.setFocus()
        self.run_status_label.setText("Check request placed in the composer. Hermes will still ask for approval before the Bridge runs it.")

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
        target = export_artifact(self._artifacts[row], self.service.paths.exports_dir)
        QMessageBox.information(self, "Artifact exported", f"Saved a copy to:\n{target}")

    # ------------------------------------------------------------------ feature dialogs
    def _after_dialog_changed(self) -> None:
        self._apply_state()
        self._refresh_conversations()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_run_deck()

    def _open_setup(self) -> None:
        dlg = SetupDialog(self.service, on_changed=self._after_setup_changed, parent=self)
        dlg.exec()
        self._after_setup_changed()

    def _open_route_inspector(self) -> None:
        dlg = RouteInspectorDialog(self.service, self.workspace, on_changed=self._after_dialog_changed, parent=self)
        dlg.exec()
        self._after_dialog_changed()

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
        sid = self._current_session()
        reason = HandoffController.block_reason(self.running, sid)
        if reason is not None:
            QMessageBox.information(self, "Agent Desk", reason)
            return
        target = HandoffController.target_for(self.workspace)

        def created(handoff: Any) -> None:
            HandoffController.register_target(self.session_by_workspace, target, handoff)
            self._switch_after_handoff(target, handoff)

        dlg = HandoffDialog(self.service, self.workspace, str(sid), on_created=created, parent=self)
        dlg.exec()

    def _switch_after_handoff(self, target: str, handoff: Any) -> None:
        self.run_controller.slot(self.workspace).live_bubble = None
        self.workspace = target
        self.run_controller.set_current_workspace(target)
        self._loaded_messages_for = None
        self._apply_state()
        self._refresh_conversations()
        self._render_conversation()
        self._refresh_timeline()
        self._refresh_changes()
        self._refresh_artifacts()
        self._refresh_run_deck()
        self.tabs.setCurrentIndex(0)
        self.run_status_label.setText(HandoffController.status_message(target, handoff))

    def _open_permissions(self) -> None:
        dlg = PermissionsDialog(self.service, self.workspace, parent=self)
        dlg.exec()
        self._refresh_inspector()

    def _open_shortcuts(self) -> None:
        dlg = ShortcutsDialog(parent=self)
        dlg.exec()

    # ------------------------------------------------------------------ shortcuts / tab order
    def _install_shortcuts(self) -> None:
        self.shortcut_new = QShortcut(QKeySequence("Ctrl+N"), self)
        self.shortcut_new.activated.connect(self._new_conversation)
        self.shortcut_search = QShortcut(QKeySequence("Ctrl+F"), self)
        self.shortcut_search.activated.connect(self._focus_conversation_search)
        self.shortcut_shortcuts = QShortcut(QKeySequence("F1"), self)
        self.shortcut_shortcuts.activated.connect(self._open_shortcuts)
        self.shortcut_setup = QShortcut(QKeySequence("Ctrl+,"), self)
        self.shortcut_setup.activated.connect(self._open_setup)
        self.tab_shortcuts: list[QShortcut] = []
        for index in range(5):
            sc = QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self)
            sc.activated.connect(lambda idx=index: self.tabs.setCurrentIndex(idx))
            self.tab_shortcuts.append(sc)

    def _focus_conversation_search(self) -> None:
        self.conv_search.setFocus()
        self.conv_search.selectAll()

    def _configure_tab_order(self) -> None:
        chain: list[Any] = [
            self.ws_buttons[PERSONAL],
            self.ws_buttons[CODING],
            self.new_conv_btn,
            self.conv_search,
            self.show_archived_chk,
            *self.tool_buttons.values(),
            self.provider_combo,
            self.model_combo,
            self.test_provider_btn,
            self.refresh_models_btn,
            self.strip_other_ws_btn,
            self.strip_deck_btn,
            self.tabs,
            self.composer,
            self.stop_btn,
            self.send_btn,
        ]
        for first, second in zip(chain, chain[1:]):
            if first is not None and second is not None:
                self.setTabOrder(first, second)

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

    def _prompt_close_active_runs(self, active: list[str], can_keep: bool, reasons: list[str]) -> str:
        ws_text = ", ".join(w.title() for w in active)
        box = QMessageBox(self)
        box.setWindowTitle("Run still active")
        if can_keep:
            box.setText(f"Active run(s) in {ws_text}. Keep running in the background or stop and quit?")
            box.setInformativeText(
                "Keeping runs alive hands them to the detached supervisor so Hermes keeps running and "
                "pending approvals stay paused instead of being denied."
            )
            keep_btn = box.addButton("Close window, keep running", QMessageBox.ButtonRole.AcceptRole)
            stop_btn = box.addButton("Stop and quit", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Keep window open", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is keep_btn:
                return "keep_running"
            if clicked is stop_btn:
                return "stop_and_quit"
            return "cancel"

        detail = "\n".join(reasons) if reasons else "The active Hermes runtime does not support detached execution."
        box.setText(f"Active run(s) in {ws_text} cannot safely keep running without Agent Desk open.")
        box.setInformativeText(detail)
        stop_btn = box.addButton("Stop and quit", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Keep window open", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is stop_btn:
            return "stop_and_quit"
        return "cancel"

    def closeEvent(self, event) -> None:  # noqa: N802
        active = self.run_controller.active_workspaces()
        if active:
            checks: list[tuple[bool, str]] = []
            for ws in active:
                rid = self.run_controller.active_run_id(ws)
                ok, reason = self.service.can_keep_running_without_ui(ws, rid)
                checks.append((bool(ok), str(reason or "")))
            all_keep = all(ok for ok, _r in checks)
            reasons = [r for ok, r in checks if not ok and r]
            decision = self._prompt_close_active_runs(active, all_keep, reasons)
            if decision == "keep_running" and all_keep:
                for ws in active:
                    rid = self.run_controller.active_run_id(ws)
                    if rid:
                        try:
                            self.service.handoff_to_supervisor(ws, rid)
                        except Exception:  # noqa: BLE001
                            pass
                self.run_controller.detach_for_walkaway(self)
                try:
                    self.service.close(keep_workspaces=set(active))
                except Exception:  # noqa: BLE001
                    pass
                self._closed = True
                self._lmstudio_poll_timer.stop()
                event.accept()
                return
            if decision == "stop_and_quit":
                self.run_controller.shutdown_for_close(self)
                try:
                    self.service.close()
                except Exception:  # noqa: BLE001
                    pass
                self._closed = True
                self._lmstudio_poll_timer.stop()
                event.accept()
                return
            event.ignore()
            return
        try:
            self.service.close()
        except Exception:  # noqa: BLE001
            pass
        self._closed = True
        self._lmstudio_poll_timer.stop()
        event.accept()
