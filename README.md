# Agent Desk

**A Linux-first desktop workspace for two separate agents: Personal and Coding. Both run on the real installed Hermes runtime.**

Agent Desk is a PySide6/Qt app that puts an explicit interface around Hermes and Tim's MCP Bridge. Personal handles plans, writing, memory, skills, and schedules. Coding works on one approved repository with enforced Ask / Plan / Build modes. In Build, every Bridge call needs your approval, every diff is previewed first, and a check result is marked **VERIFIED** only when a real check finishes with a successful exit code.

Repository: <https://github.com/tbwcheatwood-hue/agent-desk>

![Coding Build conversation](docs/screenshots/03-coding-build-conversation.webp)

## Why Agent Desk

- **Real runtime, not a mock.** Runs go through the installed Hermes Runs API and agent loop (`~/.local/bin/hermes`, v1.0.7 tested). Hermes owns the agent loop, toolsets, memory injection, skills, and cron scheduler.
- **Two real profiles, not two tabs.** Personal and Coding use separate Hermes home directories, ports, config, `.env`, histories, memory, skills, and cron jobs. Switching workspaces never moves history or credentials.
- **Policy in configuration, not prompt text.** Ask and Plan load only read-only Bridge tools and start the Bridge with `BRIDGE_READ_ONLY=true`. Build exposes patch apply and named checks, and Hermes runs the Bridge server as `trust: untrusted`, so every MCP call becomes an approval request.
- **One approved project per Coding workspace.** The Bridge workspace is the approved project folder itself. Git commit, push, and deploy are not available tools.
- **Honest labels.** A provider is `LIVE` only after a real request succeeds. A check result is `VERIFIED` only after the Bridge's `build_run` returns success with exit code 0. Missing runtime data is shown as "not reported", not guessed.

## What's new in 0.3.0

- **Recoverable runs and intent ledger:** persisted `Idempotency-Key` replay for lost submit responses, SSE `Last-Event-ID`/`last_seq` replay with `replay.truncated` reconciliation, restart preservation of live approvals, stale `execution_generation` rejection, and detached supervisor handoff when advertised by Hermes.
- **Disposable Git worktrees & task-scoped read grants:** Coding edits on Git repositories are isolated in disposable worktrees away from the primary checkout (not a security boundary). Read-only tools support revocable, time-limited task grants; writes and checks allow only `once` or `deny`.
- **Exact-patch approvals & 4-stage audit:** base-file SHA-256 checks reject stale patches with a refreshed diff when files change mid-run. Approvals track Requested, Decision, Runtime Ack, and Execution separately.
- **Run Deck & multi-workspace UI:** 4-stage cockpit (`Goal → Evidence → Changes → Checks`, `Alt+1`–`Alt+4`), background workspace switching with zero cross-profile leaks, walk-away close prompt, non-color status prefixes, and deferred large diff/log loading.
- **Durable Personal inbox & verified remote delete:** deduplicated `ScheduleReceipt` rows with explicit authoritative vs observed IDs and coverage notes, local hide markers preventing re-import while preserving exports, and HTTP 404-verified remote deletion.
- **Route Inspector & strict Local-only policy:** separate reachability, model-list, and completion checks, mismatch and `Not reported` honesty, strict Local-only blocking of cloud/unverified routes with no silent fallback, and secret redaction.
- **Repeatable Linux packaging:** pinned Python 3.12.16 + `packaging/requirements-appimage.txt` for the bundled AppImage (primary on Ubuntu 24.04). `.deb` targets distributions shipping `python3-pyside6.qtwidgets` (configured in CI on `debian:trixie`).

Full list: [CHANGELOG.md](CHANGELOG.md).

## Feature highlights

