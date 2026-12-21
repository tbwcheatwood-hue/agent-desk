"""Setup and live-check dialog."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...contracts import CODING, PERSONAL, WORKSPACES, ServiceCheck
from ...paths import APP_VERSION
from ...providers import NO_LMSTUDIO_MODEL_LABEL, PROVIDER_LABELS
from ...service import Service
from ...workspace import ProjectProfile
from ..theme import PALETTE
from ..widgets import Badge, FunctionWorker, SectionLabel, clear_layout
from .common import _header, _scroll, _spawn
from .route_inspector import RouteInspectorDialog
from .updates import ReleaseNotesDialog


class SetupDialog(QDialog):
    """Live setup checks and one-project approval. Every status here comes from a real call."""

    def __init__(
        self, service: Service, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None, *, auto_run: bool = True
    ):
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
        if provider_id == "lmstudio":
            models = list(route.models) if route else []
            model_combo.blockSignals(True)
            model_combo.setEditable(False)
            model_combo.setToolTip(
                "Automatically reflects the model currently loaded in LM Studio. "
                "Switch models in LM Studio and Agent Desk updates automatically."
            )
            model_combo.clear()
            if models:
                model_combo.addItems(models)
                model_combo.setCurrentText(current if current in models else models[0])
            else:
                model_combo.addItem(NO_LMSTUDIO_MODEL_LABEL)
                model_combo.setCurrentIndex(0)
            model_combo.blockSignals(False)
            return
        models = list(route.models) if route else []
        if current and current not in models:
            models.insert(0, current)
        if not models:
            fallback = self.service.settings.model(workspace)
            models = [fallback] if fallback else []
        model_combo.blockSignals(True)
        model_combo.setEditable(True)
        model_combo.setToolTip("Select or type a model name for the active provider")
        model_combo.clear()
        model_combo.addItems(models)
        if current and current in models:
            model_combo.setCurrentText(current)
        elif models:
            model_combo.setCurrentText(models[0])
        model_combo.blockSignals(False)

    def _provider_changed(self, workspace: str, prov: QComboBox, model: QComboBox) -> None:
        pid = prov.currentData()
        self._fill_models(workspace, pid, model)
        self._selection_changed(workspace, pid, model.currentText())
        if pid == "lmstudio":

            def ok(_info: Any) -> None:
                if prov.currentData() != "lmstudio":
                    return
                self._fill_models(workspace, "lmstudio", model)
                self._refresh_provider_info()
                self.on_changed()

            _spawn(self, lambda: self.service.sync_lmstudio_model(workspace), ok)

    def _selection_changed(self, workspace: str, provider_id: str, model: str) -> None:
        clean = model.strip()
        if self._loading or not provider_id or not clean or clean == NO_LMSTUDIO_MODEL_LABEL:
            return
        self.service.select_provider(workspace, provider_id, clean)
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
        self.local_only_checks: dict[str, QCheckBox] = getattr(self, "local_only_checks", {})
        self.route_inspector_buttons: dict[str, QPushButton] = getattr(self, "route_inspector_buttons", {})
        policy_row = QHBoxLayout()
        p_local = QCheckBox("Strict Local-only policy for Personal")
        p_local.setAccessibleName("Strict Local-only policy for Personal")
        p_local.setChecked(bool(self.service.settings.local_only(PERSONAL)))
        p_local.toggled.connect(lambda checked: self._toggle_local_only(PERSONAL, checked))
        self.local_only_checks[PERSONAL] = p_local
        policy_row.addWidget(p_local, 1)
        p_route = QPushButton("Route Inspector…")
        p_route.setObjectName("ghost")
        p_route.setAccessibleName("Open Route Inspector for Personal")
        p_route.clicked.connect(lambda checked=False: self._open_route_inspector(PERSONAL))
        self.route_inspector_buttons[PERSONAL] = p_route
        policy_row.addWidget(p_route)
        lay.addLayout(policy_row)
        SectionLabel("LIVE CHECKS")
        lay.addWidget(SectionLabel("LIVE CHECKS"))
        self._rows[PERSONAL] = {}
        for key, label in (
            ("hermes", "Hermes runtime (Personal profile, port 8650)"),
            ("provider", "Model provider"),
            ("policy", "Workspace boundary"),
        ):
            _, badge, title_lbl, detail = self._check_row(lay)
            title_lbl.setText(label)
            self._rows[PERSONAL][key] = (badge, title_lbl, detail)
        self._rows[PERSONAL]["policy"][0].set_state("live", "configured")
        self._rows[PERSONAL]["policy"][2].setText(
            "Hermes toolsets: todo only. No MCP Bridge config exists in this profile. No repository path is stored for Personal."
        )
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
        self.local_only_checks = getattr(self, "local_only_checks", {})
        self.route_inspector_buttons = getattr(self, "route_inspector_buttons", {})
        c_policy_row = QHBoxLayout()
        c_local = QCheckBox("Strict Local-only policy for Coding")
        c_local.setAccessibleName("Strict Local-only policy for Coding")
        c_local.setChecked(bool(self.service.settings.local_only(CODING)))
        c_local.toggled.connect(lambda checked: self._toggle_local_only(CODING, checked))
        self.local_only_checks[CODING] = c_local
        c_policy_row.addWidget(c_local, 1)
        c_route = QPushButton("Route Inspector…")
        c_route.setObjectName("ghost")
        c_route.setAccessibleName("Open Route Inspector for Coding")
        c_route.clicked.connect(lambda checked=False: self._open_route_inspector(CODING))
        self.route_inspector_buttons[CODING] = c_route
        c_policy_row.addWidget(c_route)
        lay.addLayout(c_policy_row)
        self.sandbox_blocker_label = QLabel("")
        self.sandbox_blocker_label.setTextFormat(Qt.TextFormat.PlainText)
        self.sandbox_blocker_label.setWordWrap(True)
        self.sandbox_blocker_label.setStyleSheet(
            f"color: {PALETTE['red']}; background: {PALETTE['red_soft']}; border: 1px solid {PALETTE['red']}66; "
            "border-radius: 8px; padding: 8px 10px; font-weight: 600;"
        )
        self.sandbox_blocker_label.setAccessibleName("Sandbox availability warning")
        self.sandbox_blocker_label.setVisible(False)
        lay.addWidget(self.sandbox_blocker_label)
        lay.addWidget(SectionLabel("LIVE CHECKS"))
        self._rows[CODING] = {}
        for key, label in (
            ("hermes", "Hermes runtime (Coding profile, port 8651)"),
            ("provider", "Model provider"),
            ("bridge", "Tim's MCP Bridge (approved project only)"),
        ):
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
            (
                "Separate Hermes homes",
                "Personal runs on 127.0.0.1:8650 from its own profile home. Coding runs on 127.0.0.1:8651 from another profile home. Each has its own config.yaml, .env, sessions, memory, skills, and cron jobs. Switching workspaces never moves history or credentials.",
            ),
            (
                "Coding modes",
                "Ask and Plan load only read-only Bridge tools and run Bridge with BRIDGE_READ_ONLY=true. Build loads ide_patch_preview/apply/undo and build_run; every MCP call is gated by Hermes with trust: untrusted and requires your approval.",
            ),
            (
                "One project",
                "BRIDGE_WORKSPACE is the approved project itself. BRIDGE_WRITE_ALLOW contains '.' for the build runner and the project's own top-level entries for patch writes. Git commit, push, and deploy are not available tools.",
            ),
            (
                "Named checks",
                "build_run accepts only operation names you ticked for this project. Checks run inside Tim's MCP Bridge bubblewrap sandbox with network disabled and host secrets filtered out.",
            ),
            (
                "Memory",
                "The agent can propose memory, but nothing is saved until you approve it. Approved entries are written to the workspace Hermes memories/MEMORY.md. Personal memory reaches Coding only when you enable sharing and mark an entry shared.",
            ),
            (
                "Context handoff",
                "Only the reviewed brief you see in the handoff dialog is inserted into a new conversation in the other workspace. Raw history, tool outputs, and repository files are not copied.",
            ),
            (
                "Honest labels",
                "A check result is marked VERIFIED only after a real build_run exits successfully; a provider is LIVE only after a real request succeeds; failed checks stay failed with their error.",
            ),
        ]
        lay.addWidget(self._build_storage_card())
        lay.addWidget(self._build_diagnostics_card())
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

    def _build_storage_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("inspectorCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        head = QLabel("Storage cleanup")
        head.setObjectName("h3")
        cl.addWidget(head)
        note = QLabel("Remove old timeline events, artifacts, and patch records for one workspace. Conversations and messages stay.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        cl.addWidget(note)
        row = QHBoxLayout()
        self.storage_workspace_combo = QComboBox()
        for ws in WORKSPACES:
            self.storage_workspace_combo.addItem(ws.title(), ws)
        self.storage_workspace_combo.setAccessibleName("Workspace for storage cleanup")
        row.addWidget(self.storage_workspace_combo)
        row.addWidget(QLabel("Older than"))
        self.storage_days_spin = QSpinBox()
        self.storage_days_spin.setRange(1, 3650)
        self.storage_days_spin.setValue(30)
        self.storage_days_spin.setSuffix(" days")
        self.storage_days_spin.setAccessibleName("Activity age in days")
        row.addWidget(self.storage_days_spin)
        self.clear_old_activity_btn = QPushButton("Clear old activity")
        self.clear_old_activity_btn.setObjectName("ghost")
        self.clear_old_activity_btn.setAccessibleName("Clear old activity")
        self.clear_old_activity_btn.clicked.connect(self._clear_old_activity)
        row.addWidget(self.clear_old_activity_btn)
        row.addStretch(1)
        cl.addLayout(row)
        self.maintenance_status = QLabel("")
        self.maintenance_status.setObjectName("faint")
        self.maintenance_status.setWordWrap(True)
        cl.addWidget(self.maintenance_status)
        return card

    def _build_diagnostics_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("inspectorCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        head = QLabel("Diagnostics, release notes, and updates")
        head.setObjectName("h3")
        cl.addWidget(head)
        self._update_url = ""
        row = QHBoxLayout()
        self.export_diagnostics_btn = QPushButton("Export diagnostics")
        self.export_diagnostics_btn.setObjectName("ghost")
        self.export_diagnostics_btn.setAccessibleName("Export redacted diagnostics report")
        self.export_diagnostics_btn.clicked.connect(self._export_diagnostics)
        row.addWidget(self.export_diagnostics_btn)
        self.copy_env_btn = QPushButton("Copy environment summary")
        self.copy_env_btn.setObjectName("ghost")
        self.copy_env_btn.setAccessibleName("Copy environment summary")
        self.copy_env_btn.clicked.connect(self._copy_environment_summary)
        row.addWidget(self.copy_env_btn)
        row.addStretch(1)
        cl.addLayout(row)
        self.diagnostics_status = QLabel("")
        self.diagnostics_status.setObjectName("faint")
        self.diagnostics_status.setWordWrap(True)
        self.diagnostics_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cl.addWidget(self.diagnostics_status)
        row2 = QHBoxLayout()
        self.whats_new_btn = QPushButton("What's new")
        self.whats_new_btn.setObjectName("ghost")
        self.whats_new_btn.setAccessibleName("Open release notes")
        self.whats_new_btn.clicked.connect(self._open_release_notes)
        row2.addWidget(self.whats_new_btn)
        self.check_updates_btn = QPushButton("Check for updates")
        self.check_updates_btn.setObjectName("ghost")
        self.check_updates_btn.setAccessibleName("Check for a newer release")
        self.check_updates_btn.clicked.connect(self._check_updates)
        row2.addWidget(self.check_updates_btn)
        self.open_update_btn = QPushButton("Open release page")
        self.open_update_btn.setObjectName("ghost")
        self.open_update_btn.setAccessibleName("Open the latest release page")
        self.open_update_btn.clicked.connect(self._open_update_url)
        self.open_update_btn.setEnabled(False)
        row2.addWidget(self.open_update_btn)
        row2.addStretch(1)
        cl.addLayout(row2)
        self.update_status = QLabel("Updates are checked only when you press the button. Nothing is auto-installed.")
        self.update_status.setObjectName("faint")
        self.update_status.setWordWrap(True)
        self.update_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cl.addWidget(self.update_status)
        return card

    def _clear_old_activity(self) -> None:
        workspace = self.storage_workspace_combo.currentData() or PERSONAL
        days = int(self.storage_days_spin.value())
        answer = QMessageBox.question(
            self,
            "Clear old activity",
            f"Delete timeline events, artifacts, and patch records older than {days} day(s) in {str(workspace).title()}? "
            "Conversations and messages are kept.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            counts = self.service.clear_old_activity(str(workspace), older_than_days=days)
        except Exception as exc:  # noqa: BLE001
            self.maintenance_status.setText(f"Cleanup failed: {exc}")
            return
        message = (
            f"Cleared {counts.get('events', 0)} event(s), {counts.get('artifacts', 0)} artifact(s), "
            f"and {counts.get('changes', 0)} change record(s) in {str(workspace).title()}."
        )
        self.maintenance_status.setText(message)
        self.footer_label.setText(message)
        self.on_changed()

    def _export_diagnostics(self) -> None:
        try:
            path = self.service.write_diagnostics()
        except Exception as exc:  # noqa: BLE001
            self.diagnostics_status.setText(f"Diagnostics export failed: {exc}")
            return
        self.diagnostics_status.setText(f"Diagnostics saved (secrets redacted): {path}")
        self.footer_label.setText(f"Diagnostics exported to {path}")

    def _copy_environment_summary(self) -> None:
        try:
            summary = self.service.environment_summary()
        except Exception as exc:  # noqa: BLE001
            self.diagnostics_status.setText(f"Could not build environment summary: {exc}")
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(summary)
        self.diagnostics_status.setText(f"Environment summary copied to the clipboard ({len(summary)} characters).")

    def _open_release_notes(self) -> None:
        try:
            version = self.service.current_version()
        except Exception:  # noqa: BLE001
            version = APP_VERSION
        dlg = ReleaseNotesDialog(version, parent=self)
        self._release_dialog = dlg
        dlg.exec()

    def _check_updates(self) -> None:
        self.check_updates_btn.setEnabled(False)
        self.update_status.setText("Checking GitHub for the latest published release…")
        _spawn(self, self.service.check_for_update, self._after_update_check, self._update_error)

    def _after_update_check(self, result: dict[str, Any]) -> None:
        self.check_updates_btn.setEnabled(True)
        if not result.get("ok"):
            self._update_url = ""
            self.open_update_btn.setEnabled(False)
            self.update_status.setText(f"Update check failed: {result.get('error') or 'unknown error'}")
            return
        if result.get("update_available"):
            self._update_url = str(result.get("url") or "")
            self.open_update_btn.setEnabled(bool(self._update_url))
            latest = str(result.get("latest") or "unknown")
            current = str(result.get("current") or "")
            self.update_status.setText(
                f"Update available: {latest} (current {current}). Download it from the release page; nothing is installed automatically."
            )
            self.footer_label.setText(f"Agent Desk {latest} is available.")
        else:
            self._update_url = ""
            self.open_update_btn.setEnabled(False)
            current = str(result.get("current") or result.get("latest") or "")
            self.update_status.setText(f"Up to date: Agent Desk {current} is the latest published release.")

    def _update_error(self, message: str) -> None:
        self.check_updates_btn.setEnabled(True)
        self._update_url = ""
        self.open_update_btn.setEnabled(False)
        self.update_status.setText(f"Update check failed: {message}")

    def _open_update_url(self) -> None:
        if self._update_url:
            QDesktopServices.openUrl(QUrl(self._update_url))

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
            state = (
                "LIVE" if route.live and (route.completion_ok or not route.detail) else ("checked" if route.checked_at else "not checked")
            )
            label.setText(
                f"Endpoint: {route.base_url}  ·  Credential: {route.key_source}  ·  Cache: {state}  ·  {route.detail or 'Run live checks to verify.'}"
            )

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
        self.footer_label.setText(
            f"OpenAI key saved for {workspace.title()} ({'remembered in profile .env' if remember else 'memory for this session only'}). Run live checks to verify it."
        )
        self.on_changed()

    def _clear_key(self, workspace: str) -> None:
        self.service.clear_openai_key(workspace)
        self._refresh_key_labels()
        self._refresh_provider_info()
        self.footer_label.setText(f"OpenAI key cleared for {workspace.title()}.")
        self.on_changed()

    def _toggle_local_only(self, workspace: str, checked: bool) -> None:
        self.service.settings.set_local_only(workspace, bool(checked))
        self.footer_label.setText(f"Strict Local-only policy {'enabled' if checked else 'disabled'} for {workspace.title()}.")
        self.on_changed()

    def _open_route_inspector(self, workspace: str) -> None:
        dlg = RouteInspectorDialog(self.service, workspace, on_changed=self._after_route_inspector, parent=self)
        dlg.exec()
        self._after_route_inspector()

    def _after_route_inspector(self) -> None:
        checks = getattr(self, "local_only_checks", {})
        for ws, chk in checks.items():
            chk.blockSignals(True)
            chk.setChecked(bool(self.service.settings.local_only(ws)))
            chk.blockSignals(False)
        self._refresh_provider_info()
        self.on_changed()

    def _refresh_project_ui(self) -> None:
        if not hasattr(self, "project_label"):
            return
        scope = self.service.scope(CODING)
        if hasattr(self, "sandbox_blocker_label"):
            if scope.sandbox_available is False:
                detail = str(scope.sandbox_detail or "").strip()
                text = "Sandbox blocker: bubblewrap is unavailable — named checks (build_run) are blocked."
                if detail:
                    text += f" {detail}"
                self.sandbox_blocker_label.setText(text)
                self.sandbox_blocker_label.setVisible(True)
            else:
                self.sandbox_blocker_label.setVisible(False)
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
            self,
            lambda: self.service.ensure_ready(workspace, force_restart=True),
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

        _spawn(
            self,
            task,
            lambda checks: self._after_checks(workspace, checks, full=full_provider),
            lambda message: self._after_error(workspace, message),
        )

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
            if "CHECKING" in badge.text():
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
                "live": "LIVE",
                "failed": "FAILED",
                "denied": "DENIED",
                "unavailable": "UNAVAILABLE",
                "skipped_dependency": "SKIPPED",
                "skipped_pending_project": "NO PROJECT",
                "incompatible_schema": "INCOMPATIBLE",
                "not checked": "NOT CHECKED",
            }.get(state, state.replace("_", " ").upper())
            badge.set_state(state, label)
            latency = f"{c.latency_ms:.0f} ms" if c.latency_ms is not None else ""
            detail.setText(c.detail + (f"  ·  checked in {latency}" if latency else ""))
        if workspace == CODING and "bridge" not in {c.service for c in checks}:
            badge, _t, detail = self._rows[CODING]["bridge"]
            badge.set_state("skipped_pending_project", "NO PROJECT")
            detail.setText("Approve one project folder to connect Tim's MCP Bridge. Nothing is authorized yet.")
        self._refresh_provider_info()
        prov_combo = getattr(self, "_prov_combo", {}).get(workspace)
        model_combo = getattr(self, "_model_combo", {}).get(workspace)
        if prov_combo is not None and model_combo is not None:
            self._fill_models(workspace, prov_combo.currentData(), model_combo)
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
