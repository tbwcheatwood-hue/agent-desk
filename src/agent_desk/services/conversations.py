"""Conversation and message storage helpers."""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts import WORKSPACES, SessionRef
from ..hermes import HermesError, redact_text
from ..paths import _atomic_write
from .context import ServiceContext


class ConversationMixin(ServiceContext):
    def new_conversation(self, workspace: str, title: str = "New conversation") -> SessionRef:
        session_id = f"desk-{workspace}-{uuid.uuid4().hex[:16]}"
        return self.store.create_conversation(workspace, session_id, title)

    def list_conversations(self, workspace: str, *, include_archived: bool = False, query: str = "") -> list[SessionRef]:
        return self.store.list_conversations(workspace, include_archived=include_archived, query=query)

    def conversation(self, session_id: str) -> SessionRef | None:
        return self.store.get_conversation(session_id)

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        return self.store.list_messages(session_id)

    def rename_conversation(self, session_id: str, title: str) -> SessionRef:
        clean = " ".join((title or "").split()).strip()
        if not clean:
            raise ValueError("Conversation title is empty.")
        updated = self.store.rename_conversation(session_id, clean)
        if updated is None:
            raise ValueError("Unknown conversation.")
        return updated

    def archive_conversation(self, session_id: str, archived: bool = True) -> SessionRef:
        updated = self.store.set_conversation_archived(session_id, archived)
        if updated is None:
            raise ValueError("Unknown conversation.")
        return updated

    def is_session_hidden(self, workspace: str, session_id: str) -> bool:
        return self.store.is_session_hidden(workspace, session_id)

    def hide_conversation(self, session_id: str, *, remove_local_copy: bool = True, reason: str = "hidden_local") -> bool:
        conv = self.store.get_conversation(session_id)
        if conv is None:
            return False
        self.store.mark_session_hidden(conv.workspace, session_id, reason=reason, remote_deleted=False)
        if remove_local_copy:
            self.store.delete_conversation(session_id)
        return True

    def unhide_conversation(self, workspace: str, session_id: str) -> bool:
        return self.store.unmark_session_hidden(workspace, session_id)

    def list_hidden_conversations(self, workspace: str) -> list[dict[str, Any]]:
        return self.store.list_hidden_sessions(workspace)

    def delete_conversation(self, session_id: str) -> bool:
        conv = self.store.get_conversation(session_id)
        if conv is None:
            return False
        self.store.mark_session_hidden(conv.workspace, session_id, reason="deleted_local", remote_deleted=False)
        return self.store.delete_conversation(session_id)

    def can_delete_remote_sessions(self, workspace: str) -> bool:
        try:
            caps = self.detect_hermes_capabilities(workspace)
        except (HermesError, NotImplementedError, OSError, RuntimeError):
            return False
        return bool(caps.session_delete)

    def delete_conversation_remote(self, session_id: str) -> dict[str, Any]:
        conv = self.store.get_conversation(session_id)
        if conv is None:
            return {"ok": False, "remote_deleted": False, "verified": False, "error": "Unknown conversation."}
        if not self.can_delete_remote_sessions(conv.workspace):
            return {
                "ok": False,
                "remote_deleted": False,
                "verified": False,
                "error": "The installed Hermes runtime does not advertise remote session deletion.",
            }
        client = self.client(conv.workspace)
        try:
            resp = client.delete_session(session_id)
        except HermesError as exc:
            return {"ok": False, "remote_deleted": False, "verified": False, "error": str(exc)}
        if not isinstance(resp, dict) or resp.get("deleted") is not True:
            return {
                "ok": False,
                "remote_deleted": False,
                "verified": False,
                "error": "Hermes did not confirm remote deletion.",
            }

        try:
            client.get_session(session_id)
        except HermesError as exc:
            if exc.status != 404:
                return {
                    "ok": False,
                    "remote_deleted": False,
                    "verified": False,
                    "error": f"Could not verify remote deletion: {exc}",
                }
        else:
            return {
                "ok": False,
                "remote_deleted": False,
                "verified": False,
                "error": "Hermes reported delete, but session still exists on verification.",
            }

        self.store.mark_session_hidden(conv.workspace, session_id, reason="deleted_remote", remote_deleted=True)
        self.store.delete_conversation(session_id)
        return {"ok": True, "remote_deleted": True, "verified": True}

    def export_conversation(self, session_id: str) -> Path:
        conv = self.store.get_conversation(session_id)
        if conv is None:
            raise ValueError("Unknown conversation.")
        messages = self.store.list_messages(session_id)
        lines = [
            f"# {conv.title}",
            "",
            f"- workspace: {conv.workspace}",
            f"- session: {conv.session_id}",
            f"- created: {datetime.fromtimestamp(conv.created_at).isoformat(timespec='seconds') if conv.created_at else 'unknown'}",
            f"- updated: {datetime.fromtimestamp(conv.updated_at).isoformat(timespec='seconds') if conv.updated_at else 'unknown'}",
            f"- provider: {conv.last_provider or 'not reported'}",
            f"- model: {conv.last_model or 'not reported'}",
            "",
            "## Messages",
            "",
        ]
        for message in messages:
            stamp = (
                datetime.fromtimestamp(message["created_at"]).isoformat(timespec="seconds") if message.get("created_at") else "unknown time"
            )
            lines.append(f"### {str(message.get('role') or 'message').upper()} · {stamp}")
            lines.append("")
            lines.append(str(message.get("content") or ""))
            lines.append("")
        target = self.paths.exports_dir / "conversations" / f"{session_id}.md"
        _atomic_write(target, redact_text("\n".join(lines)), 0o600)
        return target

    def clear_old_activity(self, workspace: str, older_than_days: int = 30, *, dry_run: bool = False) -> dict[str, int]:
        if workspace not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {workspace}")
        if older_than_days < 1:
            raise ValueError("older_than_days must be at least 1.")
        cutoff = time.time() - older_than_days * 86400
        return self.store.delete_activity_before(workspace, cutoff, dry_run=dry_run)

    def ensure_messages_loaded(self, session_id: str) -> None:
        conv = self.store.get_conversation(session_id)
        if not conv or self.store.list_messages(session_id):
            return
        try:
            raw = self.client(conv.workspace).session_messages(session_id) or []
        except Exception:  # noqa: BLE001
            return
        for idx, m in enumerate(raw):
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            content = self._message_text(m.get("content"))
            if content:
                self.store.add_message(
                    session_id,
                    role,
                    content,
                    None,
                    {"imported": True},
                    message_key=f"import:{session_id}:{idx}",
                )

    def import_hermes_sessions(self, workspace: str) -> int:
        try:
            sessions = self.client(workspace).list_sessions(100) or []
        except Exception:  # noqa: BLE001
            return 0
        count = 0
        for s in sessions:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            sid = str(s["id"])
            if self.store.is_session_hidden(workspace, sid):
                continue
            title = str(s.get("title") or f"Session {sid[:8]}")
            self.store.upsert_conversation(workspace, sid, title.strip() or "Session")
            count += 1
        return count

    @staticmethod
    def _message_text(content: Any) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text") or ""))
                elif isinstance(part, str):
                    parts.append(part)
            return "\n".join(parts).strip()
        return str(content).strip() if content is not None else ""
