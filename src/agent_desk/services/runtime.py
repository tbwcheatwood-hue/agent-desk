"""Hermes runtime gateway lifecycle and provider selection."""

from __future__ import annotations

from ..contracts import WORKSPACES, HermesCapabilities, ProviderRoute, ServiceCheck
from ..hermes import HermesClient
from ..hermes import detect_hermes_capabilities as _detect_hermes_capabilities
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

    def select_provider(self, workspace: str, provider_id: str, model: str) -> None:
        if provider_id not in ("borg", "lmstudio", "ollama", "openai"):
            raise ValueError(f"Unknown provider: {provider_id}")
        if not model.strip():
            raise ValueError("Choose a model.")
        self.settings.set_selection(workspace, provider_id, model.strip())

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
