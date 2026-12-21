"""Agent Desk dialogs package. Re-exports all dialog classes and shared helpers."""

from __future__ import annotations

from .approval import ApprovalDialog
from .common import _header, _mono_edit, _scroll, _spawn
from .handoff import HandoffDialog
from .memory import MemoryDialog
from .permissions import PermissionsDialog
from .route_inspector import RouteInspectorDialog
from .schedules import SchedulesDialog
from .setup import SetupDialog
from .shortcuts import ShortcutsDialog
from .skills import SkillsDialog
from .updates import ReleaseNotesDialog

__all__ = [
    "ApprovalDialog",
    "SetupDialog",
    "MemoryDialog",
    "SkillsDialog",
    "SchedulesDialog",
    "HandoffDialog",
    "PermissionsDialog",
    "RouteInspectorDialog",
    "ReleaseNotesDialog",
    "ShortcutsDialog",
    "_spawn",
    "_header",
    "_mono_edit",
    "_scroll",
]
