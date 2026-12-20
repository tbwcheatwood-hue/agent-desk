"""Typed context shared by the Service mixins.

The mixins access state and helpers that ``Service`` provides at runtime. Declaring
that surface here lets static type checkers resolve those cross-mixin references
without introducing runtime dependencies or changing the public Service class.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

from ..contracts import MemoryEntry, ProviderRoute, ServiceCheck, SessionRef, WorkspaceScope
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
    _delivery_seen: dict[str, str]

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
