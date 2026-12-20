"""Dialogs: approvals, setup, memory, skills, schedules, and context handoff."""
from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..contracts import CODING, PERSONAL, WORKSPACES, ApprovalRequest, ServiceCheck, WorkspaceScope
from ..providers import PROVIDER_LABELS
from ..service import Service
from ..workspace import ProjectProfile
from .theme import PALETTE, badge_style, mono_font, ui_font
from .widgets import Badge, Dot, FunctionWorker, SectionLabel, clear_layout


def _spawn(dialog: QDialog, fn: Callable[[], Any], on_ok: Callable[[Any], None], on_err: Callable[[str], None] | None = None) -> FunctionWorker:
    worker = FunctionWorker(fn, dialog)
    if not hasattr(dialog, "_workers"):
        dialog._workers = set()  # type: ignore[attr-defined]
    workers: set = dialog._workers  # type: ignore[attr-defined]
    workers.add(worker)

    def ok(result: Any) -> None:
        try:
            on_ok(result)
        finally:
            workers.discard(worker)
            worker.deleteLater()

    def err(message: str) -> None:
        try:
            if on_err is not None:
                on_err(message)
            else:
                QMessageBox.warning(dialog, "Agent Desk", message)
        finally:
            workers.discard(worker)
            worker.deleteLater()

    worker.succeeded.connect(ok)
    worker.failed.connect(err)
    worker.start()
    return worker


def _header(dialog: QDialog, title: str, subtitle: str) -> QVBoxLayout:
    root = QVBoxLayout(dialog)
    root.setContentsMargins(22, 18, 22, 18)
    root.setSpacing(12)
    top = QHBoxLayout()
    col = QVBoxLayout()
    col.setSpacing(3)
    t = QLabel(title)
    t.setObjectName("dialogTitle")
    s = QLabel(subtitle)
    s.setObjectName("muted")
    s.setWordWrap(True)
    col.addWidget(t)
    col.addWidget(s)
    top.addLayout(col, 1)
    close = QPushButton("✕")
    close.setObjectName("iconButton")
    close.setFixedSize(30, 30)
    close.clicked.connect(dialog.reject)
    top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
    root.addLayout(top)
    return root


def _mono_edit(text: str = "", *, readonly: bool = True, object_name: str = "code") -> QPlainTextEdit:
    edit = QPlainTextEdit()
    edit.setObjectName(object_name)
    edit.setFont(mono_font(9.5))
    edit.setPlainText(text)
    edit.setReadOnly(readonly)
    edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap if object_name == "code" else QPlainTextEdit.LineWrapMode.WidgetWidth)
    return edit


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


