from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from agent_desk.contracts import CODING, PERSONAL, HermesCapabilities, ScheduleReceipt  # noqa: E402
from agent_desk.hermes import HermesError, HermesTransportError  # noqa: E402
from agent_desk.service import Service  # noqa: E402
from agent_desk.services.schedules import COVERAGE_LIMIT_NOTE, _firing_id_for_job  # noqa: E402
from agent_desk.ui.dialogs.schedules import SchedulesDialog  # noqa: E402


class FakeHermesClient:
    def __init__(
        self,
        *,
        jobs: list[dict[str, Any]] | None = None,
        sessions: list[dict[str, Any]] | None = None,
        messages_by_session: dict[str, list[dict[str, Any]]] | None = None,
        delete_response: dict[str, Any] | Exception | None = None,
        get_session_response: dict[str, Any] | Exception | None = None,
        jobs_error: Exception | None = None,
    ):
        self.jobs = list(jobs or [])
        self.sessions = list(sessions or [])
        self.messages_by_session = dict(messages_by_session or {})
        self.delete_response = delete_response if delete_response is not None else {"deleted": True}
        self.get_session_response = get_session_response if get_session_response is not None else HermesError("Not found", status=404)
        self.jobs_error = jobs_error
        self.deleted_sessions: list[str] = []
        self.session_message_calls: list[str] = []
        self.get_session_calls: list[str] = []

    def list_jobs(self) -> list[dict[str, Any]]:
        if self.jobs_error is not None:
            raise self.jobs_error
        return list(self.jobs)

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        return list(self.sessions[:limit])

    def session_messages(self, session_id: str, *, include_compacted: bool = False) -> list[dict[str, Any]]:
        self.session_message_calls.append(session_id)
        return list(self.messages_by_session.get(session_id, []))

    def delete_session(self, session_id: str) -> dict[str, Any]:
        self.deleted_sessions.append(session_id)
        if isinstance(self.delete_response, Exception):
            raise self.delete_response
        return dict(self.delete_response)

    def get_session(self, session_id: str) -> dict[str, Any]:
        self.get_session_calls.append(session_id)
        if isinstance(self.get_session_response, Exception):
            raise self.get_session_response
        return dict(self.get_session_response)


def _new_service(tmp_path, monkeypatch) -> Service:
    home = tmp_path / "desk-home"
    runtime = tmp_path / "empty-hermes-runtime"
    runtime.mkdir(exist_ok=True)
    monkeypatch.setenv("AGENT_DESK_HOME", str(home))
    monkeypatch.setenv("AGENT_DESK_HERMES_RUNTIME_HOME", str(runtime))
    return Service()


def _wait_for_workers(dlg: SchedulesDialog, timeout: float = 5.0) -> None:
    app = QApplication.instance() or QApplication([])
    deadline = time.monotonic() + timeout
    while dlg._workers and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def test_firing_id_extraction_authoritative_and_observed_fallback():
    exec_id_32 = "0123456789abcdef0123456789abcdef"
    assert _firing_id_for_job({"id": "j1", "execution_id": exec_id_32}) == (exec_id_32, True)
    assert _firing_id_for_job({"id": "j1", "last_delivery_queued": {"canonical": {"execution_id": "canon-42"}}}) == ("canon-42", True)
    assert _firing_id_for_job({"id": "j1", "last_delivery_queued": "malformed"})[1] is False
    assert _firing_id_for_job({"id": "j1", "last_delivery_queued": {"canonical": None}})[1] is False
    assert _firing_id_for_job({"id": "j1", "last_execution_id": "le-1"}) == ("le-1", True)
    assert _firing_id_for_job({"id": "j1", "last_run_id": "lr-1"}) == ("lr-1", True)
    assert _firing_id_for_job({"id": "j1", "last_session_id": "ls-1"}) == ("ls-1", True)

    obs_a, auth_a = _firing_id_for_job({"id": "j1", "last_run_at": "2026-01-01T09:00:00Z", "last_status": "ok"})
    obs_b, auth_b = _firing_id_for_job({"id": "j1", "last_run_at": "2026-01-01T09:00:00Z", "last_status": "ok"})
    assert auth_a is False and auth_b is False
    assert obs_a == obs_b and obs_a.startswith("obs-")


