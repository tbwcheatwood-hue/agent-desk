"""Skills dialog."""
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

from ...contracts import CODING, PERSONAL, WORKSPACES, ApprovalRequest, ServiceCheck, WorkspaceScope
from ...providers import PROVIDER_LABELS
from ...service import Service
from ...workspace import ProjectProfile
from ..theme import PALETTE, badge_style, mono_font, ui_font
from ..widgets import Badge, Dot, FunctionWorker, SectionLabel, clear_layout


from .common import _header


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