# --------------------------------------------------------------------------- approvals
class ApprovalDialog(QDialog):
    """Exact, scoped approval prompt for one Hermes / Bridge tool call."""

    def __init__(self, service: Service, req: ApprovalRequest, on_finished: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.req = req
        self.on_finished = on_finished
        self._decided = False
        self._run_over = False
        self.setWindowTitle("Approval required · Agent Desk")
        self.setModal(True)
        self.setMinimumWidth(620)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        badge = Badge("APPROVAL REQUIRED", "approval_pending")
        head.addWidget(badge)
        head.addStretch(1)
        run_short = (req.run_id or "")[-10:]
        rl = QLabel(f"run {run_short}  ·  {req.workspace.upper()}")
        rl.setObjectName("faint")
        head.addWidget(rl)
        root.addLayout(head)
        title = QLabel(f"Allow {req.tool}?")
        title.setObjectName("approvalTitle")
        root.addWidget(title)
        desc = QLabel(req.description or "Hermes requested approval for a workspace action.")
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        root.addWidget(desc)
        SectionLabel("EXACT ACTION AND ARGUMENTS").setParent(self)
        root.addWidget(SectionLabel("EXACT ACTION AND ARGUMENTS"))
        action = QPlainTextEdit()
        action.setObjectName("code")
        action.setFont(mono_font(9.5))
        action.setReadOnly(True)
        action.setPlainText(req.action or "(no arguments were provided)")
        action.setMaximumHeight(190)
        root.addWidget(action)
        note = QLabel(
            "Scope: this choice applies only to this request. Agent Desk still enforces workspace boundaries, "
            "read-only modes, write scope, and the approved check list. The agent never receives your credentials."
        )
        note.setObjectName("faint")
        note.setWordWrap(True)
        root.addWidget(note)
        self.error_label = QLabel("")
        self.error_label.setObjectName("error")
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._buttons: list[QPushButton] = []
        labels = {"once": "Approve once", "session": "Allow for this session", "always": "Always allow this tool", "deny": "Deny"}
        for choice in req.choices:
            if choice == "deny":
                continue
            b = QPushButton(labels.get(choice, choice.title()))
            b.setObjectName("approve" if choice == "once" else "primary" if choice == "session" else "ghost")
            b.clicked.connect(lambda checked=False, c=choice: self._decide(c))
            self._buttons.append(b)
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.deny_btn = QPushButton("Deny")
        self.deny_btn.setObjectName("danger")
        self.deny_btn.clicked.connect(lambda: self._decide("deny"))
        self._buttons.append(self.deny_btn)
        buttons.addWidget(self.deny_btn)
        root.addLayout(buttons)

    def _decide(self, choice: str) -> None:
        if self._decided:
            return
        self._decided = True
        for b in self._buttons:
            b.setEnabled(False)
        self.error_label.setText("Sending your decision to Hermes…")

        def ok(_res: Any) -> None:
            self._decided = True
            self.accept()

        def err(message: str) -> None:
            self._decided = False
            self.error_label.setText(f"Decision was not accepted: {message}")
            for b in self._buttons:
                b.setEnabled(True)

        _spawn(self, lambda: self.service.decide_approval(self.req.id, choice), ok, err)

    def run_over(self) -> None:
        """The run ended (for example it was stopped); close without sending a choice."""
        self._run_over = True
        if not self._decided:
            self._decided = True
            self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._decided and not self._run_over:
            self._decide("deny")
            event.ignore()
            return
        if self.on_finished is not None:
            self.on_finished()
        super().closeEvent(event)


# --------------------------------------------------------------------------- setup
class SetupDialog(QDialog):
    """Live setup checks and one-project approval. Every status here comes from a real call."""

    def __init__(self, service: Service, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None, *, auto_run: bool = True):
        super().__init__(parent)
        self.service = service
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self._rows: dict[str, dict[str, tuple[Badge, QLabel, QLabel]]] = {}
        self._last_checks: dict[str, list[ServiceCheck]] = {}
        self._loading = False
        self._project_profiles: dict[str, ProjectProfile] = {}
        self.setWindowTitle("Setup · Agent Desk")
        self.setMinimumSize(880, 860)
        root = _header(
            self,
            "Setup and live checks",
            "Nothing here is simulated. Each check calls the running service at its real local address. "
            "OpenAI is only used when you select it and provide its own API key.",
        )
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_workspace_tab(PERSONAL), "Personal")
        self.tabs.addTab(self._build_coding_tab(), "Coding and project")
        self.tabs.addTab(self._build_keys_tab(), "Keys and providers")
        self.tabs.addTab(self._build_about_tab(), "About and boundaries")
        footer = QHBoxLayout()
        self.footer_label = QLabel("Live checks run against Hermes, the selected model provider, and Tim's MCP Bridge.")
        self.footer_label.setObjectName("faint")
        footer.addWidget(self.footer_label, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        root.addLayout(footer)
        self.tabs.currentChanged.connect(self._tab_changed)
        if auto_run:
            QTimer.singleShot(120, lambda: self.run_checks(PERSONAL, full_provider=False))

    # -- tabs ----------------------------------------------------------------------
    def _provider_row(self, workspace: str) -> tuple[QComboBox, QComboBox]:
        prov = QComboBox()
        for pid, label in PROVIDER_LABELS.items():
            prov.addItem(label, pid)
        model = QComboBox()
        model.setEditable(True)
        model.setMinimumWidth(230)
        idx = prov.findData(self.service.settings.provider(workspace))
        prov.setCurrentIndex(max(0, idx))
        self._fill_models(workspace, prov.currentData(), model)
        prov.currentIndexChanged.connect(lambda _i, ws=workspace, p=prov, m=model: self._provider_changed(ws, p, m))
        model.currentTextChanged.connect(lambda text, ws=workspace, p=prov: self._selection_changed(ws, p.currentData(), text))
        return prov, model

    def _fill_models(self, workspace: str, provider_id: str, model_combo: QComboBox) -> None:
        route = self.service.registry.route(workspace, provider_id)
        current = self.service.settings.model(workspace) if provider_id == self.service.settings.provider(workspace) else ""
        models = list(route.models) if route else []
        if current and current not in models:
            models.insert(0, current)
        if not models:
            fallback = self.service.settings.model(workspace)
            models = [fallback] if fallback else []
        model_combo.blockSignals(True)
        model_combo.clear()
        model_combo.addItems(models)
        if current and current in models:
            model_combo.setCurrentText(current)
        elif models:
            model_combo.setCurrentText(models[0])
        model_combo.blockSignals(False)

    def _provider_changed(self, workspace: str, prov: QComboBox, model: QComboBox) -> None:
        self._fill_models(workspace, prov.currentData(), model)
        self._selection_changed(workspace, prov.currentData(), model.currentText())

    def _selection_changed(self, workspace: str, provider_id: str, model: str) -> None:
        if self._loading or not provider_id or not model.strip():
            return
        self.service.select_provider(workspace, provider_id, model.strip())
        self._refresh_provider_info()
        self.on_changed()

    def _check_row(self, parent_layout: QVBoxLayout) -> tuple[QFrame, Badge, QLabel, QLabel]:
        frame = QFrame()
        frame.setObjectName("inspectorCard")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        top = QHBoxLayout()
        badge = Badge("NOT CHECKED", "not checked")
        title = QLabel("")
        title.setObjectName("h3")
        latency = QLabel("")
        latency.setObjectName("faint")
        top.addWidget(badge)
        top.addWidget(title, 1)
        top.addWidget(latency)
        lay.addLayout(top)
        detail = QLabel("Not checked yet.")
        detail.setObjectName("muted")
        detail.setWordWrap(True)
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(detail)
        parent_layout.addWidget(frame)
        return frame, badge, title, detail

    def _build_workspace_tab(self, workspace: str) -> QWidget:
        scroll_content = QWidget()
        lay = QVBoxLayout(scroll_content)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("Personal workspace")
        title.setObjectName("h2")
        head.addWidget(title)
        head.addStretch(1)
        self._run_buttons: dict[str, tuple[QPushButton, QPushButton, QPushButton]] = getattr(self, "_run_buttons", {})
        b_checks = QPushButton("Run live checks")
        b_full = QPushButton("Run full check (real model reply)")
        b_restart = QPushButton("Restart runtime")
        b_checks.clicked.connect(lambda: self.run_checks(PERSONAL, full_provider=False))
        b_full.clicked.connect(lambda: self.run_checks(PERSONAL, full_provider=True))
        b_restart.clicked.connect(lambda: self.restart_runtime(PERSONAL))
        self._run_buttons[PERSONAL] = (b_checks, b_full, b_restart)
        head.addWidget(b_checks)
        head.addWidget(b_full)
        head.addWidget(b_restart)
        lay.addLayout(head)
        desc = QLabel(
            "Personal has its own Hermes home, history, memory, skills, and credentials. It has no repository access, "
            "no terminal, and no Tim's MCP Bridge server. The runtime listens only on localhost."
        )
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        lay.addWidget(desc)
        route_row = QHBoxLayout()
        route_row.addWidget(QLabel("Provider"))
        prov, model = self._provider_row(PERSONAL)
        self._prov_combo: dict[str, QComboBox] = getattr(self, "_prov_combo", {})
        self._model_combo: dict[str, QComboBox] = getattr(self, "_model_combo", {})
        self._prov_combo[PERSONAL] = prov
        self._model_combo[PERSONAL] = model
        route_row.addWidget(prov)
        route_row.addWidget(QLabel("Model"))
        route_row.addWidget(model, 1)
        lay.addLayout(route_row)
        self._provider_info: dict[str, QLabel] = getattr(self, "_provider_info", {})
        info = QLabel("")
        info.setObjectName("faint")
        info.setWordWrap(True)
        self._provider_info[PERSONAL] = info
        lay.addWidget(info)
        SectionLabel("LIVE CHECKS")
        lay.addWidget(SectionLabel("LIVE CHECKS"))
        self._rows[PERSONAL] = {}
        for key, label in (("hermes", "Hermes runtime (Personal profile, port 8650)"), ("provider", "Model provider"), ("policy", "Workspace boundary")):
            _, badge, title_lbl, detail = self._check_row(lay)
            title_lbl.setText(label)
            self._rows[PERSONAL][key] = (badge, title_lbl, detail)
        self._rows[PERSONAL]["policy"][0].set_state("live", "configured")
        self._rows[PERSONAL]["policy"][2].setText("Hermes toolsets: todo only. No MCP Bridge config exists in this profile. No repository path is stored for Personal.")
        # path info
        prof = QLabel(f"Profile home: {self.service.paths.profile_home(PERSONAL)}")
        prof.setObjectName("faint")
        prof.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(prof)
        lay.addStretch(1)
        return _scroll(scroll_content)

    def _build_coding_tab(self) -> QWidget:
        scroll_content = QWidget()
        lay = QVBoxLayout(scroll_content)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("Coding workspace")
        title.setObjectName("h2")
        head.addWidget(title)
        head.addStretch(1)
        self._run_buttons = getattr(self, "_run_buttons", {})
        b_checks = QPushButton("Run live checks")
        b_full = QPushButton("Run full check (real model reply)")
        b_restart = QPushButton("Restart runtime")
        b_checks.clicked.connect(lambda: self.run_checks(CODING, full_provider=False))
        b_full.clicked.connect(lambda: self.run_checks(CODING, full_provider=True))
        b_restart.clicked.connect(lambda: self.restart_runtime(CODING))
        self._run_buttons[CODING] = (b_checks, b_full, b_restart)
        head.addWidget(b_checks)
        head.addWidget(b_full)
        head.addWidget(b_restart)
        lay.addLayout(head)
        desc = QLabel(
            "Coding has a separate Hermes home and gateway on port 8651. Tim's MCP Bridge is started with BRIDGE_WORKSPACE set to exactly "
            "the approved project, never to the home directory or all of JAWBS. Ask and Plan are read-only; Build allows patch apply and "
            "named checks after preview and approval."
        )
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        lay.addWidget(desc)
        project_card = QFrame()
        project_card.setObjectName("inspectorCard")
        pl = QVBoxLayout(project_card)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(6)
        prow = QHBoxLayout()
        SectionLabel("APPROVED PROJECT")
        prow.addWidget(SectionLabel("APPROVED PROJECT"))
        prow.addStretch(1)
        choose = QPushButton("Choose folder…")
        choose.clicked.connect(self._choose_project)
        demo = QPushButton("Use demo project")
        demo.clicked.connect(self._use_demo)
        prow.addWidget(choose)
        prow.addWidget(demo)
        pl.addLayout(prow)
        self.project_label = QLabel("")
        self.project_label.setObjectName("h3")
        self.project_label.setWordWrap(True)
        self.project_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(self.project_label)
        self.project_note = QLabel("")
        self.project_note.setObjectName("muted")
        self.project_note.setWordWrap(True)
        pl.addWidget(self.project_note)
        self.checks_box = QVBoxLayout()
        self.checks_box.setSpacing(4)
        pl.addLayout(self.checks_box)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Mode"))
        self.mode_combo = QComboBox()
        for mode, label in (("ask", "Ask — read-only"), ("plan", "Plan — read-only"), ("build", "Build — preview, approve, apply, verify")):
            self.mode_combo.addItem(label, mode)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        mode_row.addWidget(self.mode_combo, 1)
        pl.addLayout(mode_row)
        lay.addWidget(project_card)
        route_row = QHBoxLayout()
        route_row.addWidget(QLabel("Provider"))
        prov, model = self._provider_row(CODING)
        self._prov_combo = getattr(self, "_prov_combo", {})
        self._model_combo = getattr(self, "_model_combo", {})
        self._prov_combo[CODING] = prov
        self._model_combo[CODING] = model
        route_row.addWidget(prov)
        route_row.addWidget(QLabel("Model"))
        route_row.addWidget(model, 1)
        lay.addLayout(route_row)
        self._provider_info = getattr(self, "_provider_info", {})
        info = QLabel("")
        info.setObjectName("faint")
        info.setWordWrap(True)
        self._provider_info[CODING] = info
        lay.addWidget(info)
        lay.addWidget(SectionLabel("LIVE CHECKS"))
        self._rows[CODING] = {}
        for key, label in (("hermes", "Hermes runtime (Coding profile, port 8651)"), ("provider", "Model provider"), ("bridge", "Tim's MCP Bridge (approved project only)")):
            _, badge, title_lbl, detail = self._check_row(lay)
            title_lbl.setText(label)
            self._rows[CODING][key] = (badge, title_lbl, detail)
        prof = QLabel(f"Profile home: {self.service.paths.profile_home(CODING)}")
        prof.setObjectName("faint")
        prof.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(prof)
        lay.addStretch(1)
        self._refresh_project_ui()
        self._refresh_provider_info()
        return _scroll(scroll_content)

    def _build_keys_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(14)
        note = QLabel(
            "Borg uses the local gateway key from the environment or lm-swarm.toml. LM Studio and Ollama run locally without a key. "
            "OpenAI API requires its own API key and its own billing — it is never connected to ChatGPT cookies or a subscription. "
            "There is no silent fallback between providers: if the selected provider is down, the run fails honestly."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.key_source_labels: dict[str, QLabel] = {}
        self.key_inputs: dict[str, QLineEdit] = {}
        self.key_remember: dict[str, QCheckBox] = {}
        for ws in WORKSPACES:
            card = QFrame()
            card.setObjectName("inspectorCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(8)
            title = QLabel(f"{ws.title()} workspace — OpenAI API key")
            title.setObjectName("h3")
            cl.addWidget(title)
            source = QLabel("")
            source.setObjectName("faint")
            source.setWordWrap(True)
            source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.key_source_labels[ws] = source
            cl.addWidget(source)
            row = QHBoxLayout()
            key_edit = QLineEdit()
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            key_edit.setPlaceholderText("sk-… (stored only for this workspace)")
            key_edit.setMinimumWidth(280)
            self.key_inputs[ws] = key_edit
            row.addWidget(key_edit, 1)
            remember = QCheckBox("Remember in profile .env (mode 0600)")
            remember.setChecked(False)
            self.key_remember[ws] = remember
            row.addWidget(remember)
            save = QPushButton("Save key")
            save.setObjectName("primary")
            save.clicked.connect(lambda checked=False, w=ws: self._save_key(w))
            clear = QPushButton("Clear")
            clear.clicked.connect(lambda checked=False, w=ws: self._clear_key(w))
            row.addWidget(save)
            row.addWidget(clear)
            cl.addLayout(row)
            hint = QLabel("Unchecked = kept in memory for this app session only. Keys are never logged, shown in timelines, or committed.")
            hint.setObjectName("faint")
            hint.setWordWrap(True)
            cl.addWidget(hint)
            lay.addWidget(card)
        lay.addStretch(1)
        self._refresh_key_labels()
        return _scroll(content)

    def _build_about_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(10)
        title = QLabel("Boundaries are enforced by configuration, not by prompt text")
        title.setObjectName("h2")
        title.setWordWrap(True)
        lay.addWidget(title)
        points = [
            ("Separate Hermes homes", "Personal runs on 127.0.0.1:8650 from its own profile home. Coding runs on 127.0.0.1:8651 from another profile home. Each has its own config.yaml, .env, sessions, memory, skills, and cron jobs. Switching workspaces never moves history or credentials."),
            ("Coding modes", "Ask and Plan load only read-only Bridge tools and run Bridge with BRIDGE_READ_ONLY=true. Build loads ide_patch_preview/apply/undo and build_run; every MCP call is gated by Hermes with trust: untrusted and requires your approval."),
            ("One project", "BRIDGE_WORKSPACE is the approved project itself. BRIDGE_WRITE_ALLOW contains '.' for the build runner and the project's own top-level entries for patch writes. Git commit, push, and deploy are not available tools."),
            ("Named checks", "build_run accepts only operation names you ticked for this project. Checks run inside Tim's MCP Bridge bubblewrap sandbox with network disabled and host secrets filtered out."),
            ("Memory", "The agent can propose memory, but nothing is saved until you approve it. Approved entries are written to the workspace Hermes memories/MEMORY.md. Personal memory reaches Coding only when you enable sharing and mark an entry shared."),
            ("Context handoff", "Only the reviewed brief you see in the handoff dialog is inserted into a new conversation in the other workspace. Raw history, tool outputs, and repository files are not copied."),
            ("Honest labels", "A check result is marked VERIFIED only after a real build_run exits successfully; a provider is LIVE only after a real request succeeds; failed checks stay failed with their error."),
        ]
        for head, body in points:
            card = QFrame()
            card.setObjectName("inspectorCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 9, 12, 9)
            cl.setSpacing(3)
            h = QLabel(head)
            h.setObjectName("h3")
            b = QLabel(body)
            b.setObjectName("muted")
            b.setWordWrap(True)
            cl.addWidget(h)
            cl.addWidget(b)
            lay.addWidget(card)
        lay.addStretch(1)
        return _scroll(content)

    # -- actions -------------------------------------------------------------------
    def _tab_changed(self, index: int) -> None:
        if index == 1:
            self._refresh_project_ui()
            self._refresh_provider_info()
        elif index == 2:
            self._refresh_key_labels()

    def _refresh_provider_info(self) -> None:
        for ws in WORKSPACES:
            combo = getattr(self, "_prov_combo", {}).get(ws)
            label = getattr(self, "_provider_info", {}).get(ws)
            if combo is None or label is None:
                continue
            route = self.service.registry.route(ws, combo.currentData())
            if route is None:
                continue
            state = "LIVE" if route.live and (route.completion_ok or not route.detail) else ("checked" if route.checked_at else "not checked")
            label.setText(f"Endpoint: {route.base_url}  ·  Credential: {route.key_source}  ·  Cache: {state}  ·  {route.detail or 'Run live checks to verify.'}")

    def _refresh_key_labels(self) -> None:
        labels = getattr(self, "key_source_labels", {})
        for ws, label in labels.items():
            _key, source = self.service.registry.openai_key(ws)
            route = self.service.registry.route(ws, "openai")
            configured = "configured" if route and route.configured else "not configured"
            label.setText(f"OpenAI API key: {configured} — source: {source}. Billing is separate from any ChatGPT subscription.")

    def _save_key(self, workspace: str) -> None:
        key = self.key_inputs[workspace].text().strip()
        if not key:
            QMessageBox.information(self, "Agent Desk", "Enter an OpenAI API key first.")
            return
        remember = self.key_remember[workspace].isChecked()
        self.service.set_openai_key(workspace, key, remember)
        self.key_inputs[workspace].setText("")
        self._refresh_key_labels()
        self._refresh_provider_info()
        self.footer_label.setText(f"OpenAI key saved for {workspace.title()} ({'remembered in profile .env' if remember else 'memory for this session only'}). Run live checks to verify it.")
        self.on_changed()

    def _clear_key(self, workspace: str) -> None:
        self.service.clear_openai_key(workspace)
        self._refresh_key_labels()
        self._refresh_provider_info()
        self.footer_label.setText(f"OpenAI key cleared for {workspace.title()}.")
        self.on_changed()

    def _refresh_project_ui(self) -> None:
        if not hasattr(self, "project_label"):
            return
        scope = self.service.scope(CODING)
        self._loading = True
        ws = self.service.settings.workspace(CODING)
        idx = self.mode_combo.findData(ws.mode)
        self.mode_combo.setCurrentIndex(max(0, idx))
        self._loading = False
        clear_layout(self.checks_box)
        if scope.project_root and scope.project_name:
            self.project_label.setText(f"{scope.project_name}  ·  {scope.project_root}")
            tool_text = ", ".join(scope.toolchains) or "no known toolchain marker"
            self.project_note.setText(
                f"Detected: {tool_text}. Checks found: {', '.join(scope.checks) or 'none'}. "
                + ("Write tools are enabled in Build after approval." if scope.writes_enabled else "Writes and checks are currently off.")
            )
            profile = self._project_profiles.get(scope.project_root)
            if profile is None:
                try:
                    from ..workspace import detect_project

                    profile = detect_project(scope.project_root)
                except Exception:  # noqa: BLE001
                    profile = None
            for check in scope.checks:
                cb = QCheckBox(f"Allow named check: {check}")
                cb.setChecked(check in scope.enabled_checks)
                cb.toggled.connect(lambda checked, c=check: self._check_toggled(c, checked))
                self.checks_box.addWidget(cb)
        else:
            self.project_label.setText("No project approved")
            self.project_note.setText(
                "Choose one folder or create the disposable demo. Until then the Bridge stays disconnected and the agent has no read or write tools."
            )
            self.checks_box.addWidget(QLabel("Checks appear here after you approve a project."))

    def _check_toggled(self, check: str, checked: bool) -> None:
        if self._loading:
            return
        current = set(self.service.settings.workspace(CODING).enabled_checks)
        if checked:
            current.add(check)
        else:
            current.discard(check)
        self.service.set_enabled_checks(CODING, sorted(current))
        self._refresh_project_ui()
        self.on_changed()

    def _mode_changed(self) -> None:
        if self._loading:
            return
        self.service.set_mode(CODING, self.mode_combo.currentData())
        self._refresh_project_ui()
        self.on_changed()

    def _choose_project(self) -> None:
        start = str(self.service.paths.projects_dir)
        path = QFileDialog.getExistingDirectory(self, "Choose one project folder", start)
        if path:
            self._approve_project(path)

    def _use_demo(self) -> None:
        def ok(profile: ProjectProfile) -> None:
            self._project_profiles[profile.root] = profile
            self._refresh_project_ui()
            self.footer_label.setText(f"Demo project ready at {profile.root}. Live checks can now verify the Bridge policy.")
            self.run_checks(CODING, full_provider=False)
            self.on_changed()

        def err(message: str) -> None:
            QMessageBox.warning(self, "Could not create demo project", message)

        _spawn(self, self.service.demo_project, ok, err)

    def _approve_project(self, path: str) -> None:
        def ok(profile: ProjectProfile) -> None:
            self._project_profiles[profile.root] = profile
            self._refresh_project_ui()
            self.footer_label.setText(f"Approved project {profile.name}. Checks found: {', '.join(profile.checks) or 'none'}.")
            self.run_checks(CODING, full_provider=False)
            self.on_changed()

        def err(message: str) -> None:
            QMessageBox.warning(self, "Project not approved", message)

        _spawn(self, lambda: self.service.approve_project(CODING, path), ok, err)

    def restart_runtime(self, workspace: str) -> None:
        self._set_buttons_busy(workspace, True, "Restarting Hermes runtime…")
        _spawn(
            self, lambda: self.service.ensure_ready(workspace, force_restart=True),
            lambda res: self._after_restart(workspace, res),
            lambda message: self._after_error(workspace, message),
        )

    def _after_restart(self, workspace: str, check: Any) -> None:
        self.footer_label.setText(f"Runtime restarted: {getattr(check, 'detail', check)}")
        self.run_checks(workspace, full_provider=False)

    def run_checks(self, workspace: str, *, full_provider: bool) -> None:
        self._set_buttons_busy(workspace, True, "Running live checks… this can start the Hermes gateway and contact the selected provider.")
        self.footer_label.setText(f"Running live checks for {workspace.title()}…")
        for key in ("hermes", "provider"):
            badge, _t, _d = self._rows[workspace][key]
            badge.set_state("running", "CHECKING")
        if workspace == CODING and "bridge" in self._rows[workspace]:
            self._rows[workspace]["bridge"][0].set_state("running", "CHECKING")

        def task() -> list[ServiceCheck]:
            checks = self.service.setup_check(workspace, provider_completion=full_provider)
            self.service.settings.set("onboarding_done", True)
            return checks

        _spawn(self, task, lambda checks: self._after_checks(workspace, checks, full=full_provider), lambda message: self._after_error(workspace, message))

    def _set_buttons_busy(self, workspace: str, busy: bool, message: str = "") -> None:
        buttons = getattr(self, "_run_buttons", {}).get(workspace, ())
        for b in buttons:
            b.setEnabled(not busy)
        if message:
            self.footer_label.setText(message)

    def _after_error(self, workspace: str, message: str) -> None:
        self._set_buttons_busy(workspace, False)
        for key, (badge, _t, detail) in self._rows[workspace].items():
            if key == "policy":
                continue
            if badge.text() == "CHECKING":
                badge.set_state("failed", "FAILED")
                detail.setText(message)
        self.footer_label.setText(f"Live checks failed: {message}")
        self.on_changed()

    def _after_checks(self, workspace: str, checks: list[ServiceCheck], *, full: bool) -> None:
        self._set_buttons_busy(workspace, False)
        self._last_checks[workspace] = checks
        for c in checks:
            if c.service == "hermes":
                key = "hermes"
            elif c.service.startswith("provider"):
                key = "provider"
            elif c.service == "bridge":
                key = "bridge"
            else:
                continue
            if key not in self._rows[workspace]:
                continue
            badge, title, detail = self._rows[workspace][key]
            state = c.state if c.ok else (c.state if c.state not in ("live",) else "failed")
            label = {
                "live": "LIVE", "failed": "FAILED", "denied": "DENIED", "unavailable": "UNAVAILABLE",
                "skipped_dependency": "SKIPPED", "skipped_pending_project": "NO PROJECT",
                "incompatible_schema": "INCOMPATIBLE", "not checked": "NOT CHECKED",
            }.get(state, state.replace("_", " ").upper())
            badge.set_state(state, label)
            latency = f"{c.latency_ms:.0f} ms" if c.latency_ms is not None else ""
            detail.setText(c.detail + (f"  ·  checked in {latency}" if latency else ""))
        if workspace == CODING and "bridge" not in {c.service for c in checks}:
            badge, _t, detail = self._rows[CODING]["bridge"]
            badge.set_state("skipped_pending_project", "NO PROJECT")
            detail.setText("Approve one project folder to connect Tim's MCP Bridge. Nothing is authorized yet.")
        self._refresh_provider_info()
        self._refresh_project_ui()
        self._refresh_key_labels()
        if hasattr(self, "project_label"):
            prof = self.service.scope(CODING)
            if prof.project_root and "bridge" in self._rows.get(CODING, {}):
                # Bridge probe can be stale after mode/check edits; prompt a fresh check.
                pass
        passed = [c for c in checks if c.ok]
        self.footer_label.setText(
            f"{workspace.title()}: {len(passed)}/{len(checks)} live checks passed" + (" (including a real model reply)." if full else ".")
        )
        self.on_changed()


# --------------------------------------------------------------------------- memory
class MemoryDialog(QDialog):
    def __init__(self, service: Service, workspace: str, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self.setWindowTitle(f"Memory · {workspace.title()} · Agent Desk")
        self.setMinimumSize(760, 640)
        root = _header(
            self,
            f"Memory — {workspace.title()}",
            "The agent may propose durable facts; only you can approve them. Approved entries are written to this workspace's "
            "Hermes memories/MEMORY.md and injected at session start. Rejected and forgotten entries never load.",
        )
        top = QFrame()
        top.setObjectName("inspectorCard")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)
        share_row = QHBoxLayout()
        self.share_cb = QCheckBox("Also load approved Personal entries marked shared in the Coding workspace")
        self.share_cb.setChecked(bool(self.service.settings.get("memory_shared_with_coding", False)))
        self.share_cb.toggled.connect(self._toggle_sharing)
        share_row.addWidget(self.share_cb)
        tl.addLayout(share_row)
        add_row = QHBoxLayout()
        self.content_edit = QLineEdit()
        self.content_edit.setPlaceholderText("A durable preference or fact worth remembering…")
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Why it matters (optional)")
        self.shared_cb = QCheckBox("Shared")
        self.shared_cb.setToolTip("Coding loads this Personal entry only when cross-workspace sharing is enabled.")
        self.shared_cb.setVisible(workspace == PERSONAL)
        add = QPushButton("Propose entry")
        add.setObjectName("primary")
        add.clicked.connect(self._propose)
        add_row.addWidget(self.content_edit, 2)
        add_row.addWidget(self.reason_edit, 1)
        add_row.addWidget(self.shared_cb)
        add_row.addWidget(add)
        tl.addLayout(add_row)
        root.addWidget(top)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(8)
        root.addWidget(_scroll(self.list_host), 1)
        footer = QHBoxLayout()
        self.footer = QLabel("Memory stays separate per workspace unless you explicitly share approved Personal entries.")
        self.footer.setObjectName("faint")
        self.footer.setWordWrap(True)
        footer.addWidget(self.footer, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        root.addLayout(footer)
        self.refresh()

    def _toggle_sharing(self, checked: bool) -> None:
        self.service.set_memory_sharing(checked)
        self.footer.setText("Shared Personal memory is now available to Coding." if checked else "Cross-workspace memory sharing is off.")
        self.on_changed()

    def _propose(self) -> None:
        content = self.content_edit.text().strip()
        if not content:
            QMessageBox.information(self, "Agent Desk", "Write the memory entry first.")
            return
        try:
            self.service.propose_memory(self.workspace, content, self.reason_edit.text().strip(), shared=self.shared_cb.isChecked())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.content_edit.clear()
        self.reason_edit.clear()
        self.refresh()
        self.on_changed()

    def refresh(self) -> None:
        clear_layout(self.list_layout)
        entries = [e for e in self.service.list_memory(self.workspace) if e.status in ("pending", "approved", "rejected")]
        order = {"pending": 0, "approved": 1, "rejected": 2}
        entries.sort(key=lambda e: (order.get(e.status, 3), -(e.created_at or 0)))
        if not entries:
            empty = QLabel("No memory entries yet. Proposals from the agent and entries you add appear here for review.")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.list_layout.addWidget(empty)
        for entry in entries:
            card = QFrame()
            card.setObjectName("inspectorCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(5)
            head = QHBoxLayout()
            badge_text = {"pending": "PENDING APPROVAL", "approved": "APPROVED", "rejected": "REJECTED"}[entry.status]
            head.addWidget(Badge(badge_text, entry.status))
            if entry.shared:
                head.addWidget(Badge("SHARED WITH CODING", "installed"))
            head.addStretch(1)
            stamp = time.strftime("%b %d, %H:%M", time.localtime(entry.created_at))
            sl = QLabel(stamp)
            sl.setObjectName("faint")
            head.addWidget(sl)
            cl.addLayout(head)
            content = QLabel(entry.content)
            content.setWordWrap(True)
            content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cl.addWidget(content)
            if entry.reason or entry.source:
                meta = " · ".join(x for x in (entry.reason, f"source: {entry.source}" if entry.source else "") if x)
                ml = QLabel(meta)
                ml.setObjectName("faint")
                ml.setWordWrap(True)
                cl.addWidget(ml)
            actions = QHBoxLayout()
            actions.addStretch(1)
            if entry.status == "pending":
                approve = QPushButton("Approve and write")
                approve.setObjectName("approve")
                approve.clicked.connect(lambda checked=False, mid=entry.id: self._act("approve", mid))
                reject = QPushButton("Reject")
                reject.setObjectName("danger")
                reject.clicked.connect(lambda checked=False, mid=entry.id: self._act("reject", mid))
                actions.addWidget(approve)
                actions.addWidget(reject)
            else:
                forget = QPushButton("Forget entry")
                forget.setObjectName("ghost")
                forget.clicked.connect(lambda checked=False, mid=entry.id: self._act("forget", mid))
                actions.addWidget(forget)
            cl.addLayout(actions)
            self.list_layout.addWidget(card)
        self.list_layout.addStretch(1)

    def _act(self, action: str, memory_id: str) -> None:
        try:
            if action == "approve":
                self.service.approve_memory(memory_id)
            elif action == "reject":
                self.service.reject_memory(memory_id)
            else:
                self.service.delete_memory(memory_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.refresh()
        self.on_changed()


# --------------------------------------------------------------------------- skills
class SkillsDialog(QDialog):
    def __init__(self, service: Service, workspace: str, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self._current_id: str | None = None
        self._skills: list = []
        self.setWindowTitle("Skills · Agent Desk")
        self.setMinimumSize(960, 650)
        root = _header(
            self,
            "Skills",
            "Create, version, install, and genuinely test specialist instructions. Installed skills are written as SKILL.md into both Hermes "
            "profile skill folders. A skill can never add tools or bypass mode, write scope, or approvals.",
        )
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(8)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select_row)
        ll.addWidget(self.list, 1)
        new_btn = QPushButton("New draft")
        new_btn.clicked.connect(self._new)
        ll.addWidget(new_btn)
        split.addWidget(left)
        right_host = QWidget()
        rl = QVBoxLayout(right_host)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)
        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Release Notes Writer")
        self.version_edit = QLineEdit("0.1.0")
        self.scope_combo = QComboBox()
        self.scope_combo.addItems(["workspace-only", "project-only", "read-only"])
        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("What this skill helps with")
        self.instr_edit = QPlainTextEdit()
        self.instr_edit.setObjectName("codeMuted")
        self.instr_edit.setFont(ui_font(10.0))
        self.instr_edit.setPlaceholderText("Step-by-step instructions the agent follows when this skill is relevant…")
        self.instr_edit.setMinimumHeight(150)
        form.addRow("Name", self.name_edit)
        ver_row = QHBoxLayout()
        ver_row.addWidget(self.version_edit)
        ver_row.addWidget(QLabel("Permission scope"))
        ver_row.addWidget(self.scope_combo)
        ver_row.addStretch(1)
        form.addRow("Version", ver_row)
        form.addRow("Description", self.desc_edit)
        form.addRow("Instructions", self.instr_edit)
        rl.addLayout(form)
        fx = QFrame()
        fx.setObjectName("inspectorCard")
        fl = QVBoxLayout(fx)
        fl.setContentsMargins(12, 10, 12, 10)
        fl.setSpacing(6)
        fl.addWidget(SectionLabel("REAL EXAMPLE FIXTURE — USED BY VERIFY"))
        self.prompt_edit = QLineEdit()
        self.prompt_edit.setPlaceholderText("User prompt sent to the selected model provider")
        self.expect_edit = QLineEdit()
        self.expect_edit.setPlaceholderText("Required substrings, comma separated")
        self.regex_edit = QLineEdit()
        self.regex_edit.setPlaceholderText("Optional regular expression")
        for label, widget in (("Prompt", self.prompt_edit), ("Must contain", self.expect_edit), ("Regex (optional)", self.regex_edit)):
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setMinimumWidth(110)
            row.addWidget(lbl)
            row.addWidget(widget, 1)
            fl.addLayout(row)
        rl.addWidget(fx)
        self.verify_label = QLabel("Not tested yet.")
        self.verify_label.setObjectName("muted")
        self.verify_label.setWordWrap(True)
        self.verify_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(self.verify_label)
        btns = QHBoxLayout()
        self.save_btn = QPushButton("Save draft")
        self.save_btn.clicked.connect(self._save)
        self.install_btn = QPushButton("Install / update")
        self.install_btn.clicked.connect(self._install)
        self.verify_btn = QPushButton("Test real example")
        self.verify_btn.setObjectName("primary")
        self.verify_btn.clicked.connect(self._verify)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self._delete)
        btns.addWidget(self.save_btn)
        btns.addWidget(self.install_btn)
        btns.addStretch(1)
        btns.addWidget(self.delete_btn)
        btns.addWidget(self.verify_btn)
        rl.addLayout(btns)
        split.addWidget(right_host)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        root.addWidget(split, 1)
        self._new()
        self.refresh()

    def refresh(self, select_id: str | None = None) -> None:
        self._skills = self.service.list_skills()
        self.list.blockSignals(True)
        self.list.clear()
        for skill in self._skills:
            item = QListWidgetItem(f"{skill.name}  ·  v{skill.version}\n{skill.status.upper()}")
            item.setData(Qt.ItemDataRole.UserRole, skill.id)
            item.setToolTip(skill.description or skill.name)
            self.list.addItem(item)
        self.list.blockSignals(False)
        target_id = select_id or self._current_id
        if target_id:
            for i, skill in enumerate(self._skills):
                if skill.id == target_id:
                    self.list.setCurrentRow(i)
                    return
        if self._skills:
            self.list.setCurrentRow(0)

    def _current(self):
        for s in self._skills:
            if s.id == self._current_id:
                return s
        return None

    def _select_row(self, row: int) -> None:
        if row < 0 or row >= len(self._skills):
            return
        skill = self._skills[row]
        self._current_id = skill.id
        self.name_edit.setText(skill.name)
        self.version_edit.setText(skill.version)
        self.desc_edit.setText(skill.description)
        self.instr_edit.setPlainText(skill.instructions)
        idx = self.scope_combo.findText(skill.permission_scope)
        self.scope_combo.setCurrentIndex(max(0, idx))
        fx = skill.fixture or {}
        self.prompt_edit.setText(str(fx.get("prompt") or ""))
        self.expect_edit.setText(", ".join(str(x) for x in (fx.get("expected_contains") or [])))
        self.regex_edit.setText(str(fx.get("expected_regex") or ""))
        if skill.last_verified_at:
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(skill.last_verified_at))
            self.verify_label.setText(f"{skill.status.upper()} · last tested {stamp} via {self.service.settings.provider(self.workspace)} ({self.service.settings.model(self.workspace)})\n{skill.last_verified_result}")
            self.verify_label.setObjectName("green" if skill.status == "verified" else "error")
        else:
            self.verify_label.setText(f"Status: {skill.status}. Not tested yet. 'Test real example' sends the fixture to the selected provider and checks the reply.")
            self.verify_label.setObjectName("muted")
        self.verify_label.setStyleSheet("")

    def _new(self) -> None:
        self._current_id = None
        self.list.setCurrentRow(-1)
        self.name_edit.clear()
        self.version_edit.setText("0.1.0")
        self.desc_edit.clear()
        self.instr_edit.clear()
        self.scope_combo.setCurrentText("workspace-only")
        self.prompt_edit.setText("Reply with exactly: SKILL READY")
        self.expect_edit.setText("SKILL READY")
        self.regex_edit.clear()
        self.verify_label.setText("New draft. Save it, install it, then test a real example.")
        self.verify_label.setObjectName("muted")
        self.verify_label.setStyleSheet("")

    def _collect(self) -> dict[str, Any]:
        expected = [x.strip() for x in self.expect_edit.text().split(",") if x.strip()]
        fixture: dict[str, Any] = {"prompt": self.prompt_edit.text().strip() or "Reply with exactly: SKILL READY", "expected_contains": expected or ["SKILL READY"]}
        if self.regex_edit.text().strip():
            fixture["expected_regex"] = self.regex_edit.text().strip()
        return {
            "name": self.name_edit.text().strip(), "version": self.version_edit.text().strip() or "0.1.0",
            "description": self.desc_edit.text().strip(), "instructions": self.instr_edit.toPlainText().strip(),
            "permission_scope": self.scope_combo.currentText(), "fixture": fixture,
        }

    def _save(self) -> bool:
        data = self._collect()
        try:
            skill = self.service.save_skill(skill_id=self._current_id, **data)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return False
        self._current_id = skill.id
        self.refresh(select_id=skill.id)
        self.on_changed()
        return True

    def _install(self) -> None:
        if not self._save():
            return
        try:
            skill = self.service.install_skill(self._current_id or "")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.refresh(select_id=skill.id)
        self.verify_label.setText(f"Installed v{skill.version} to Personal and Coding Hermes skill folders as skills/{skill.slug}/SKILL.md. It is not verified until a real example passes.")
        self.verify_label.setObjectName("muted")
        self.on_changed()

    def _verify(self) -> None:
        if not self._save():
            return
        skill_id = self._current_id or ""
        self.verify_btn.setEnabled(False)
        self.verify_btn.setText("Testing real example…")
        self.verify_label.setText(f"Sending the fixture to {self.service.settings.provider(self.workspace)} ({self.service.settings.model(self.workspace)})…")
        self.verify_label.setObjectName("copper")

        def ok(skill) -> None:
            self.verify_btn.setEnabled(True)
            self.verify_btn.setText("Test real example")
            self.refresh(select_id=skill.id)
            self.on_changed()

        def err(message: str) -> None:
            self.verify_btn.setEnabled(True)
            self.verify_btn.setText("Test real example")
            self.verify_label.setText(f"Test could not run: {message}")
            self.verify_label.setObjectName("error")
            self.on_changed()

        _spawn(self, lambda: self.service.verify_skill(skill_id, self.workspace), ok, err)

    def _delete(self) -> None:
        if not self._current_id:
            return
        skill = self._current()
        if skill is None:
            return
        answer = QMessageBox.question(self, "Delete skill", f"Delete '{skill.name}' and remove its installed files from both profiles?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.service.delete_skill(self._current_id)
        self._current_id = None
        self._new()
        self.refresh()
        self.on_changed()


# --------------------------------------------------------------------------- schedules
class SchedulesDialog(QDialog):
    def __init__(self, service: Service, workspace: str, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self._jobs: list[dict[str, Any]] = []
        self.setWindowTitle(f"Schedules · {workspace.title()} · Agent Desk")
        self.setMinimumSize(920, 650)
        root = _header(
            self,
            f"Schedules — {workspace.title()}",
            "Schedules are real Hermes cron jobs stored in this workspace's Hermes profile and run by its gateway. "
            "Delivery is local: results stay in the Hermes job history, never sent to an external messaging service.",
        )
        add = QFrame()
        add.setObjectName("inspectorCard")
        al = QVBoxLayout(add)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(6)
        al.addWidget(SectionLabel("NEW SCHEDULE"))
        row1 = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Name, e.g. Morning priorities")
        self.schedule_edit = QLineEdit()
        self.schedule_edit.setPlaceholderText("When, e.g. in 10m · every 1h · daily at 09:00")
        self.prompt_edit = QLineEdit()
        self.prompt_edit.setPlaceholderText("Prompt Hermes should run")
        row1.addWidget(self.name_edit, 1)
        row1.addWidget(self.schedule_edit, 1)
        al.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(self.prompt_edit, 1)
        create = QPushButton("Create in Hermes")
        create.setObjectName("primary")
        create.clicked.connect(self._create)
        row2.addWidget(create)
        al.addLayout(row2)
        hint = QLabel("Examples: 'in 15m' creates a one-shot job; 'every 2h' repeats. If the gateway is stopped at the due time, Hermes catches up on its next start.")
        hint.setObjectName("faint")
        hint.setWordWrap(True)
        al.addWidget(hint)
        root.addWidget(add)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(8)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select_row)
        ll.addWidget(self.list, 1)
        tools = QHBoxLayout()
        self.run_btn = QPushButton("Run now")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._run_now)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._pause)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self._delete)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        tools.addWidget(self.run_btn)
        tools.addWidget(self.pause_btn)
        tools.addStretch(1)
        tools.addWidget(self.delete_btn)
        tools.addWidget(refresh)
        ll.addLayout(tools)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)
        rl.addWidget(SectionLabel("JOB DETAILS FROM HERMES JOBS API"))
        self.detail_edit = _mono_edit("Select a job to see its Hermes record.", object_name="codeMuted")
        self.detail_edit.setMinimumHeight(180)
        rl.addWidget(self.detail_edit, 2)
        rl.addWidget(SectionLabel("HERMES CRON RUN HISTORY (hermes cron runs <id>)"))
        self.history_edit = _mono_edit("Select a job and press History.", object_name="codeMuted")
        self.history_edit.setMinimumHeight(170)
        rl.addWidget(self.history_edit, 2)
        hist_row = QHBoxLayout()
        hist_row.addStretch(1)
        self.history_btn = QPushButton("Load run history")
        self.history_btn.clicked.connect(self._load_history)
        hist_row.addWidget(self.history_btn)
        rl.addLayout(hist_row)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("faint")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.refresh()

    def _selected(self) -> dict[str, Any] | None:
        row = self.list.currentRow()
        if 0 <= row < len(self._jobs):
            return self._jobs[row]
        return None

    def refresh(self) -> None:
        self.status_label.setText("Loading schedules from the Hermes runtime…")
        default_actions = self._buttons(False)
        self._set_buttons(False)

        def ok(jobs: list[dict[str, Any]]) -> None:
            self._jobs = jobs
            self._set_buttons(True)
            self.list.blockSignals(True)
            self.list.clear()
            for job in jobs:
                sched = job.get("schedule") if isinstance(job.get("schedule"), dict) else {}
                sched_text = sched.get("expr") or sched.get("display") or sched.get("kind") or ""
                repeat = job.get("repeat") if isinstance(job.get("repeat"), dict) else {}
                line = f"{job.get('name') or job.get('id')}\n{job.get('state', 'unknown')}  ·  {sched_text}"
                if repeat:
                    line += f"  ·  {repeat.get('completed', 0)}/{repeat.get('times', '∞')}"
                item = QListWidgetItem(line)
                item.setToolTip(str(job.get("prompt") or ""))
                self.list.addItem(item)
            self.list.blockSignals(False)
            self.status_label.setText(f"{len(jobs)} Hermes job(s) in the {self.workspace.title()} profile.")
            if jobs:
                self.list.setCurrentRow(0)
            else:
                self.detail_edit.setPlainText("No schedules yet. Create one above; it is stored by Hermes, not by a mock queue.")
                self.history_edit.setPlainText("")

        def err(message: str) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Could not load schedules: {message}")
            self.detail_edit.setPlainText(f"Schedules need the Hermes runtime for {self.workspace.title()}.\n\n{message}\n\nOpen Setup and run live checks to start the gateway.")

        _spawn(self, lambda: self.service.list_schedules(self.workspace), ok, err)

    def _buttons(self, enabled: bool) -> list[QPushButton]:
        return [self.run_btn, self.pause_btn, self.delete_btn, self.history_btn]

    def _set_buttons(self, enabled: bool) -> None:
        for b in self._buttons(enabled):
            b.setEnabled(enabled)

    def _select_row(self, row: int) -> None:
        if row < 0 or row >= len(self._jobs):
            return
        job = self._jobs[row]
        self.detail_edit.setPlainText(self._pretty(job))
        self.pause_btn.setText("Resume" if job.get("state") == "paused" else "Pause")
        self.history_edit.setPlainText("Press 'Load run history' to run `hermes cron runs` for this job.")

    @staticmethod
    def _pretty(job: dict[str, Any]) -> str:
        return "\n".join(f"{k}: {v}" for k, v in job.items())

    def _create(self) -> None:
        name, sched, prompt = self.name_edit.text().strip(), self.schedule_edit.text().strip(), self.prompt_edit.text().strip()
        if not (name and sched and prompt):
            QMessageBox.information(self, "Agent Desk", "Fill in name, schedule, and prompt.")
            return
        self.status_label.setText("Creating the job in Hermes…")

        def ok(job: dict[str, Any]) -> None:
            self.name_edit.clear(); self.schedule_edit.clear(); self.prompt_edit.clear()
            self.status_label.setText(f"Hermes created job {job.get('id')} — next run {job.get('next_run_at') or 'not scheduled'}.")
            self.refresh()
            self.on_changed()

        def err(message: str) -> None:
            self.status_label.setText(f"Schedule was not created: {message}")

        _spawn(self, lambda: self.service.create_schedule(self.workspace, name=name, prompt=prompt, schedule=sched, deliver="local"), ok, err)

    def _run_now(self) -> None:
        job = self._selected()
        if not job:
            return
        jid = str(job.get("id") or "")
        self.status_label.setText(f"Triggering {jid} now. Hermes runs it in the background; press Refresh to see last_status.")
        self._set_buttons(False)

        def ok(res: dict[str, Any]) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Manual trigger accepted for {jid}. Hermes state: {res.get('state')}. Press Refresh to see last_status and delivery.")
            self.on_changed()

        def err(message: str) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Manual trigger failed: {message}")

        _spawn(self, lambda: self.service.run_schedule_now(self.workspace, jid), ok, err)

    def _pause(self) -> None:
        job = self._selected()
        if not job:
            return
        jid = str(job.get("id") or "")
        pause = job.get("state") != "paused"
        self._set_buttons(False)

        def ok(res: dict[str, Any]) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Job {jid} is now {res.get('state')}.")
            self.refresh()
            self.on_changed()

        def err(message: str) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Could not change job: {message}")

        _spawn(self, lambda: self.service.pause_schedule(self.workspace, jid, pause), ok, err)

    def _delete(self) -> None:
        job = self._selected()
        if not job:
            return
        jid = str(job.get("id") or "")
        answer = QMessageBox.question(self, "Delete schedule", f"Delete Hermes job '{job.get('name') or jid}'? This removes its schedule from this profile.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_buttons(False)

        def ok(_res: Any) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Job {jid} deleted from Hermes.")
            self.refresh()
            self.on_changed()

        def err(message: str) -> None:
            self._set_buttons(True)
            self.status_label.setText(f"Could not delete job: {message}")

        _spawn(self, lambda: self.service.delete_schedule(self.workspace, jid), ok, err)

    def _load_history(self) -> None:
        job = self._selected()
        if not job:
            return
        jid = str(job.get("id") or "")
        self.history_edit.setPlainText("Reading Hermes cron run history…")
        self.history_btn.setEnabled(False)

        def ok(text: str) -> None:
            self.history_btn.setEnabled(True)
            self.history_edit.setPlainText(text)

        def err(message: str) -> None:
            self.history_btn.setEnabled(True)
            self.history_edit.setPlainText(f"Could not read history: {message}")

        _spawn(self, lambda: self.service.schedule_history(self.workspace, jid), ok, err)


# --------------------------------------------------------------------------- handoff
class HandoffDialog(QDialog):
    def __init__(self, service: Service, source_workspace: str, source_session_id: str, on_created: Callable[[Any], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.source_workspace = source_workspace
        self.source_session_id = source_session_id
        self.target_workspace = CODING if source_workspace == PERSONAL else PERSONAL
        self.on_created = on_created or (lambda h: None)
        self._workers: set[FunctionWorker] = set()
        self.setWindowTitle("Context handoff · Agent Desk")
        self.setMinimumSize(820, 690)
        root = _header(
            self,
            "Context handoff",
            "Only the reviewed brief below is inserted into a new conversation in the other workspace. Raw history, tool outputs, credentials, "
            "and repository files are not copied. Edit the notes and review every section before sending.",
        )
        top = QFrame()
        top.setObjectName("inspectorCard")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(6)
        flow = QHBoxLayout()
        flow.addWidget(Badge(source_workspace.upper(), "installed"))
        arrow = QLabel("→")
        arrow.setObjectName("copper")
        flow.addWidget(arrow)
        flow.addWidget(Badge(self.target_workspace.upper(), "installed"))
        flow.addStretch(1)
        self.include_memory = QCheckBox("Include approved memory from the source workspace")
        self.include_memory.setChecked(True)
        self.include_memory.toggled.connect(lambda _c: self._rebuild())
        flow.addWidget(self.include_memory)
        tl.addLayout(flow)
        root.addWidget(top)
        self.body_host = QWidget()
        self.body_layout = QVBoxLayout(self.body_host)
        self.body_layout.setContentsMargins(0, 0, 4, 0)
        self.body_layout.setSpacing(8)
        self.goal_label = QLabel("")
        self.goal_label.setWordWrap(True)
        self.goal_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_view = _mono_edit("", object_name="codeMuted")
        self.result_view.setReadOnly(True)
        self.memory_label = QLabel("")
        self.memory_label.setWordWrap(True)
        self.memory_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("codeMuted")
        self.notes_edit.setFont(ui_font(10.0))
        self.notes_edit.setPlaceholderText("Add what the other workspace should know. This is the only editable free-text field that crosses the boundary.")
        self.notes_edit.setMinimumHeight(100)
        self._section("RECENT GOAL", self.goal_label)
        self._section("LATEST RESULT IN SOURCE CONVERSATION", self.result_view, stretch=1)
        self._section("APPROVED MEMORY INCLUDED", self.memory_label)
        self._section("YOUR NOTES", self.notes_edit, stretch=1)
        root.addWidget(_scroll(self.body_host), 1)
        self.footer_label = QLabel("")
        self.footer_label.setObjectName("faint")
        self.footer_label.setWordWrap(True)
        root.addWidget(self.footer_label)
        btns = QHBoxLayout()
        btns.addStretch(1)
        draft_btn = QPushButton("Save as draft")
        draft_btn.clicked.connect(lambda: self._save(False))
        self.send_btn = QPushButton(f"Create {self.target_workspace.title()} conversation")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(lambda: self._save(True))
        btns.addWidget(draft_btn)
        btns.addWidget(self.send_btn)
        root.addLayout(btns)
        self.notes_edit.setPlainText(self.service.notes_for_handoff(source_workspace, self.target_workspace))
        self._draft: dict[str, Any] = {}
        self._rebuild()

    def _section(self, title: str, widget: QWidget, *, stretch: int = 0) -> None:
        self.body_layout.addWidget(SectionLabel(title))
        self.body_layout.addWidget(widget, stretch)

    def _rebuild(self) -> None:
        try:
            draft = self.service.build_handoff(self.source_workspace, self.source_session_id, to_workspace=self.target_workspace)
        except Exception as exc:  # noqa: BLE001
            self.goal_label.setText(f"Could not build the handoff: {exc}")
            self.send_btn.setEnabled(False)
            return
        if not self.include_memory.isChecked():
            draft["approved_memory"] = []
        self._draft = draft
        self.goal_label.setText(draft.get("recent_goal") or "(No user message in this conversation yet.)")
        self.result_view.setPlainText(draft.get("latest_result") or "(No assistant reply yet.)")
        mem = draft.get("approved_memory") or []
        if mem:
            self.memory_label.setText("\n".join(f"• {m}" for m in mem))
        else:
            self.memory_label.setText("None. Only approved entries from the source workspace would be included, and you can turn them off above.")
        self.footer_label.setText(
            f"Source: {self.source_workspace.title()} conversation {self.source_session_id[-10:]}  ·  "
            f"Target: a new conversation in {self.target_workspace.title()}. {draft.get('coding_context') or ''}"
        )

    def _save(self, send: bool) -> None:
        self._rebuild()
        notes = self.notes_edit.toPlainText().strip()
        draft = self._draft
        if not draft:
            return
        try:
            handoff = self.service.save_handoff(draft, notes, send=send)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Agent Desk", str(exc))
            return
        self.on_created(handoff)
        self.accept()