def test_durable_receipts_survive_reopen_without_duplicating_firings(tmp_path, monkeypatch):
    hex_exec_id = "abcdef0123456789abcdef0123456789"
    jobs = [
        {
            "id": "job-auth",
            "name": "Morning brief",
            "execution_id": hex_exec_id,
            "last_run_at": "2026-05-01T09:00:00Z",
            "last_status": "ok",
            "deliver": "local",
            "result_summary": "Ready for the day",
        },
        {
            "id": "job-obs",
            "name": "Evening recap",
            "last_run_at": "2026-05-01T18:00:00Z",
            "last_status": "completed",
            "deliver": "local",
        },
    ]
    fake = FakeHermesClient(jobs=jobs)

    svc1 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc1.gateways, "client", lambda ws: fake)
    first = svc1.sync_schedule_inbox(PERSONAL)
    assert len(first) == 2
    by_job = {r.job_id: r for r in first}
    assert by_job["job-auth"].firing_id == hex_exec_id
    assert by_job["job-auth"].firing_id_authoritative is True
    assert by_job["job-auth"].coverage_note == COVERAGE_LIMIT_NOTE
    assert by_job["job-obs"].firing_id.startswith("obs-")
    assert by_job["job-obs"].firing_id_authoritative is False
    assert by_job["job-obs"].coverage_note == COVERAGE_LIMIT_NOTE

    # Reopen Service on the exact same SQLite database and re-sync the same jobs.
    svc2 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc2.gateways, "client", lambda ws: fake)
    second = svc2.sync_schedule_inbox(PERSONAL)
    assert len(second) == 2
    assert {r.id for r in second} == {r.id for r in first}
    assert len(svc2.list_schedule_receipts(PERSONAL)) == 2
    assert len(svc2.store.list_schedule_log("job-auth")) == 1
    assert len(svc2.store.list_schedule_log("job-obs")) == 1

    # Also verify list_schedules persists receipts via _collect_schedule_receipts.
    returned_jobs = svc2.list_schedules(PERSONAL)
    assert len(returned_jobs) == 2
    assert len(svc2.list_schedule_receipts(PERSONAL)) == 2


