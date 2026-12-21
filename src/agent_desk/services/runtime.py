"""Hermes runtime gateway lifecycle and provider selection."""

from __future__ import annotations

from typing import Any

from ..contracts import WORKSPACES, HermesCapabilities, ProviderRoute, ServiceCheck
from ..hermes import HermesClient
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
        """Reflect the model currently loaded in LM Studio into workspace settings."""
        info = self.registry.lmstudio_loaded_models(workspace)
        loaded: list[str] = list(info.get("models") or [])
        current = self.settings.model(workspace)
        seen_map = getattr(self, "_lmstudio_seen_loaded", None)
        if seen_map is None:
            seen_map = {}
            self._lmstudio_seen_loaded = seen_map
        prev_seen = seen_map.get(workspace)
        if loaded:
            newly_loaded = [m for m in loaded if prev_seen is not None and m not in prev_seen]
            if newly_loaded:
                chosen = newly_loaded[0]
            elif current in loaded:
                chosen = current
            else:
                chosen = loaded[0]
            if self.settings.provider(workspace) == "lmstudio" and chosen != current:
                self.settings.set_selection(workspace, "lmstudio", chosen)
            seen_map[workspace] = set(loaded)
        else:
            chosen = ""
            if info.get("source") in ("http_v0", "lms_cli"):
                seen_map[workspace] = set()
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

    def check_provider(
        self, workspace: str, provider_id: str | None = None, model: str | None = None, *, completion: bool = True
    ) -> ProviderRoute:
        pid = provider_id or self.settings.provider(workspace)
        mdl = model or (self.settings.model(workspace) if pid == self.settings.provider(workspace) else None)
        return self.registry.test_provider(pid, workspace, mdl, completion=completion)

    def set_openai_key(self, workspace: str, key: str, remember: bool) -> None:
        self.registry.set_openai_key(workspace, key, remember)

    def clear_openai_key(self, workspace: str) -> None:
        self.registry.clear_openai_key(workspace)
