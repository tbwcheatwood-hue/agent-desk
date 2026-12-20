"""Typed context shared by the Service mixins.

The mixins access state and helpers that ``Service`` provides at runtime. Declaring
that surface here lets static type checkers resolve those cross-mixin references
without introducing runtime dependencies or changing the public Service class.
"""

from __future__ import annotations

from typing import Any

from ..contracts import MemoryEntry, ServiceCheck, SessionRef, WorkspaceScope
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
    _gateway_lock: Any
    _run_locks: dict[str, Any]
    _stop_flags: dict[str, bool]
    _delivery_seen: dict[str, str]

    def scope(self, workspace: str) -> WorkspaceScope:
        raise NotImplementedError

    def client(self, workspace: str) -> HermesClient:
        raise NotImplementedError

    def ensure_ready(self, workspace: str, *, force_restart: bool = False) -> ServiceCheck:
        raise NotImplementedError

    def check_provider(self, *args: Any, **kwargs: Any) -> Any:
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

    def _post_process_run(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError

    def _extract_memory_proposals(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError
