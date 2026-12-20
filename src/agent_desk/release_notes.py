"""User-facing release notes bundled with the application."""

from __future__ import annotations

RELEASE_NOTES: dict[str, str] = {
    "0.2.0": """## Agent Desk 0.2.0

- **Run recovery:** interrupted runs are reconciled at startup. Unresolved runs are marked unknown, stale approvals are denied, and the last message is offered for retry.
- **Conversation tools:** search conversations, rename, archive, delete, export to Markdown, and clear old events, artifacts, and changes.
- **Better Coding review:** diffs are shown file by file with line numbers. Undo results appear in the timeline and artifacts. Check results offer a re-run action that still goes through Hermes approval.
- **Saved approvals and audit:** session and always-allow grants are stored locally, can be revoked, and approval history can be exported. Hermes still asks each time.
- **Provider tools:** test the selected provider and refresh its model list from the top bar, with no silent fallback.
- **Diagnostics:** export a redacted diagnostics report or copy an environment summary from Setup.
- **Accessibility:** keyboard shortcuts, focus styling, and screen-reader labels for primary controls.
- **Packaging and updates:** tested Debian and AppImage packaging, release workflow, changelog view, and an optional update check.
""",
}


def notes_for(version: str) -> str:
    clean = str(version or "").strip().lstrip("vV")
    return RELEASE_NOTES.get(clean, f"No release notes are available for version {clean or 'unknown'}.")