| Area | What you get |
| --- | --- |
| **Conversations** | Real Hermes runs with streamed output, recoverable intents and SSE replay, a real **Stop run** button, search, rename, archive, local hide (preserving exports), verified remote delete when supported, and Markdown export. |
| **Run Deck** | 4-stage cockpit (`Goal → Evidence → Changes → Checks`, `Alt+1`–`Alt+4`) with worktree status, revocable read grants, deferred large diff/log payloads, patch export, stale-diff refresh, and honest `OUT OF DATE` / `FIXTURE` / `VERIFIED` labels. |
| **Run Timeline** | Runtime events as they arrived: approvals, tool calls, changes, checks, failures, cancellation, recovery, reconnection, and undo results, with incremental updates and never displaying private model reasoning. |
| **Changes** | Preview diffs file by file with line numbers, applied patches in disposable Git worktrees, patch IDs, proposed/applied/stale/undone states, and Build-mode Bridge undo. |
| **Artifacts** | Diffs, check results with exit codes, build outputs, final answers, verified state, copy/export, open-file actions, and a safe re-run request for approved checks. |
| **Approval dialog** | Exact tool, arguments, base-hash freshness, and 4-stage lifecycle (Requested → Decision → Runtime Ack → Execution). Writes and checks allow only `Approve once` or `Deny`; read-only tools also offer a task-scoped 30-minute read grant. |
| **Run Inspector** | Scope, profile home, approved project/worktree, named checks, write access, enabled tool count, latest run details, pending approvals, and live service badges. |
| **Personal tools** | Approval-only Memory, versioned Skills with real example checks, durable **Inbox & Schedules** (`ScheduleReceipt` deduplication with coverage notes), and a reviewable Context handoff. |
| **Route Inspector & Providers** | Temu Borg gateway, LM Studio, Ollama, and OpenAI API (own key and billing), selected per workspace with no silent fallback, strict per-workspace **Local-only** enforcement, separate reachability/model/completion checks, and honest `Not reported` worker/model telemetry. |
| **Diagnostics and updates** | Export a redacted diagnostics report, copy an environment summary, read release notes after an update, and optionally check for a newer GitHub release. Nothing auto-installs. |

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| `Enter` | Send message from composer |
| `Shift+Enter` | New line in composer |
| `Ctrl+N` | New conversation |
| `Ctrl+F` | Focus conversation search |
| `Ctrl+1` … `Ctrl+4` | Conversation, Run Timeline, Changes, Artifacts |
| `Alt+1` … `Alt+4` | Run Deck stages: Goal, Evidence, Changes, Checks |
| `Ctrl+,` | Setup and live checks |
| `F1` | Keyboard shortcuts |

## Screenshots

Rendered offscreen from a live test home on 2026-12-20. More images and descriptions: [docs/screenshots.md](docs/screenshots.md).

| Coding Build run | Artifacts, verified check |
| --- | --- |
| ![Coding Build run](docs/screenshots/03-coding-build-conversation.webp) | ![Artifacts](docs/screenshots/06-artifacts-verified.webp) |

## Quick install

Requirements: Linux with Python 3.11+ (tested with 3.14), Hermes at `~/.hermes` with `~/.local/bin/hermes`, Tim's MCP Bridge at `~/.local/bin/tim-mcp-bridge` for Coding, and one model backend (Borg, LM Studio, Ollama, or an OpenAI API key). See [docs/providers.md](docs/providers.md).

```bash
git clone https://github.com/tbwcheatwood-hue/agent-desk.git
cd agent-desk
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
./bin/agent-desk
```

Install a per-user launcher, application menu entry, and desktop shortcut (no `sudo`):

```bash
./install-linux.sh
agent-desk
```

`install-linux.sh` creates `~/.local/bin/agent-desk`, `~/.local/share/applications/agent-desk.desktop`, and `~/Desktop/agent-desk.desktop` when a Desktop folder exists.

Useful commands:

```bash
./bin/agent-desk --version
./bin/agent-desk --workspace coding
./bin/agent-desk --home /tmp/agent-desk-try --no-autostart
```

### Linux packages

