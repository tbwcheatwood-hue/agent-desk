"""Typed context shared by the Service mixins.

The mixins access state and helpers that ``Service`` provides at runtime. Declaring
that surface here lets static type checkers resolve those cross-mixin references
without introducing runtime dependencies or changing the public Service class.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

from ..contracts import (
    ApprovalRequest,
    HermesCapabilities,
    MemoryEntry,
    ProviderRoute,
    ReadGrant,
    ServiceCheck,
    SessionRef,
    WorkspaceScope,
    WorktreeRef,
)
from ..hermes import HermesClient, HermesGatewayManager
from ..paths import AppPaths, Settings
from ..providers import ProviderRegistry
from ..store import Store


class ServiceContext:
    """Attribute and method surface supplied by the composed Service class."""

    paths: AppPaths
    settings: Settings
    store: Store
    registry: ProviderRegistry
    gateways: HermesGatewayManager
    _gateway_lock: AbstractContextManager[bool]
    _stop_flags: dict[str, bool]
    _lmstudio_seen_loaded: dict[str, set[str]]

    def scope(self, workspace: str) -> WorkspaceScope:
        raise NotImplementedError

    def client(self, workspace: str) -> HermesClient:
        raise NotImplementedError

    def ensure_ready(self, workspace: str, *, force_restart: bool = False) -> ServiceCheck:
        raise NotImplementedError

    def check_provider(
        self, workspace: str, provider_id: str | None = None, model: str | None = None, *, completion: bool = True
    ) -> ProviderRoute:
        raise NotImplementedError

    def sync_lmstudio_model(self, workspace: str) -> dict[str, Any]:
        raise NotImplementedError

    def new_conversation(self, workspace: str, title: str = "New conversation") -> SessionRef:
        raise NotImplementedError

    def propose_memory(self, workspace: str, content: str, reason: str = "", *, shared: bool = False, source: str = "") -> MemoryEntry:
        raise NotImplementedError

    def approved_memory_text(self, workspace: str) -> str:
        raise NotImplementedError

    @staticmethod
    def _message_text(content: Any) -> str:
        raise NotImplementedError

    @staticmethod
    def _logical_tool_name(name: str) -> str:
        raise NotImplementedError

    def _post_process_run(self, scope: WorkspaceScope, session_id: str, run_id: str, pre_count: int, output: str, status: str) -> None:
        raise NotImplementedError

    def _extract_memory_proposals(self, workspace: str, session_id: str, run_id: str, output: str) -> None:
        raise NotImplementedError

    def detect_hermes_capabilities(self, workspace: str) -> HermesCapabilities:
        raise NotImplementedError

    def can_keep_running_without_ui(self, workspace: str, run_id: str | None = None) -> tuple[bool, str]:
        raise NotImplementedError

    def ensure_worktree_for_session(self, session_id: str, *, run_id: str = "") -> WorktreeRef | None:
        raise NotImplementedError

    def enrich_approval_request(
        self,
        req: ApprovalRequest,
        scope_snapshot: dict[str, Any] | WorkspaceScope | None,
        *,
        latest_change: dict[str, Any] | None = None,
        check_plan: dict[str, Any] | None = None,
    ) -> ApprovalRequest:
        raise NotImplementedError

    def validate_approval_freshness(self, req: ApprovalRequest) -> tuple[bool, str, dict[str, Any] | None]:
        raise NotImplementedError

    def match_read_grant(self, req: ApprovalRequest) -> ReadGrant | None:
        raise NotImplementedError

    def expire_read_grants_for_run(self, run_id: str) -> int:
        raise NotImplementedError

    def record_approval_execution(
        self,
        run_id: str,
        tool: str,
        tool_call_id: str = "",
        *,
        patch_id: str = "",
        operation: str = "",
        ok: bool,
        detail: str = "",
    ) -> None:
        raise NotImplementedError

    def extract_live_preview(
        self,
        scope: WorkspaceScope,
        session_id: str,
        run_id: str,
        pre_count: int = 0,
        patch_id: str = "",
    ) -> dict[str, Any] | None:
        raise NotImplementedError

    def mark_checks_out_of_date(self, workspace: str, session_id: str, reason: str, *, run_id: str = "") -> int:
        raise NotImplementedError

    def enforce_local_only(self, workspace: str, provider_id: str) -> None:
        raise NotImplementedError

    def is_session_hidden(self, workspace: str, session_id: str) -> bool:
        raise NotImplementedError
