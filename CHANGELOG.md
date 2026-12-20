# Changelog

## 0.2.0 — 2026-12-20

### Reliability

- Reconcile runs left active after a crash, close, or lost connection. Pending approvals are denied locally, interrupted runs become `unknown` unless Hermes reports a final status, a timeline event is recorded, and the last user message is restored to the composer for retry.
- Add safe run recovery on startup without blocking on an unreachable Hermes gateway.
- Make Bridge undo results visible in the timeline and artifacts, and show clear proposed/applied/undone states in Changes.

### Conversations and data

- Add conversation search, rename, archive/unarchive, delete, and Markdown export.
- Show all conversations instead of truncating the list at 30.
- Add cleanup of old events, artifacts, and changes by age.
- Add a diagnostics export and environment summary with secret redaction.

### Providers and approvals

- Add a top-bar selected-provider test and model refresh action. Provider choices still have no silent fallback.
- Track “Allow for this session” and “Always allow this tool” as local, revocable tool permissions. Changes are sent to Hermes as one-time approvals while Agent Desk auto-approves matching future requests.
- Add an Approvals & permissions dialog to review and revoke saved grants and export approval history.

### Coding review

- Split diffs file by file with line numbers.
- Add a safe “Ask Hermes to re-run check” action for verified check artifacts, enabled only for checks approved in the current Build scope. It prefills the composer and never bypasses approval.

### UI, accessibility, and releases

- Add keyboard shortcuts (`Ctrl+N`, `Ctrl+F`, `Ctrl+1`–`Ctrl+4`, `F1`), a shortcut help dialog, accessible names on primary controls, and visible focus styling.
- Add release notes shown after an update, a What’s new dialog, and an optional update check against GitHub Releases. No update is installed automatically.
- Split main-window controller logic into small controller modules under `ui/controllers/`.

### Packaging, CI, and docs

- Build a self-contained AppImage with a bundled standalone Python runtime and dependencies; it no longer copies the local `.venv`.
- Make `.deb` and AppImage builds testable in CI with package-content checks and offscreen startup smoke tests.
- Add a tag-triggered release workflow that publishes `.deb`, AppImage, and `SHA256SUMS` on GitHub Releases.
- Add `docs/verification.md`, `scripts/live_verify.py`, and `scripts/smoke_package.sh` for repeatable live and package verification.

## 0.1.0 — 2026-12-20

- Initial Linux-first PySide6 desktop workspace for Personal and Coding agents on the real Hermes runtime.
- Two isolated Hermes profiles, Ask / Plan / Build modes, approval-gated Tim's MCP Bridge, verified named checks, Memory, Skills, Schedules, Context handoff, provider selection, SQLite persistence, and per-user Linux install.
- Expanded offline test suite, CI workflow, Linux `desktop` install, Debian and AppImage build scripts, split backend/UI modules, and optimized WebP screenshots.
