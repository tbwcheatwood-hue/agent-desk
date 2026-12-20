"""Run Inspector view: workspace scope, latest run, approvals, and live services."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...contracts import CODING, PERSONAL, ServiceCheck
from ...providers import PROVIDER_LABELS
from ..dialogs import _scroll
from ..theme import PALETTE
from ..widgets import Badge, Dot, SectionLabel, clear_layout


class InspectorView(QFrame):
    """Right-side inspector panel with cards rendered from real run and check data."""

    def __init__(self, on_refresh_checks: Callable[[], None], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("inspector")
        self.setFixedWidth(310)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(SectionLabel("RUN INSPECTOR"))
        head.addStretch(1)
        self.inspector_live = Badge("IDLE", "not checked")
        head.addWidget(self.inspector_live)
        lay.addLayout(head)
        self.inspector_host = QWidget()
        self.inspector_layout = QVBoxLayout(self.inspector_host)
        self.inspector_layout.setContentsMargins(0, 0, 4, 0)
        self.inspector_layout.setSpacing(9)
        lay.addWidget(_scroll(self.inspector_host), 1)
        bottom = QHBoxLayout()
        refresh = QPushButton("Refresh live checks")
        refresh.setObjectName("link")
        refresh.clicked.connect(lambda checked=False: on_refresh_checks())
        bottom.addWidget(refresh)
        bottom.addStretch(1)
        self.inspector_foot = QLabel("")
        self.inspector_foot.setObjectName("railFooter")
        bottom.addWidget(self.inspector_foot)
        lay.addLayout(bottom)

    def card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("inspectorCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(11, 9, 11, 9)
        cl.setSpacing(5)
        cl.addWidget(SectionLabel(title))
        self.inspector_layout.addWidget(card)
        return card, cl

    @staticmethod
    def kv(label: str, value: str, *, color: str = "") -> QWidget:
        row = QWidget()
        rl = QVBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        k = QLabel(label.upper())
        k.setObjectName("inspectorLabel")
        v = QLabel(value)
        v.setObjectName("inspectorValue")
        v.setWordWrap(True)
        v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if color:
            v.setStyleSheet(f"color: {color};")
        rl.addWidget(k)
        rl.addWidget(v)
        return row

    @staticmethod
    def check_for(checks: list[ServiceCheck], prefix: str) -> ServiceCheck | None:
        for c in checks:
            if c.service == prefix or c.service.startswith(prefix + ":"):
                return c
        return None

    def render(  # type: ignore[override]
        self,
        scope: Any,
        workspace: str,
        session_id: str | None,
        latest: dict[str, Any] | None,
        pending: list[Any],
        running: bool,
        checks: list[ServiceCheck],
        settings: Any,
    ) -> None:
        clear_layout(self.inspector_layout)
        if not running:
            self.inspector_live.set_state(
                "ok"
                if scope.workspace == PERSONAL
                else {"ask": "installed", "plan": "installed", "build": "pending"}.get(scope.mode, "ok"),
                "READY" if scope.workspace == PERSONAL else f"{scope.mode.upper()} READY",
            )
        # scope card
        _, cl = self.card("WORKSPACE SCOPE")
        cl.addWidget(self.kv("Workspace", scope.label + " · " + scope.mode.title()))
        cl.addWidget(self.kv("Profile home", scope.profile_home))
        if scope.workspace == CODING:
            cl.addWidget(self.kv("Approved project", scope.project_root or "None — approve one in Setup"))
            cl.addWidget(
                self.kv(
                    "Named checks",
                    ", ".join(scope.enabled_checks) if scope.enabled_checks else ("None" if not scope.checks else "None approved"),
                )
            )
            cl.addWidget(
                self.kv(
                    "Write access",
                    "Enabled in Build" if scope.writes_enabled else "Read-only",
                    color=PALETTE["green"] if scope.writes_enabled else PALETTE["amber"],
                )
            )
            cl.addWidget(self.kv("Bridge tools", f"{len(scope.enabled_tools)} enabled" if scope.project_root else "0 — no project"))
            cl.addWidget(self.kv("Boundary", "This project only. No commit, push, or deploy tools.", color=PALETTE["muted"]))
        else:
            cl.addWidget(self.kv("Toolsets", "conversation · todo · memory · skills · schedules"))
            cl.addWidget(self.kv("Boundary", "No repository, no terminal, no Bridge, no Coding history.", color=PALETTE["muted"]))
        # latest run card
        _, cl = self.card("LATEST RUN")
        if latest:
            status = str(latest.get("status") or "unknown")
            row = QHBoxLayout()
            row.addWidget(Badge(status.upper(), status))
            row.addStretch(1)
            lat = latest.get("latency_ms")
            if lat:
                lat_label = QLabel(f"{lat / 1000:.1f} s")
                lat_label.setObjectName("faint")
                row.addWidget(lat_label)
            holder = QWidget()
            holder.setLayout(row)
            cl.addWidget(holder)
            cl.addWidget(self.kv("Run id", str(latest.get("id") or "")))
            cl.addWidget(
                self.kv(
                    "Requested",
                    f"{latest.get('requested_provider') or '—'} · {latest.get('requested_model') or '—'}",
                )
            )
            served = latest.get("served_model") or "not reported by Hermes"
            cl.addWidget(self.kv("Served model", str(served)))
            cl.addWidget(self.kv("Worker", str(latest.get("worker") or "worker not reported")))
            if latest.get("error"):
                cl.addWidget(self.kv("Error", str(latest["error"]), color=PALETTE["red"]))
        else:
            hint = QLabel("No run yet in this conversation. Send a message to start a real Hermes run.")
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            cl.addWidget(hint)
        # pending approvals
        if pending or running:
            _, cl = self.card("APPROVALS")
            if pending:
                p = QLabel(f"{len(pending)} pending approval(s). Every Bridge call waits for your explicit choice.")
                p.setWordWrap(True)
                p.setStyleSheet(f"color: {PALETTE['amber']}; font-size: 11px; font-weight: 600;")
                cl.addWidget(p)
                for a in pending:
                    cl.addWidget(self.kv(a.tool, a.status, color=PALETTE["amber"]))
            else:
                h = QLabel("No pending approvals.")
                h.setObjectName("muted")
                cl.addWidget(h)
        # live services
        _, cl = self.card("LIVE SERVICES")
        hermes = self.check_for(checks, "hermes")
        port = 8650 if workspace == PERSONAL else 8651
        if hermes:
            row = QHBoxLayout()
            row.addWidget(Dot(PALETTE["green"] if hermes.ok else PALETTE["red"], 8))
            t = QLabel(f"Hermes {workspace.title()} · :{port}")
            t.setObjectName("h3")
            row.addWidget(t, 1)
            row.addWidget(
                Badge(
                    hermes.state.upper(),
                    hermes.state if hermes.ok else ("failed" if hermes.state not in ("not checked", "live") else "not checked"),
                )
            )
            w = QWidget()
            w.setLayout(row)
            cl.addWidget(w)
        else:
            row = QHBoxLayout()
            row.addWidget(Dot(PALETTE["faint"], 8))
            t = QLabel(f"Hermes {workspace.title()} · :{port} — not checked yet")
            t.setObjectName("muted")
            t.setWordWrap(True)
            row.addWidget(t, 1)
            w = QWidget()
            w.setLayout(row)
            cl.addWidget(w)
        prov = self.check_for(checks, "provider")
        pid = settings.provider(workspace)
        model = settings.model(workspace)
        row = QHBoxLayout()
        if prov:
            row.addWidget(
                Dot(
                    PALETTE["green"]
                    if prov.ok
                    else (PALETTE["amber"] if prov.state in ("unavailable", "skipped_dependency") else PALETTE["red"]),
                    8,
                )
            )
            pl = QLabel(f"{PROVIDER_LABELS.get(pid, pid)} · {model}")
            pl.setObjectName("h3")
            pl.setWordWrap(True)
            row.addWidget(pl, 1)
            row.addWidget(Badge(prov.state.upper(), prov.state))
        else:
            row.addWidget(Dot(PALETTE["faint"], 8))
            pl = QLabel(f"{PROVIDER_LABELS.get(pid, pid)} · {model} — not checked yet")
            pl.setObjectName("muted")
            pl.setWordWrap(True)
            row.addWidget(pl, 1)
        w = QWidget()
        w.setLayout(row)
        cl.addWidget(w)
        if workspace == CODING:
            bridge = self.check_for(checks, "bridge")
            row = QHBoxLayout()
            if bridge:
                state = bridge.state
                good = bridge.ok
                color = PALETTE["green"] if good else (PALETTE["amber"] if state == "skipped_pending_project" else PALETTE["red"])
                row.addWidget(Dot(color, 8))
                bl = QLabel("Tim's MCP Bridge · approved project only")
                bl.setObjectName("h3")
                bl.setWordWrap(True)
                row.addWidget(bl, 1)
                row.addWidget(Badge(state.upper().replace("_", " "), state))
            else:
                row.addWidget(Dot(PALETTE["faint"], 8))
                bl = QLabel("Tim's MCP Bridge — not checked yet")
                bl.setObjectName("muted")
                bl.setWordWrap(True)
                row.addWidget(bl, 1)
            w = QWidget()
            w.setLayout(row)
            cl.addWidget(w)
        if prov and prov.detail:
            d = QLabel(prov.detail)
            d.setObjectName("faint")
            d.setWordWrap(True)
            cl.addWidget(d)
        if scope.workspace == CODING:
            sweep = QLabel(
                "Ask and Plan: read-only tools + BRIDGE_READ_ONLY=true. Build: every MCP call gated by Hermes approval; "
                "Build checks limited to the list above."
            )
            sweep.setObjectName("faint")
            sweep.setWordWrap(True)
            self.inspector_layout.addWidget(sweep)
        self.inspector_layout.addStretch(1)
        # status in header
        if not running and checks:
            ok = all(c.ok or c.state == "skipped_pending_project" for c in checks)
            self.inspector_live.set_state("live" if ok else "failed", "LIVE" if ok else "ISSUE")
            self.inspector_live.setText("LIVE" if ok else "CHECK")
