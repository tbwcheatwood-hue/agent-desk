"""Agent Desk dialogs package. Re-exports all dialog classes and shared helpers."""

from __future__ import annotations

from .approval import ApprovalDialog
from .common import _header, _mono_edit, _scroll, _spawn
from .handoff import HandoffDialog
from .memory import MemoryDialog
from .schedules import SchedulesDialog
from .setup import SetupDialog
from .skills import SkillsDialog

__all__ = [
    "ApprovalDialog",
    "SetupDialog",
    "MemoryDialog",
    "SkillsDialog",
    "SchedulesDialog",
    "HandoffDialog",
    "_spawn",
    "_header",
    "_mono_edit",
    "_scroll",
]
