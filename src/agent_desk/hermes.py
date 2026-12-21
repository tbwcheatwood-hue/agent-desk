"""Hermes runtime integration: one managed gateway per workspace and HTTP/SSE client.

Uses Hermes's documented API server surface only. No terminal scraping.
Capabilities are feature-detected from /v1/capabilities.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
import yaml

from .bridge import bridge_env
from .contracts import (
    HermesCapabilities,
    RunEvent,
    ServiceCheck,
    WorkspaceScope,
    hermes_provider,
)
from .paths import AppPaths, Settings, _atomic_write, read_env_file, update_env_file, write_env_file
from .workspace import tool_caps

_PROVIDER_SECRET_KEYS = ("OPENAI_API_KEY", "BORG_GATEWAY_KEY", "API_SERVER_KEY", "LM_API_KEY")


def _workspace_port(workspace: str) -> int:
    env_var = "AGENT_DESK_PERSONAL_PORT" if workspace == "personal" else "AGENT_DESK_CODING_PORT"
    default = 8650 if workspace == "personal" else 8651
    raw = os.environ.get(env_var, "").strip()
    if raw:
        try:
            port = int(raw)
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
    return default


SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s\"']{4,}"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
)


def redact_text(text: str) -> str:
    out = text or ""
    for pat in SECRET_PATTERNS:
        if pat.groups:
            out = pat.sub(lambda m: (m.group(1) or "") + "<redacted>", out)
        else:
            out = pat.sub("<redacted>", out)
    return out


class HermesError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class HermesTransportError(HermesError):
    """Network drop, timeout, or connection error with no HTTP response status."""

    def __init__(self, message: str, code: str = "transport_error"):
        super().__init__(message, status=None, code=code)


class HermesStreamLost(Exception):
    """The SSE stream ended without a terminal event and polling could not settle it."""


def _extract_error(resp: httpx.Response) -> tuple[str, str]:
    try:
        payload = resp.json()
    except ValueError:
        return resp.text[:400], ""
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err), str(err.get("code") or "")
        if isinstance(err, str):
            return err, str(payload.get("code") or "")
        return str(payload.get("detail") or payload.get("error") or payload)[:400], str(payload.get("code") or "")
    return str(payload)[:400], ""


class HermesClient:
    def __init__(self, base_url: str, api_key: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        h = self.headers.copy()
        if headers:
            h.update(headers)
        try:
            with httpx.Client(timeout=timeout or self.timeout) as client:
                resp = client.request(method, self.base_url + path, json=json_body, params=params, headers=h)
        except httpx.ConnectError as exc:
            raise HermesTransportError(f"Hermes is not reachable at {self.base_url}. Start the runtime in Setup.") from exc
        except httpx.TimeoutException as exc:
            raise HermesTransportError(f"Hermes did not answer {method} {path} in time.") from exc
        except httpx.HTTPError as exc:
            raise HermesTransportError(f"Hermes request failed: {type(exc).__name__}: {exc}") from exc
        if resp.status_code >= 400:
            msg, code = _extract_error(resp)
            raise HermesError(msg or f"Hermes returned HTTP {resp.status_code}", resp.status_code, code)
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError as exc:
            raise HermesError(f"Hermes returned non-JSON for {method} {path}") from exc

    # -- discovery / control -------------------------------------------------------
    def capabilities(self) -> dict[str, Any]:
        return self._request("GET", "/v1/capabilities", timeout=8.0)

    def toolsets(self) -> Any:
        data = self._request("GET", "/v1/toolsets")
        return data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])

    def skills(self) -> Any:
        data = self._request("GET", "/v1/skills")
        return data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])

    def list_sessions(self, limit: int = 100) -> list[Any] | None:
        data = self._request("GET", "/api/sessions", params={"limit": limit})
        return data.get("data") if isinstance(data, dict) else []

    def get_session(self, session_id: str) -> dict[str, Any]:
        data = self._request("GET", f"/api/sessions/{session_id}")
        return data if isinstance(data, dict) else {}

    def delete_session(self, session_id: str) -> dict[str, Any]:
        data = self._request("DELETE", f"/api/sessions/{session_id}")
        return data if isinstance(data, dict) else {}

    def session_messages(self, session_id: str, *, include_compacted: bool = False) -> list[Any] | None:
        data = self._request(
            "GET", f"/api/sessions/{session_id}/messages", params={"include_compacted": "true" if include_compacted else "false"}
        )
        return data.get("data") if isinstance(data, dict) else []

    def patch_session(self, session_id: str, title: str) -> Any:
        return self._request("PATCH", f"/api/sessions/{session_id}", json_body={"title": title[:120]})

    def submit_run(
        self,
        *,
        input_text: str,
        session_id: str,
        model: str,
        provider: str,
        instructions: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "input": input_text,
            "session_id": session_id,
            "model": model,
            "provider": hermes_provider(provider) if provider and not provider.startswith("custom:") else provider,
        }
        if instructions:
            body["instructions"] = instructions
        headers = {"Idempotency-Key": idempotency_key or uuid.uuid4().hex}
        return self._request("POST", "/v1/runs", json_body=body, headers=headers, timeout=30.0)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/runs/{run_id}", timeout=10.0)

    def stop_run(self, run_id: str) -> dict[str, Any]:
        return self._request("POST", f"/v1/runs/{run_id}/stop", json_body={}, timeout=10.0)

    def resolve_unknown_run(self, run_id: str, admission_id: str, execution_generation: int) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/v1/runs/{run_id}/resolve-unknown",
            json_body={"admission_id": admission_id, "execution_generation": int(execution_generation)},
            timeout=15.0,
        )

    def respond_approval(
        self, run_id: str, choice: str, *, request_id: str = "", execution_generation: int | None = None
    ) -> dict[str, Any]:
        if execution_generation is not None:
            body: dict[str, Any] = {"request_id": request_id, "execution_generation": int(execution_generation), "choice": choice}
        else:
            body = {"choice": choice}
            if request_id:
                body["request_id"] = request_id
        return self._request("POST", f"/v1/runs/{run_id}/approval", json_body=body, timeout=15.0)

    def stream_run(self, run_id: str, *, last_seq: int | None = None) -> Iterator[dict[str, Any]]:
        """Yield parsed SSE JSON objects for a run until the stream closes."""
        url = self.base_url + f"/v1/runs/{run_id}/events"
        timeout = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
        headers = self.headers.copy()
        stream_kwargs: dict[str, Any] = {"headers": headers}
        if last_seq is not None and last_seq >= 0:
            seq_str = str(int(last_seq))
            headers["Last-Event-ID"] = seq_str
            stream_kwargs["params"] = {"last_seq": seq_str}
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream("GET", url, **stream_kwargs) as resp:
                    if resp.status_code >= 400:
                        msg, code = _extract_error(resp)
                        raise HermesError(msg or f"Hermes returned HTTP {resp.status_code}", resp.status_code, code)
                    data_lines: list[str] = []
                    for line in resp.iter_lines():
                        if line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                        elif line == "":
                            if data_lines:
                                blob = "\n".join(data_lines)
                                data_lines = []
                                try:
                                    obj = json.loads(blob)
                                except ValueError:
                                    continue
                                if isinstance(obj, dict):
                                    yield obj
        except (HermesError, HermesStreamLost):
            raise
        except httpx.HTTPError as exc:
            raise HermesStreamLost(f"{type(exc).__name__}: {exc}") from exc

    # -- jobs (Hermes scheduler) ----------------------------------------------------
    def list_jobs(self) -> list[Any] | None:
        data = self._request("GET", "/api/jobs", params={"include_disabled": "true"})
        return data.get("jobs") if isinstance(data, dict) else []

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        data = self._request("GET", f"/api/jobs/{job_id}")
        return data.get("job") if isinstance(data, dict) else {}

    def create_job(
        self, *, name: str, prompt: str, schedule: str, timezone: str, deliver: str = "local", repeat: int | None = None
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {
            "name": name,
            "prompt": prompt,
            "schedule": schedule,
            "timezone": timezone,
            "deliver": deliver,
        }
        if repeat is not None:
            body["repeat"] = int(repeat)
        data = self._request("POST", "/api/jobs", json_body=body)
        return data.get("job") if isinstance(data, dict) else {}

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        data = self._request("PATCH", f"/api/jobs/{job_id}", json_body=fields)
        return data.get("job") if isinstance(data, dict) else {}

    def delete_job(self, job_id: str) -> Any:
        return self._request("DELETE", f"/api/jobs/{job_id}")

    def pause_job(self, job_id: str) -> dict[str, Any] | None:
        data = self._request("POST", f"/api/jobs/{job_id}/pause", json_body={})
        return data.get("job") if isinstance(data, dict) else {}

    def resume_job(self, job_id: str) -> dict[str, Any] | None:
        data = self._request("POST", f"/api/jobs/{job_id}/resume", json_body={})
        return data.get("job") if isinstance(data, dict) else {}

    def run_job(self, job_id: str) -> dict[str, Any] | None:
        data = self._request("POST", f"/api/jobs/{job_id}/run", json_body={})
        return data.get("job") if isinstance(data, dict) else {}


def _endpoint_present(endpoints: Any, keys: tuple[str, ...], substrings: tuple[str, ...] = ()) -> bool:
    if isinstance(endpoints, dict):
        for key in keys:
            if endpoints.get(key):
                return True
        for k, v in endpoints.items():
            blob = f"{k} {v}".lower()
            if any(sub in blob for sub in substrings):
                return True
    elif isinstance(endpoints, (list, tuple)):
        for item in endpoints:
            blob = str(item).lower()
            if any(k.lower() in blob for k in keys) or any(sub in blob for sub in substrings):
                return True
    return False


def _probe_hermes_version(data: dict[str, Any], hermes_bin: str) -> str:
    for field in ("version", "hermes_version"):
        val = data.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    platform = data.get("platform")
    if isinstance(platform, str) and platform.strip():
        return platform.strip()
    if isinstance(platform, dict):
        ver = platform.get("version") or platform.get("name")
        if ver:
            return str(ver).strip()
    if hermes_bin:
        bin_path = Path(hermes_bin).expanduser()
        if bin_path.is_file():
            try:
                proc = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, timeout=3, check=False)
                if proc.returncode == 0:
                    for line in (proc.stdout or proc.stderr or "").splitlines():
                        clean = line.strip()
                        if clean:
                            return clean
            except Exception:  # noqa: BLE001
                pass
    return ""


def detect_hermes_capabilities(client: HermesClient, hermes_bin: str = "") -> HermesCapabilities:
    """Feature-detect Hermes runtime capabilities without assuming optional features exist."""
    raw = client.capabilities()
    data = raw if isinstance(raw, dict) else {}
    raw_features = data.get("features")
    features: dict[str, Any] = raw_features if isinstance(raw_features, dict) else {}
    endpoints = data.get("endpoints")

    run_submission = bool(features.get("run_submission"))
    run_events_sse = bool(features.get("run_events_sse"))
    run_status = bool(features.get("run_status"))
    run_stop = bool(features.get("run_stop"))
    if "run_approval_response" in features:
        run_approval = bool(features.get("run_approval_response"))
    else:
        run_approval = _endpoint_present(endpoints, ("run_approval",), ("/approval",))

    raw_idem = features.get("runs_idempotency")
    if isinstance(raw_idem, dict):
        runs_idempotency = bool(raw_idem.get("supported"))
        runs_idempotency_durable = bool(raw_idem.get("durable"))
    else:
        runs_idempotency = bool(raw_idem)
        runs_idempotency_durable = False

    if "run_unknown_resolution" in features:
        run_unknown_resolution = bool(features.get("run_unknown_resolution"))
    else:
        run_unknown_resolution = _endpoint_present(endpoints, ("run_unknown_resolution",), ("resolve-unknown", "resolve_unknown"))

    if "session_delete" in features:
        session_delete = bool(features.get("session_delete")) or _endpoint_present(
            endpoints, ("session_delete",), ("delete /api/sessions",)
        )
    else:
        session_delete = _endpoint_present(endpoints, ("session_delete",), ("delete /api/sessions",))

    jobs_api = False
    try:
        client.list_jobs()
        jobs_api = True
    except HermesError:
        jobs_api = False

    sse_replay = bool(run_events_sse)
    can_keep_running_without_ui = bool(run_submission and run_events_sse and run_status and run_stop and run_approval)
    version = _probe_hermes_version(data, hermes_bin)

    limitations: list[str] = [
        "Hermes Jobs API exposes only the latest firing per job; earlier firings are only retained once observed by Agent Desk."
    ]
    if run_events_sse:
        limitations.append(
            "SSE replay uses Last-Event-ID/last_seq; if Hermes emits replay.truncated, Agent Desk reconciles state from run status."
        )
    if not runs_idempotency:
        limitations.append("Hermes does not advertise runs_idempotency; uncertain submissions cannot be replayed automatically.")
    elif not runs_idempotency_durable:
        limitations.append("Hermes runs_idempotency is not marked durable across Hermes restarts.")
    if not run_unknown_resolution:
        limitations.append("Hermes does not advertise run_unknown_resolution; unknown runs cannot be resolved via API.")
    if not session_delete:
        limitations.append("Hermes does not advertise session_delete; deleting a conversation hides it locally.")
    if not run_approval:
        limitations.append("Hermes does not advertise run_approval_response; runs waiting for approval cannot be controlled remotely.")
    if not jobs_api:
        limitations.append("Hermes Jobs API is unavailable or returned an error.")
    if not can_keep_running_without_ui:
        limitations.append("Hermes lacks one or more Runs API capabilities required to keep runs alive without the UI.")

    return HermesCapabilities(
        detected_at=time.time(),
        version=version,
        run_submission=run_submission,
        run_events_sse=run_events_sse,
        run_status=run_status,
        run_stop=run_stop,
        run_approval=run_approval,
        runs_idempotency=runs_idempotency,
        runs_idempotency_durable=runs_idempotency_durable,
        run_unknown_resolution=run_unknown_resolution,
        sse_replay=sse_replay,
        session_delete=session_delete,
        jobs_api=jobs_api,
        jobs_firing_history="latest_only",
        can_keep_running_without_ui=can_keep_running_without_ui,
        limitations=limitations,
    )


def _norm_failed(raw: dict[str, Any]) -> str:
    return str(raw.get("error") or raw.get("turn_exit_reason") or "Hermes reported that the run failed.")


def normalize_hermes_event(raw: dict[str, Any], *, run_id: str, session_id: str, workspace: str) -> RunEvent | None:
    """Map a Hermes run event to the one Agent Desk RunEvent contract.

    Reasoning events are dropped. Unknown runtime events remain unknown; they
    are never shown as hidden model reasoning.
    """
    name = str(raw.get("event") or raw.get("type") or "")
    ts = float(raw.get("timestamp") or time.time())
    seq = int(raw.get("seq") or 0)
    base: dict[str, Any] = dict(run_id=run_id, session_id=session_id, workspace=workspace, timestamp=ts, seq=seq)
    if name == "message.delta":
        return RunEvent(kind="message_delta", summary=str(raw.get("delta") or ""), data={"delta": str(raw.get("delta") or "")}, **base)
    if name == "reasoning.available" or name.startswith("reasoning."):
        return None
    if name == "replay.truncated":
        return RunEvent(kind="runtime_event", summary="Hermes stream replay buffer was truncated; reconciling run state.", data=raw, **base)
    if name == "run.stopping":
        return RunEvent(kind="stop_requested", summary="Hermes is stopping the run.", data=raw, **base)
    if name == "run.waiting_for_approval":
        return RunEvent(kind="runtime_event", summary="Hermes is waiting for approval.", data=raw, **base)
    if name == "message.interim":
        return RunEvent(kind="commentary", summary=str(raw.get("text") or ""), data=raw, **base)
    if name in ("run.queued", "run.started", "run.running", "run.submitted"):
        return RunEvent(
            kind="running", summary="Hermes accepted the run." if name != "run.running" else "Hermes is running the goal.", data=raw, **base
        )
    if name == "tool.started":
        tool = str(raw.get("tool") or "tool")
        preview = str(raw.get("preview") or "")
        return RunEvent(
            kind="tool_proposed",
            tool=tool,
            tool_call_id=str(raw.get("tool_call_id") or ""),
            summary=preview or f"{tool} proposed",
            data=raw,
            **base,
        )
    if name == "tool.completed":
        tool = str(raw.get("tool") or "tool")
        is_error = bool(raw.get("error"))
        preview = str(raw.get("preview") or "")
        dur = raw.get("duration")
        summary = preview or (f"{tool} failed after {dur}s" if is_error else f"{tool} completed in {dur}s")
        return RunEvent(
            kind="tool_failed" if is_error else "tool_completed",
            tool=tool,
            tool_call_id=str(raw.get("tool_call_id") or ""),
            summary=summary,
            data=raw,
            **base,
        )
    if name == "approval.request":
        action = str(raw.get("command") or raw.get("action") or "")
        desc = str(raw.get("description") or "")
        tool = str(raw.get("tool") or "")
        if not tool:
            m = re.search(r"MCP tool '([^']+)'", action)
            if m:
                tool = m.group(1)
        if not tool:
            m = re.search(r"(?:run|use|call) '([^']+)'", desc, flags=re.I)
            tool = m.group(1) if m else "workspace action"
        # Hermes names the approval request ``prompt_id``. Keep it in the RunEvent
        # data under the runtime's key; the service copies it into ApprovalRequest.request_id.
        return RunEvent(kind="approval_pending", tool=tool, summary=desc or action or "Approval requested", data=raw, **base)
    if name in ("approval.responded", "approval.settled"):
        choice = str(raw.get("choice") or raw.get("decision") or "")
        return RunEvent(kind="approval_decided", summary=f"Approval decision recorded: {choice or 'settled'}", data=raw, **base)
    if name == "run.completed":
        return RunEvent(kind="finished", summary="Hermes finished the run.", data=raw, **base)
    if name == "run.cancelled":
        return RunEvent(kind="cancelled", summary="Run cancelled by Hermes.", data=raw, **base)
    if name in ("run.failed", "run.interrupted"):
        return RunEvent(kind="failed", summary=_norm_failed(raw), data=raw, **base)
    if name.startswith("subagent."):
        tool = "subagent"
        kind = "tool_proposed" if name.endswith(".start") else "tool_completed"
        return RunEvent(kind=kind, tool=tool, summary=str(raw.get("goal") or raw.get("summary") or name), data=raw, **base)
    if name in ("request.cancel", "gateway.ready"):
        return RunEvent(kind="runtime_event", summary=f"Hermes event: {name}", data=raw, **base)
    return RunEvent(kind="runtime_event", summary=f"Hermes event: {name or 'unknown'}", data=raw, **base)


class HermesGatewayManager:
    """Owns the two isolated Hermes profile gateways and their config."""

    def __init__(
        self,
        paths: AppPaths,
        settings: Settings,
        scope_provider: Callable[[str], WorkspaceScope],
        *,
        active_run_checker: Callable[[str], bool] | None = None,
    ):
        self.paths = paths
        self.settings = settings
        self.scope_provider = scope_provider
        self.active_run_checker = active_run_checker
        self.procs: dict[str, subprocess.Popen[str]] = {}
        self.signatures: dict[str, str] = {}
        self.log_handles: dict[str, Any] = {}
        self._secret_fingerprints: dict[str, str] = {}

    def hermes_bin(self) -> str:
        return str(Path(str(self.settings.get("hermes_bin") or "~/.local/bin/hermes")).expanduser())

    def api_key(self, workspace: str) -> str:
        env_path = self.paths.profile_home(workspace) / ".env"
        env = read_env_file(env_path)
        key = env.get("API_SERVER_KEY", "").strip()
        if len(key) < 16:
            key = secrets.token_hex(32)
            update_env_file(env_path, {"API_SERVER_KEY": key})
        return key

    def client(self, workspace: str) -> HermesClient:
        scope = self.scope_provider(workspace)
        port = int(scope.port or _workspace_port(workspace))
        return HermesClient(f"http://127.0.0.1:{port}", self.api_key(workspace))

    def is_gateway_live(self, workspace: str) -> bool:
        return bool(self._live(workspace).ok)

    def signature_path(self, workspace: str) -> Path:
        return self.paths.profile_home(workspace) / "runtime_signature.txt"

    def build_config(self, scope: WorkspaceScope) -> dict[str, Any]:
        workspace = scope.workspace
        provider_id = self.settings.provider(workspace)
        model = self.settings.model(workspace)
        profile_home = self.paths.profile_home(workspace)
        port = int(scope.port or _workspace_port(workspace))
        effective_root = scope.worktree_root or scope.project_root
        disabled = [
            "web",
            "browser",
            "terminal",
            "file",
            "code_execution",
            "vision",
            "video",
            "image_gen",
            "video_gen",
            "x_search",
            "tts",
            "stt",
            "skills",
            "kanban",
            "memory",
            "session_search",
            "connections",
            "clarify",
            "delegation",
            "cronjob",
            "computer_use",
            "a2a",
            "mobile_device",
        ]
        config: dict[str, Any] = {
            "model": {
                "default": model,
                "provider": hermes_provider(provider_id),
            },
            "providers": {
                "borg": {"base_url": "http://127.0.0.1:8080/v1", "key_env": "BORG_GATEWAY_KEY", "api_mode": "chat_completions"},
                "lmstudio": {"base_url": "http://127.0.0.1:1234/v1", "api_mode": "chat_completions"},
                "ollama": {"base_url": "http://127.0.0.1:11434/v1", "api_mode": "chat_completions"},
                "openai": {"base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY", "api_mode": "chat_completions"},
            },
            "platforms": {
                "api_server": {"enabled": True, "host": "127.0.0.1", "port": port},
            },
            "platform_toolsets": {
                "api_server": ["todo"] + (["tim-bridge"] if scope.bridge_workspace else []),
            },
            "agent": {
                "max_turns": 14,
                "gateway_timeout": 300,
                "disabled_toolsets": disabled,
            },
            "approvals": {"mode": "manual"},
            "memory": {"memory_enabled": True, "nudge_interval": 0},
            "skills": {"creation_nudge_interval": 0},
            "gateway": {"trust_env": False},
            "terminal": {"cwd": effective_root or str(profile_home)},
        }
        if scope.bridge_workspace and effective_root:
            read_tools, write_tools = tool_caps(workspace, scope.mode, effective_root)
            include = read_tools + write_tools
            sandbox_ok = scope.sandbox_available is not False
            if not sandbox_ok:
                include = [t for t in include if t != "build_run"]
            allowed_ops = scope.enabled_checks if (scope.writes_enabled and sandbox_ok) else []
            mcp_env = bridge_env(
                effective_root,
                str(self.paths.bridge_dir / workspace),
                readonly=not scope.writes_enabled,
                allowed_operations=allowed_ops,
            )
            mcp_env["BRIDGE_SANDBOX"] = "bwrap"
            for secret_key in _PROVIDER_SECRET_KEYS:
                mcp_env.pop(secret_key, None)
            config["mcp_servers"] = {
                "tim-bridge": {
                    "command": str(Path(str(self.settings.get("bridge_launcher") or "~/.local/bin/tim-mcp-bridge")).expanduser()),
                    "args": [],
                    "env": mcp_env,
                    "trust": "untrusted" if scope.writes_enabled else "full",
                    "timeout": 120,
                    "tools": {"include": include, "prompts": False, "resources": False},
                }
            }
        return config

    def _write_profile(self, scope: WorkspaceScope, borg_key: str) -> str:
        workspace = scope.workspace
        home = self.paths.profile_home(workspace)
        home.mkdir(parents=True, exist_ok=True)
        config = self.build_config(scope)
        config_text = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
        _atomic_write(home / "config.yaml", config_text, 0o600)
        api_key = self.api_key(workspace)
        env_path = home / ".env"
        env = read_env_file(env_path)
        updates: dict[str, str | None] = {
            "API_SERVER_ENABLED": "true",
            "API_SERVER_HOST": "127.0.0.1",
            "API_SERVER_PORT": str(int(scope.port or _workspace_port(workspace))),
            "API_SERVER_KEY": api_key,
        }
        if borg_key:
            updates["BORG_GATEWAY_KEY"] = borg_key
        write_env_file(env_path, {**env, **{k: v for k, v in updates.items() if v is not None}})
        fingerprint = hashlib.sha256(
            (
                config_text
                + json.dumps({k: v for k, v in updates.items()}, sort_keys=True)
                + read_env_file(env_path).get("OPENAI_API_KEY", "")
            ).encode()
        ).hexdigest()
        self._secret_fingerprints[workspace] = fingerprint
        return fingerprint

    def _live(self, workspace: str) -> ServiceCheck:
        scope = self.scope_provider(workspace)
        port = int(scope.port or _workspace_port(workspace))
        try:
            client = self.client(workspace)
            data = client.capabilities()
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=True,
                state="live",
                detail=f"Hermes API server answered at http://127.0.0.1:{port}.",
                checked_at=time.time(),
                data=data,
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=False,
                state="unavailable",
                detail=str(exc),
                checked_at=time.time(),
            )

    def _read_log_tail(self, workspace: str, limit: int = 1800) -> str:
        log = self.paths.profile_home(workspace) / "gateway.out"
        try:
            data = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return redact_text(data[-limit:])

    def ensure(self, scope: WorkspaceScope, *, borg_key: str = "", force_restart: bool = False, timeout: float = 35.0) -> ServiceCheck:
        workspace = scope.workspace
        live = self._live(workspace)
        if live.ok and self.active_run_checker and self.active_run_checker(workspace):
            note = " Active run in progress; gateway was not restarted."
            data = dict(live.data) if isinstance(live.data, dict) else {}
            data["kept_alive_for_active_run"] = True
            return ServiceCheck(
                service=live.service,
                label=live.label,
                ok=True,
                state=live.state,
                detail=live.detail + note,
                checked_at=live.checked_at,
                latency_ms=live.latency_ms,
                data=data,
            )
        sig = self._write_profile(scope, borg_key)
        live = self._live(workspace)
        saved_sig = ""
        try:
            saved_sig = self.signature_path(workspace).read_text(encoding="utf-8").strip()
        except OSError:
            pass
        if live.ok and not force_restart and saved_sig == sig and workspace not in self.procs:
            self.signatures[workspace] = sig
            return live
        if workspace in self.procs or (live.ok and force_restart):
            self.stop(workspace)
        elif live.ok and saved_sig != sig:
            self._stop_from_pidfile(workspace)
        elif not live.ok and workspace not in self.procs:
            # A stale gateway from an earlier app process may still hold the port
            # with an older key. Stop it only when the pid file names our gateway
            # for this exact profile home.
            self._stop_from_pidfile(workspace)
            live = self._live(workspace)
        # If the port still answers with our key and the profile is current, reuse it.
        live = self._live(workspace)
        if live.ok and saved_sig == sig and not force_restart:
            return live
        return self._start(workspace, sig, timeout=timeout)

    def _stop_from_pidfile(self, workspace: str) -> None:
        home = self.paths.profile_home(workspace)
        try:
            pid = int((home / "gateway.pid").read_text().strip())
        except (OSError, ValueError):
            return
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
        except OSError:
            return
        if "hermes" not in cmdline or "gateway" not in cmdline:
            return
        try:
            env = Path(f"/proc/{pid}/environ").read_bytes().decode("utf-8", "replace")
        except OSError:
            env = ""
        if f"HERMES_HOME={home}" not in env:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.time() + 8
        while time.time() < deadline:
            if not Path(f"/proc/{pid}").exists():
                break
            time.sleep(0.2)

    def _start(self, workspace: str, sig: str, *, timeout: float) -> ServiceCheck:
        bin_path = self.hermes_bin()
        if not Path(bin_path).is_file():
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=False,
                state="unavailable",
                detail=(
                    f"Hermes was not found at {bin_path}. Install Hermes Agent, or set the Hermes executable in Setup. "
                    "Agent Desk never substitutes a model for the agent runtime."
                ),
                checked_at=time.time(),
            )
        home = self.paths.profile_home(workspace)
        log_path = home / "gateway.out"
        env = os.environ.copy()
        env.update(read_env_file(home / ".env"))
        env["HERMES_HOME"] = str(home)
        env["PYTHONUNBUFFERED"] = "1"
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
        path_parts = [env.get("PATH", ""), str(Path.home() / ".local/bin"), str(Path.home() / ".cargo/bin")]
        env["PATH"] = ":".join(p for p in path_parts if p)
        try:
            log_fh = log_path.open("w", encoding="utf-8")
            proc = subprocess.Popen(
                [bin_path, "gateway", "run"],
                cwd=str(home),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
        except OSError as exc:
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=False,
                state="failed",
                detail=f"Could not start Hermes: {exc}",
                checked_at=time.time(),
            )
        self.procs[workspace] = proc
        self.log_handles[workspace] = log_fh
        try:
            _atomic_write(home / "gateway.pid", str(proc.pid), 0o600)
        except OSError:
            pass
        deadline = time.time() + timeout
        last_error = ""
        while time.time() < deadline:
            if proc.poll() is not None:
                tail = self._read_log_tail(workspace)
                self.procs.pop(workspace, None)
                try:
                    log_fh.close()
                except OSError:
                    pass
                self.log_handles.pop(workspace, None)
                try:
                    (home / "gateway.pid").unlink()
                except OSError:
                    pass
                return ServiceCheck(
                    service="hermes",
                    label=f"Hermes runtime ({workspace})",
                    ok=False,
                    state="failed",
                    detail=f"Hermes gateway exited with code {proc.returncode} during startup. {tail[-900:]}",
                    checked_at=time.time(),
                )
            try:
                client = self.client(workspace)
                data = client.capabilities()
                self.signatures[workspace] = sig
                _atomic_write(self.signature_path(workspace), sig, 0o600)
                return ServiceCheck(
                    service="hermes",
                    label=f"Hermes runtime ({workspace})",
                    ok=True,
                    state="live",
                    detail=f"Hermes gateway started on 127.0.0.1:{int(self.scope_provider(workspace).port or _workspace_port(workspace))}.",
                    checked_at=time.time(),
                    data=data,
                )
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                time.sleep(0.5)
        self.stop(workspace)
        tail = self._read_log_tail(workspace)
        return ServiceCheck(
            service="hermes",
            label=f"Hermes runtime ({workspace})",
            ok=False,
            state="failed",
            detail=f"Hermes did not become ready within {timeout:.0f}s: {last_error}. {tail[-700:]}",
            checked_at=time.time(),
        )

    def stop(self, workspace: str) -> None:
        proc = self.procs.pop(workspace, None)
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    proc.kill()
        fh = self.log_handles.pop(workspace, None)
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
        try:
            (self.paths.profile_home(workspace) / "gateway.pid").unlink()
        except OSError:
            pass
        self.signatures.pop(workspace, None)

    def stop_all(self, keep_workspaces: set[str] | None = None) -> None:
        keep = keep_workspaces or set()
        for ws in list(self.procs):
            if ws in keep:
                continue
            self.stop(ws)
