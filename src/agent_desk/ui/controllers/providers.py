"""Provider/model selection, testing, and model refresh controller."""

from __future__ import annotations

from typing import Any, Callable

from ...hermes import redact_text
from ...providers import PROVIDER_LABELS


def _route_status_detail(route: Any, *, include_completion: bool) -> str:
    detail = redact_text(str(getattr(route, "detail", "") or "")).strip()
    parts: list[str] = [detail] if detail else []
    if include_completion:
        served = str(getattr(route, "served_model", "") or "").strip()
        if served and f"Served model: {served}" not in detail and f"got {served}" not in detail:
            parts.append(f"Served model: {served}.")
        worker = str(getattr(route, "worker", "") or "").strip()
        if worker and worker not in detail:
            parts.append(f"Worker: {worker}.")
        mismatch = bool(getattr(route, "model_mismatch", False))
        if mismatch and "mismatch" not in detail.lower() and "unexpected served model" not in detail.lower():
            parts.append("MODEL MISMATCH detected.")
    locality = str(getattr(route, "locality_status", "") or "").strip()
    if locality and locality.lower() not in detail.lower():
        parts.append(f"Locality: {locality}.")
    return redact_text(" ".join(parts).strip())


class ProviderController:
    """Owns provider/model combo state and provider actions for MainWindow."""

    def __init__(
        self,
        service: Any,
        provider_combo: Any,
        model_combo: Any,
        set_status: Callable[[str], None],
        refresh_inspector: Callable[[], None] | None = None,
    ):
        self.service = service
        self.provider_combo = provider_combo
        self.model_combo = model_combo
        self.set_status = set_status
        self.refresh_inspector = refresh_inspector or (lambda: None)

    def load(self, workspace: str) -> None:
        routes = self.service.routes(workspace)
        self.provider_combo.blockSignals(True)
        self.model_combo.blockSignals(True)
        idx = self.provider_combo.findData(self.service.settings.provider(workspace))
        self.provider_combo.setCurrentIndex(max(0, idx))
        pid = self.provider_combo.currentData()
        route = next((r for r in routes if r.id == pid), None)
        current_model = self.service.settings.model(workspace)
        self._fill_models(route.models if route else [], current_model)
        self.model_combo.blockSignals(False)
        self.provider_combo.blockSignals(False)

    def _fill_models(self, route_models: list[str], current_model: str) -> None:
        models = list(route_models)
        if current_model and current_model not in models:
            models.insert(0, current_model)
        if not models:
            models = [current_model] if current_model else []
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if current_model:
            self.model_combo.setCurrentText(current_model)
        elif models:
            self.model_combo.setCurrentText(models[0])

    def provider_changed(self, workspace: str) -> None:
        pid = self.provider_combo.currentData()
        if not pid:
            return
        route = self.service.registry.route(workspace, pid)
        models = list(route.models) if route else []
        if not models:
            fallback = self.service.settings.model(workspace)
            if fallback:
                models = [fallback]
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if models:
            self.model_combo.setCurrentText(models[0])
        self.model_combo.blockSignals(False)
        model = self.model_combo.currentText().strip()
        if model:
            self.service.select_provider(workspace, pid, model)
            self.set_status(
                f"Provider for {workspace.title()} set to {PROVIDER_LABELS.get(pid, pid)} · {model}. "
                "Existing conversations stay in this workspace."
            )
        if not route or not route.configured:
            self.set_status(
                f"{PROVIDER_LABELS.get(pid, pid)} is not configured. Open Setup → Keys & providers. There is no silent fallback."
            )
        self.refresh_inspector()

    def model_changed(self, workspace: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        pid = self.service.settings.provider(workspace)
        if self.service.settings.model(workspace) == text:
            return
        self.service.select_provider(workspace, pid, text)
        self.set_status(
            f"Model for {workspace.title()} set to {text}. This does not import any conversation from another model or workspace."
        )
        self.refresh_inspector()

    def test_selected(
        self,
        workspace: str,
        run_async: Callable[..., Any],
        set_busy: Callable[[bool], None],
    ) -> None:
        pid = str(self.provider_combo.currentData() or self.service.settings.provider(workspace))
        model = self.model_combo.currentText().strip() or self.service.settings.model(workspace)
        label = PROVIDER_LABELS.get(pid, pid)
        set_busy(True)
        self.set_status(f"Testing {label} with a real completion request…")

        def ok(route: Any) -> None:
            set_busy(False)
            passed = bool(getattr(route, "live", False) and getattr(route, "completion_verified", getattr(route, "completion_ok", False)))
            detail = _route_status_detail(route, include_completion=True)
            self.set_status(f"{label} test {'passed' if passed else 'failed'}: {detail or 'no detail reported'}")
            self.refresh_inspector()

        def err(message: str) -> None:
            set_busy(False)
            self.set_status(f"{label} test failed: {redact_text(message)}")
            self.refresh_inspector()

        run_async(lambda: self.service.check_provider(workspace, pid, model, completion=True), ok, err)
        self.refresh_inspector()

    def refresh_selected(
        self,
        workspace: str,
        run_async: Callable[..., Any],
        set_busy: Callable[[bool], None],
    ) -> None:
        pid = str(self.provider_combo.currentData() or self.service.settings.provider(workspace))
        label = PROVIDER_LABELS.get(pid, pid)
        set_busy(True)
        self.set_status(f"Refreshing models for {label}…")

        def ok(route: Any) -> None:
            set_busy(False)
            self.load(workspace)
            count = len(getattr(route, "models", []) or [])
            detail = _route_status_detail(route, include_completion=False)
            self.set_status(f"{label}: {count} model(s) reported. {detail}".strip())
            self.refresh_inspector()

        def err(message: str) -> None:
            set_busy(False)
            self.set_status(f"Model refresh failed for {label}: {redact_text(message)}")
            self.refresh_inspector()

        run_async(lambda: self.service.refresh_provider_route(workspace, pid), ok, err)
        self.refresh_inspector()
