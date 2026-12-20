"""Primary panel views for Agent Desk."""

from __future__ import annotations

from .artifacts import ArtifactsView
from .changes import ChangesView
from .conversation import ComposerEdit, ConversationView
from .inspector import InspectorView
from .timeline import TimelineView

__all__ = [
    "ArtifactsView",
    "ChangesView",
    "ComposerEdit",
    "ConversationView",
    "InspectorView",
    "TimelineView",
]
