"""Hermes cron schedules through the runtime Jobs API."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from ..hermes import HermesClient, HermesError, redact_text
from ..paths import read_env_file
from .common import _local_tz
from .context import ServiceContext


class ScheduleMixin(ServiceContext):
    def list_schedules(self, workspace: str) -> list[dict[str, Any]]:
        client = self.gateways.client(workspace)
        try:
            jobs = client.list_jobs() or []
        except HermesError:
            raise
        self._maybe_collect_deliveries(workspace, client, jobs)
        return jobs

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
        """Record scheduler firings once and import local-delivery messages when present."""
        for job in jobs:
            if not isinstance(job, dict):
                continue
            job_id = str(job.get("id") or "")
            last_run = str(job.get("last_run_at") or "")
            last_status = str(job.get("last_status") or "")
            key = f"{job_id}|{last_run}|{last_status}"
            if not job_id or not last_run or last_status not in ("ok", "completed", "success"):
                continue
            if self._delivery_seen.get(job_id) == key:
                continue
            self._delivery_seen[job_id] = key
            result: dict[str, Any] = {
                k: job.get(k)
                for k in ("name", "last_run_at", "last_status", "last_error", "last_delivery_error", "session_id", "delivery")
                if k in job
            }
            self.store.add_schedule_log(
                workspace, job_id, "delivered" if last_status in ("ok", "completed", "success") else "failed", result
            )
            raw_delivery = job.get("delivery")
            delivery: dict[str, Any] = raw_delivery if isinstance(raw_delivery, dict) else {}
            session_id = str(job.get("session_id") or job.get("last_session_id") or delivery.get("session_id") or "")
            if session_id:
                try:
                    raw = client.session_messages(session_id) or []
                except Exception:  # noqa: BLE001
                    raw = []
                self.store.upsert_conversation(workspace, session_id, f"Scheduled: {job.get('name') or job_id}")
                existing = self.store.list_messages(session_id)
                if not existing:
                    for m in raw:
                        if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
                            txt = self._message_text(m.get("content"))
                            if txt:
                                self.store.add_message(session_id, m["role"], txt, None, {"scheduled_job": job_id, "imported": True})
                    self.store.add_message(
                        session_id, "user", f"[Scheduled job: {job.get('name') or job_id}]", None, {"scheduled_job": job_id}
                    )
