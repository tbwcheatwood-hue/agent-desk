"""Handoff switching decisions and state updates."""

from __future__ import annotations

from typing import Any

from ...contracts import CODING, PERSONAL


class HandoffController:
    """Small handoff state helper kept separate from the window shell."""

    @staticmethod
    def target_for(workspace: str) -> str:
        return CODING if workspace == PERSONAL else PERSONAL

    @staticmethod
    def block_reason(running: bool, session_id: str | None) -> str | None:
        if running:
            return "Stop or finish the active run before creating a handoff."
        if not session_id:
            return "Start or open a conversation first. Handoff builds a reviewable brief from the current conversation only."
        return None

    @staticmethod
    def register_target(session_by_workspace: dict[str, str | None], target: str, handoff: Any) -> None:
        session_by_workspace[target] = handoff.target_conversation_id

    @staticmethod
    def status_message(target: str, handoff: Any) -> str:
        return (
            f"Handoff saved. You are now viewing the new {target.title()} conversation "
            f"({handoff.target_conversation_id[-10:]}). Review it, then send when ready."
        )
