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

## What's new in 0.2.0

- Startup run recovery for crashes, closes, and lost connections; stale approvals are denied locally and the last message returns to the composer.
- Conversation search, rename, archive/unarchive, delete, Markdown export, and cleanup of old events/artifacts.
- Top-bar provider test and model refresh, plus a diagnostics export with secret redaction.
- Revocable session/tool approval grants and an approval history/export dialog.
- File-by-file diffs with line numbers, visible undo results, and an **Ask Hermes to re-run check** action limited to approved Build checks.
- Keyboard shortcuts, accessible control names, visible focus styling, release notes, and an optional update check.
- Self-contained AppImage packaging, tested `.deb`/AppImage CI builds, and a tag-triggered release workflow.

Full list: [CHANGELOG.md](CHANGELOG.md).

## Feature highlights

| Area | What you get |
| --- | --- |
| **Conversations** | Real Hermes runs with streamed output, a composer with Enter-to-send, a real **Stop run** button, search, rename, archive, delete, and Markdown export. |
| **Run Timeline** | Runtime events as they arrived: approvals, tool calls, changes, checks, failures, cancellation, recovery, and undo results. |
| **Changes** | Preview diffs file by file with line numbers, applied patches, patch IDs, clear proposed/applied/undone states, and Build-mode Bridge undo. |
| **Artifacts** | Diffs, check results with exit codes, build outputs, final answers, verified state, copy/export, open-file actions, and a safe re-run request for approved checks. |
| **Approval dialog** | Exact tool and arguments with `Approve once`, `Allow for this session`, `Always allow this tool`, and `Deny`. Closing the dialog sends Deny. Session/tool grants are stored locally and can be revoked in **Approvals & permissions**. |
| **Run Inspector** | Scope, profile home, approved project, named checks, write access, enabled tool count, latest run details, pending approvals, and live service badges. |
| **Personal tools** | Approval-only Memory, versioned Skills with real example checks, Hermes cron Schedules, and a reviewable Context handoff. |
| **Providers** | Temu Borg gateway, LM Studio, Ollama, and OpenAI API (own key and billing), selected per workspace with no silent fallback. Test the selected provider or refresh its models from the top bar. |
| **Diagnostics and updates** | Export a redacted diagnostics report, copy an environment summary, read release notes after an update, and optionally check for a newer GitHub release. Nothing auto-installs. |

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| `Enter` | Send message from composer |
| `Shift+Enter` | New line in composer |
| `Ctrl+N` | New conversation |
| `Ctrl+F` | Focus conversation search |
| `Ctrl+1` … `Ctrl+4` | Conversation, Run Timeline, Changes, Artifacts |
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

Tagged releases publish a Debian package, a self-contained AppImage, and `SHA256SUMS` on GitHub Releases. Build them locally with:

```bash
./packaging/build-deb.sh
./packaging/build-appimage.sh    # needs uv and appimagetool; use --stage-only to skip appimagetool
./scripts/smoke_package.sh dist
```

The AppImage bundles a standalone Python runtime and dependencies; it does not use your local `.venv` or system Python. See [docs/development.md](docs/development.md#linux-packaging).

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

Live tests on 2026-12-20 used Hermes v1.0.7, live Borg `qwen/qwen4-35b-a3b`, and Tim's MCP Bridge in an isolated test home. They covered Personal runs, a Coding Build run clicked through all real approval dialogs, Stop while an approval was pending, memory, skills, handoff, schedules, and live setup checks. Bridge preview/apply/undo also passed live in a disposable temp project, including undo from a fresh Bridge process.

Still not live tested: provider completions on OpenAI, LM Studio, and Ollama; clicking through every non-Setup tool dialog end to end on a physical display; and real crash recovery against an interrupted Hermes run. See [docs/verification.md](docs/verification.md) and the full matrix in [docs/development.md](docs/development.md#verification-matrix).

## License

MIT License. Copyright (c) 2026 MothMan. See [LICENSE](LICENSE).
