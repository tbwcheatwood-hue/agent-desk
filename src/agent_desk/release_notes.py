"""User-facing release notes bundled with the application."""

from __future__ import annotations

RELEASE_NOTES: dict[str, str] = {
    "0.3.0": """## Agent Desk 0.3.0

- **Recoverable runs and immutable intent ledger:** runs persist a submission intent and `Idempotency-Key` before contacting Hermes, replay lost submissions with the same key when Hermes advertises `runs_idempotency`, reconnect over SSE with `Last-Event-ID`/`last_seq` (reconciling on `replay.truncated`), and hand off to a detached supervisor when the runtime advertises full Runs API control.
- **Disposable Git worktrees:** Coding runs on Git repositories isolate edits inside a disposable Git worktree away from your canonical primary checkout. Worktrees reduce accidental edits; they are not a security boundary.
- **Task-scoped read grants:** read-only Bridge tools can be granted for specific paths and tools within one task/worktree, with an expiry capped at 24 hours and one-click revocation. Write and check tools always require `once` or `deny`.
- **Exact-patch and named-check approvals:** write approvals record expected base-file SHA-256 hashes and reject stale approvals with a refreshed diff when files change mid-run. Check approvals record the exact named operation, command, and sandbox policy. Every approval tracks four separate stages: Requested, Decision, Runtime Ack, and Execution.
- **Run Deck and multi-workspace runs:** a 4-stage cockpit (Goal, Evidence, Changes, Checks) with `Alt+1`–`Alt+4` shortcuts, non-color status prefixes, live background workspace switching, walk-away close prompt (offering keep-running only when supported), and deferred large diff/log rendering.
- **Durable Personal inbox and safe conversation removal:** scheduled runs persist deduplicated `ScheduleReceipt` rows distinguishing authoritative Hermes IDs from observed local keys, honest run outcome vs delivery status labels, and explicit latest-firing coverage notes. Local hide markers prevent re-import while preserving exports; remote delete succeeds only after `deleted: true` and HTTP 404 verification.
- **Route Inspector and strict Local-only policy:** inspect endpoint reachability, model listing, completion verification, locality attestation, worker, served model mismatch, and TTFO with explicit `Not reported` values and no silent fallback. Strict Local-only blocks cloud/unverified routes (allowing loopback LM Studio/Ollama and attested local Borg). Credentials are redacted across diagnostics, exports, and dialogs.
- **Repeatable Linux packaging:** AppImage builds pin Python 3.12.16 and `packaging/requirements-appimage.txt` (primary on Ubuntu 24.04). CI and release workflows split `package-appimage` (`ubuntu-24.04`) from `package-deb` (`debian:trixie`), because Ubuntu 24.04 does not ship `python3-pyside6.qtwidgets`.
""",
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