def test_outcome_and_delivery_classification_and_missed_never_fabricated(tmp_path, monkeypatch):
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    jobs = [
        {
            "id": "j-ok-delivered",
            "name": "OK delivered",
            "last_run_at": "2026-05-01T09:00:00Z",
            "last_status": "ok",
            "deliver": "local",
        },
        {
            "id": "j-ok-none",
            "name": "OK no delivery",
            "last_run_at": "2026-05-01T09:05:00Z",
            "last_status": "success",
            "deliver": "none",
        },
        {
            "id": "j-delivery-failed",
            "name": "Delivery failed",
            "last_run_at": "2026-05-01T09:10:00Z",
            "last_status": "ok",
            "deliver": "local",
            "last_delivery_error": "mailbox unavailable",
        },
        {
            "id": "j-delivery-unverified",
            "name": "Delivery unverified",
            "last_run_at": "2026-05-01T09:15:00Z",
            "last_status": "completed",
            "deliver": "local",
            "last_delivery_unverified": True,
        },
        {
            "id": "j-failed",
            "name": "Run failed",
            "last_run_at": "2026-05-01T09:20:00Z",
            "last_status": "error",
            "deliver": "local",
            "last_error": "boom",
        },
        {
            "id": "j-running",
            "name": "Currently running",
            "state": "running",
            "deliver": "local",
        },
        {
            "id": "j-explicit-missed",
            "name": "Explicit missed",
            "last_status": "missed",
            "missed_at": "2026-05-01T08:00:00Z",
            "deliver": "local",
        },
        {
            "id": "j-grace-missed",
            "name": "Grace overdue",
            "next_run_at": past_iso,
            "grace_minutes": 15,
            "deliver": "local",
            "enabled": True,
        },
        {
            "id": "j-no-grace-not-missed",
            "name": "No grace evidence",
            "next_run_at": past_iso,
            "deliver": "local",
            "enabled": True,
        },
        {
            "id": "j-rich-history",
            "name": "Rich history",
            "last_run_at": "2026-05-01T10:00:00Z",
            "last_status": "ok",
            "deliver": "local",
            "history": [],
        },
        {
            "id": "j-delivery-dict-pending",
            "name": "Pending delivery",
            "last_run_at": "2026-05-01T10:05:00Z",
            "last_status": "ok",
            "deliver": "local",
            "delivery": {"status": "pending"},
        },
    ]

    svc = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc.gateways, "client", lambda ws: FakeHermesClient(jobs=jobs))
    receipts = svc.sync_schedule_inbox(PERSONAL)
    by_job = {r.job_id: r for r in receipts}

    assert by_job["j-ok-delivered"].run_outcome == "completed"
    assert by_job["j-ok-delivered"].delivery_status == "delivered"

    assert by_job["j-ok-none"].run_outcome == "completed"
    assert by_job["j-ok-none"].delivery_status == "not_applicable"

    assert by_job["j-delivery-failed"].run_outcome == "completed"
    assert by_job["j-delivery-failed"].delivery_status == "delivery_failed"

    assert by_job["j-delivery-unverified"].run_outcome == "completed"
    assert by_job["j-delivery-unverified"].delivery_status == "delivery_unverified"

    assert by_job["j-failed"].run_outcome == "failed"
    assert by_job["j-failed"].delivery_status == "not_delivered"

    assert by_job["j-running"].run_outcome == "running"

    assert by_job["j-explicit-missed"].run_outcome == "missed"
    assert by_job["j-explicit-missed"].delivery_status == "not_delivered"

    assert by_job["j-grace-missed"].run_outcome == "missed"
    assert by_job["j-grace-missed"].actual_run_at == ""
    assert by_job["j-grace-missed"].scheduled_at == past_iso

    assert "j-no-grace-not-missed" not in by_job
    assert by_job["j-rich-history"].coverage_note == ""
    assert by_job["j-delivery-dict-pending"].delivery_status == "pending"


def test_last_failure_preserved_and_secrets_redacted(tmp_path, monkeypatch):
    jobs = [
        {
            "id": "j-recover",
            "name": "Recovered job",
            "execution_id": "exec-ok-002",
            "last_run_at": "2026-05-02T09:00:00Z",
            "last_status": "ok",
            "deliver": "local",
            "result_summary": "Used token sk-supersecret123456 successfully",
            "last_delivery_error": "api_key=mytopsecret999 refused",
            "last_failure": {
                "at": "2026-05-01T09:00:00Z",
                "detail": "Upstream failed with Bearer abcdef1234567890",
            },
        },
        {
            "id": "j-same-fail",
            "name": "Still failing",
            "last_run_at": "2026-05-02T10:00:00Z",
            "last_status": "failed",
            "deliver": "local",
            "last_error": "secret=hunter2password",
            "last_failure": {
                "at": "2026-05-02T10:00:00Z",
                "detail": "Same failure timestamp",
            },
        },
    ]

    svc = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc.gateways, "client", lambda ws: FakeHermesClient(jobs=jobs))
    receipts = svc.sync_schedule_inbox(PERSONAL)

    recover_receipts = [r for r in receipts if r.job_id == "j-recover"]
    assert len(recover_receipts) == 2
    by_outcome = {r.run_outcome: r for r in recover_receipts}
    assert by_outcome["completed"].firing_id == "exec-ok-002"
    assert by_outcome["completed"].delivery_status == "delivery_failed"
    assert "sk-supersecret123456" not in by_outcome["completed"].result_summary
    assert "<redacted>" in by_outcome["completed"].result_summary
    assert "mytopsecret999" not in by_outcome["completed"].delivery_error
    assert "<redacted>" in by_outcome["completed"].delivery_error

    fail_rcpt = by_outcome["failed"]
    assert fail_rcpt.firing_id.startswith("obs-fail-")
    assert fail_rcpt.firing_id_authoritative is False
    assert fail_rcpt.actual_run_at == "2026-05-01T09:00:00Z"
    assert fail_rcpt.delivery_status == "not_delivered"
    assert "abcdef1234567890" not in fail_rcpt.error
    assert "<redacted>" in fail_rcpt.error
    assert "abcdef1234567890" not in str(fail_rcpt.raw)

    same_fail_receipts = [r for r in receipts if r.job_id == "j-same-fail"]
    assert len(same_fail_receipts) == 1
    assert "hunter2password" not in same_fail_receipts[0].error
    assert "<redacted>" in same_fail_receipts[0].error