The **bundled AppImage** is the primary Linux package and the supported package on **Ubuntu 24.04** (and other modern glibc Linux desktops). It bundles a pinned standalone Python 3.12 runtime and dependencies from `packaging/requirements-appimage.txt`; it does not use your local `.venv` or system Python.

The **Debian package (`.deb`)** targets only distributions that ship `python3-pyside6.qtwidgets` and pass install + launch (configured in CI on **`debian:trixie`**). Ubuntu 24.04 does **not** ship `python3-pyside6.qtwidgets` and should use the AppImage.

Tagged releases are configured to publish both artifacts and `SHA256SUMS` on GitHub Releases once `verify`, `package-appimage`, and `package-deb` pass. Build locally with:

```bash
./packaging/build-appimage.sh    # primary (needs uv and appimagetool; use --stage-only to skip appimagetool)
./scripts/smoke_package.sh --appimage-only dist

./packaging/build-deb.sh         # only on distros shipping python3-pyside6.qtwidgets (e.g. debian:trixie)
./scripts/smoke_package.sh --deb-only dist
```

See [docs/development.md](docs/development.md#linux-packaging).

## First use

1. Open **Setup & live checks**. Each status comes from a real call to Hermes, the selected provider, and (for Coding) Tim's MCP Bridge.
2. Pick a provider and model in the top bar. Use **Test** for a real provider check and **Refresh models** to re-read the model list. Choices are independent per workspace.
3. In Coding, choose one project folder or **Use demo project**, tick the named checks Build may run, and select **Ask**, **Plan**, or **Build**.
4. Send a message. Use **■ Stop run** to cancel. In Build, review each approval dialog before the Bridge acts.
5. Use **Memory**, **Skills**, **Schedules**, **Context handoff**, and **Approvals & permissions** from the left rail.

## Documentation

| Document | Contents |
| --- | --- |
| [Architecture](docs/architecture.md) | Diagram, run lifecycle, recovery, profile homes, workspace boundaries, coding modes, approvals, data layout |
| [Providers and credentials](docs/providers.md) | Provider endpoints, keys, live checks, top-bar testing, key storage rules |
| [Development and testing](docs/development.md) | Local setup, CLI options, testing/lint/type commands, packaging, CI/releases, code map, verification matrix |
| [Live verification](docs/verification.md) | Safety rules, automated `live_verify.py` checks, manual UI checklist, recorded evidence |
| [Troubleshooting and uninstall](docs/troubleshooting.md) | Common failures, permissions, recovery, diagnostics, desktop shortcut issues, uninstall steps |
| [Changelog](CHANGELOG.md) | Release history |
| [Screenshots](docs/screenshots.md) | All seven offscreen captures from the live run |

## Verification and limits

The 0.2.0 baseline was live tested on 2026-12-20 with Hermes v1.0.7, live Borg `qwen/qwen4-35b-a3b`, and Tim's MCP Bridge in an isolated test home (Personal run, Coding Build clicked through all real approval dialogs, Stop while an approval was pending, memory, skills, handoff, schedules, live setup checks, and Bridge preview/apply/undo via script).

In 0.3.0, all six release gates are covered by automated loopback HTTP/SSE fixture, disposable Git repo, and offscreen Qt tests in [tests/test_release_gates_03.py](tests/test_release_gates_03.py), alongside unit/UI suites for run lifecycle, worktrees/approvals, Personal inbox, Route Inspector, and Run Deck. Still not live tested in 0.3.0: live Hermes Runs API crash/idempotency recovery against a real updated Hermes server, live provider completions on OpenAI/LM Studio/Ollama, physical-display UI review, and observed GitHub Actions execution of the split `package-appimage` / `package-deb` jobs. See [docs/verification.md](docs/verification.md) and [docs/development.md](docs/development.md#verification-matrix).

## License

MIT License. Copyright (c) 2026 MothMan. See [LICENSE](LICENSE).
