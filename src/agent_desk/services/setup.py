"""Hermes setup, live checks, and project approval."""

from __future__ import annotations

from typing import Any

from ..contracts import CODING, PERSONAL, WORKSPACES, ProviderRoute, ServiceCheck
from ..workspace import ProjectProfile
from .context import ServiceContext
from .runtime import RuntimeMixin


class SetupCheckMixin(ServiceContext):
    def _provider_check(self, workspace: str, completion: bool) -> tuple[ProviderRoute, ServiceCheck]:
        pid = self.settings.provider(workspace)
        lm_sync: dict[str, object] | None = None
        if pid == "lmstudio":
            # Only sync LM Studio when the active provider is lmstudio; otherwise
            # the server-side /v1/models and /api/v0/models lists must not replace
            # the workspace's chosen model.
            lm_sync = self.sync_lmstudio_model(workspace)
            sync_models = list(lm_sync.get("models") or [])  # type: ignore[call-overload]
            source = str(lm_sync.get("source") or "")
            server_reachable = bool(lm_sync.get("server_reachable"))
            if source in ("http_v0", "lms_cli") and not sync_models and server_reachable:
                cached = self.registry.route(workspace, "lmstudio")
                assert cached is not None
                detail = "LM Studio server is reachable, but no model is currently loaded."
                return cached, ServiceCheck(
                    service="provider:lmstudio",
                    label=cached.label,
                    ok=False,
                    state="unavailable",
                    detail=detail,
                    checked_at=cached.checked_at or time.time(),
                    latency_ms=cached.latency_ms,
                    data=cached.to_dict(),
                )
        selected_model = (str(lm_sync.get("selected_model") or "") if lm_sync is not None else "") or self.settings.model(workspace)
        route = self.check_provider(workspace, pid, selected_model, completion=completion)
        detail = redact_text(route.detail)
        if lm_sync is not None and str(lm_sync.get("source") or "") == "lms_cli" and not bool(lm_sync.get("server_reachable")):
            loaded_list = list(lm_sync.get("models") or [])  # type: ignore[call-overload]
            if loaded_list:
                prefix = f"Loaded in LM Studio: {', '.join(str(m) for m in loaded_list)}."
                if prefix not in detail:
                    detail = f"{prefix} {detail}".strip()
        err_text = redact_text(route.error or route.detail).lower()
        ok = route.live and (route.completion_verified if completion else True)
        if ok:
            state = "live"
        elif "strict local-only policy blocked" in err_text:
            state = "blocked_local_only"
        elif "not reported" in err_text:
            state = "not_reported"
        else:
            state = "failed"
        return route, ServiceCheck(
            service="provider:" + pid,
            label=route.label,
            ok=ok,
            state=state,
            detail=detail,
            checked_at=route.checked_at or time.time(),
            latency_ms=route.latency_ms,
            data=route.to_dict(),
        )

    def check_setup(self, workspace: str, *, completion: bool = False) -> dict[str, ServiceCheck]:
        self._ensure_gateway_checker()
        checks: list[ServiceCheck] = []
        client = self.client(workspace)
        ready = self.ensure_ready(workspace)
        checks.append(ready)
        if ready.ok:
            hermes = self.detect_hermes_capabilities(workspace)
            checks.append(hermes)
            if hermes.ok:
                try:
                    jobs = client.list_jobs() or []
                    hermes.data.setdefault("capabilities", {})
                    hermes.detail = (
                        f"Hermes Runs API passed on 127.0.0.1:{self.scope(workspace).port}: submit, events, status and stop are live. "
                        f"Jobs API answered with {len(jobs)} job(s)."
                    )
                    hermes.data["jobs_supported"] = True
                except Exception as exc:
                    hermes.data["jobs_supported"] = False
                    hermes.detail += f" Jobs API check did not pass: {exc}"
            checks.append(hermes)
        else:
            checks.append(ready)
        _, pcheck = self._provider_check(workspace, completion)
        checks.append(pcheck)
        if not self.scope(workspace).project_root:
            checks.append(
                ServiceCheck(
                    service="bridge",
                    label="Tim's MCP Bridge",
                    ok=False,
                    state="skipped_pending_project",
                    detail="Approve one project folder to connect Tim's MCP Bridge. Nothing is authorized yet.",
                    checked_at=time.time(),
                )
            )
        elif self.settings.get("bridge_probe", False):
            launcher = str(Path(str(self.settings.get("bridge_launcher") or "~/.local/bin/tim-mcp-bridge")).expanduser())
            readonly = not self.scope(workspace).writes_enabled
            probe = probe_bridge(
                launcher,
                self.scope(workspace).bridge_workspace or self.scope(workspace).project_root or "",
                str(self.paths.bridge_dir / CODING),
                readonly=readonly,
                allowed_operations=self.scope(workspace).enabled_checks if self.scope(workspace).writes_enabled else [],
                test_denied_write=readonly,
            )
            if self.scope(workspace).mode == "build" and not self.scope(workspace).enabled_checks:
                probe.ok = False
                probe.state = "skipped_pending_project"
                probe.detail = "Build mode needs at least one approved named check before Bridge tools can write or run."
            checks.append(probe)
        return {c.service: c for c in checks}

    def approve_project(self, workspace: str, project_root: str) -> tuple[bool, str]:
        try:
            profile = ProjectProfile.from_path(project_root)
            self.store.save_project_profile(workspace, profile)
            return True, f"Project approved: {profile.root}"
        except Exception as exc:
            return False, f"Project approval failed: {exc}"
