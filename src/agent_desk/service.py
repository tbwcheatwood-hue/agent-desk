"""Application service facade.

The Service class is composed from focused mixins under ``agent_desk.services``.
This module keeps the historical import surface intact for callers and tests.
"""

from __future__ import annotations

import threading

from .bridge import BridgeError, bridge_env, call_bridge_tool, probe_bridge
from .contracts import (
    CODING,
    CODING_MODES,
    PERSONAL,
    WORKSPACES,
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    Handoff,
    MemoryEntry,
    ProviderRoute,
    RunEvent,
    ServiceCheck,
    SessionRef,
    SkillEntry,
    WorkspaceScope,
    hermes_provider,
)
from .hermes import (
    HermesClient,
    HermesError,
    HermesGatewayManager,
    HermesStreamLost,
    normalize_hermes_event,
    redact_text,
)
from .paths import AppPaths, Settings, WorkspaceSettings, _atomic_write, read_env_file
from .providers import ProviderRegistry, hermes_check
from .services import (
    CODING_PORT,
    MEMORY_DELIMITER,
    PERSONAL_PORT,
    TERMINAL_RUN_STATUSES,
    ApprovalMixin,
    ArtifactMixin,
    ConversationMixin,
    DiagnosticsMixin,
    ExtractionMixin,
    HandoffMixin,
    MemoryMixin,
    RunMixin,
    RuntimeMixin,
    ScheduleMixin,
    SetupCheckMixin,
    SkillMixin,
    WorkspaceMixin,
    _files_from_preview,
    _local_tz,
    _short,
    _strip_mcp_prefix,
)
from .store import Store
from .workspace import ProjectProfile, ScopeError, create_demo_project, detect_project, tool_caps, validate_project_root


class Service(
    WorkspaceMixin,
    RuntimeMixin,
    SetupCheckMixin,
    ConversationMixin,
    ApprovalMixin,
    RunMixin,
    ExtractionMixin,
    ArtifactMixin,
    MemoryMixin,
    SkillMixin,
    ScheduleMixin,
    HandoffMixin,
    DiagnosticsMixin,
):
    """Stateful application service shared by the UI and worker threads."""

    def __init__(self, paths: AppPaths | None = None, settings: Settings | None = None, store: Store | None = None):
        self.paths = paths or AppPaths.default()
        self.paths.ensure()
        self.settings = settings or Settings(self.paths)
        self.store = store or Store(self.paths.db_file)
        self.registry = ProviderRegistry(self.paths, self.settings)
        self.gateways = HermesGatewayManager(
            self.paths,
            self.settings,
            self.scope,
            active_run_checker=lambda ws: bool(self.store.list_active_runs(ws)),
        )
        self._gateway_lock = threading.RLock()
        self._stop_flags: dict[str, bool] = {}
        self._lmstudio_seen_loaded: dict[str, set[str]] = {}

    # -- cleanup ---------------------------------------------------------------------
    def close(self, *, keep_workspaces: set[str] | None = None) -> None:
        self.stop_gateways(keep_workspaces=keep_workspaces)


__all__ = [
    "ApprovalMixin",
    "ArtifactMixin",
    "ArtifactRef",
    "ApprovalRequest",
    "AppPaths",
    "BridgeError",
    "CODING",
    "CODING_MODES",
    "CODING_PORT",
    "ChangeRef",
    "ConversationMixin",
    "DiagnosticsMixin",
    "ExtractionMixin",
    "Handoff",
    "HandoffMixin",
    "HermesClient",
    "HermesError",
    "HermesGatewayManager",
    "HermesStreamLost",
    "MEMORY_DELIMITER",
    "MemoryEntry",
    "MemoryMixin",
    "PERSONAL",
    "PERSONAL_PORT",
    "ProjectProfile",
    "ProviderRegistry",
    "ProviderRoute",
    "RunEvent",
    "RunMixin",
    "RuntimeMixin",
    "ScheduleMixin",
    "ScopeError",
    "Service",
    "ServiceCheck",
    "SessionRef",
    "Settings",
    "SetupCheckMixin",
    "SkillEntry",
    "SkillMixin",
    "Store",
    "TERMINAL_RUN_STATUSES",
    "WORKSPACES",
    "WorkspaceMixin",
    "WorkspaceScope",
    "WorkspaceSettings",
    "_atomic_write",
    "_files_from_preview",
    "_local_tz",
    "_short",
    "_strip_mcp_prefix",
    "bridge_env",
    "call_bridge_tool",
    "create_demo_project",
    "detect_project",
    "hermes_check",
    "hermes_provider",
    "normalize_hermes_event",
    "probe_bridge",
    "read_env_file",
    "redact_text",
    "tool_caps",
    "validate_project_root",
]
