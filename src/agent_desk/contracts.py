"""Shared contracts for Agent Desk.

Every subsystem (Hermes, providers, Bridge, workbench, personal features and the
Qt shell) uses these types. There is one contract, not one registry per feature.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

PERSONAL = "personal"
CODING = "coding"
WORKSPACES = (PERSONAL, CODING)
CODING_MODES = ("ask", "plan", "build")

# Hermes run event -> Agent Desk run event. Unknown runtime events are kept as
# "runtime_event" and never relabelled as model reasoning.
RUN_EVENT_KINDS = (
    "submitted",
    "running",
    "tool_proposed",
    "approval_pending",
    "approval_decided",
    "tool_completed",
    "failed",
    "cancelled",
    "finished",
    "connection_lost",
    "outcome_unknown",
    "runtime_event",
)


def _dict(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, (list, tuple)):
        return [_dict(v) for v in value]
    if isinstance(value, dict):
        return {k: _dict(v) for k, v in value.items()}
    return value


@dataclass
class WorkspaceScope:
    workspace: str
    label: str
    scope_label: str
    profile_home: str
    port: int
    mode: str = "personal"
    project_root: str | None = None
    project_name: str | None = None
    toolchains: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    enabled_checks: list[str] = field(default_factory=list)
    bridge_workspace: str | None = None
    enabled_tools: list[str] = field(default_factory=list)
    config_signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))

    @property
    def read_only(self) -> bool:
        return self.workspace == PERSONAL or self.mode in ("ask", "plan")

    @property
    def writes_enabled(self) -> bool:
        return self.workspace == CODING and self.mode == "build" and bool(self.project_root) and bool(self.enabled_checks)


@dataclass
class ProviderRoute:
    id: str
    label: str
    kind: Literal["local_gateway", "local", "cloud"]
    base_url: str
    configured: bool = False
    live: bool = False
    completion_ok: bool = False
    checked_at: float | None = None
    latency_ms: float | None = None
    detail: str = ""
    models: list[str] = field(default_factory=list)
    key_source: str = ""
    served_model: str = ""
    worker: str = "worker not reported"
    cloud: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ServiceCheck:
    service: str
    label: str
    ok: bool = False
    state: str = "not checked"  # live, failed, not configured, unavailable, not checked
    detail: str = ""
    checked_at: float | None = None
    latency_ms: float | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class SessionRef:
    workspace: str
    session_id: str
    title: str = "New conversation"
    created_at: float = 0.0
    updated_at: float = 0.0
    last_model: str = ""
    last_provider: str = ""
    archived: bool = False

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ToolCapability:
    name: str
    source: str
    read_only: bool = True
    requires_approval: bool = False
    state: str = "enabled"  # enabled, disabled, denied, unavailable, incompatible
    scope: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class RunEvent:
    run_id: str
    session_id: str
    workspace: str
    kind: str
    timestamp: float = field(default_factory=time.time)
    summary: str = ""
    tool: str = ""
    tool_call_id: str = ""
    seq: int = 0
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ApprovalRequest:
    id: str
    run_id: str
    session_id: str
    workspace: str
    request_id: str = ""
    tool: str = "workspace action"
    action: str = ""
    preview: str = ""
    description: str = ""
    choices: list[str] = field(default_factory=lambda: ["once", "deny"])
    execution_generation: int | None = None
    status: str = "pending"  # pending, allowed, denied, expired, stale
    created_at: float = 0.0
    decided_at: float | None = None
    decision: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ArtifactRef:
    id: str
    workspace: str
    session_id: str
    run_id: str
    kind: str  # report, check, plan, preview, output
    title: str
    path: str = ""
    content: str = ""
    verified: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ChangeRef:
    id: str
    workspace: str
    session_id: str
    run_id: str
    patch_id: str = ""
    diff: str = ""
    files: list[str] = field(default_factory=list)
    status: str = "proposed"  # proposed, applied, undone, rejected, stale, failed
    created_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class MemoryEntry:
    id: str
    workspace: str
    content: str
    reason: str
    source: str
    shared: bool = False
    status: str = "pending"  # pending, approved, rejected, forgotten
    created_at: float = 0.0
    approved_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class SkillEntry:
    id: str
    name: str
    slug: str
    version: str
    description: str
    instructions: str
    required_tools: list[str] = field(default_factory=list)
    permission_scope: str = "workspace-only"
    source: str = "draft from conversation"
    status: str = "draft"  # draft, enabled, disabled, rejected
    fixture: dict[str, Any] = field(default_factory=dict)
    last_verified_at: float | None = None
    last_verified_result: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class ScheduleEntry:
    id: str
    workspace: str
    name: str
    prompt: str
    schedule: str
    timezone: str
    deliver: str = "local"
    next_run_at: str | None = None
    last_run_at: str | None = None
    last_status: str | None = None
    last_error: str | None = None
    state: str = ""
    enabled: bool = True
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


@dataclass
class Handoff:
    id: str
    source_workspace: str
    target_workspace: str
    source_conversation_id: str
    target_conversation_id: str
    brief: str
    notes: str = ""
    files: list[str] = field(default_factory=list)
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return _dict(asdict(self))


# Hermes provider ids are named custom providers. This mapping lives in one place.
def hermes_provider(provider_id: str) -> str:
    return f"custom:{provider_id}"
