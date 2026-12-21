"""Hermes cron schedules and durable inbox receipts through the runtime Jobs API."""

from __future__ import annotations

import hashlib
import math
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..contracts import ScheduleReceipt
from ..hermes import HermesClient, HermesError, redact_text
from ..paths import read_env_file
from .common import _local_tz
from .context import ServiceContext

COVERAGE_LIMIT_NOTE = "Hermes Jobs API exposes latest firing only; earlier firings before observation are not fabricated."

_COMPLETED_STATUSES = frozenset({"ok", "completed", "success"})
_FAILED_STATUSES = frozenset({"error", "failed", "failure", "delivery_failed", "timeout"})
_RUNNING_STATUSES = frozenset({"running", "in_progress"})
_DELIVERED_STATUSES = frozenset({"delivered", "ok", "completed", "success", "sent"})
_UNVERIFIED_STATUSES = frozenset({"unverified", "delivery_unverified"})
_DELIVERY_FAILED_STATUSES = frozenset({"failed", "delivery_failed", "error"})
_PENDING_DELIVERY_STATUSES = frozenset({"pending", "queued"})
_NOT_DELIVERED_STATUSES = frozenset({"not_delivered", "skipped"})
_SENSITIVE_RAW_FIELDS = frozenset(
    {
        "detail",
        "error",
        "last_error",
        "last_delivery_error",
        "delivery_error",
        "result_summary",
        "last_result_summary",
        "last_output",
        "summary",
    }
)


def _non_empty_id(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (str, int)):
        clean = str(value).strip()
        return clean
    return ""


def _receipt_id(workspace: str, job_id: str, firing_id: str) -> str:
    digest = hashlib.sha1(f"{workspace}|{job_id}|{firing_id}".encode("utf-8")).hexdigest()
    return f"rcpt-{digest[:20]}"


def _firing_id_for_job(job: dict[str, Any]) -> tuple[str, bool]:
    """Extract an authoritative Hermes firing ID when present, else build an observed local key."""
    candidates: list[Any] = [job.get("execution_id")]
    last_delivery_queued = job.get("last_delivery_queued")
    if isinstance(last_delivery_queued, dict):
        canonical = last_delivery_queued.get("canonical")
        if isinstance(canonical, dict):
            candidates.append(canonical.get("execution_id"))
    candidates.extend(
        [
            job.get("last_execution_id"),
            job.get("last_run_id"),
            job.get("last_session_id"),
        ]
    )
    for candidate in candidates:
        clean = _non_empty_id(candidate)
        if clean:
            return clean, True

    job_id = str(job.get("id") or "")
    last_run_at = str(job.get("last_run_at") or "")
    last_status = str(job.get("last_status") or "")
    last_error = str(job.get("last_error") or "")
    last_delivery_error = str(job.get("last_delivery_error") or "")
    digest = hashlib.sha1(f"{job_id}|{last_run_at}|{last_status}|{last_error}|{last_delivery_error}".encode("utf-8")).hexdigest()
    return f"obs-{digest[:16]}", False


