"""Hermes runtime gateway lifecycle and provider selection."""

from __future__ import annotations

import time
from typing import Any

from ..contracts import WORKSPACES, HermesCapabilities, ProviderRoute, ServiceCheck
from ..hermes import HermesClient, HermesError, HermesGatewayManager, HermesStreamLost, normalize_hermes_event, redact_text
from ..hermes import detect_hermes_capabilities as _detect_hermes_capabilities
from ..providers import NO_LMSTUDIO_MODEL_LABEL
from .context import ServiceContext


class RuntimeMixin(ServiceContext):
    def _ensure_gateway_checker(self) -> None:
        if self.gateways.active_run_checker is None:
            self.gateways.active_run_checker = lambda ws: bool(self.store.list_active_runs(ws))

    def ensure_ready(self, workspace: str, *, force_restart: bool = False) -> ServiceCheck:
        self._ensure_gateway_checker()
        scope = self.scope(workspace)
        borg_key, _ = self.registry.borg_key()
        with self._gateway_lock:
            check = self.gateways.ensure(scope, borg_key=borg_key, force_restart=force_restart)
        return check

    def ensure_ready_all(self) -> dict[str, ServiceCheck]:
        return {ws: self.ensure_ready(ws) for ws in WORKSPACES}

    def detect_hermes_capabilities(self, workspace: str) -> HermesCapabilities:
        self._ensure_gateway_checker()
        return _detect_hermes_capabilities(self.client(workspace), hermes_bin=self.gateways.hermes_bin())

    def stop_gateways(self, keep_workspaces: set[str] | None = None) -> None:
        self._ensure_gateway_checker()
        with self._gateway_lock:
            self.gateways.stop_all(keep_workspaces=keep_workspaces)

    def client(self, workspace: str) -> HermesClient:
        return self.gateways.client(workspace)

    def routes(self, workspace: str) -> list[ProviderRoute]:
        return self.registry.routes(workspace)

    def refresh_provider_route(self, workspace: str, provider_id: str) -> ProviderRoute:
        return self.registry.refresh_route(workspace, provider_id)

    def sync_lmstudio_model(self, workspace: str) -> dict[str, Any]:
        """Reflect the model currently loaded in LM Studio into workspace settings.

        Updating workspace settings only matters when the active provider is LM Studio;
        otherwise the server-side loaded-model list must not replace the workspace's
        chosen model for another provider.
        """
        info = self.registry.lmstudio_loaded_models(workspace)
        loaded: list[str] = list(info.get("models") or [])
        current = self.settings.model(workspace)
        seen_map = getattr(self, "_lmstudio_seen_loaded", None)
        if seen_map is None:
            seen_map = {}
            self._lmstudio_seen_loaded = seen_map
        prev_seen = seen_map.get(workspace)
        if self.settings.provider(workspace) == "lmstudio":
            if loaded:
                newly_loaded = [m for m in loaded if prev_seen is not None and m not in prev_seen]
                if newly_loaded:
                    chosen = newly_loaded[0]
                elif current in loaded:
                    chosen = current
                else:
                    chosen = loaded[0]
                if chosen != current:
                    self.settings.set_selection(workspace, "lmstudio", chosen)
                seen_map[workspace] = set(loaded)
            else:
                chosen = ""
                if info.get("source") in ("http_v0", "lms_cli"):
                    seen_map[workspace] = set()
        else:
            chosen = current
        return {**info, "selected_model": chosen, "changed": bool(chosen and chosen != current)}

    def select_provider(self, workspace: str, provider_id: str, model: str) -> None:
        if provider_id not in ("borg", "lmstudio", "ollama", "openai"):
            raise ValueError(f"Unknown provider: {provider_id}")
        clean = model.strip()
        if clean == NO_LMSTUDIO_MODEL_LABEL:
            return
        if not clean:
            raise ValueError("Choose a model.")
        self.settings.set_selection(workspace, provider_id, clean)

    def set_local_only(self, workspace: str, enabled: bool) -> None:
        self.settings.set_local_only(workspace, enabled)

    def enforce_local_only(self, workspace: str, provider_id: str) -> None:
        self.registry.enforce_local_only(workspace, provider_id)

    def _provider_check(self, workspace: str, completion: bool) -> tuple[ProviderRoute, ServiceCheck]:
        pid = self.settings.provider(workspace)
        lm_sync: dict[str, object] | None = None
        if pid == "lmstudio":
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

    def check_provider(
        self,
        workspace: str,
        provider_id: str,
        model: str | None = None,
        *,
        completion: bool = False,
        route: ProviderRoute | None = None,
    ) -> ProviderRoute:
        if route is None:
            route = self.registry.route(workspace, provider_id)
            if route is None:
                raise RuntimeError(f"Unknown provider route: {provider_id}")
            route = self.registry.refresh_route(workspace, provider_id)
        return route
