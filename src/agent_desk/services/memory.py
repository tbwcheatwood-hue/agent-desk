"""Reviewed memory entries and per-profile MEMORY.md file synchronization."""

from __future__ import annotations

import time
import uuid

from ..contracts import CODING, PERSONAL, WORKSPACES, MemoryEntry
from ..paths import _atomic_write
from .common import MEMORY_DELIMITER
from .context import ServiceContext


class MemoryMixin(ServiceContext):
    def propose_memory(self, workspace: str, content: str, reason: str = "", *, shared: bool = False, source: str = "") -> MemoryEntry:
        content = " ".join((content or "").split()).replace("§", "").strip()
        if not content:
            raise ValueError("Memory content is empty.")
        entry = MemoryEntry(
            id=f"mem-{uuid.uuid4().hex[:12]}",
            workspace=workspace,
            content=content,
            reason=reason.strip(),
            source=source,
            shared=bool(shared and workspace == PERSONAL),
            status="pending",
            created_at=time.time(),
        )
        self.store.add_memory(entry)
        return entry

    def list_memory(self, workspace: str | None = None) -> list[MemoryEntry]:
        return self.store.list_memory(workspace)

    def approve_memory(self, memory_id: str) -> MemoryEntry:
        entry = self.store.get_memory(memory_id)
        if entry is None:
            raise ValueError("Unknown memory entry.")
        self.store.update_memory(memory_id, status="approved", approved_at=time.time())
        self._sync_memory_files()
        updated = self.store.get_memory(memory_id)
        assert updated is not None
        return updated

    def reject_memory(self, memory_id: str, reason: str = "") -> MemoryEntry:
        entry = self.store.get_memory(memory_id)
        if entry is None:
            raise ValueError("Unknown memory entry.")
        self.store.update_memory(memory_id, status="rejected", approved_at=None)
        self._sync_memory_files()
        updated = self.store.get_memory(memory_id)
        assert updated is not None
        return updated

    def delete_memory(self, memory_id: str) -> None:
        self.store.update_memory(memory_id, status="forgotten")
        self._sync_memory_files()

    def set_memory_sharing(self, enabled: bool) -> None:
        """Let approved Personal entries marked shared also load in Coding."""
        self.settings.set("memory_shared_with_coding", bool(enabled))
        self._sync_memory_files()

    def approved_memory_entries(self, workspace: str) -> list[MemoryEntry]:
        entries = self.store.list_memory(workspace=workspace, statuses=["approved"])
        if workspace == CODING and not self.settings.get("memory_shared_with_coding", False):
            entries = [e for e in entries if not e.shared]
        return entries

    def approved_memory_text(self, workspace: str) -> str:
        entries = self.stored_approved_memory(workspace)
        return "\n".join(f"- {e}" for e in entries)

    def stored_approved_memory(self, workspace: str) -> list[str]:
        """Return exactly the entries that live in this workspace's Hermes memory file."""
        out: list[str] = []
        seen: set[str] = set()
        for e in self.store.list_memory(workspace=workspace, statuses=["approved"]):
            if e.content not in seen:
                out.append(e.content)
                seen.add(e.content)
        if workspace == CODING and self.settings.get("memory_shared_with_coding", False):
            for e in self.store.list_memory(workspace=PERSONAL, statuses=["approved"]):
                if e.shared and e.content not in seen:
                    out.append(e.content)
                    seen.add(e.content)
        return out

    def _sync_memory_files(self) -> None:
        for ws in WORKSPACES:
            entries = self.stored_approved_memory(ws)
            text = MEMORY_DELIMITER.join(entries) if entries else ""
            path = self.paths.profile_home(ws) / "memories" / "MEMORY.md"
            _atomic_write(path, text, 0o600)
        self._write_memory_index()

    def _write_memory_index(self) -> None:
        lines = ["# Agent Desk memory", "", "Approved entries are written into each Hermes profile's memories/MEMORY.md.", ""]
        for ws in WORKSPACES:
            lines.append(f"## {ws.title()}")
            entries = self.store.list_memory(workspace=ws, statuses=["approved", "pending", "rejected"])
            if not entries:
                lines.append("(none)")
            for e in entries:
                shared = " [shared with Coding]" if e.shared else ""
                lines.append(f"- [{e.status}{shared}] {e.content}")
            lines.append("")
        _atomic_write(self.paths.exports_dir / "MEMORY.md", "\n".join(lines), 0o644)
