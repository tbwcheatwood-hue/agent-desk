"""Schedules and durable Personal Inbox dialog."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...contracts import PERSONAL, ScheduleReceipt
from ...service import Service
from ...services.schedules import COVERAGE_LIMIT_NOTE
from ..widgets import Badge, FunctionWorker, SectionLabel
from .common import _header, _mono_edit, _spawn

_OUTCOME_LABELS: dict[str, tuple[str, str]] = {
    "completed": ("✓ COMPLETED", "completed"),
    "failed": ("✕ FAILED", "failed"),
    "missed": ("! MISSED", "pending"),
    "running": ("▶ RUNNING", "running"),
    "unknown": ("? UNKNOWN", "unknown"),
}

_DELIVERY_LABELS: dict[str, tuple[str, str]] = {
    "delivered": ("✓ DELIVERED", "completed"),
    "delivery_failed": ("✕ DELIVERY FAILED", "failed"),
    "delivery_unverified": ("! DELIVERY UNVERIFIED", "pending"),
    "pending": ("… PENDING", "pending"),
    "not_delivered": ("— NOT DELIVERED", "unavailable"),
    "not_applicable": ("— NOT APPLICABLE", "unavailable"),
}


def _outcome_display(outcome: str) -> tuple[str, str]:
    key = (outcome or "unknown").strip().lower()
    return _OUTCOME_LABELS.get(key, ("? UNKNOWN", "unknown"))


def _delivery_display(status: str) -> tuple[str, str]:
    key = (status or "not_applicable").strip().lower()
    return _DELIVERY_LABELS.get(key, (f"? {key.upper().replace('_', ' ')}", "unknown"))


class SchedulesDialog(QDialog):
    def __init__(self, service: Service, workspace: str, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._workers: set[FunctionWorker] = set()
        self._jobs: list[dict[str, Any]] = []
        self._receipts: list[ScheduleReceipt] = []
        self.setWindowTitle(f"Schedules · {workspace.title()} · Agent Desk")
        self.setMinimumSize(940, 680)
        root = _header(
            self,
            f"Schedules — {workspace.title()}",
            "Schedules are real Hermes cron jobs stored in this workspace's Hermes profile and run by its gateway. "
            "Delivery is local: results stay in the Hermes job history, never sent to an external messaging service.",
        )

        self.tabs = QTabWidget()
        self.inbox_tab = self._build_inbox_tab()
        self.schedules_tab = self._build_schedules_tab()
        self.tabs.addTab(self.inbox_tab, "Inbox")
        self.tabs.addTab(self.schedules_tab, "Schedules")
        self.tabs.setCurrentIndex(0 if workspace == PERSONAL else 1)
        root.addWidget(self.tabs, 1)

        self.refresh_inbox()
        self.refresh()

    def _build_inbox_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)

        banner = QFrame()
        banner.setObjectName("inspectorCard")
        bl = QVBoxLayout(banner)
        bl.setContentsMargins(12, 8, 12, 8)
        self.coverage_banner = QLabel(f"Coverage: {COVERAGE_LIMIT_NOTE}")
        self.coverage_banner.setObjectName("muted")
        self.coverage_banner.setWordWrap(True)
        bl.addWidget(self.coverage_banner)
        layout.addWidget(banner)

        toolbar = QHBoxLayout()
        self.refresh_inbox_btn = QPushButton("Refresh inbox")
        self.refresh_inbox_btn.setAccessibleName("Refresh durable schedule inbox")
        self.refresh_inbox_btn.clicked.connect(self.refresh_inbox)
        toolbar.addWidget(self.refresh_inbox_btn)
        toolbar.addStretch(1)
        self.inbox_count_label = QLabel("")
        self.inbox_count_label.setObjectName("faint")
        toolbar.addWidget(self.inbox_count_label)
        layout.addLayout(toolbar)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(6)
        ll.addWidget(SectionLabel("DURABLE SCHEDULE RECEIPTS"))
        self.inbox_list = QListWidget()
        self.inbox_list.currentRowChanged.connect(self._select_inbox_row)
        ll.addWidget(self.inbox_list, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)
        rl.addWidget(SectionLabel("RECEIPT DETAILS"))
        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self.outcome_badge = Badge("—", "not checked")
        self.delivery_badge = Badge("—", "not checked")
        badge_row.addWidget(self.outcome_badge)
        badge_row.addWidget(self.delivery_badge)
        badge_row.addStretch(1)
        rl.addLayout(badge_row)
        self.inbox_detail = _mono_edit("Select a receipt to inspect its outcome, delivery state, and firing ID.", object_name="codeMuted")
        self.inbox_detail.setMinimumHeight(240)
        rl.addWidget(self.inbox_detail, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        layout.addWidget(split, 1)

        self.inbox_status = QLabel("")
        self.inbox_status.setObjectName("faint")
        self.inbox_status.setWordWrap(True)
        layout.addWidget(self.inbox_status)
        return tab

    def _build_schedules_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)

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
        hint = QLabel(
            "Examples: 'in 15m' creates a one-shot job; 'every 2h' repeats. If the gateway is stopped at the due time, Hermes catches up on its next start."
        )
        hint.setObjectName("faint")
        hint.setWordWrap(True)
        al.addWidget(hint)
        layout.addWidget(add)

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
        layout.addWidget(split, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("faint")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        return tab

    def _selected_receipt(self) -> ScheduleReceipt | None:
        row = self.inbox_list.currentRow()
        if 0 <= row < len(self._receipts):
            return self._receipts[row]
        return None

    def refresh_inbox(self) -> None:
        self.inbox_status.setText("Syncing durable schedule inbox from Hermes…")
        self.refresh_inbox_btn.setEnabled(False)

        def load() -> tuple[list[ScheduleReceipt], str]:
            try:
                return self.service.sync_schedule_inbox(self.workspace), ""
            except Exception as exc:  # noqa: BLE001 - fall back to cached receipts offline
                return self.service.list_schedule_receipts(self.workspace), str(exc)

        def ok(result: tuple[list[ScheduleReceipt], str]) -> None:
            receipts, sync_error = result
            self._receipts = receipts
            self.refresh_inbox_btn.setEnabled(True)
            self.inbox_list.blockSignals(True)
            self.inbox_list.clear()
            for receipt in receipts:
                outcome_text, _ = _outcome_display(receipt.run_outcome)
                delivery_text, _ = _delivery_display(receipt.delivery_status)
                when = receipt.actual_run_at or receipt.scheduled_at or "time not reported"
                line = f"{receipt.job_name or receipt.job_id}\n{outcome_text}  ·  {delivery_text}\n{when}"
                item = QListWidgetItem(line)
                item.setToolTip(receipt.coverage_note or "")
                self.inbox_list.addItem(item)
            self.inbox_list.blockSignals(False)
            self.inbox_count_label.setText(f"{len(receipts)} receipt(s)")
            if sync_error:
                self.inbox_status.setText(f"Hermes offline — showing {len(receipts)} cached durable receipt(s). Sync error: {sync_error}")
            else:
                self.inbox_status.setText(f"{len(receipts)} durable receipt(s) in the {self.workspace.title()} inbox.")
            if receipts:
                self.inbox_list.setCurrentRow(0)
            else:
                self.outcome_badge.set_state("not checked", "—")
                self.delivery_badge.set_state("not checked", "—")
                self.inbox_detail.setPlainText(
                    "No durable schedule receipts recorded yet. Once Hermes reports a firing, it is stored here locally."
                )

        def err(message: str) -> None:
            self.refresh_inbox_btn.setEnabled(True)
            self.inbox_status.setText(f"Could not load durable schedule inbox: {message}")

        _spawn(self, load, ok, err)

    def _select_inbox_row(self, row: int) -> None:
        if row < 0 or row >= len(self._receipts):
            return
        receipt = self._receipts[row]
        outcome_text, outcome_state = _outcome_display(receipt.run_outcome)
        delivery_text, delivery_state = _delivery_display(receipt.delivery_status)
        self.outcome_badge.set_state(outcome_state, outcome_text)
        self.delivery_badge.set_state(delivery_state, delivery_text)
        id_kind = "authoritative Hermes ID" if receipt.firing_id_authoritative else "observed local key"
        lines = [
            f"job_name: {receipt.job_name or receipt.job_id}",
            f"job_id: {receipt.job_id}",
            f"run_outcome: {outcome_text} ({receipt.run_outcome})",
            f"delivery_status: {delivery_text} ({receipt.delivery_status})",
            f"scheduled_at: {receipt.scheduled_at or '(not reported)'}",
            f"actual_run_at: {receipt.actual_run_at or '(not reported)'}",
            f"firing_id: {receipt.firing_id} ({id_kind})",
        ]
        if receipt.session_id:
            lines.append(f"session_id: {receipt.session_id}")
        if receipt.result_summary:
            lines.append(f"result_summary: {receipt.result_summary}")
        if receipt.error:
            lines.append(f"error: {receipt.error}")
        if receipt.delivery_error:
            lines.append(f"delivery_error: {receipt.delivery_error}")
        if receipt.coverage_note:
            lines.append(f"coverage_note: {receipt.coverage_note}")
        self.inbox_detail.setPlainText("\n".join(lines))

    def _selected(self) -> dict[str, Any] | None:
        row = self.list.currentRow()
        if 0 <= row < len(self._jobs):
            return self._jobs[row]
        return None

    def refresh(self) -> None:
        self.status_label.setText("Loading schedules from the Hermes runtime…")
        self._set_buttons(False)

        def ok(jobs: list[dict[str, Any]]) -> None:
            self._jobs = jobs
            self._set_buttons(True)
            self.list.blockSignals(True)
            self.list.clear()
            for job in jobs:
                raw_sched = job.get("schedule")
                sched: dict[str, Any] = raw_sched if isinstance(raw_sched, dict) else {}
                sched_text = sched.get("expr") or sched.get("display") or sched.get("kind") or ""
                raw_repeat = job.get("repeat")
                repeat: dict[str, Any] = raw_repeat if isinstance(raw_repeat, dict) else {}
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
            self.detail_edit.setPlainText(
                f"Schedules need the Hermes runtime for {self.workspace.title()}.\n\n{message}\n\nOpen Setup and run live checks to start the gateway."
            )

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
            self.name_edit.clear()
            self.schedule_edit.clear()
            self.prompt_edit.clear()
            self.status_label.setText(f"Hermes created job {job.get('id')} — next run {job.get('next_run_at') or 'not scheduled'}.")
            self.refresh()
            self.on_changed()

        def err(message: str) -> None:
            self.status_label.setText(f"Schedule was not created: {message}")

        _spawn(
            self, lambda: self.service.create_schedule(self.workspace, name=name, prompt=prompt, schedule=sched, deliver="local"), ok, err
        )

    def _run_now(self) -> None:
        job = self._selected()
        if not job:
            return
        jid = str(job.get("id") or "")
        self.status_label.setText(f"Triggering {jid} now. Hermes runs it in the background; press Refresh to see last_status.")
        self._set_buttons(False)

        def ok(res: dict[str, Any]) -> None:
            self._set_buttons(True)
            self.status_label.setText(
                f"Manual trigger accepted for {jid}. Hermes state: {res.get('state')}. Press Refresh to see last_status and delivery."
            )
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
        answer = QMessageBox.question(
            self, "Delete schedule", f"Delete Hermes job '{job.get('name') or jid}'? This removes its schedule from this profile."
        )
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