def _parse_iso_dt(value: Any, *, tz_name: str = "") -> datetime | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        tz: timezone | ZoneInfo = timezone.utc
        if tz_name:
            try:
                tz = ZoneInfo(tz_name)
            except (ZoneInfoNotFoundError, ValueError):
                tz = timezone.utc
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def _grace_minutes(job: dict[str, Any]) -> float | None:
    raw = job.get("grace_minutes")
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
    elif isinstance(raw, str):
        try:
            val = float(raw.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(val) or val < 0:
        return None
    return val


def _is_overdue_beyond_grace(job: dict[str, Any], *, now: datetime | None = None) -> bool:
    grace = _grace_minutes(job)
    if grace is None:
        return False
    if job.get("enabled") is False:
        return False
    state = str(job.get("state") or "").strip().lower()
    if state in ("paused", "disabled", "running", "completed"):
        return False
    tz_name = str(job.get("timezone") or "")
    due_dt = _parse_iso_dt(job.get("due_at") or job.get("next_run_at"), tz_name=tz_name)
    if due_dt is None:
        return False
    last_run_at = str(job.get("last_run_at") or "").strip()
    if last_run_at:
        last_run_dt = _parse_iso_dt(last_run_at, tz_name=tz_name)
        if last_run_dt is None or last_run_dt >= due_dt:
            return False
    current = now if now is not None else datetime.now(timezone.utc)
    return current > (due_dt + timedelta(minutes=grace))


def _classify_run_outcome(job: dict[str, Any], *, now: datetime | None = None) -> str:
    last_status = str(job.get("last_status") or "").strip().lower()
    state = str(job.get("state") or "").strip().lower()
    if last_status == "missed" or state == "missed" or bool(str(job.get("missed_at") or "").strip()):
        return "missed"
    if last_status in _COMPLETED_STATUSES:
        return "completed"
    if last_status in _FAILED_STATUSES:
        return "failed"
    if last_status in _RUNNING_STATUSES or state == "running":
        return "running"
    if _is_overdue_beyond_grace(job, now=now):
        return "missed"
    return "unknown"


def _classify_delivery_status(job: dict[str, Any], run_outcome: str) -> str:
    last_status = str(job.get("last_status") or "").strip().lower()
    last_delivery_error = str(job.get("last_delivery_error") or "").strip()
    raw_delivery = job.get("delivery")
    delivery: dict[str, Any] = raw_delivery if isinstance(raw_delivery, dict) else {}
    delivery_err = str(delivery.get("error") or "").strip()
    delivery_status = str(delivery.get("status") or "").strip().lower()
    deliver_target = str(job.get("deliver") or "").strip().lower()

    if last_delivery_error or delivery_err or last_status == "delivery_failed" or delivery_status in _DELIVERY_FAILED_STATUSES:
        return "delivery_failed"
    if bool(job.get("last_delivery_unverified")) or bool(delivery.get("unverified")) or delivery_status in _UNVERIFIED_STATUSES:
        return "delivery_unverified"
    if delivery_status in _DELIVERED_STATUSES:
        return "delivered"
    if delivery_status in _PENDING_DELIVERY_STATUSES:
        return "pending"
    if delivery_status in _NOT_DELIVERED_STATUSES:
        return "not_delivered"
    if deliver_target in ("", "none"):
        return "not_applicable"
    if run_outcome == "completed":
        return "delivered"
    if run_outcome in ("failed", "missed"):
        return "not_delivered"
    return "not_delivered"


def _redact_raw(data: Any) -> Any:
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for key, value in data.items():
            if key in _SENSITIVE_RAW_FIELDS and isinstance(value, str):
                out[key] = redact_text(value)
            else:
                out[key] = _redact_raw(value)
        return out
    if isinstance(data, list):
        return [_redact_raw(item) for item in data]
    return data


def _extract_result_summary(job: dict[str, Any]) -> str:
    raw_delivery = job.get("delivery")
    delivery: dict[str, Any] = raw_delivery if isinstance(raw_delivery, dict) else {}
    for candidate in (
        job.get("result_summary"),
        job.get("last_result_summary"),
        job.get("summary"),
        job.get("last_output"),
        delivery.get("summary"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return redact_text(candidate.strip())
    return ""


def _coverage_note_for_job(job: dict[str, Any]) -> str:
    for key in ("history", "runs", "firings"):
        if isinstance(job.get(key), list):
            return ""
    return COVERAGE_LIMIT_NOTE


def _has_observable_firing(job: dict[str, Any], run_outcome: str, authoritative: bool) -> bool:
    if authoritative:
        return True
    if run_outcome in ("completed", "failed", "running", "missed"):
        return True
    return any(
        str(job.get(field) or "").strip() for field in ("last_run_at", "last_status", "last_error", "last_delivery_error", "missed_at")
    )


class ScheduleMixin(ServiceContext):
    def list_schedules(self, workspace: str) -> list[dict[str, Any]]:
        client = self.gateways.client(workspace)
        try:
            jobs = client.list_jobs() or []
        except HermesError:
            raise
        self._collect_schedule_receipts(workspace, client, jobs)
        return jobs

    def sync_schedule_inbox(self, workspace: str) -> list[ScheduleReceipt]:
        client = self.gateways.client(workspace)
        jobs = client.list_jobs() or []
        self._collect_schedule_receipts(workspace, client, jobs)
        return self.list_schedule_receipts(workspace)

    def list_schedule_receipts(self, workspace: str, *, job_id: str | None = None, limit: int = 200) -> list[ScheduleReceipt]:
        return self.store.list_schedule_receipts(workspace, job_id=job_id, limit=limit)

    def create_schedule(
        self, workspace: str, *, name: str, prompt: str, schedule: str, repeat: int | None = None, deliver: str = "local"
    ) -> dict[str, Any]:
        if not name.strip() or not prompt.strip() or not schedule.strip():
            raise ValueError("Schedule needs a name, prompt, and schedule.")
        client = self.gateways.client(workspace)
        job = (
            client.create_job(
                name=name.strip(), prompt=prompt.strip(), schedule=schedule.strip(), timezone=_local_tz(), deliver=deliver, repeat=repeat
            )
            or {}
        )
        self.store.add_schedule_log(
            workspace, str(job.get("id") or ""), "created", {"name": name, "schedule": schedule, "next_run_at": job.get("next_run_at")}
        )
        return job

    def run_schedule_now(self, workspace: str, job_id: str) -> dict[str, Any]:
        client = self.gateways.client(workspace)
        job = client.run_job(job_id) or {}
        self.store.add_schedule_log(workspace, job_id, "manual_trigger", {"state": job.get("state"), "next_run_at": job.get("next_run_at")})
        return job

    def pause_schedule(self, workspace: str, job_id: str, pause: bool) -> dict[str, Any]:
        client = self.gateways.client(workspace)
        job = (client.pause_job(job_id) if pause else client.resume_job(job_id)) or {}
        self.store.add_schedule_log(workspace, job_id, "paused" if pause else "resumed", {"state": job.get("state")})
        return job

    def delete_schedule(self, workspace: str, job_id: str) -> None:
        client = self.gateways.client(workspace)
        client.delete_job(job_id)
        self.store.add_schedule_log(workspace, job_id, "deleted", {})

    def schedule_history(self, workspace: str, job_id: str) -> str:
        env = self._hermes_cli_env(workspace)
        try:
            proc = subprocess.run(
                [self.gateways.hermes_bin(), "cron", "runs", job_id],
                env=env,
                cwd=str(self.paths.profile_home(workspace)),
                capture_output=True,
                text=True,
                timeout=20,
            )
            text = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return redact_text(text.strip()) or "(no Hermes cron runs reported yet)"
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"Could not read Hermes cron history: {exc}"

    def _hermes_cli_env(self, workspace: str) -> dict[str, str]:
        home = self.paths.profile_home(workspace)
        env = {
            k: v
            for k, v in os.environ.items()
            if k in ("PATH", "HOME", "LANG", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
        }
        env.update(read_env_file(home / ".env"))
        env["HERMES_HOME"] = str(home)
        env["PATH"] = ":".join(p for p in [env.get("PATH", ""), str(Path.home() / ".local/bin"), str(Path.home() / ".cargo/bin")] if p)
        return env

    def _maybe_collect_deliveries(self, workspace: str, client: HermesClient, jobs: list[dict[str, Any]]) -> None:
        self._collect_schedule_receipts(workspace, client, jobs)

    def _collect_schedule_receipts(self, workspace: str, client: HermesClient, jobs: list[dict[str, Any]]) -> list[ScheduleReceipt]:
        """Persist durable schedule receipts and import visible scheduled session messages idempotently."""
        collected: list[ScheduleReceipt] = []
        now = datetime.now(timezone.utc)
        for job in jobs:
            if not isinstance(job, dict):
                continue
            job_id = _non_empty_id(job.get("id"))
            if not job_id:
                continue
            job_name = str(job.get("name") or job_id)
            last_run_at = str(job.get("last_run_at") or "").strip()
            last_status = str(job.get("last_status") or "").strip().lower()
            raw_delivery = job.get("delivery")
            delivery: dict[str, Any] = raw_delivery if isinstance(raw_delivery, dict) else {}
            session_id = _non_empty_id(job.get("session_id") or job.get("last_session_id") or delivery.get("session_id"))
            coverage_note = _coverage_note_for_job(job)

            existing_firing_ids = {r.firing_id for r in self.store.list_schedule_receipts(workspace, job_id=job_id, limit=500)}
            firing_id, authoritative = _firing_id_for_job(job)
            run_outcome = _classify_run_outcome(job, now=now)
            delivery_status = _classify_delivery_status(job, run_outcome)
            redacted_raw = _redact_raw(job)

            if _has_observable_firing(job, run_outcome, authoritative):
                scheduled_at = str(
                    job.get("scheduled_at")
                    or job.get("due_at")
                    or job.get("last_scheduled_at")
                    or (job.get("missed_at") or job.get("next_run_at") or "" if run_outcome == "missed" else "")
                )
                actual_run_at = "" if (run_outcome == "missed" and last_status != "missed") else last_run_at
                error_text = redact_text(str(job.get("last_error") or "").strip())
                delivery_error = redact_text(str(job.get("last_delivery_error") or delivery.get("error") or "").strip())
                receipt = ScheduleReceipt(
                    id=_receipt_id(workspace, job_id, firing_id),
                    workspace=workspace,
                    job_id=job_id,
                    job_name=job_name,
                    firing_id=firing_id,
                    firing_id_authoritative=authoritative,
                    scheduled_at=scheduled_at,
                    actual_run_at=actual_run_at,
                    run_outcome=run_outcome,
                    delivery_status=delivery_status,
                    result_summary=_extract_result_summary(job),
                    error=error_text,
                    delivery_error=delivery_error,
                    session_id="" if run_outcome == "missed" else session_id,
                    coverage_note=coverage_note,
                    raw=redacted_raw if isinstance(redacted_raw, dict) else {},
                )
                saved = self.store.upsert_schedule_receipt(receipt)
                collected.append(saved)

                if firing_id not in existing_firing_ids:
                    existing_firing_ids.add(firing_id)
                    action = "delivered" if delivery_status == "delivered" else run_outcome
                    self.store.add_schedule_log(
                        workspace,
                        job_id,
                        action,
                        {
                            "firing_id": firing_id,
                            "firing_id_authoritative": authoritative,
                            "run_outcome": run_outcome,
                            "delivery_status": delivery_status,
                            "actual_run_at": actual_run_at,
                            "error": error_text,
                            "delivery_error": delivery_error,
                        },
                    )

            # Record a distinct missed receipt when a completed/failed job also has an overdue next firing beyond grace_minutes.
            if run_outcome not in ("missed", "running") and _is_overdue_beyond_grace(job, now=now):
                due_raw = str(job.get("due_at") or job.get("next_run_at") or "").strip()
                missed_digest = hashlib.sha1(f"{job_id}|{due_raw}|missed".encode("utf-8")).hexdigest()
                missed_firing_id = f"obs-missed-{missed_digest[:16]}"
                missed_receipt = ScheduleReceipt(
                    id=_receipt_id(workspace, job_id, missed_firing_id),
                    workspace=workspace,
                    job_id=job_id,
                    job_name=job_name,
                    firing_id=missed_firing_id,
                    firing_id_authoritative=False,
                    scheduled_at=due_raw,
                    actual_run_at="",
                    run_outcome="missed",
                    delivery_status="not_delivered",
                    result_summary="",
                    error="",
                    delivery_error="",
                    session_id="",
                    coverage_note=coverage_note,
                    raw=redacted_raw if isinstance(redacted_raw, dict) else {},
                )
                collected.append(self.store.upsert_schedule_receipt(missed_receipt))
                if missed_firing_id not in existing_firing_ids:
                    existing_firing_ids.add(missed_firing_id)
                    self.store.add_schedule_log(
                        workspace,
                        job_id,
                        "missed",
                        {"firing_id": missed_firing_id, "scheduled_at": due_raw},
                    )

            # Hermes keeps last_failure even after a later successful firing.
            last_failure = job.get("last_failure")
            if isinstance(last_failure, dict):
                fail_at = str(last_failure.get("at") or "").strip()
                if fail_at and fail_at != last_run_at:
                    fail_exec_id = _non_empty_id(last_failure.get("execution_id"))
                    if fail_exec_id:
                        fail_firing_id = fail_exec_id
                        fail_auth = True
                    else:
                        fail_detail_raw = str(last_failure.get("detail") or "")
                        fail_digest = hashlib.sha1(f"{job_id}|{fail_at}|{fail_detail_raw}".encode("utf-8")).hexdigest()
                        fail_firing_id = f"obs-fail-{fail_digest[:16]}"
                        fail_auth = False
                    fail_detail = redact_text(str(last_failure.get("detail") or "Scheduled run failed"))
                    fail_raw = _redact_raw(last_failure)
                    fail_receipt = ScheduleReceipt(
                        id=_receipt_id(workspace, job_id, fail_firing_id),
                        workspace=workspace,
                        job_id=job_id,
                        job_name=job_name,
                        firing_id=fail_firing_id,
                        firing_id_authoritative=fail_auth,
                        scheduled_at=str(last_failure.get("scheduled_at") or ""),
                        actual_run_at=fail_at,
                        run_outcome="failed",
                        delivery_status="not_delivered",
                        result_summary="",
                        error=fail_detail,
                        delivery_error="",
                        session_id=_non_empty_id(last_failure.get("session_id")),
                        coverage_note=coverage_note,
                        raw=fail_raw if isinstance(fail_raw, dict) else {},
                    )
                    collected.append(self.store.upsert_schedule_receipt(fail_receipt))
                    if fail_firing_id not in existing_firing_ids:
                        existing_firing_ids.add(fail_firing_id)
                        self.store.add_schedule_log(
                            workspace,
                            job_id,
                            "failed",
                            {"firing_id": fail_firing_id, "actual_run_at": fail_at, "error": fail_detail},
                        )

            # Respect hidden_sessions before touching or importing any scheduled conversation or messages.
            if session_id and run_outcome != "missed" and not self.store.is_session_hidden(workspace, session_id):
                self._import_scheduled_session(workspace, client, job_id, job_name, session_id)

        return collected

    def _import_scheduled_session(self, workspace: str, client: HermesClient, job_id: str, job_name: str, session_id: str) -> None:
        if self.store.is_session_hidden(workspace, session_id):
            return
        try:
            raw = client.session_messages(session_id) or []
        except Exception:  # noqa: BLE001
            raw = []
        self.store.upsert_conversation(workspace, session_id, f"Scheduled: {job_name}")
        for idx, message in enumerate(raw):
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            if role not in ("user", "assistant"):
                continue
            txt = self._message_text(message.get("content"))
            if not txt:
                continue
            self.store.add_message(
                session_id,
                role,
                txt,
                None,
                {"scheduled_job": job_id, "imported": True},
                message_key=f"import:{session_id}:{idx}",
            )
        self.store.add_message(
            session_id,
            "user",
            f"[Scheduled job: {job_name}]",
            None,
            {"scheduled_job": job_id},
            message_key=f"sched-header:{session_id}:{job_id}",
        )