def test_scheduled_session_import_respects_hidden_and_deduplicates(tmp_path, monkeypatch):
    jobs = [
        {
            "id": "j-visible",
            "name": "Visible job",
            "last_run_at": "2026-05-02T09:00:00Z",
            "last_status": "ok",
            "deliver": "local",
            "session_id": "sess-vis",
        },
        {
            "id": "j-hidden",
            "name": "Hidden job",
            "last_run_at": "2026-05-02T09:05:00Z",
            "last_status": "ok",
            "deliver": "local",
            "session_id": "sess-hid",
        },
    ]
    messages = {
        "sess-vis": [
            {"role": "user", "content": "Run digest"},
            {"role": "assistant", "content": "Digest ready"},
        ],
        "sess-hid": [
            {"role": "user", "content": "Secret run"},
        ],
    }
    fake = FakeHermesClient(jobs=jobs, messages_by_session=messages)

    svc1 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc1.gateways, "client", lambda ws: fake)
    svc1.store.mark_session_hidden(PERSONAL, "sess-hid", reason="hidden_local", remote_deleted=False)
    svc1.sync_schedule_inbox(PERSONAL)

    assert svc1.conversation("sess-hid") is None
    assert "sess-hid" not in fake.session_message_calls
    assert svc1.conversation("sess-vis") is not None
    first_msgs = svc1.messages("sess-vis")
    assert len(first_msgs) == 3

    # Reopen and re-sync plus ensure_messages_loaded: zero duplicate messages.
    svc2 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc2.gateways, "client", lambda ws: fake)
    svc2.sync_schedule_inbox(PERSONAL)
    svc2.ensure_messages_loaded("sess-vis")
    assert svc2.conversation("sess-hid") is None
    assert len(svc2.messages("sess-vis")) == 3


def test_hide_unhide_delete_local_and_import_respects_hidden(tmp_path, monkeypatch):
    svc = _new_service(tmp_path, monkeypatch)
    fake = FakeHermesClient(sessions=[{"id": "s-remote-1", "title": "Remote One"}, {"id": "s-remote-2", "title": "Remote Two"}])
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake)

    assert svc.import_hermes_sessions(PERSONAL) == 2
    export_path = svc.export_conversation("s-remote-1")
    assert export_path.exists()

    assert svc.hide_conversation("s-remote-1") is True
    assert svc.is_session_hidden(PERSONAL, "s-remote-1") is True
    assert svc.conversation("s-remote-1") is None
    assert export_path.exists()
    assert fake.deleted_sessions == []
    assert any(row["session_id"] == "s-remote-1" for row in svc.list_hidden_conversations(PERSONAL))
    assert svc.hide_conversation("missing-session") is False

    # Re-import skips hidden session.
    assert svc.import_hermes_sessions(PERSONAL) == 1
    assert svc.conversation("s-remote-1") is None

    # delete_conversation also writes hidden_sessions marker.
    assert svc.delete_conversation("s-remote-2") is True
    assert svc.is_session_hidden(PERSONAL, "s-remote-2") is True
    assert svc.import_hermes_sessions(PERSONAL) == 0

    # Unhide allows re-import.
    assert svc.unhide_conversation(PERSONAL, "s-remote-1") is True
    assert svc.is_session_hidden(PERSONAL, "s-remote-1") is False
    assert svc.import_hermes_sessions(PERSONAL) == 1
    assert svc.conversation("s-remote-1") is not None


