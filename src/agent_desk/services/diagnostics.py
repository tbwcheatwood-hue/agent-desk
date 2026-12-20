"""Redacted diagnostics, environment summary, and optional update checks."""

from __future__ import annotations

import os
import platform
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts import WORKSPACES
from ..hermes import redact_text
from ..paths import APP_NAME, APP_VERSION, _atomic_write
from ..updates import check_latest_release
from .context import ServiceContext


class DiagnosticsMixin(ServiceContext):
    @staticmethod
    def _workspaces_for(workspace: str | None) -> list[str]:
        if workspace is None:
            return list(WORKSPACES)
        if workspace not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {workspace}")
        return [workspace]

    def current_version(self) -> str:
        return APP_VERSION

    def check_for_update(self) -> dict[str, Any]:
        return check_latest_release(APP_VERSION)

    def environment_summary(self, workspace: str | None = None) -> str:
        lines = [f"{APP_NAME} {APP_VERSION} · Python {platform.python_version()} · {platform.system()} {platform.release()}"]
        for ws in self._workspaces_for(workspace):
            scope = self.scope(ws)
            route = self.registry.route(ws, self.settings.provider(ws))
            lines.append(
                f"- {ws}: provider={self.settings.provider(ws)} model={self.settings.model(ws)} mode={scope.mode} "
                f"project={scope.project_root or 'none'} provider_configured={'yes' if route and route.configured else 'no'} "
                f"key_source={route.key_source if route else 'unknown'}"
            )
        return redact_text("\n".join(lines))

    def diagnostics_report(self, workspace: str | None = None) -> str:
        workspaces = self._workspaces_for(workspace)
        hermes_bin = Path(str(self.settings.get("hermes_bin") or "~/.local/bin/hermes")).expanduser()
        bridge_bin = Path(str(self.settings.get("bridge_launcher") or "~/.local/bin/tim-mcp-bridge")).expanduser()
        lines = [
            "# Agent Desk diagnostics",
            "",
            f"- generated: {datetime.now().isoformat(timespec='seconds')}",
            f"- app: {APP_NAME} {APP_VERSION}",
            f"- python: {platform.python_version()} ({sys.executable})",
            f"- platform: {platform.platform()}",
            f"- data root: {self.paths.root}",
            f"- hermes binary: {hermes_bin} ({'found' if hermes_bin.is_file() and os.access(hermes_bin, os.X_OK) else 'missing'})",
            f"- bridge launcher: {bridge_bin} ({'found' if bridge_bin.is_file() and os.access(bridge_bin, os.X_OK) else 'missing'})",
            "",
            "## Workspaces",
        ]
        for ws in workspaces:
            scope = self.scope(ws)
            convs = self.store.list_conversations(ws, include_archived=True)
            runs: list[dict[str, Any]] = []
            for conv in convs:
                runs.extend(self.store.list_runs(conv.session_id))
            approvals = self.store.list_approvals(workspace=ws)
            artifacts = self.store.list_artifacts(ws)
            changes = self.store.list_changes(ws)
            permissions = self.store.list_tool_permissions(ws)
            routes = self.registry.routes(ws)
            lines += [
                "",
                f"### {ws}",
                f"- scope: {scope.scope_label}",
                f"- profile home: {scope.profile_home}",
                f"- port: {scope.port}",
                f"- mode: {scope.mode}",
                f"- project: {scope.project_root or 'none'}",
                f"- enabled checks: {', '.join(scope.enabled_checks) or 'none'}",
                f"- selected provider: {self.settings.provider(ws)}",
                f"- selected model: {self.settings.model(ws)}",
                f"- conversations: {len(convs)} · runs: {len(runs)} · approvals: {len(approvals)} · artifacts: {len(artifacts)} · changes: {len(changes)} · saved permissions: {len(permissions)}",
                "- provider routes:",
            ]
            for route in routes:
                lines.append(
                    f"  - {route.id}: configured={'yes' if route.configured else 'no'} live={'yes' if route.live else 'no'} "
                    f"completion={route.completion_ok} models={len(route.models)} key_source={route.key_source}"
                )
            errors: list[dict[str, Any]] = []
            for run in sorted(runs, key=lambda r: float(r.get("started_at") or 0), reverse=True):
                if run.get("status") in ("failed", "unknown") or str(run.get("error") or "").strip():
                    errors.append(run)
                if len(errors) >= 10:
                    break
            if errors:
                lines.append("- recent failed or unknown runs:")
                for run in errors:
                    lines.append(
                        f"  - {run.get('id')} · {run.get('status')} · {datetime.fromtimestamp(float(run.get('started_at') or 0)).isoformat(timespec='seconds')} · "
                        f"{redact_text(str(run.get('error') or 'no error message'))}"
                    )
            bad_approvals = [a for a in approvals if a.error]
            if bad_approvals:
                lines.append("- approval errors:")
                for item in bad_approvals[-10:]:
                    lines.append(f"  - {item.id} · {item.tool} · {item.status} · {redact_text(item.error)}")
        return redact_text("\n".join(lines)) + "\n"

    def write_diagnostics(self, workspace: str | None = None) -> Path:
        report = self.diagnostics_report(workspace)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.paths.exports_dir / "diagnostics" / f"diagnostics-{workspace or 'all'}-{stamp}.md"
        _atomic_write(target, report, 0o600)
        return target
