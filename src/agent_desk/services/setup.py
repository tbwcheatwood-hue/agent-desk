"""Live setup checks for Hermes, the selected model provider, and the Bridge."""

from __future__ import annotations

import time
from pathlib import Path

from ..bridge import probe_bridge
from ..contracts import CODING, PERSONAL, ProviderRoute, ServiceCheck
from ..hermes import HermesError
from ..providers import hermes_check
from .context import ServiceContext


class SetupCheckMixin(ServiceContext):
    def _provider_check(self, workspace: str, completion: bool) -> tuple[ProviderRoute, ServiceCheck]:
        pid = self.settings.provider(workspace)
        route = self.check_provider(workspace, pid, self.settings.model(workspace), completion=completion)
        ok = route.live and (route.completion_ok if completion else True)
        state = (
            "live"
            if ok
            else ("unavailable" if not route.configured else ("denied" if "rejected the credential" in route.detail else "failed"))
        )
        if route.live and not route.completion_ok and completion:
            state = "incompatible_schema" if "completion failed" in route.detail and "HTTP" in route.detail else "failed"
        return route, ServiceCheck(
            service=f"provider:{pid}",
            label=route.label,
            ok=ok,
            state=state,
            detail=route.detail,
            checked_at=route.checked_at or time.time(),
            latency_ms=route.latency_ms,
            data=route.to_dict(),
        )

    def setup_check(self, workspace: str, *, provider_completion: bool = False, bridge_probe: bool = True) -> list[ServiceCheck]:
        checks: list[ServiceCheck] = []
        scope = self.scope(workspace)
        ready = self.ensure_ready(workspace)
        if ready.ok:
            client = self.client(workspace)
            hermes = hermes_check(client, workspace)
            if hermes.ok:
                # Feature-detect jobs explicitly instead of assuming they exist.
                try:
                    jobs = client.list_jobs() or []
                    hermes.data.setdefault("capabilities", {})
                    hermes.detail = (
                        f"Hermes Runs API passed on 127.0.0.1:{scope.port}: submit, events, status and stop are live. "
                        f"Jobs API answered with {len(jobs)} job(s)."
                    )
                    hermes.data["jobs_supported"] = True
                except HermesError as exc:
                    hermes.data["jobs_supported"] = False
                    hermes.detail += f" Jobs API check did not pass: {exc}"
            checks.append(hermes)
        else:
            checks.append(ready)
            checks.append(
                ServiceCheck(
                    service="provider",
                    label="Model provider",
                    ok=False,
                    state="skipped_dependency",
                    detail="Skipped: Hermes runtime is not ready.",
                    checked_at=time.time(),
                )
            )
            if workspace == CODING:
                checks.append(
                    ServiceCheck(
                        service="bridge",
                        label="Tim's MCP Bridge",
                        ok=False,
                        state="skipped_dependency",
                        detail="Skipped: Hermes runtime is not ready.",
                        checked_at=time.time(),
                    )
                )
            return checks

        if workspace == PERSONAL:
            _, pcheck = self._provider_check(workspace, provider_completion)
            checks.append(pcheck)
            return checks

        _, pcheck = self._provider_check(workspace, provider_completion)
        checks.append(pcheck)
        if not scope.project_root:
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
        elif bridge_probe:
            launcher = str(Path(str(self.settings.get("bridge_launcher") or "~/.local/bin/tim-mcp-bridge")).expanduser())
            readonly = not scope.writes_enabled
            probe = probe_bridge(
                launcher,
                scope.bridge_workspace or scope.project_root or "",
                str(self.paths.bridge_dir / CODING),
                readonly=readonly,
                allowed_operations=scope.enabled_checks if scope.writes_enabled else [],
                test_denied_write=readonly,
            )
            if scope.mode == "build" and not scope.enabled_checks:
                probe.ok = False
                probe.state = "skipped_pending_project"
                probe.detail = "Build mode needs at least one approved named check before Bridge tools can write or run."
            checks.append(probe)
        return checks
