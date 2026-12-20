"""Conversation and message storage helpers."""

from __future__ import annotations

import uuid
from typing import Any

from ..contracts import SessionRef
from .context import ServiceContext


class ConversationMixin(ServiceContext):
    def new_conversation(self, workspace: str, title: str = "New conversation") -> SessionRef:
        session_id = f"desk-{workspace}-{uuid.uuid4().hex[:16]}"
        return self.store.create_conversation(workspace, session_id, title)

    def list_conversations(self, workspace: str) -> list[SessionRef]:
        return self.store.list_conversations(workspace)

    def conversation(self, session_id: str) -> SessionRef | None:
        return self.store.get_conversation(session_id)

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        return self.store.list_messages(session_id)

    def ensure_messages_loaded(self, session_id: str) -> None:
        conv = self.store.get_conversation(session_id)
        if not conv or self.store.list_messages(session_id):
            return
        try:
            raw = self.client(conv.workspace).session_messages(session_id) or []
        except Exception:  # noqa: BLE001
            return
        for m in raw:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            content = self._message_text(m.get("content"))
            if content and role == "assistant":
                self.store.add_message(session_id, role, content, None, {"imported": True})
            elif content:
                self.store.add_message(session_id, role, content, None, {"imported": True})

    def import_hermes_sessions(self, workspace: str) -> int:
        try:
            sessions = self.client(workspace).list_sessions(100) or []
        except Exception:  # noqa: BLE001
            return 0
        count = 0
        for s in sessions:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            title = str(s.get("title") or f"Session {str(s['id'])[:8]}")
            self.store.upsert_conversation(workspace, str(s["id"]), title.strip() or "Session")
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
