# Agent Desk

**A Linux-first desktop workspace for two separate agents: Personal and Coding. Both run on the real installed Hermes runtime.**

Agent Desk is a PySide6/Qt app that puts a calm, explicit interface around Hermes and Tim's MCP Bridge. Personal handles plans, writing, memory, skills, and schedules. Coding works on one approved repository with enforced Ask / Plan / Build modes. In Build, every Bridge call needs your approval, every diff is previewed first, and a check result is marked **VERIFIED** only when a real check finishes with a successful exit code.

Repository: <https://github.com/tbwcheatwood-hue/agent-desk>

![Personal workspace](docs/screenshots/01-personal-empty.png)

## Contents

- [Why Agent Desk](#why-agent-desk)
- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Install](#install)
- [First use](#first-use)
- [Providers and credentials](#providers-and-credentials)
- [Workspace boundaries](#workspace-boundaries)
- [Coding modes and approvals](#coding-modes-and-approvals)
- [Memory, skills, schedules, handoff](#memory-skills-schedules-handoff)
- [Command-line options](#command-line-options)
- [Data layout](#data-layout)
- [Code map](#code-map)
- [Verification matrix](#verification-matrix)
- [Known limitations](#known-limitations)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)

## Why Agent Desk

Most agent desktop apps blur three things: what the model said, what a tool changed, and what was actually verified. Agent Desk keeps those separate.

- **Real runtime, not a mock.** Runs go through the installed Hermes Runs API and agent loop (`~/.local/bin/hermes`, v1.0.7 tested). Hermes owns the agent loop, toolsets, memory injection, skills, and cron scheduler.
- **Two real profiles, not two tabs.** Personal and Coding use different Hermes home directories, ports, config, `.env`, histories, memory, skills, and cron jobs. Switching workspaces never moves history or credentials.
- **Policy in configuration, not prompt text.** Ask and Plan load only read-only Bridge tools and start the Bridge with `BRIDGE_READ_ONLY=true`. Build exposes patch apply and named checks, and Hermes runs the Bridge server as `trust: untrusted`, so every MCP call becomes an approval request.
- **One approved project per Coding workspace.** The Bridge workspace is the approved project folder itself. Git commit, push, and deploy are not available tools.
- **Honest labels.** A provider is `LIVE` only after a real request succeeds. A check result is `VERIFIED` only after the Bridge's `build_run` returns success with exit code 0. Missing runtime data is shown as "not reported", not guessed.

## Features

### Workspaces and runs

- Left rail with workspace cards, conversation list, and workspace tools.
- Top bar with provider and model selection per workspace, plus Ask / Plan / Build for Coding.
- Center tabs: **Conversation**, **Run Timeline**, **Changes**, and **Artifacts**.
- Right **Run Inspector**: active scope, profile home, approved project, named checks, write access, enabled Bridge tool count, latest run (status, ID, requested provider/model, served model, worker, latency), pending approvals, and live service badges.
- Composer with Enter-to-send, Shift+Enter newline, and a real **Stop run** button. Stop asks Hermes to cancel the run and denies pending approvals.
- Real-time streamed output in the conversation bubble while Hermes works.
- Non-blocking approval dialog per tool call with `Approve once`, `Allow for this session`, `Always allow this tool`, and `Deny`. Closing the dialog sends Deny.
- Conversation history is stored in SQLite and can be reloaded after restart. Hermes sessions can also be imported on demand when a conversation has no local messages.

### Coding workflow artifacts

- **Run Timeline**: runtime events as they arrived (run accepted, tool proposed, approval pending, approval decided, tool completed, changes, checks, failures, cancellation).
- **Changes**: patches proposed by `ide_patch_preview`, updated to `applied` when `ide_patch_apply` succeeds, with unified diff, files, patch ID, and a Build-mode **Undo patch** button that calls `ide_patch_undo`.
- **Artifacts**: diffs, check results, build output files, and final answers. Verified state is stored per artifact. Check results include operation, outcome, exit code, stdout/stderr, bridge run ID, sandbox info, and budget use.
- **Export copy** writes a Markdown copy of the selected artifact to the app's `exports/artifacts/` folder; build outputs can be opened in the default app.

### Personal tools

- **Memory**: proposed by the agent or added by you, then approved, rejected, or forgotten. Approved entries are written into each Hermes profile's `memories/MEMORY.md` with mode 0600. Cross-workspace sharing is off by default.
- **Skills**: versioned Markdown skills installed into both profiles at `skills/<slug>/SKILL.md`. Each skill has a real example fixture; "Test real example" sends it to the selected provider and records PASS/FAIL with latency and model.
- **Schedules**: real Hermes cron jobs in that workspace's profile, using the Jobs API. Delivery is local (results stay in Hermes history, `nothing sent` externally). You can create, run now, pause/resume, delete, and read `hermes cron runs` history.
- **Context handoff**: builds a reviewable brief from the current conversation, lets you edit notes and choose whether approved memory is included, and creates a new conversation in the other workspace containing only that brief.

### Providers

- Temu Borg gateway (`http://127.0.0.1:8080/v1`)
- LM Studio (`http://127.0.0.1:1234/v1`)
- Ollama (`http://127.0.0.1:11434/v1`)
- OpenAI API (`https://api.openai.com/v1`) with its own key and billing

There is no silent fallback between providers. If the chosen provider is down or unconfigured, the run fails honestly.

## Screenshots

All screenshots were rendered offscreen (`QT_QPA_PLATFORM=offscreen`) from a live test home using real Borg, Hermes, and Bridge runs on 2026-12-20.

| Screenshot | What it shows |
| --- | --- |
| ![Personal empty state](docs/screenshots/01-personal-empty.png) | Personal empty state with live service checks |
| ![Personal run](docs/screenshots/02-personal-conversation.png) | A real Personal run returning `PERSONAL READY` |
| ![Coding Build run](docs/screenshots/03-coding-build-conversation.png) | A verified Coding Build run on the demo project |
| ![Run Timeline](docs/screenshots/04-run-timeline.png) | Real Hermes events and approval decisions |
| ![Changes](docs/screenshots/05-changes.png) | Applied patch diff from Tim's Bridge |
| ![Artifacts](docs/screenshots/06-artifacts-verified.png) | Check result marked VERIFIED from real exit code 0 |
| ![Setup live checks](docs/screenshots/07-setup-live-checks.png) | Coding live checks: Hermes, provider, and Bridge all LIVE |

## Architecture

```mermaid
flowchart LR
    subgraph UI["PySide6 desktop UI"]
        MW["MainWindow<br/>rail, tabs, inspector, composer"]
        DLG["Dialogs<br/>approval, setup, memory,<br/>skills, schedules, handoff"]
        RW["RunWorker thread<br/>events, deltas, approvals"]
    end

    subgraph CORE["Agent Desk core"]
        SVC["Service<br/>scope, runs, approvals,<br/>extraction, memory, skills,<br/>schedules, handoff"]
        STORE[("SQLite store<br/>conversations, runs, events,<br/>approvals, artifacts, changes")]
        PROV["ProviderRegistry<br/>Borg, LM Studio, Ollama, OpenAI"]
        GW["HermesGatewayManager<br/>per-profile home + config"]
        BR["Bridge stdio MCP client<br/>env, write allowlist, probe"]
    end

    subgraph RUNTIME["Real local runtime"]
        HP["Hermes Personal<br/>127.0.0.1:8650<br/>toolsets: todo"]
        HC["Hermes Coding<br/>127.0.0.1:8651<br/>trust: untrusted in Build"]
        TB["Tim's MCP Bridge<br/>BRIDGE_WORKSPACE = approved project"]
        LLM["Selected model provider"]
    end

    UI --> SVC
    RW --> SVC
    SVC --> STORE
    SVC --> PROV
    SVC --> GW
    SVC --> BR
    GW --> HP
    GW --> HC
    HC -->|"MCP stdio"| TB
    HP -->|"custom:provider"| LLM
    HC -->|"custom:provider"| LLM
    BR -.->|"live setup probe"| TB
```

### One run, step by step

1. The UI ensures a conversation exists for the current workspace and starts `RunWorker` on a background thread.
2. `Service.start_run` computes the workspace scope, ensures the correct Hermes gateway is up with the right generated config and MCP policy, and submits `POST /v1/runs` with the selected model and provider.
3. Hermes streams events over SSE. Agent Desk normalizes them (`normalize_hermes_event`) into shared `RunEvent` records and stores them.
4. When Hermes needs approval, it emits `approval.request` with a `prompt_id` and `execution_generation`. Agent Desk stores an `ApprovalRequest` and opens a dialog. Your choice is posted back to Hermes as `{request_id: prompt_id, execution_generation, choice}`.
5. On completion, Agent Desk settles the run (stream terminal event or polling fallback), stores the answer, then reads the fresh Hermes session transcript to extract Bridge results: preview diffs, applied patches, build checks and outputs. Results become `ChangeRef` and `ArtifactRef` records.
6. The UI rebuilds the conversation, timeline, changes, artifacts, and inspector from the store.

### Profile homes

Each workspace is a real Hermes data root at `homes/<workspace>/` — deliberately **not** under `profiles/`, because Hermes would treat that as a named profile of a parent data root. To keep startup fast and leave the shared Hermes install untouched, each home links `tools` and `runtime` to `~/.hermes/*` and gets a small local copy of Hermes PM install state (`facts.json`, `inputs/`, `bootstrap/default.json`) with `environments` and `pm-runtime` linked. All Hermes data (config, `.env`, sessions, memory, skills, cron) lives only in that home.

## Requirements

- Linux desktop with Python 3.11+ (built and tested with Python 3.14).
- Hermes installed at `~/.hermes` with `~/.local/bin/hermes` (v1.0.7 tested).
- Tim's MCP Bridge installed at `~/.local/bin/tim-mcp-bridge` for Coding.
- At least one model backend:
  - **Temu Borg gateway** at `http://127.0.0.1:8080/v1` (default in the live test setup).
  - **LM Studio** at `http://127.0.0.1:1234/v1`, or **Ollama** at `http://127.0.0.1:11434/v1`.
  - **OpenAI API** key.
- Python packages: `PySide6`, `httpx`, `PyYAML`. Dev extras: `pytest`, `pytest-qt`.

Hermes and Tim's Bridge are external dependencies. This repository does not bundle them.

## Install

### 1. App environment

```bash
git clone https://github.com/tbwcheatwood-hue/agent-desk.git
cd agent-desk
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

### 2. Run

```bash
./bin/agent-desk
```

Options:

```bash
./bin/agent-desk --version
./bin/agent-desk --help
./bin/agent-desk --workspace coding
./bin/agent-desk --home /tmp/agent-desk-try --no-autostart
```

### 3. Launcher and desktop shortcut

```bash
./install-linux.sh
```

This per-user installer does not use `sudo`. It creates:

- `~/.local/bin/agent-desk` — symlink to `bin/agent-desk`
- `~/.local/share/applications/agent-desk.desktop` — application menu entry
- `~/Desktop/agent-desk.desktop` — desktop shortcut when a Desktop folder exists (executable, and marked trusted with `gio` when supported)

Then run `agent-desk` from a terminal, or click **Agent Desk** in your app menu or desktop. Make sure `~/.local/bin` is on your `PATH`.

## First use

1. Open **Setup & live checks**. Every status comes from a real call:
   - **Hermes runtime**: Runs API on the workspace's port (submit, events, status, stop), plus a Jobs API feature check.
   - **Model provider**: models endpoint; use **Run full check (real model reply)** to send an actual completion.
   - **Tim's MCP Bridge** (Coding): handshake, tool count, real read of the project README, and in read-only modes a deliberately denied write that must fail with `READ_ONLY`.
2. Pick a provider and model in the top bar. Choices are independent per workspace.
3. In Coding:
   - Press **Choose folder…** and pick one project folder, or **Use demo project** to create a disposable zero-dependency Node.js habit tracker under the app data folder.
   - Tick the named checks that Build may run (for the demo: `test`).
   - Choose **Ask**, **Plan**, or **Build**.
4. Send a message. Use **■ Stop run** to cancel.
5. In Build, review each approval dialog and choose an action. Then read the result in **Changes** and **Artifacts**.
6. Use **Memory**, **Skills**, **Schedules**, and **Context handoff** from the left rail.

## Providers and credentials

| Provider | Endpoint | Credential |
| --- | --- | --- |
| Temu Borg gateway | `http://127.0.0.1:8080/v1` | `BORG_GATEWAY_KEY` env var, or `gateway_api_key` in the TOML file at `settings.lm_swarm_config` (default lookup: repo sibling `lm-swarm.toml`, then `~/JAWBS/lm-swarm.toml`) |
| LM Studio | `http://127.0.0.1:1234/v1` | None (loopback) |
| Ollama | `http://127.0.0.1:11434/v1` | None (loopback) |
| OpenAI API | `https://api.openai.com/v1` | `OPENAI_API_KEY` env var, OpenAI key entered per workspace in Setup, or `OPENAI_API_KEY` in that workspace's profile `.env` |

OpenAI keys entered in **Setup → Keys and providers** stay in memory for the app session by default. If you tick "Remember in profile .env", the key is written only to that workspace's profile `.env` with mode 0600. Agent Desk never puts keys in `settings.json`, SQLite, timelines, or logs.

No silent cloud fallback: selecting OpenAI is the only way requests go to OpenAI.

## Workspace boundaries

| Boundary | Personal | Coding |
| --- | --- | --- |
| Hermes home | `homes/personal` | `homes/coding` |
| Gateway | `127.0.0.1:8650` | `127.0.0.1:8651` |
| Hermes toolsets | `todo` only | `todo`, `tim-bridge` |
| Repository | None stored or mounted | One approved project folder |
| Bridge MCP server | Not configured | `BRIDGE_WORKSPACE` = approved project root |
| Bridge trust | n/a | `untrusted` in Build (every call gated); Bridge read-only in Ask/Plan |
| History | Personal conversations only | Coding conversations only |
| Memory | Personal `MEMORY.md` | Coding `MEMORY.md` (+ shared Personal entries only when sharing is enabled) |
| Credentials | Personal `.env` | Coding `.env` (keys entered separately) |
| Skills | Installed to both profiles, but tool access still comes from the current scope | Same |

Project validation rejects the home directory, `/`, `/home`, the user's parent directory, files that are not folders, and `.git` directories. Empty projects are allowed but have no checks and no tools until a project with tools is approved.

### Bridge write scope

- `BRIDGE_WORKSPACE` is the approved project itself, never its parent.
- `BRIDGE_WRITE_ALLOW` is `.` (required for `build_run(project=".")`) plus each non-protected top-level entry of that project.
- The sandbox mounts only that project read-write.
- `ide_write_file` is excluded from Hermes's MCP tool list.
- Git commit, push, tag, deploy, and publish are not exposed as tools.
- Ask/Plan: only read tools plus `ide_patch_preview`, `build_plan`, `build_adapters`; Bridge starts with `BRIDGE_READ_ONLY=true`.
- Build: adds `ide_patch_apply`, `ide_patch_undo`, and `build_run`. `WorkspaceScope.writes_enabled` is true only in Build with an approved project **and** at least one approved named check.
- Build checks are limited to ticked check names discovered for the project, and run inside Tim's Bridge bubblewrap sandbox (network disabled, host secrets filtered).

## Coding modes and approvals

| Mode | Read / search / git status | `ide_patch_preview`, plans, adapters | Apply patch / undo / `build_run` | Bridge read-only |
| --- | --- | --- | --- | --- |
| **Ask** | Yes | Yes | No | Yes |
| **Plan** | Yes | Yes | No | Yes |
| **Build** | Yes | Yes (MCP calls still need approval) | Yes (each call needs approval; checks limited to approved names) | No |

Build workflow requested from Hermes by run instructions:

1. Inspect relevant files first.
2. Call `ide_patch_preview`; review the returned diff.
3. Call `ide_patch_apply` with the returned `patch_id`.
4. Run approved checks through `build_run(project=".", operation="<approved check>")`.
5. If a check fails, diagnose and fix the cause; never weaken tests or hide errors.
6. Report files changed, each check with outcome and exit code, artifacts produced or read, and anything unverified.

The approval dialog shows the exact tool and arguments. Approval scope is per request (or the choice Hermes offers for session/always). Closing the dialog sends Deny.

## Memory, skills, schedules, handoff

- **Memory**: pending entries are never written to Hermes. Approval writes `memories/MEMORY.md` in that profile. Rejected or forgotten entries are removed from the file. Sharing is a global switch plus a per-entry `shared` flag on Personal entries. A Markdown index is written to `exports/MEMORY.md`.
- **Skills**: saved in SQLite as drafts, installed as `SKILL.md` into both Hermes profiles, and verified with a real provider completion against a prompt fixture (required substrings and optional regex). A skill cannot add tools or bypass mode, write scope, or approvals.
- **Schedules**: Hermes Jobs API jobs with local delivery. The dialog shows job state, schedule, next run, last status, repeat count, and `hermes cron runs <id>` history. Example schedules: `in 15m` (one-shot), `every 2h`, `daily at 09:00`.
- **Context handoff**: only the reviewed brief is inserted as a user message into a new conversation in the other workspace. Raw source messages, tool outputs, credentials, and repo files are not copied. You can turn off approved memory in the dialog.

## Command-line options

```text
agent-desk [--home PATH] [--workspace {personal,coding}] [--no-autostart] [--version]
```

- `--home PATH` sets the data root (same as `AGENT_DESK_HOME`).
- `--workspace coding` opens Coding first.
- `--no-autostart` skips startup live checks until you press **Refresh live checks**.
- `AGENT_DESK_AUTOSTART=0` has the same effect for scripted use.
- `AGENT_DESK_PYTHON` overrides the Python used by `bin/agent-desk`.
- `AGENT_DESK_HERMES_RUNTIME_HOME` overrides the Hermes install borrowed by each profile home (default `~/.hermes`).

## Data layout

Default root: `~/.local/share/agent-desk/` (or `$AGENT_DESK_HOME`).

```text
~/.local/share/agent-desk/
├── settings.json          non-secret settings (no API keys)
├── desk.sqlite3           conversations, messages, runs, events, approvals,
│                          artifacts, changes, memory, skills, handoffs, schedule log
├── homes/
│   ├── personal/          real Hermes data root for Personal
│   │   ├── config.yaml    generated by Agent Desk (0600)
│   │   ├── .env           optional remembered key (0600)
│   │   ├── memories/MEMORY.md
│   │   ├── skills/<slug>/SKILL.md
│   │   ├── sessions/, cron/, logs/
│   │   ├── gateway.pid, gateway.out
│   │   └── tools, runtime, installs/...  borrowed from ~/.hermes
│   └── coding/            separate Hermes data root for Coding
├── bridge/<workspace>/    per-call Bridge state and logs
├── projects/              demo project
└── exports/               memory index and exported artifacts
```

Generated config and `.env` files use mode 0600. The shared Hermes launcher under `~/.hermes` is never rewritten by Agent Desk.

## Code map

```text
agent-desk/
├── bin/agent-desk                 launcher (venv python -m agent_desk.app)
├── install-linux.sh               per-user launcher, menu entry, desktop shortcut
├── packaging/agent-desk.desktop.in
├── assets/agent-desk.svg
├── pyproject.toml
├── docs/screenshots/
├── src/agent_desk/
│   ├── contracts.py               WorkspaceScope, ProviderRoute, SessionRef, ToolCapability,
│   │                              RunEvent, ApprovalRequest, ArtifactRef, ChangeRef,
│   │                              MemoryEntry, SkillEntry, ScheduleEntry, Handoff
│   ├── paths.py                   AppPaths, Settings, profile home runtime borrowing, env files
│   ├── store.py                   SQLite schema and CRUD
│   ├── providers.py               provider routes, live checks, chat, key handling
│   ├── bridge.py                  stdio MCP client, Bridge env/write allowlist, probe
│   ├── workspace.py               project validation/detection, Node demo, tool capability map
│   ├── hermes.py                  Runs/Jobs/Sessions client, SSE, event normalization, gateway manager
│   ├── service.py                 run execution, approvals, stop, extraction, memory,
│   │                              skills, schedules, handoff
│   ├── app.py                     QApplication entry point and CLI
│   └── ui/
│       ├── theme.py               ink-slate palette, copper active, cool green verified, QSS
│       ├── widgets.py             logo, badges, message bubbles, empty state, background worker
│       ├── dialogs.py             approval, setup/live checks, memory, skills, schedules, handoff
│       └── main_window.py         rail, top bar, tabs, inspector, composer, RunWorker, run lifecycle
└── tests/                         contracts, backend, fixture extraction, offscreen UI tests
```

Shared contracts are `WorkspaceScope`, `ProviderRoute`, `SessionRef`, `ToolCapability`, `RunEvent`, `ApprovalRequest`, and `ArtifactRef`, plus supporting records for changes, memory, skills, schedules, and handoffs.

## Verification matrix

Tested live on the build machine on 2026-12-20 with Hermes v1.0.7, live Borg `qwen/qwen4-35b-a3b`, and Tim's MCP Bridge, using an isolated test home.

| Area | Status | Evidence |
| --- | --- | --- |
| Personal live run through the real UI worker | **Live tested** | Sent "Reply with exactly: PERSONAL READY" through the MainWindow composer; `RunWorker` → Hermes → Borg returned `PERSONAL READY` (about 1.9 s warm, about 10–13 s cold). Message saved; final-answer artifact created. |
| Coding Build end-to-end on demo, clicked through the UI approval dialogs | **Live tested** | Latest run on a fresh isolated home (alternate localhost ports 8660/8661, so the installed app's gateways on 8650/8651 were untouched): clicked `Approve once` in all 7 real approval dialogs (`ide_list_files`, 3× `ide_read_file`, `ide_patch_preview`, `ide_patch_apply`, `build_run`). Patch applied to `src/habit.js`, check `test` exited 0 with 2 tests passing, change `applied`, one check artifact `verified=true`, diff and final answer unverified. Completed in about 45 s. An earlier direct-service run approved 8 calls because the model ran `build_run` once before the patch and again after it. |
| Coding Ask read-only | **Live tested** | Read source and test files through `mcp__tim_bridge__ide_read_file`, returned a correct answer, made no changes. This run used the earlier Python demo before the demo changed to Node.js. |
| Live setup checks | **Live tested** | Personal: Hermes API and provider LIVE. Coding: Hermes 8651, provider models LIVE, Bridge handshake with 33 tools and a real README read; in Ask mode a denied write was refused with `READ_ONLY`. In Build the probe reports `read-only=false, denied write refused (not tested)` because writes are enabled. |
| Stop run while an approval is pending | **Live tested** | In a fresh Coding Build conversation, the Stop button was clicked while an `ide_read_file` approval dialog was open. The stored approval changed to `denied` (decision `deny`), the Hermes run ended `cancelled`, the approval dialog closed, `README.md` was byte-identical before and after, and no changes were created. This re-test covers the pending-approval denial path. |
| Memory | **Live tested + unit tested** | Approving a Personal entry writes `personal/memories/MEMORY.md`; Coding stays empty while sharing is off and contains the entry when sharing is on; turning sharing off restores empty. Pending and rejected entries are not written. |
| Skills | **Live tested + unit tested** | Installed "Readiness Checker" to both homes; Verify via live Borg returned PASS in 1.8 s (`SKILL READY`), status `verified`. |
| Context handoff | **Live tested + unit tested** | Created a new Personal conversation from a Coding handoff containing only the reviewed brief. Unit test proves an earlier private source message and unchecked memory do not cross. |
| Schedules (Hermes cron) | **Live tested** | Job `1e9d82e4e9f1` in the live Personal profile (`in 2m`, one-shot, local delivery). Manual run completed (`last_status ok`, delivery `nothing sent`). The due run fired at 01:04:27; Hermes history shows two completed entries total (one manual, one due). Final state `completed`, repeat `1/1`, `next_run_at: null`. No repeated firing observed. |
| UI rendering | **Offscreen only** | MainWindow, Setup dialog, and tabs were rendered offscreen and captured in `docs/screenshots/`. Not viewed on a physical display. |
| Approval dialog with a live approval click | **Live tested (offscreen)** | Seven real approval dialogs were shown and answered with `Approve once` in the isolated Build run above; the Stop test also closed a live approval dialog through the Stop button. The dialog was rendered offscreen, not on a physical display. |
| Undo button / `ide_patch_undo` | **Not live tested** | Implemented through the Bridge tool and shown in Changes; no live undo run was performed. |
| Memory / Skills / Schedules / Handoff dialogs | **Not clicked through live** | Backend operations are live tested; these dialogs were structurally exercised in tests, not used end-to-end on screen. |
| OpenAI, LM Studio, Ollama live completions | **Not live tested** | Implemented with explicit selection and no fallback. OpenAI key storage (session vs profile `.env` 0600) is unit tested with a placeholder key; no real completion was run against these three providers. Ollama was not listening. |
| Automated tests | **Passing** | 19 passing tests: contract invariants, workspace isolation, project validation, mode/tool gating, per-workspace provider selection, key storage, memory files/sharing, skill install/verify/delete, handoff boundary, Hermes tool-result unwrapping, diff/check/artifact extraction (fixture client), and offscreen UI tests. |

Both live tests in this round used a fresh isolated test home and alternate localhost ports 8660/8661, because the installed app was open on the default ports 8650/8651. The installed app's gateways and data were not touched.

## Known limitations

- Hermes 1.0.7 often does not report `served_model` or `worker` on completed runs; the UI shows "not reported by Hermes" / "worker not reported" instead of guessing.
- New top-level files created outside the project's existing top-level entries may be refused by the Bridge write scope, because `BRIDGE_WRITE_ALLOW` is computed from the project's entries when the Bridge starts. Existing entries and nested files work.
- The separate-gateway design relies on Hermes's one-gateway-per-host check being tied to `HERMES_HOME`; a future Hermes release may change that.
- `.desktop` launching depends on a desktop session with a working Qt platform plugin. The tested paths are the launcher script and offscreen Qt.
- The screenshots were not viewed on a physical monitor.
- Agent Desk never commits, pushes, deploys, or publishes without your action. There is no auto-update mechanism.

## Testing

```bash
cd agent-desk
QT_QPA_PLATFORM=offscreen AGENT_DESK_AUTOSTART=0 PYTHONPATH=src .venv/bin/python -m pytest tests -q
```

Tests never call live services. Fixtures isolate `AGENT_DESK_HOME` and point `AGENT_DESK_HERMES_RUNTIME_HOME` at an empty folder. Two extraction/verification tests use a stub client or provider and are labelled as such in the matrix.

Compile check:

```bash
python -m compileall -q src tests
```

## Troubleshooting

**Hermes is not reachable at 127.0.0.1:8650 or :8651.**
Open **Setup & live checks** and run live checks for that workspace, or press **Restart runtime**. Check `~/.local/share/agent-desk/homes/<workspace>/gateway.out`.

**Provider check fails.**
Run the provider locally (Borg gateway, LM Studio, or Ollama) or set the OpenAI key. Agent Desk does not fall back to another provider. For Borg, set `BORG_GATEWAY_KEY` or make sure the TOML file contains `[auth] gateway_api_key`.

**Bridge check fails.**
Confirm `~/.local/bin/tim-mcp-bridge` exists and works, approve one project folder, and make sure the project has at least one detected check in Build before enabling writes. Read the check detail in Setup.

**Build approvals keep appearing.**
That is intended: the Bridge runs with `trust: untrusted` in Build. Choose **Approve once**, **Allow for this session**, or **Always allow this tool**.

**A run fails with "Hermes runtime is not ready".**
Check the detail on the failure bubble and run Setup live checks. The runtime start can take a few seconds on first launch.

**Desktop shortcut does nothing.**
Run `./bin/agent-desk` from a terminal to see errors. On GNOME, right-click the desktop file and choose **Allow Launching** if it is not trusted. Make sure `~/.local/bin` is on `PATH`.

## Uninstall

```bash
rm -f ~/.local/bin/agent-desk
rm -f ~/.local/share/applications/agent-desk.desktop
rm -f ~/Desktop/agent-desk.desktop
rm -rf ~/.local/share/agent-desk
```

This removes the launchers and Agent Desk data (conversations, memories, skills, schedules, generated Hermes profiles). It does not remove Hermes, Tim's Bridge, or your projects.

## License

MIT License. See [LICENSE](LICENSE).

Copyright (c) 2026 MothMan.