def test_ensure_messages_loaded_deduplicates_with_message_key(tmp_path, monkeypatch):
    svc = _new_service(tmp_path, monkeypatch)
    fake = FakeHermesClient(
        messages_by_session={
            "s-load": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi there"},
            ]
        }
    )
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake)
    svc.store.create_conversation(PERSONAL, "s-load", "Loaded")
    svc.ensure_messages_loaded("s-load")
    assert len(svc.messages("s-load")) == 2
    svc.ensure_messages_loaded("s-load")
    assert len(svc.messages("s-load")) == 2


def test_delete_conversation_remote_capability_and_verification(tmp_path, monkeypatch):
    svc = _new_service(tmp_path, monkeypatch)
    conv = svc.store.create_conversation(PERSONAL, "s-del", "To delete")
    export_path = svc.export_conversation(conv.session_id)

    # Missing conversation.
    res_missing = svc.delete_conversation_remote("nope")
    assert res_missing["ok"] is False and res_missing["verified"] is False

    # Capability missing / unavailable.
    monkeypatch.setattr(svc, "detect_hermes_capabilities", lambda ws: HermesCapabilities(session_delete=False))
    assert svc.can_delete_remote_sessions(PERSONAL) is False
    res_nocap = svc.delete_conversation_remote(conv.session_id)
    assert res_nocap["ok"] is False and res_nocap["remote_deleted"] is False
    assert svc.conversation(conv.session_id) is not None

    def raise_not_impl(ws):
        raise NotImplementedError("no caps")

    monkeypatch.setattr(svc, "detect_hermes_capabilities", raise_not_impl)
    assert svc.can_delete_remote_sessions(PERSONAL) is False

    # Enable capability.
    monkeypatch.setattr(svc, "detect_hermes_capabilities", lambda ws: HermesCapabilities(session_delete=True))
    assert svc.can_delete_remote_sessions(PERSONAL) is True

    # Failed delete (HTTP 500) leaves local untouched.
    fake_err = FakeHermesClient(delete_response=HermesError("boom", status=500))
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake_err)
    res_err = svc.delete_conversation_remote(conv.session_id)
    assert res_err["ok"] is False and res_err["remote_deleted"] is False
    assert svc.conversation(conv.session_id) is not None

    # Explicit deleted=False leaves local untouched.
    fake_false = FakeHermesClient(delete_response={"deleted": False})
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake_false)
    res_false = svc.delete_conversation_remote(conv.session_id)
    assert res_false["ok"] is False and res_false["verified"] is False
    assert svc.conversation(conv.session_id) is not None

    # Unverified delete (get_session still returns 200) leaves local untouched.
    fake_still_there = FakeHermesClient(
        delete_response={"deleted": True},
        get_session_response={"id": conv.session_id},
    )
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake_still_there)
    res_200 = svc.delete_conversation_remote(conv.session_id)
    assert res_200["ok"] is False and res_200["remote_deleted"] is False and res_200["verified"] is False
    assert svc.conversation(conv.session_id) is not None

    # Unverified delete (get_session returns 500) leaves local untouched.
    fake_verify_err = FakeHermesClient(
        delete_response={"deleted": True},
        get_session_response=HermesError("server error", status=500),
    )
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake_verify_err)
    res_500 = svc.delete_conversation_remote(conv.session_id)
    assert res_500["ok"] is False and res_500["verified"] is False
    assert svc.conversation(conv.session_id) is not None

    # Verified delete (deleted=True + get_session 404) removes local copy, marks remote_deleted=True, keeps export.
    fake_ok = FakeHermesClient(
        delete_response={"deleted": True},
        get_session_response=HermesError("not found", status=404),
    )
    monkeypatch.setattr(svc.gateways, "client", lambda ws: fake_ok)
    res_ok = svc.delete_conversation_remote(conv.session_id)
    assert res_ok == {"ok": True, "remote_deleted": True, "verified": True}
    assert svc.conversation(conv.session_id) is None
    assert export_path.exists()
    hidden = svc.list_hidden_conversations(PERSONAL)
    assert any(h["session_id"] == conv.session_id and h["remote_deleted"] is True and h["reason"] == "deleted_remote" for h in hidden)


