"""Artifact, change, and Bridge undo operations."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from ..bridge import bridge_env, call_bridge_tool
from ..contracts import CODING, ArtifactRef, RunEvent
from ..hermes import redact_text
from ..workspace import ScopeError
from .context import ServiceContext


class ArtifactMixin(ServiceContext):
    def artifacts(self, workspace: str, session_id: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_artifacts(workspace, conversation_id=session_id, run_id=run_id)

    def changes(self, workspace: str, session_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_changes(workspace, conversation_id=session_id)

    def _record_undo(self, change: dict[str, Any], result: dict[str, Any], *, ok: bool) -> None:
        patch_id = str(change.get("patch_id") or "")
        change_id = str(change.get("id") or "")
        error = redact_text(str(result.get("error") or ""))
        content = redact_text(
            json.dumps(
                {"ok": ok, "patch_id": patch_id, "change_id": change_id, "result": result}, indent=2, ensure_ascii=False, default=str
            )
        )
        title_state = "done" if ok else "failed"
        self.store.add_artifact(
            ArtifactRef(
                id=f"undo-{patch_id or change_id}-{uuid.uuid4().hex[:8]}",
                workspace=CODING,
                session_id=str(change.get("session_id") or ""),
                run_id=str(change.get("run_id") or ""),
                kind="change_undo",
                title=f"Patch undo — {patch_id[:12] or 'patch'} — {title_state}",
                content=content,
                verified=bool(ok),
                meta={"patch_id": patch_id, "change_id": change_id, "ok": bool(ok), "error": error},
                created_at=time.time(),
            )
        )
        summary = (
            f"User undid patch {patch_id[:12]} via Tim's MCP Bridge."
            if ok
            else f"Patch undo {patch_id[:12] or ''} failed: {error or 'Bridge refused the undo'}."
        )
        self.store.add_event(
            RunEvent(
                run_id=str(change.get("run_id") or ""),
                session_id=str(change.get("session_id") or ""),
                workspace=CODING,
                kind="change.reverted" if ok else "change.revert_failed",
                tool="ide_patch_undo",
                summary=summary,
                data={"patch_id": patch_id, "change_id": change_id, "ok": bool(ok), "error": error},
            )
        )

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
        try:
            result = call_bridge_tool(launcher, env, "ide_patch_undo", {"patch_id": change["patch_id"], "approve": True}, timeout=60.0)
        except Exception as exc:
            failed = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            self._record_undo(change, failed, ok=False)
            raise
        ok = bool(result.get("ok"))
        if ok:
            self.store.update_change(change_id, status="undone")
        self._record_undo(change, result, ok=ok)
        return result
