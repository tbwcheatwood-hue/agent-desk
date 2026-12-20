"""Artifact, change, and Bridge undo operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..bridge import bridge_env, call_bridge_tool
from ..contracts import CODING, RunEvent
from ..workspace import ScopeError
from .context import ServiceContext


class ArtifactMixin(ServiceContext):
    def artifacts(self, workspace: str, session_id: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_artifacts(workspace, conversation_id=session_id, run_id=run_id)

    def changes(self, workspace: str, session_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_changes(workspace, conversation_id=session_id)

    def undo_change(self, change_id: str) -> dict[str, Any]:
        rows = [c for c in self.store.list_changes(CODING) if c["id"] == change_id]
        if not rows:
            raise ScopeError("Unknown change.")
        change = rows[0]
        if not change.get("patch_id"):
            raise ScopeError("This change has no Bridge patch id to undo.")
        scope = self.scope(CODING)
        if scope.mode != "build":
            raise ScopeError("Undo is a write operation. Switch to Build mode to undo a patch.")
        if not scope.project_root:
            raise ScopeError("Approve a project before undoing changes.")
        launcher = str(Path(str(self.settings.get("bridge_launcher") or "~/.local/bin/tim-mcp-bridge")).expanduser())
        env = bridge_env(scope.project_root, str(self.paths.bridge_dir / CODING), readonly=False, allowed_operations=scope.enabled_checks)
        result = call_bridge_tool(launcher, env, "ide_patch_undo", {"patch_id": change["patch_id"], "approve": True}, timeout=60.0)
        ok = bool(result.get("ok"))
        if ok:
            self.store.update_change(change_id, status="undone")
            self.store.add_event(
                RunEvent(
                    run_id=change["run_id"],
                    session_id=change["session_id"],
                    workspace=CODING,
                    kind="change.reverted",
                    tool="ide_patch_undo",
                    summary="User undid patch via Tim's MCP Bridge.",
                    data={"patch_id": change["patch_id"], "result": result},
                )
            )
        return result