def test_schedules_dialog_inbox_tab_labels_and_offline_fallback(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    svc = _new_service(tmp_path, monkeypatch)
    # Seed cached durable receipts covering authoritative and observed IDs.
    svc.store.upsert_schedule_receipt(
        ScheduleReceipt(
            id="rcpt-1",
            workspace=PERSONAL,
            job_id="j1",
            job_name="Daily Brief",
            firing_id="exec-auth-1",
            firing_id_authoritative=True,
            scheduled_at="2026-05-01T09:00:00Z",
            actual_run_at="2026-05-01T09:00:05Z",
            run_outcome="completed",
            delivery_status="delivery_unverified",
            result_summary="Summary text",
            coverage_note=COVERAGE_LIMIT_NOTE,
            created_at=200.0,
            updated_at=200.0,
        )
    )
    svc.store.upsert_schedule_receipt(
        ScheduleReceipt(
            id="rcpt-2",
            workspace=PERSONAL,
            job_id="j2",
            job_name="Nightly Check",
            firing_id="obs-1234567890abcdef",
            firing_id_authoritative=False,
            scheduled_at="2026-05-01T22:00:00Z",
            actual_run_at="2026-05-01T22:00:02Z",
            run_outcome="failed",
            delivery_status="delivery_failed",
            error="timeout",
            delivery_error="smtp down",
            coverage_note=COVERAGE_LIMIT_NOTE,
            created_at=100.0,
            updated_at=100.0,
        )
    )
    monkeypatch.setattr(svc.gateways, "client", lambda ws: FakeHermesClient(jobs_error=HermesTransportError("offline")))

    dlg = SchedulesDialog(svc, PERSONAL)
    _wait_for_workers(dlg)
    try:
        # Personal opens on Inbox tab; existing Schedules tab widgets remain intact.
        assert dlg.tabs.tabText(dlg.tabs.currentIndex()) == "Inbox"
        assert COVERAGE_LIMIT_NOTE in dlg.coverage_banner.text()
        assert dlg.refresh_inbox_btn.accessibleName() == "Refresh durable schedule inbox"
        assert "offline" in dlg.inbox_status.text().lower()
        assert "cached" in dlg.inbox_status.text().lower()
        assert dlg.inbox_list.count() == 2

        # Row 0: authoritative completed + delivery_unverified.
        assert dlg.outcome_badge.text() == "✓ COMPLETED"
        assert dlg.delivery_badge.text() == "! DELIVERY UNVERIFIED"
        detail0 = dlg.inbox_detail.toPlainText()
        assert "authoritative Hermes ID" in detail0
        assert COVERAGE_LIMIT_NOTE in detail0

        # Row 1: observed local key failed + delivery_failed.
        dlg.inbox_list.setCurrentRow(1)
        assert dlg.outcome_badge.text() == "✕ FAILED"
        assert dlg.delivery_badge.text() == "✕ DELIVERY FAILED"
        detail1 = dlg.inbox_detail.toPlainText()
        assert "observed local key" in detail1
        assert "timeout" in detail1 and "smtp down" in detail1

        # Existing attributes still present on Schedules tab.
        assert hasattr(dlg, "list") and hasattr(dlg, "detail_edit") and hasattr(dlg, "history_edit")
        assert hasattr(dlg, "run_btn") and hasattr(dlg, "pause_btn") and hasattr(dlg, "delete_btn") and hasattr(dlg, "history_btn")
        assert hasattr(dlg, "status_label")
    finally:
        dlg.close()

    coding_dlg = SchedulesDialog(svc, CODING)
    _wait_for_workers(coding_dlg)
    try:
        assert coding_dlg.tabs.tabText(coding_dlg.tabs.currentIndex()) == "Schedules"
    finally:
        coding_dlg.close()
