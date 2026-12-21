"""Provider Route Inspector dialog with strict Local-only controls."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...hermes import redact_text
from ...providers import NOT_REPORTED, PROVIDER_ORDER
from ..widgets import Badge, SectionLabel
from .common import _header, _scroll, _spawn


def _locality_badge(status: str, verified: bool) -> tuple[str, str]:
    if status == "local_verified" and verified:
        return "✓ LOCAL VERIFIED", "live"
    if status == "remote_cloud":
        return "⊘ REMOTE CLOUD", "failed"
    return "! UNVERIFIED", "pending"


class RouteInspectorDialog(QDialog):
    """Inspect provider endpoints, locality verification, and live telemetry honestly."""

    def __init__(
        self,
        service: Any,
        workspace: str,
        on_changed: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.service = service
        self.workspace = workspace
        self.on_changed = on_changed or (lambda: None)
        self._cards: dict[str, dict[str, Any]] = {}
        self.setWindowTitle(f"Route Inspector · {workspace.title()} · Agent Desk")
        self.setMinimumSize(780, 680)

        root = _header(
            self,
            f"Provider route inspector — {workspace.title()}",
            "Inspect endpoint reachability, model listing, completion evidence, and locality policy before sending prompts. "
            "Unknown fields are shown as 'Not reported'. There is no silent fallback between providers.",
        )

        # Strict Local-only policy card
        policy_card = QFrame()
        policy_card.setObjectName("inspectorCard")
        policy_lay = QVBoxLayout(policy_card)
        policy_lay.setContentsMargins(14, 10, 14, 10)
        policy_lay.setSpacing(6)

        self.local_only_chk = QCheckBox("Strict Local-only policy for this workspace")
        self.local_only_chk.setAccessibleName("Strict Local-only policy")
        self.local_only_chk.setChecked(bool(self.service.settings.local_only(self.workspace)))
        self.local_only_chk.toggled.connect(self._toggle_local_only)
        policy_lay.addWidget(self.local_only_chk)

        policy_note = QLabel(
            "A local Borg gateway URL alone does NOT prove downstream inference stays on this machine. "
            "When strict Local-only mode is enabled, prompts and completion checks are blocked before dispatch unless "
            "locality is verified via direct loopback (LM Studio/Ollama), x-borg-locality: local attestation, "
            "or a trusted local lm-swarm.toml disabling discovery, manual peers, tailscale, and non-private routes."
        )
        policy_note.setObjectName("muted")
        policy_note.setWordWrap(True)
        policy_note.setTextFormat(Qt.TextFormat.PlainText)
        policy_lay.addWidget(policy_note)
        root.addWidget(policy_card)

        root.addWidget(SectionLabel("PROVIDER ROUTES"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(2, 2, 2, 8)
        body_lay.setSpacing(10)
        for pid in PROVIDER_ORDER:
            card = self._build_card(pid)
            body_lay.addWidget(card)
        body_lay.addStretch(1)
        root.addWidget(_scroll(body), 1)

        footer = QHBoxLayout()
        self.status_label = QLabel("Use 'Check endpoint & models' to inspect a route without sending any prompt.")
        self.status_label.setObjectName("faint")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        footer.addWidget(self.status_label, 1)

        self.refresh_btn = QPushButton("Refresh view")
        self.refresh_btn.setAccessibleName("Refresh route inspector view")
        self.refresh_btn.clicked.connect(self.refresh)
        footer.addWidget(self.refresh_btn)

        close_btn = QPushButton("Close")
        close_btn.setAccessibleName("Close route inspector")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.refresh()

    def _build_card(self, pid: str) -> QFrame:
        card = QFrame()
        card.setObjectName("inspectorCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        title_lbl = QLabel(pid)
        title_lbl.setObjectName("h3")
        title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        top.addWidget(title_lbl, 1)
        locality_badge = Badge("! UNVERIFIED", "pending")
        top.addWidget(locality_badge)
        lay.addLayout(top)

        dest_lbl = QLabel("")
        dest_lbl.setObjectName("inspectorValue")
        dest_lbl.setWordWrap(True)
        dest_lbl.setTextFormat(Qt.TextFormat.PlainText)
        dest_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(dest_lbl)

        locality_detail_lbl = QLabel("")
        locality_detail_lbl.setObjectName("faint")
        locality_detail_lbl.setWordWrap(True)
        locality_detail_lbl.setTextFormat(Qt.TextFormat.PlainText)
        locality_detail_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(locality_detail_lbl)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        endpoint_badge = Badge("ENDPOINT: NOT REACHABLE", "not checked")
        model_badge = Badge("MODEL: NOT LISTED", "not checked")
        completion_badge = Badge("COMPLETION: NOT VERIFIED", "not checked")
        status_row.addWidget(endpoint_badge)
        status_row.addWidget(model_badge)
        status_row.addWidget(completion_badge)
        status_row.addStretch(1)
        lay.addLayout(status_row)

        requested_lbl = self._telemetry_label()
        served_row = QHBoxLayout()
        served_row.setSpacing(8)
        served_lbl = self._telemetry_label()
        mismatch_badge = Badge("! MISMATCH", "failed")
        mismatch_badge.setVisible(False)
        served_row.addWidget(served_lbl)
        served_row.addWidget(mismatch_badge)
        served_row.addStretch(1)

        worker_lbl = self._telemetry_label()
        ttfo_lbl = self._telemetry_label()
        cred_lbl = self._telemetry_label()

        lay.addWidget(requested_lbl)
        lay.addLayout(served_row)
        lay.addWidget(worker_lbl)
        lay.addWidget(ttfo_lbl)
        lay.addWidget(cred_lbl)

        detail_lbl = QLabel("")
        detail_lbl.setObjectName("muted")
        detail_lbl.setWordWrap(True)
        detail_lbl.setTextFormat(Qt.TextFormat.PlainText)
        detail_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(detail_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        check_btn = QPushButton("Check endpoint & models")
        check_btn.clicked.connect(lambda checked=False, p=pid: self._run_check(p, completion=False))
        verify_btn = QPushButton("Verify completion (sends prompt)")
        verify_btn.setObjectName("primary")
        verify_btn.clicked.connect(lambda checked=False, p=pid: self._run_check(p, completion=True))
        btn_row.addWidget(check_btn)
        btn_row.addWidget(verify_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        self._cards[pid] = {
            "card": card,
            "title": title_lbl,
            "locality_badge": locality_badge,
            "destination": dest_lbl,
            "locality_detail": locality_detail_lbl,
            "endpoint_badge": endpoint_badge,
            "model_badge": model_badge,
            "completion_badge": completion_badge,
            "requested": requested_lbl,
            "served": served_lbl,
            "mismatch_badge": mismatch_badge,
            "worker": worker_lbl,
            "ttfo": ttfo_lbl,
            "cred": cred_lbl,
            "detail": detail_lbl,
            "check_btn": check_btn,
            "verify_btn": verify_btn,
        }
        return card

    @staticmethod
    def _telemetry_label() -> QLabel:
        lbl = QLabel("")
        lbl.setObjectName("inspectorLabel")
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.PlainText)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    def _selected_model(self, provider_id: str) -> str | None:
        if provider_id == self.service.settings.provider(self.workspace):
            return str(self.service.settings.model(self.workspace) or "") or None
        return None

    def _toggle_local_only(self, checked: bool) -> None:
        self.service.settings.set_local_only(self.workspace, bool(checked))
        state = "enabled" if checked else "disabled"
        self.status_label.setText(
            f"Strict Local-only policy {state} for {self.workspace.title()}. Unverified or remote routes will "
            + ("be blocked before prompt dispatch." if checked else "no longer be blocked by this policy.")
        )
        self.refresh()
        self.on_changed()

    def _set_card_busy(self, pid: str, busy: bool) -> None:
        widgets = self._cards.get(pid)
        if not widgets:
            return
        widgets["check_btn"].setEnabled(not busy)
        widgets["verify_btn"].setEnabled(not busy)

    def _run_check(self, pid: str, *, completion: bool) -> None:
        model = self._selected_model(pid)
        self._set_card_busy(pid, True)
        action = "Verifying completion (sends prompt)" if completion else "Checking endpoint & models (no prompt sent)"
        self.status_label.setText(f"{action} for {pid}…")

        def ok(route: Any) -> None:
            self._set_card_busy(pid, False)
            detail = redact_text(str(getattr(route, "detail", "") or ""))
            label = str(getattr(route, "label", pid))
            if completion:
                verified = bool(getattr(route, "completion_verified", False))
                self.status_label.setText(f"{label} completion {'verified' if verified else 'not verified'}: {detail or NOT_REPORTED}")
            else:
                reachable = bool(getattr(route, "endpoint_reachable", False))
                listed = bool(getattr(route, "model_listed", False))
                self.status_label.setText(
                    f"{label} inspected (no prompt sent) — reachable: {'yes' if reachable else 'no'}, "
                    f"model listed: {'yes' if listed else 'no'}. {detail}"
                )
            self.refresh()
            self.on_changed()

        def err(message: str) -> None:
            self._set_card_busy(pid, False)
            self.status_label.setText(f"{pid} check failed: {redact_text(message)}")
            self.refresh()

        def task() -> Any:
            target_model = model
            if pid == "lmstudio" and pid == self.service.settings.provider(self.workspace):
                sync = self.service.sync_lmstudio_model(self.workspace)
                target_model = str(sync.get("selected_model") or "") or target_model
            return self.service.check_provider(self.workspace, pid, target_model, completion=completion)

        _spawn(
            self,
            task,
            ok,
            err,
        )

    def refresh(self) -> None:
        local_only = bool(self.service.settings.local_only(self.workspace))
        self.local_only_chk.blockSignals(True)
        self.local_only_chk.setChecked(local_only)
        self.local_only_chk.blockSignals(False)

        routes = {r.id: r for r in self.service.routes(self.workspace)}
        for pid in PROVIDER_ORDER:
            route = routes.get(pid)
            widgets = self._cards.get(pid)
            if route is None or widgets is None:
                continue
            label = str(route.label)
            widgets["title"].setText(label)
            widgets["check_btn"].setAccessibleName(f"Check endpoint and models for {label} (no prompt sent)")
            widgets["verify_btn"].setAccessibleName(f"Verify completion for {label} (sends prompt)")

            loc_text, loc_state = _locality_badge(route.locality_status, bool(route.locality_verified))
            widgets["locality_badge"].set_state(loc_state, loc_text)
            widgets["destination"].setText(f"Destination: {route.destination or route.base_url}")
            widgets["locality_detail"].setText(redact_text(route.locality_detail or "Locality not yet evaluated."))

            checked = route.checked_at is not None
            ep_ok = bool(route.endpoint_reachable)
            ml_ok = bool(route.model_listed)
            cv_ok = bool(route.completion_verified)
            widgets["endpoint_badge"].set_state(
                "live" if ep_ok else ("failed" if checked else "not checked"),
                "ENDPOINT: REACHABLE" if ep_ok else "ENDPOINT: NOT REACHABLE",
            )
            widgets["model_badge"].set_state(
                "live" if ml_ok else ("failed" if checked else "not checked"),
                "MODEL: LISTED" if ml_ok else "MODEL: NOT LISTED",
            )
            widgets["completion_badge"].set_state(
                "live" if cv_ok else "not checked",
                "COMPLETION: VERIFIED" if cv_ok else "COMPLETION: NOT VERIFIED",
            )

            requested = route.requested_model or NOT_REPORTED
            served = route.served_model or NOT_REPORTED
            mismatch = bool(route.model_mismatch)
            widgets["requested"].setText(f"Requested model: {requested}")
            widgets["served"].setText(f"Served model: {served}{' [! MISMATCH]' if mismatch else ''}")
            widgets["mismatch_badge"].setVisible(mismatch)
            widgets["worker"].setText(f"Borg worker: {route.worker or NOT_REPORTED}")
            ttfo = f"{route.ttfo_ms:.0f} ms" if route.ttfo_ms is not None else NOT_REPORTED
            widgets["ttfo"].setText(f"Time to first output: {ttfo}")
            widgets["cred"].setText(f"Credential source: {redact_text(route.key_source or NOT_REPORTED)}")
            raw_detail = route.detail or (
                "Blocked by strict Local-only policy until locality is verified."
                if local_only and not route.locality_verified
                else "Not checked yet."
            )
            widgets["detail"].setText(redact_text(raw_detail))
