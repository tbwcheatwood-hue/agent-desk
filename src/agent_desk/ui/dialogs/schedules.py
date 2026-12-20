"""Schedules dialog."""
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


from .common import _header, _mono_edit, _spawn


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
