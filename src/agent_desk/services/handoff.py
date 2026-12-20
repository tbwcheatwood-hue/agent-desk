"""Reviewable cross-workspace context handoff briefs."""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any

from ..contracts import CODING, PERSONAL, Handoff, MemoryEntry, SessionRef
from .common import _short
from .context import ServiceContext


class HandoffMixin(ServiceContext):
    def build_handoff(self, source_workspace: str, source_session_id: str, *, to_workspace: str | None = None) -> dict[str, Any]:
        """Prepare an explicit, reviewable summary in the source workspace before switching."""
        conv = self.store.get_conversation(source_session_id)
        if conv is None or conv.workspace != source_workspace:
            raise ValueError("Conversation not found in this workspace.")
        target = to_workspace or (CODING if source_workspace == PERSONAL else PERSONAL)

        def relevant(ws: str) -> list[MemoryEntry]:
            if ws == CODING and not self.settings.get("memory_shared_with_coding", False):
                return [e for e in self.store.list_memory(ws, statuses=["approved"]) if not e.shared]
            return self.store.list_memory(ws, statuses=["approved"])

        messages = [m for m in self.store.list_messages(source_session_id) if m["role"] in ("user", "assistant")]
        last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        last_assistant = next((m["content"] for m in reversed(messages) if m["role"] == "assistant"), "")
        decisions = [m["content"] for m in messages if m["role"] == "assistant"][-3:]
        mem = relevant(source_workspace)
        scope = self.scope(CODING)
        coding_context = ""
        if source_workspace == CODING and scope.project_root:
            coding_context = f"Approved project: {scope.project_root} (mode {scope.mode})."
        notes = ""
        if to_workspace:
            notes = self.settings.get(f"handoff_note:{source_workspace}:{target}", "")
        draft = {
            "brief": f"Handoff from {source_workspace.title()} to {target.title()}",
            "notes": notes,
            "source_workspace": source_workspace,
            "target_workspace": target,
            "source_session_id": source_session_id,
            "recent_goal": last_user,
            "latest_result": last_assistant,
            "decisions": decisions,
            "approved_memory": [e.content for e in mem],
            "coding_context": coding_context,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "files": [],
        }
        return draft

    def notes_for_handoff(self, source_workspace: str, target_workspace: str) -> str:
        return str(self.settings.get(f"handoff_note:{source_workspace}:{target_workspace}", ""))

    def save_handoff(self, draft: dict[str, Any], notes: str, send: bool = True) -> Handoff:
        source = draft["source_workspace"]
        target = draft["target_workspace"]
        self.settings.set(f"handoff_note:{source}:{target}", notes)
        target_conv: SessionRef
        if send:
            target_conv = self.new_conversation(
                target, title=f"Handoff from {source.title()}: {_short(draft.get('recent_goal', ''), 40) or 'context'}"
            )
            lines = [
                "[Context handoff — review and edit this brief before the agent acts on it.]",
                f"From: {source.title()}  →  To: {target.title()}",
            ]
            if notes.strip():
                lines += ["", "User notes:", notes.strip()]
            lines += ["", "Recent goal:", draft.get("recent_goal") or "(none)"]
            if draft.get("latest_result"):
                lines += ["", "Latest result in source conversation:", draft["latest_result"][:2500]]
            if draft.get("approved_memory"):
                lines += ["", "Approved memory explicitly included:", *[f"- {m}" for m in draft["approved_memory"]]]
            if draft.get("coding_context"):
                lines += ["", draft["coding_context"]]
            lines += [
                "",
                "Only this brief crossed the workspace boundary. Source history, credentials, tools, and project files were not shared.",
            ]
            self.store.add_message(target_conv.session_id, "user", "\n".join(lines), None, {"handoff": True, "from": source})
        else:
            target_conv = self.new_conversation(target, title=f"Handoff draft from {source.title()}")
        handoff = Handoff(
            id=f"handoff-{uuid.uuid4().hex[:10]}",
            source_workspace=source,
            target_workspace=target,
            source_conversation_id=draft["source_session_id"],
            target_conversation_id=target_conv.session_id,
            brief=str(draft.get("brief") or ""),
            notes=notes.strip(),
            files=list(draft.get("files") or []),
            created_at=time.time(),
        )
        self.store.add_handoff(handoff)
        return handoff

    def handoffs(self) -> list[Handoff]:
        return self.store.list_handoffs()
