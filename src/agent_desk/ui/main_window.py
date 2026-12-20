"""Main window: rail, conversation + tabs, inspector, composer, and run orchestration."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QSettings, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QKeyEvent, QTextCursor
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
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
    _mono_edit,
    _scroll,
)
from .theme import PALETTE, badge_style, mono_font
from .widgets import Badge, Dot, EmptyState, FunctionWorker, LogoMark, MessageBubble, SectionLabel, clear_layout


EXTRA_QSS = f"""
QFrame#centerPane {{ background: {PALETTE['ink']}; }}
QTabWidget#centerTabs::pane {{ background: {PALETTE['ink']}; border: none; }}
QTabWidget#centerTabs > QTabBar {{ background: {PALETTE['ink']}; padding-left: 14px; border-bottom: 1px solid {PALETTE['border_soft']}; }}
QLabel#railFooter {{ color: {PALETTE['faint']}; font-size: 10px; }}
QLabel#composerHint {{ color: {PALETTE['faint']}; font-size: 10px; }}
QLabel#tabHint {{ color: {PALETTE['muted']}; font-size: 11px; }}
QPushButton#convItem {{ background: transparent; border: none; border-radius: 8px; color: {PALETTE['text_2']}; text-align: left; padding: 7px 9px; font-weight: 500; font-size: 12px; }}
QPushButton#convItem:hover {{ background: {PALETTE['panel_2']}; color: {PALETTE['text']}; }}
QPushButton#convItem:checked {{ background: {PALETTE['panel_2']}; color: {PALETTE['text']}; border-left: 2px solid {PALETTE['copper']}; }}
QPushButton#convItem:disabled {{ color: {PALETTE['faint']}; }}
QFrame#tabToolbar {{ background: {PALETTE['ink_2']}; border-bottom: 1px solid {PALETTE['border_soft']}; }}
QFrame#eventCard {{ background: {PALETTE['panel']}; border: 1px solid {PALETTE['border_soft']}; border-left: 3px solid {PALETTE['border']}; border-radius: 8px; }}
QFrame#eventCard[kind="approval"] {{ border-left-color: {PALETTE['amber']}; }}
QFrame#eventCard[kind="good"] {{ border-left-color: {PALETTE['green']}; }}
QFrame#eventCard[kind="bad"] {{ border-left-color: {PALETTE['red']}; }}
QFrame#eventCard[kind="active"] {{ border-left-color: {PALETTE['copper']}; }}
QLabel#pendingApprovalBanner {{ background: {PALETTE['amber_soft']}; color: {PALETTE['amber']}; border: 1px solid {PALETTE['amber']}55; border-radius: 8px; padding: 7px 10px; font-weight: 700; font-size: 11px; }}
"""


class RunWorker(QThread):
    """Runs one real Hermes run on a background thread and relays events."""

    event = Signal(object)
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
                self.workspace, self.session_id, self.text,
                on_event=self.event.emit, on_delta=self.delta.emit, approval_precheck=self.approval.emit,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced in the conversation
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.done.emit(result or {})


class ComposerEdit(QPlainTextEdit):
    """Enter sends, Shift+Enter inserts a newline."""

    submitted = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            event.accept()
            self.submitted.emit()
            return
        super().keyPressEvent(event)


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
            b.setToolTip({
                "ask": "Ask — read-only. Inspect files and answer. No writes, patches, builds, or tests.",
                "plan": "Plan — read-only. Inspect and produce an implementation plan. No writes or checks.",
                "build": "Build — preview diffs, approve every Bridge call, apply patch, run only approved named checks.",
            }[mode])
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
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setObjectName("chatScroll")
        self.msg_host = QWidget()
        self.msg_layout = QVBoxLayout(self.msg_host)
        self.msg_layout.setContentsMargins(26, 22, 26, 18)
        self.msg_layout.setSpacing(12)
        self.empty_state = EmptyState(self.msg_host)
        self.empty_state.suggestion.connect(self._send_suggestion)
        self.empty_state.setup_requested.connect(self._open_setup)
        self.msg_layout.addWidget(self.empty_state, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.msg_layout.addStretch(1)
        self.chat_scroll.setWidget(self.msg_host)
        lay.addWidget(self.chat_scroll, 1)
        # composer
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(20, 8, 20, 12)
        wl.setSpacing(6)
        self.pending_banner = QLabel("")
        self.pending_banner.setObjectName("pendingApprovalBanner")
        self.pending_banner.setWordWrap(True)
        self.pending_banner.setVisible(False)
        wl.addWidget(self.pending_banner)
        self.composer_frame = QFrame()
        self.composer_frame.setObjectName("composerFrame")
        cl = QVBoxLayout(self.composer_frame)
        cl.setContentsMargins(14, 10, 12, 10)
        cl.setSpacing(6)
        self.composer = ComposerEdit()
        self.composer.setObjectName("composer")
        self.composer.setPlaceholderText("Message Hermes in Personal…")
        self.composer.setFixedHeight(64)
        self.composer.setTabChangesFocus(True)
        self.composer.submitted.connect(self._send_current)
        self.composer.installEventFilter(self)
        cl.addWidget(self.composer)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.composer_hint = QLabel("Enter to send · Shift+Enter for a new line")
        self.composer_hint.setObjectName("composerHint")
        row.addWidget(self.composer_hint, 1)
        self.run_status_label = QLabel("")
        self.run_status_label.setObjectName("faint")
        row.addWidget(self.run_status_label)
        self.stop_btn = QPushButton("■ Stop run")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self._stop_run)
        self.stop_btn.setVisible(False)
        row.addWidget(self.stop_btn)
        self.send_btn = QPushButton("Send  ⏎")
        self.send_btn.setObjectName("primary")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._send_current)
        row.addWidget(self.send_btn)
        cl.addLayout(row)
        wl.addWidget(self.composer_frame)
        hint2 = QLabel("Runs are executed by the real installed Hermes runtime in this workspace's own profile home. Every tool call in Coding Build asks for your approval first.")
        hint2.setObjectName("composerHint")
        hint2.setWordWrap(True)
        wl.addWidget(hint2)
        lay.addWidget(wrap)
        return page

    def _build_timeline_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.timeline_hint = QLabel("Timeline events come from real Hermes runs in this workspace.")
        self.timeline_hint.setObjectName("tabHint")
        self.timeline_hint.setWordWrap(True)
        bl.addWidget(self.timeline_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.clicked.connect(self._refresh_timeline)
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.timeline_host = QWidget()
        self.timeline_layout = QVBoxLayout(self.timeline_host)
        self.timeline_layout.setContentsMargins(22, 16, 22, 18)
        self.timeline_layout.setSpacing(8)
        self.timeline_scroll = _scroll(self.timeline_host)
        lay.addWidget(self.timeline_scroll, 1)
        return page

    def _build_changes_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.changes_hint = QLabel("Diffs proposed and applied through Tim's MCP Bridge. Undo is available in Build mode.")
        self.changes_hint.setObjectName("tabHint")
        self.changes_hint.setWordWrap(True)
        bl.addWidget(self.changes_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.clicked.connect(self._refresh_changes)
        bl.addWidget(refresh)
        lay.addWidget(bar)
        self.changes_host = QWidget()
        self.changes_layout = QVBoxLayout(self.changes_host)
        self.changes_layout.setContentsMargins(22, 16, 22, 18)
        self.changes_layout.setSpacing(12)
        lay.addWidget(_scroll(self.changes_host), 1)
        return page

    def _build_artifacts_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 8, 18, 8)
        self.artifacts_hint = QLabel("Reports, previews, check results, build outputs, and final answers from real runs.")
        self.artifacts_hint.setObjectName("tabHint")
        self.artifacts_hint.setWordWrap(True)
        bl.addWidget(self.artifacts_hint, 1)
        refresh = QPushButton("Refresh")
        refresh.setObjectName("ghost")
        refresh.clicked.connect(self._refresh_artifacts)
        bl.addWidget(refresh)
        lay.addWidget(bar)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 8, 12)
        ll.setSpacing(6)
        ll.addWidget(SectionLabel("ARTIFACTS"))
        self.artifacts_list = QListWidget()
        self.artifacts_list.currentRowChanged.connect(self._select_artifact)
        ll.addWidget(self.artifacts_list, 1)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 18, 12)
        rl.setSpacing(8)
        head = QHBoxLayout()
        self.artifact_title = QLabel("Select an artifact")
        self.artifact_title.setObjectName("h3")
        self.artifact_title.setWordWrap(True)
        head.addWidget(self.artifact_title, 1)
        self.artifact_verified_badge = Badge("", "not checked")
        self.artifact_verified_badge.setVisible(False)
        head.addWidget(self.artifact_verified_badge)
        rl.addLayout(head)
        self.artifact_meta = QLabel("")
        self.artifact_meta.setObjectName("faint")
        self.artifact_meta.setWordWrap(True)
        self.artifact_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(self.artifact_meta)
        self.artifact_view = _mono_edit("", object_name="codeMuted")
        self.artifact_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        rl.addWidget(self.artifact_view, 1)
        arow = QHBoxLayout()
        self.artifact_open_btn = QPushButton("Open file in default app")
        self.artifact_open_btn.setObjectName("ghost")
        self.artifact_open_btn.clicked.connect(self._open_artifact_file)
        self.artifact_open_btn.setEnabled(False)
        arow.addWidget(self.artifact_open_btn)
        self.artifact_export_btn = QPushButton("Export copy")
        self.artifact_export_btn.setObjectName("ghost")
        self.artifact_export_btn.clicked.connect(self._export_artifact)
        self.artifact_export_btn.setEnabled(False)
        arow.addWidget(self.artifact_export_btn)
        arow.addStretch(1)
        rl.addLayout(arow)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        self._artifacts: list[dict[str, Any]] = []
        return page

    def _build_inspector(self) -> QFrame:
        inspector = QFrame()
        inspector.setObjectName("inspector")
        inspector.setFixedWidth(310)
        lay = QVBoxLayout(inspector)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(SectionLabel("RUN INSPECTOR"))
        head.addStretch(1)
        self.inspector_live = Badge("IDLE", "not checked")
        head.addWidget(self.inspector_live)
        lay.addLayout(head)
        self.inspector_host = QWidget()
        self.inspector_layout = QVBoxLayout(self.inspector_host)
        self.inspector_layout.setContentsMargins(0, 0, 4, 0)
        self.inspector_layout.setSpacing(9)
        lay.addWidget(_scroll(self.inspector_host), 1)
        bottom = QHBoxLayout()
        refresh = QPushButton("Refresh live checks")
        refresh.setObjectName("link")
        refresh.clicked.connect(self._startup_checks)
        bottom.addWidget(refresh)
        bottom.addStretch(1)
        self.inspector_foot = QLabel("")
        self.inspector_foot.setObjectName("railFooter")
        bottom.addWidget(self.inspector_foot)
        lay.addLayout(bottom)
        return inspector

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
            "Message Hermes in Personal…" if self.workspace == PERSONAL
            else {
                "ask": "Ask about the approved project (read-only)…",
                "plan": "Describe what you want planned (read-only)…",
                "build": "Describe the change to build. You will approve each Bridge call…",
            }.get(scope.mode, "Message Hermes in Coding…")
        )
        self.empty_state.update_state(
            self.workspace, scope.mode, has_project=bool(scope.project_root),
            project_name=scope.project_name or "", runtime_live=any(c.ok for c in self._last_checks.get(self.workspace, []) if c.service == "hermes"),
        )
        self._refresh_inspector()

    def _request_workspace(self, workspace: str) -> None:
        if self.running:
            QMessageBox.information(self, "Agent Desk", "A run is active. Stop it or let it finish before switching workspaces. Workspace boundaries stay enforced.")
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
            self.run_status_label.setText(f"Provider for {ws.title()} set to {PROVIDER_LABELS.get(pid, pid)} · {model}. Existing conversations stay in this workspace.")
        if not route or not route.configured:
            self.run_status_label.setText(f"{PROVIDER_LABELS.get(pid, pid)} is not configured. Open Setup → Keys & providers. There is no silent fallback.")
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
        self.run_status_label.setText(f"Model for {ws.title()} set to {text}. This does not import any conversation from another model or workspace.")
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
        clear_layout(self.msg_layout)
        self.empty_state = EmptyState(self.msg_host)
        self.empty_state.suggestion.connect(self._send_suggestion)
        self.empty_state.setup_requested.connect(self._open_setup)
        scope = self._scope()
        self.empty_state.update_state(
            self.workspace, scope.mode, has_project=bool(scope.project_root),
            project_name=scope.project_name or "",
            runtime_live=any(c.ok for c in self._last_checks.get(self.workspace, []) if c.service == "hermes"),
        )
        self.msg_layout.addWidget(self.empty_state, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        sid = self.session_by_workspace.get(self.workspace)
        messages: list[dict[str, Any]] = []
        if sid:
            try:
                self.service.ensure_messages_loaded(sid)
            except Exception:  # noqa: BLE001
                pass
            messages = [m for m in self.service.messages(sid) if m.get("role") in ("user", "assistant")]
        self.empty_state.setVisible(not messages)
        if messages:
            for m in messages:
                role = m["role"]
                meta = ""
                stamp = time.strftime("%H:%M", time.localtime(m.get("created_at") or time.time()))
                if role == "assistant":
                    status = str(m.get("status") or "")
                    bits = []
                    if status:
                        bits.append(status)
                    if m.get("model"):
                        bits.append(str(m["model"]))
                    if m.get("partial"):
                        bits.append("partial")
                    meta = " · ".join(bits + [stamp])
                else:
                    meta = stamp
                bubble = MessageBubble(role, str(m.get("content") or ""), meta, parent=self.msg_host)
                self.msg_layout.addWidget(bubble)
        self.msg_layout.addStretch(1)
        self._loaded_messages_for = sid
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        bar = self.chat_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _append_message_bubble(self, role: str, content: str, meta: str = "", *, streaming: bool = False) -> MessageBubble:
        if self.empty_state.isVisible():
            self.empty_state.setVisible(False)
        # Remove the stretch item before adding, then re-add it.
        count = self.msg_layout.count()
        if count and self.msg_layout.itemAt(count - 1).spacerItem() is not None:
            self.msg_layout.takeAt(count - 1)
        bubble = MessageBubble(role, content, meta, streaming=streaming, parent=self.msg_host)
        self.msg_layout.addWidget(bubble)
        self.msg_layout.addStretch(1)
        QTimer.singleShot(0, self._scroll_to_bottom)
        return bubble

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
                self, "No approved project yet",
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
        self.pending_banner.setText(f"Approval needed: {req.tool} — review the exact action in the dialog. Run {str(req.run_id)[-8:]} is waiting.")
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
            }.get(status, f"Run ended: {status}.") + " Press New for a fresh conversation."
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
        card = QFrame()
        card.setObjectName("inspectorCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(11, 9, 11, 9)
        cl.setSpacing(5)
        cl.addWidget(SectionLabel(title))
        self.inspector_layout.addWidget(card)
        return card, cl

    @staticmethod
    def _kv(label: str, value: str, *, color: str = "") -> QWidget:
        row = QWidget()
        rl = QVBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        k = QLabel(label.upper())
        k.setObjectName("inspectorLabel")
        v = QLabel(value)
        v.setObjectName("inspectorValue")
        v.setWordWrap(True)
        v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if color:
            v.setStyleSheet(f"color: {color};")
        rl.addWidget(k)
        rl.addWidget(v)
        return row

    def _check_for(self, workspace: str, prefix: str) -> ServiceCheck | None:
        for c in self._last_checks.get(workspace, []):
            if c.service == prefix or c.service.startswith(prefix + ":"):
                return c
        return None

    def _refresh_inspector(self) -> None:
        if not hasattr(self, "inspector_layout"):
            return
        clear_layout(self.inspector_layout)
        scope = self._scope()
        if not self.running:
            self.inspector_live.set_state("ok" if scope.workspace == PERSONAL else {"ask": "installed", "plan": "installed", "build": "pending"}.get(scope.mode, "ok"), "READY" if scope.workspace == PERSONAL else f"{scope.mode.upper()} READY")
        # scope card
        _, cl = self._inspector_card("WORKSPACE SCOPE")
        cl.addWidget(self._kv("Workspace", scope.label + " · " + scope.mode.title()))
        cl.addWidget(self._kv("Profile home", scope.profile_home))
        if scope.workspace == CODING:
            cl.addWidget(self._kv("Approved project", scope.project_root or "None — approve one in Setup"))
            cl.addWidget(self._kv("Named checks", ", ".join(scope.enabled_checks) if scope.enabled_checks else ("None" if not scope.checks else "None approved")))
            cl.addWidget(self._kv("Write access", "Enabled in Build" if scope.writes_enabled else "Read-only", color=PALETTE["green"] if scope.writes_enabled else PALETTE["amber"]))
            cl.addWidget(self._kv("Bridge tools", f"{len(scope.enabled_tools)} enabled" if scope.project_root else "0 — no project"))
            cl.addWidget(self._kv("Boundary", "This project only. No commit, push, or deploy tools.", color=PALETTE["muted"]))
        else:
            cl.addWidget(self._kv("Toolsets", "conversation · todo · memory · skills · schedules"))
            cl.addWidget(self._kv("Boundary", "No repository, no terminal, no Bridge, no Coding history.", color=PALETTE["muted"]))
        # latest run card
        sid = self.session_by_workspace.get(self.workspace)
        latest = self.service.store.latest_run(sid) if sid else None
        _, cl = self._inspector_card("LATEST RUN")
        if latest:
            status = str(latest.get("status") or "unknown")
            row = QHBoxLayout()
            row.addWidget(Badge(status.upper(), status))
            row.addStretch(1)
            lat = latest.get("latency_ms")
            if lat:
                l = QLabel(f"{lat / 1000:.1f} s")
                l.setObjectName("faint")
                row.addWidget(l)
            holder = QWidget()
            holder.setLayout(row)
            cl.addWidget(holder)
            cl.addWidget(self._kv("Run id", str(latest.get("id") or "")))
            cl.addWidget(self._kv("Requested", f"{latest.get('requested_provider') or '—'} · {latest.get('requested_model') or '—'}"))
            served = latest.get("served_model") or "not reported by Hermes"
            cl.addWidget(self._kv("Served model", str(served)))
            cl.addWidget(self._kv("Worker", str(latest.get("worker") or "worker not reported")))
            if latest.get("error"):
                cl.addWidget(self._kv("Error", str(latest["error"]), color=PALETTE["red"]))
        else:
            hint = QLabel("No run yet in this conversation. Send a message to start a real Hermes run.")
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            cl.addWidget(hint)
        # pending approvals
        pending = [a for a in self.service.store.list_approvals(workspace=self.workspace, pending_only=True) if latest is None or a.run_id == latest.get("id")]
        if pending or self.running:
            _, cl = self._inspector_card("APPROVALS")
            if pending:
                p = QLabel(f"{len(pending)} pending approval(s). Every Bridge call waits for your explicit choice.")
                p.setWordWrap(True)
                p.setStyleSheet(f"color: {PALETTE['amber']}; font-size: 11px; font-weight: 600;")
                cl.addWidget(p)
                for a in pending:
                    cl.addWidget(self._kv(a.tool, a.status, color=PALETTE["amber"]))
            else:
                h = QLabel("No pending approvals.")
                h.setObjectName("muted")
                cl.addWidget(h)
        # live services
        _, cl = self._inspector_card("LIVE SERVICES")
        for ws in (self.workspace,):
            hermes = self._check_for(ws, "hermes")
            port = 8650 if ws == PERSONAL else 8651
            if hermes:
                row = QHBoxLayout()
                row.addWidget(Dot(PALETTE["green"] if hermes.ok else PALETTE["red"], 8))
                t = QLabel(f"Hermes {ws.title()} · :{port}")
                t.setObjectName("h3")
                row.addWidget(t, 1)
                row.addWidget(Badge(hermes.state.upper(), hermes.state if hermes.ok else ("failed" if hermes.state not in ("not checked", "live") else "not checked")))
                w = QWidget(); w.setLayout(row); cl.addWidget(w)
            else:
                row = QHBoxLayout()
                row.addWidget(Dot(PALETTE["faint"], 8))
                t = QLabel(f"Hermes {ws.title()} · :{port} — not checked yet")
                t.setObjectName("muted")
                t.setWordWrap(True)
                row.addWidget(t, 1)
                w = QWidget(); w.setLayout(row); cl.addWidget(w)
            prov = self._check_for(ws, "provider")
            pid = self.service.settings.provider(ws)
            model = self.service.settings.model(ws)
            row = QHBoxLayout()
            if prov:
                row.addWidget(Dot(PALETTE["green"] if prov.ok else (PALETTE["amber"] if prov.state in ("unavailable", "skipped_dependency") else PALETTE["red"]), 8))
                pl = QLabel(f"{PROVIDER_LABELS.get(pid, pid)} · {model}")
                pl.setObjectName("h3")
                pl.setWordWrap(True)
                row.addWidget(pl, 1)
                row.addWidget(Badge(prov.state.upper(), prov.state))
            else:
                row.addWidget(Dot(PALETTE["faint"], 8))
                pl = QLabel(f"{PROVIDER_LABELS.get(pid, pid)} · {model} — not checked yet")
                pl.setObjectName("muted")
                pl.setWordWrap(True)
                row.addWidget(pl, 1)
            w = QWidget(); w.setLayout(row); cl.addWidget(w)
            if ws == CODING:
                bridge = self._check_for(CODING, "bridge")
                row = QHBoxLayout()
                if bridge:
                    state = bridge.state
                    good = bridge.ok
                    color = PALETTE["green"] if good else (PALETTE["amber"] if state == "skipped_pending_project" else PALETTE["red"])
                    row.addWidget(Dot(color, 8))
                    bl = QLabel("Tim's MCP Bridge · approved project only")
                    bl.setObjectName("h3")
                    bl.setWordWrap(True)
                    row.addWidget(bl, 1)
                    row.addWidget(Badge(state.upper().replace("_", " "), state))
                else:
                    row.addWidget(Dot(PALETTE["faint"], 8))
                    bl = QLabel("Tim's MCP Bridge — not checked yet")
                    bl.setObjectName("muted")
                    bl.setWordWrap(True)
                    row.addWidget(bl, 1)
                w = QWidget(); w.setLayout(row); cl.addWidget(w)
            prov_check = self._check_for(ws, "provider")
            if prov_check and prov_check.detail:
                d = QLabel(prov_check.detail)
                d.setObjectName("faint")
                d.setWordWrap(True)
                cl.addWidget(d)
        if scope.workspace == CODING:
            sweep = QLabel("Ask and Plan: read-only tools + BRIDGE_READ_ONLY=true. Build: every MCP call gated by Hermes approval; Build checks limited to the list above.")
            sweep.setObjectName("faint")
            sweep.setWordWrap(True)
            self.inspector_layout.addWidget(sweep)
        self.inspector_layout.addStretch(1)
        # status in header
        if not self.running:
            checks = self._last_checks.get(self.workspace, [])
            if checks:
                ok = all(c.ok or c.state == "skipped_pending_project" for c in checks)
                self.inspector_live.set_state("live" if ok else "failed", "LIVE" if ok else "ISSUE")
                self.inspector_live.setText("LIVE" if ok else "CHECK")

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
        clear_layout(self.timeline_layout)
        sid = self._current_session()
        events = self.service.store.list_events_for_conversation(sid) if sid else []
        self.timeline_hint.setText(
            f"{len(events)} event(s) from real Hermes runs in this {self.workspace.title()} conversation. Events are recorded from the runtime stream, never invented."
            if sid else "Select or start a conversation to see its real run timeline. No events are fabricated when nothing has run."
        )
        if not events:
            empty = QLabel("Nothing has run in this conversation yet. Start one in the Conversation tab.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.timeline_layout.addWidget(empty)
            self.timeline_layout.addStretch(1)
            return
        for ev in events[-120:]:
            kind = str(ev.get("kind") or "runtime_event")
            accent = "active" if kind in ("submitted", "running", "tool_proposed") else "approval" if kind in ("approval_pending", "approval_decided") else "good" if kind in ("finished", "tool_completed", "change.proposed", "change.applied", "change.reverted", "check.completed") else "bad" if kind in ("failed", "cancelled", "check.failed", "change.apply_failed", "connection_lost", "outcome_unknown") else ""
            card = QFrame()
            card.setObjectName("eventCard")
            card.setProperty("kind", accent)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(12, 8, 12, 8)
            cl.setSpacing(10)
            stamp = QLabel(time.strftime("%H:%M:%S", time.localtime(ev.get("timestamp") or time.time())))
            stamp.setObjectName("faint")
            stamp.setFont(mono_font(8.5))
            cl.addWidget(stamp, 0, Qt.AlignmentFlag.AlignTop)
            state = {"approval_pending": "pending", "approval_decided": "approved" if (ev.get("data") or {}).get("choice") != "deny" else "denied", "finished": "verified", "failed": "failed", "cancelled": "cancelled", "check.completed": "verified", "check.failed": "failed", "change.applied": "applied", "change.proposed": "proposed", "change.reverted": "undone", "running": "running", "submitted": "started", "tool_proposed": "pending", "tool_completed": "ok"}.get(kind, "draft")
            b = Badge(kind.upper().replace("_", " "), state)
            cl.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(2)
            summary = QLabel(str(ev.get("summary") or ""))
            summary.setWordWrap(True)
            summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            col.addWidget(summary)
            sub_bits = []
            if ev.get("tool"):
                sub_bits.append(f"tool: {ev['tool']}")
            if ev.get("run_id"):
                sub_bits.append(f"run: {str(ev['run_id'])[-10:]}")
            data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
            if kind == "approval_decided" and data.get("choice"):
                sub_bits.append(f"choice: {data['choice']}")
            if data.get("error"):
                sub_bits.append(f"error: {str(data['error'])[:220]}")
            if sub_bits:
                sub = QLabel("  ·  ".join(sub_bits))
                sub.setObjectName("faint")
                sub.setWordWrap(True)
                sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                col.addWidget(sub)
            cl.addLayout(col, 1)
            self.timeline_layout.addWidget(card)
        self.timeline_layout.addStretch(1)

    def _refresh_changes(self) -> None:
        clear_layout(self.changes_layout)
        sid = self._current_session()
        changes = self.service.changes(self.workspace, sid) if self.workspace == CODING else []
        scope = self._scope() if self.workspace == CODING else None
        self.changes_hint.setText(
            "Diffs proposed and applied through Tim's MCP Bridge. Undo calls ide_patch_undo in Build mode only."
            if self.workspace == CODING else "Personal workspace has no repository and cannot make code changes. Changes appear only in Coding."
        )
        if not changes:
            empty = QLabel(
                "No changes yet. In Coding Build mode, Hermes calls ide_patch_preview first; the diff appears here, then ide_patch_apply changes the real file after your approval."
                if self.workspace == CODING else "Nothing to show here."
            )
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.changes_layout.addWidget(empty)
            self.changes_layout.addStretch(1)
            return
        for ch in changes:
            status = str(ch.get("status") or "proposed")
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(8)
            head = QHBoxLayout()
            head.addWidget(Badge(status.upper(), status))
            files = ch.get("files") or []
            title = QLabel(", ".join(files) if files else f"Patch {str(ch.get('patch_id') or '')[:12]}")
            title.setObjectName("h3")
            title.setWordWrap(True)
            head.addWidget(title, 1)
            stamp = time.strftime("%b %d, %H:%M", time.localtime(ch.get("created_at") or time.time()))
            sl = QLabel(stamp)
            sl.setObjectName("faint")
            head.addWidget(sl)
            cl.addLayout(head)
            meta = QLabel(f"patch_id: {ch.get('patch_id') or '—'}  ·  run: {str(ch.get('run_id') or '')[-10:]}  ·  session: {str(ch.get('session_id') or '')[-10:]}")
            meta.setObjectName("faint")
            meta.setWordWrap(True)
            meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(meta)
            diff = str(ch.get("diff") or "")
            if diff:
                view = _mono_edit(diff, object_name="codeMuted")
                view.setMaximumHeight(230)
                view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                cl.addWidget(view)
            actions = QHBoxLayout()
            actions.addStretch(1)
            if status == "applied" and ch.get("patch_id"):
                undo = QPushButton("Undo patch (Bridge)" if (scope and scope.mode == "build") else "Undo requires Build mode")
                undo.setObjectName("ghost")
                undo.setEnabled(bool(scope and scope.mode == "build" and not self.running))
                undo.clicked.connect(lambda checked=False, cid=ch["id"], c=ch: self._undo_change(cid, c))
                actions.addWidget(undo)
            cl.addLayout(actions)
            self.changes_layout.addWidget(card)
        self.changes_layout.addStretch(1)

    def _undo_change(self, change_id: str, change: dict[str, Any]) -> None:
        answer = QMessageBox.question(
            self, "Undo patch",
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
        self._artifacts = self.service.artifacts(self.workspace, sid)
        self.artifacts_list.blockSignals(True)
        self.artifacts_list.clear()
        for a in self._artifacts:
            flags = []
            if a.get("verified"):
                flags.append("VERIFIED")
            kind = str(a.get("kind") or "artifact")
            label = f"{a.get('title') or kind}\n{kind.replace('_', ' ').upper()}" + (f"  ·  {', '.join(flags)}" if flags else "")
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, a.get("id"))
            self.artifacts_list.addItem(item)
        self.artifacts_list.blockSignals(False)
        self.artifacts_hint.setText(
            f"{len(self._artifacts)} artifact(s) for this {self.workspace.title()} conversation. VERIFIED marks only come from a real successful check."
            if sid else
            f"{len(self._artifacts)} recent artifact(s) in {self.workspace.title()}. Open a conversation to see its own artifacts."
        )
        if self._artifacts:
            self.artifacts_list.setCurrentRow(0)
        else:
            self.artifact_title.setText("No artifacts yet")
            self.artifact_meta.setText("Diffs, check results, build outputs, and final answers appear after real runs. Diffs and answers are not marked verified unless a real check passed.")
            self.artifact_view.setPlainText("")
            self.artifact_verified_badge.setVisible(False)
            self.artifact_open_btn.setEnabled(False)
            self.artifact_export_btn.setEnabled(False)

    def _select_artifact(self, row: int) -> None:
        if row < 0 or row >= len(self._artifacts):
            return
        a = self._artifacts[row]
        self.artifact_title.setText(str(a.get("title") or "Artifact"))
        if a.get("verified"):
            self.artifact_verified_badge.set_state("verified", "VERIFIED")
            self.artifact_verified_badge.setVisible(True)
        else:
            self.artifact_verified_badge.set_state("not checked", "NOT VERIFIED" if a.get("kind") in ("diff", "final_answer", "report", "build_output") else "UNVERIFIED")
            self.artifact_verified_badge.setVisible(True)
        meta_bits = [f"kind: {a.get('kind')}", f"run: {str(a.get('run_id') or '')[-10:]}", time.strftime("%b %d, %H:%M", time.localtime(a.get("created_at") or time.time()))]
        if a.get("path"):
            meta_bits.append(f"file: {a['path']}")
        meta = a.get("meta") if isinstance(a.get("meta"), dict) else {}
        if meta.get("exit_code") is not None:
            meta_bits.append(f"exit code: {meta['exit_code']}")
        if meta.get("operation"):
            meta_bits.append(f"operation: {meta['operation']}")
        self.artifact_meta.setText("  ·  ".join(meta_bits))
        content = str(a.get("content") or "")
        if not content and a.get("path"):
            content = f"Build output stored at:\n{a['path']}\n\n(Content is on disk and was produced by the approved check inside Tim's MCP Bridge sandbox.)"
        self.artifact_view.setPlainText(content or "(empty artifact)")
        path = str(a.get("path") or "")
        self.artifact_open_btn.setEnabled(bool(path and Path(path).exists()))
        self.artifact_export_btn.setEnabled(True)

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
            f"# {title}", "",
            f"- workspace: {a.get('workspace')}",
            f"- kind: {a.get('kind')}",
            f"- verified: {'yes — real successful check' if a.get('verified') else 'no'}",
            f"- run: {a.get('run_id')}",
            f"- created: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(a.get('created_at') or time.time()))}",
            f"- file: {a.get('path') or '—'}", "",
            "## Content", "", str(a.get("content") or "(no inline content; see file path above)"), "",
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
            QMessageBox.information(self, "Agent Desk", "Start or open a conversation first. Handoff builds a reviewable brief from the current conversation only.")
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
        self.run_status_label.setText(f"Handoff saved. You are now viewing the new {target.title()} conversation ({handoff.target_conversation_id[-10:]}). Review it, then send when ready.")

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
                self, "Run still active", "A run is still active. Stop it and quit Agent Desk?",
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
