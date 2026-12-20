# Architecture

Agent Desk is a PySide6 desktop shell over a local service layer. That service layer drives the installed Hermes runtime, a selected model provider, Tim's MCP Bridge, and a SQLite store. This document covers the system shape, the run lifecycle, and the boundaries that are enforced in configuration.

## System diagram

```mermaid
flowchart LR
    subgraph UI["PySide6 desktop UI"]
        MW["MainWindow<br/>shell, rail, tabs, inspector, composer"]
        CTRL["Controllers<br/>run/approvals, providers,<br/>exports, handoff"]
        DLG["Dialogs<br/>approval, setup, memory,<br/>skills, schedules, handoff,<br/>permissions, release notes"]
        RW["RunWorker thread<br/>events, deltas, approvals"]
    end

    subgraph CORE["Agent Desk core"]
        SVC["Service<br/>scope, runs, approvals,<br/>extraction, memory, skills,<br/>schedules, handoff"]
        STORE[("SQLite store<br/>conversations, runs, events,<br/>approvals, tool permissions,<br/>artifacts, changes")]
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
    MW --> CTRL
    CTRL --> SVC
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

## One run, step by step

1. The UI ensures a conversation exists for the current workspace and starts `RunWorker` on a background thread.
2. `Service.start_run` computes the workspace scope, ensures the correct Hermes gateway is up with the right generated config and MCP policy, and submits `POST /v1/runs` with the selected model and provider.
3. Hermes streams events over SSE. Agent Desk normalizes them (`normalize_hermes_event`) into shared `RunEvent` records and stores them.
4. When Hermes needs approval, it emits `approval.request` with a `prompt_id` and `execution_generation`. Agent Desk stores an `ApprovalRequest`. If a matching saved local permission exists (same workspace and tool, plus session for session grants), Agent Desk sends a one-time approval automatically and records the decision. Otherwise it opens a dialog. For **Allow for this session** and **Always allow this tool**, Agent Desk records a local revocable grant and sends a one-time `once` approval to Hermes, so the grant can be reviewed and revoked in Agent Desk. All choices still post `{request_id: prompt_id, execution_generation, choice}` back to Hermes.
5. On completion, Agent Desk settles the run (stream terminal event or polling fallback), stores the answer, then reads the fresh Hermes session transcript to extract Bridge results: preview diffs, applied patches, build checks and outputs. Results become `ChangeRef` and `ArtifactRef` records.
6. Manual Bridge undo adds a timeline event and an undo-result artifact, and updates the change to `undone` after the Bridge confirms it.
7. The UI rebuilds the conversation, timeline, changes, artifacts, and inspector from the store.

## Recovery after crash, close, or lost connection

On startup, Agent Desk checks stored runs that are still active in each workspace. If Hermes reports a terminal status, the local run is updated to match. If Hermes is unreachable or still reports a non-terminal state, the run is marked `unknown` with a clear error, pending approvals for it are denied locally, an event is written to the timeline, and the last user message is restored to the composer for retry. Recovery does not start gateways or call a model by itself.

## Profile homes

Each workspace is a real Hermes data root at `homes/<workspace>/` — deliberately **not** under `profiles/`, because Hermes would treat that as a named profile of a parent data root. To keep startup fast and leave the shared Hermes install untouched, each home links `tools` and `runtime` to `~/.hermes/*` and gets a small local copy of Hermes PM install state (`facts.json`, `inputs/`, `bootstrap/default.json`) with `environments` and `pm-runtime` linked. All Hermes data (config, `.env`, sessions, memory, skills, cron) lives only in that home.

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

The approval dialog shows the exact tool and arguments. **Approve once** is the default per-request scope. **Allow for this session** and **Always allow this tool** create local grants stored in SQLite and can be revoked in **Approvals & permissions**; Agent Desk sends Hermes a one-time approval for those choices so the local grant remains the source of truth. Closing the dialog sends Deny. Approval history is stored with decisions and can be exported as Markdown.

## Conversations, review, diagnostics, and updates

- **Conversations:** search matches titles and message content. Rename, archive/unarchive, delete, and Markdown export are available from the conversation rail. Deleting a conversation removes its messages, runs, events, artifacts, changes, approvals, and session-scoped permissions. The rail shows all conversations, including archived ones when **Archived** is enabled.
- **Old-activity cleanup:** Setup can remove events, artifacts, and changes older than a chosen age while keeping conversations, messages, memory, skills, and schedules.
- **Coding review:** Changes splits unified diffs by file and displays old/new line numbers. Check artifacts offer **Ask Hermes to re-run check** only when that check is approved in the current Build scope; the action prefills the composer and still goes through Hermes and approval.
- **Diagnostics:** Setup writes a redacted Markdown report under `exports/diagnostics/` with app/Python/platform info, workspace/provider configuration (no secret values), recent failures, and counts. It can also copy an environment summary.
- **Providers:** the top bar can test the selected provider with a real completion and refresh its model list. Selected routes still never fall back to another provider.
- **Updates and release notes:** after a version change, a What's new dialog shows the bundled release notes; Setup has an optional **Check for updates** action that reads the latest GitHub Release and never installs anything.
- **Accessibility:** primary controls have accessible names, focus styling, and shortcuts (`Ctrl+N`, `Ctrl+F`, `Ctrl+1`–`4`, `F1`).

## Memory, skills, schedules, handoff

- **Memory**: pending entries are never written to Hermes. Approval writes `memories/MEMORY.md` in that profile. Rejected or forgotten entries are removed from the file. Sharing is a global switch plus a per-entry `shared` flag on Personal entries. A Markdown index is written to `exports/MEMORY.md`.
- **Skills**: saved in SQLite as drafts, installed as `SKILL.md` into both Hermes profiles, and verified with a real provider completion against a prompt fixture (required substrings and optional regex). A skill cannot add tools or bypass mode, write scope, or approvals.
- **Schedules**: Hermes Jobs API jobs with local delivery. The dialog shows job state, schedule, next run, last status, repeat count, and `hermes cron runs <id>` history. Example schedules: `in 15m` (one-shot), `every 2h`, `daily at 09:00`.
- **Context handoff**: only the reviewed brief is inserted as a user message into a new conversation in the other workspace. Raw source messages, tool outputs, credentials, and repo files are not copied. You can turn off approved memory in the dialog.

## Data layout

Default root: `~/.local/share/agent-desk/` (or `$AGENT_DESK_HOME`).

```text
~/.local/share/agent-desk/
├── settings.json          non-secret settings (no API keys)
├── agent_desk.db          conversations, messages, runs, events, approvals,
│                          tool permissions, artifacts, changes, memory, skills,
│                          handoffs, schedule log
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
└── exports/               memory index, exported artifacts, conversation markdown,
                           diagnostics reports, approval-history exports
```

Generated config and `.env` files use mode 0600. The shared Hermes launcher under `~/.hermes` is never rewritten by Agent Desk.
