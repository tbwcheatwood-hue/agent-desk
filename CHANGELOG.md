# Changelog

## 0.3.0 — 2026-12-20

### Run lifecycle and recovery

- Add an immutable run intent ledger with persisted `Idempotency-Key`, immutable `scope_snapshot`, and workspace run ownership locks.
- Reconcile dropped submit responses with `reconcile_uncertain_submission` using the exact same `Idempotency-Key` when Hermes advertises `runs_idempotency`; never resubmit under a new key when unsupported.
- Add SSE replay (`Last-Event-ID` / `last_seq`), `replay.truncated` reconciliation, deduplicated event keys, and stream-drop polling without cancelling active runs.
- Preserve live `waiting_for_approval` requests across restarts, reject stale `execution_generation` approvals without calling `respond_approval`, and hand off active runs to a detached `RunSupervisor` when Hermes advertises the required Runs API capabilities.
- Skip gateway restarts during active runs and keep specified workspaces alive during shutdown.

### Worktrees, read grants, and exact approvals

- Create and manage disposable Git worktrees per Coding session so edits stay isolated from the canonical primary checkout (explicitly documented as edit isolation, not a security boundary).
- Add revocable, time-limited, read-only task-scoped `ReadGrant` rules (capped at 24 h) and forbid `session`/`always` grants on write and check tools (`ide_patch_apply`, `build_run`).
- Pin write approvals to `expected_base_hashes` and diff hashes; mid-run edits invalidate approvals as `stale`, refresh the diff, and keep the primary checkout untouched.
- Track approvals across four independent stages (`Requested`, `Decision`, `Runtime Ack`, `Execution`) and distinguish `out_of_date` and `fixture` check artifacts from real `VERIFIED` exit-0 checks.

### Run Deck and multi-workspace UI

- Add the 4-stage `RunDeckView` cockpit (`Goal → Evidence → Changes → Checks`, `Alt+1`–`Alt+4`) with deferred rendering for large diffs and logs, patch export, stale-diff refresh, and read-grant revocation.
- Support switching between Personal and Coding during an active run with a live background status pill and zero cross-profile leaks.
- Add a walk-away close prompt that offers keeping active runs alive only when Hermes advertises full detached control.
- Add non-color symbol prefixes on status badges, scroll stability in Conversation, incremental card appending in Timeline, and startup auto-reattach for recoverable runs.

### Personal durable inbox and conversation deletion

- Persist deduplicated `ScheduleReceipt` rows across restarts with explicit authoritative Hermes IDs vs observed local keys, honest `run_outcome` and `delivery_status` labels, `last_failure` preservation, secret redaction, and `COVERAGE_LIMIT_NOTE`.
- Add `hidden_sessions` markers so locally hidden/deleted conversations are not re-imported while exports stay intact.
- Add `delete_conversation_remote` requiring advertised `session_delete`, `deleted: true`, and HTTP 404 confirmation on `GET /api/sessions/{id}`; failures leave the local copy intact.

### Provider Route Inspector and Local-only policy

- Add `RouteInspectorDialog` separating endpoint reachability, model listing, and completion verification, reporting `served_model` mismatches, `worker`, and `ttfo_ms` honestly (`Not reported` when omitted), and never falling back silently.
- Add strict per-workspace `local_only` policy blocking OpenAI and unverified Borg routes while allowing loopback LM Studio/Ollama and attested local Borg (`x-borg-locality: local` or explicit safe `lm-swarm.toml`).
- Redact API keys and tokens in provider errors, Route Inspector, diagnostics, approval history exports, and conversation exports.

### Packaging, CI, and QA

- Pin AppImage Python (`3.12.16` default) and dependencies in `packaging/requirements-appimage.txt` (generated via `uv pip compile --python-version 3.12`).
- Extend `scripts/smoke_package.sh` with `--appimage-only` / `--deb-only` flags and traceback/import-error detection in startup logs.
- Split `.github/workflows/ci.yml` and `.github/workflows/release.yml` into `verify` (`ubuntu-24.04`), primary `package-appimage` (`ubuntu-24.04` with pinned `appimagetool` `1.9.0` and no distro PySide6), and `package-deb` (`debian:trixie` container where `python3-pyside6.qtwidgets` is shipped).
- Clarify in `packaging/build-deb.sh` and docs that Ubuntu 24.04 uses the bundled AppImage, not `.deb`.
- Add `tests/test_release_gates_03.py` covering all 6 release gates with deterministic loopback HTTP/SSE fixture servers, disposable Git repos, and offscreen Qt.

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
