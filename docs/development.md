# Development and testing

## Requirements

- Linux desktop with Python 3.11+ (built and tested with Python 3.14).
- Hermes installed at `~/.hermes` with `~/.local/bin/hermes` (v1.0.7 tested).
- Tim's MCP Bridge installed at `~/.local/bin/tim-mcp-bridge` for Coding.
- At least one model backend: Temu Borg gateway, LM Studio, Ollama, or an OpenAI API key. See [providers.md](providers.md).
- Python packages: `PySide6`, `httpx`, `PyYAML`. Dev extras: `pytest`, `pytest-qt`, `ruff`, `mypy`.

Hermes and Tim's Bridge are external dependencies. This repository does not bundle them.

## Local setup

```bash
git clone https://github.com/tbwcheatwood-hue/agent-desk.git
cd agent-desk
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
./bin/agent-desk
```

`./bin/agent-desk` uses `$AGENT_DESK_PYTHON` or `.venv/bin/python` and sets `PYTHONPATH=src`. The console entry point `agent-desk = agent_desk.app:main` is also installed by pip.

Install per-user launchers and a desktop shortcut without `sudo`:

```bash
./install-linux.sh
```

The script is idempotent and creates:

- `~/.local/bin/agent-desk` — symlink to `bin/agent-desk`
- `~/.local/share/applications/agent-desk.desktop` — application menu entry
- `~/Desktop/agent-desk.desktop` — desktop shortcut when a Desktop folder exists (executable, and marked trusted with `gio` when supported)

## Command-line options and environment

```text
agent-desk [--home PATH] [--workspace {personal,coding}] [--no-autostart] [--version]
```

- `--home PATH` sets the data root (same as `AGENT_DESK_HOME`).
- `--workspace coding` opens Coding first.
- `--no-autostart` skips startup live checks until you press **Refresh live checks**.
- `AGENT_DESK_AUTOSTART=0` has the same effect for scripted use.
- `AGENT_DESK_PYTHON` overrides the Python used by `bin/agent-desk`.
- `AGENT_DESK_HERMES_RUNTIME_HOME` overrides the Hermes install borrowed by each profile home (default `~/.hermes`).
- `BORG_GATEWAY_KEY` supplies the Borg gateway key.

## Code map

Agent Desk keeps compatibility facades at the original import paths while the implementation is split into focused modules:

```text
agent-desk/
├── bin/agent-desk                 launcher (venv python -m agent_desk.app)
├── install-linux.sh               per-user launcher, menu entry, desktop shortcut
├── packaging/                     desktop template, AppRun, .deb and AppImage build scripts
├── assets/agent-desk.svg
├── pyproject.toml                 metadata, dev extras, ruff/mypy/pytest config
├── .github/workflows/ci.yml       lint, format check, type check, headless tests
├── docs/                          architecture, providers, development, troubleshooting, screenshots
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
│   ├── service.py                 compatibility facade re-exporting Service and helpers
│   ├── services/                  domain modules: runs, conversations, changes/artifacts,
│   │                              setup checks, memory, skills, schedules, handoff
│   ├── app.py                     QApplication entry point and CLI
│   └── ui/
│       ├── theme.py               ink-slate palette, copper active, cool green verified, QSS
│       ├── widgets.py             logo, badges, message bubbles, empty state, background worker
│       ├── dialogs/               per-dialog modules; ui/dialogs.py facade re-exports all dialogs
│       ├── views/                 conversation, timeline, changes, artifacts, inspector panels
│       └── main_window.py         window shell, layout, navigation, RunWorker, run lifecycle
└── tests/                         contracts, backend, store, providers, hermes, bridge,
                                   workspace, fixture extraction, and offscreen UI tests
```

Shared contracts are `WorkspaceScope`, `ProviderRoute`, `SessionRef`, `ToolCapability`, `RunEvent`, `ApprovalRequest`, and `ArtifactRef`, plus supporting records for changes, memory, skills, schedules, and handoffs.

## Testing and checks

Run the offline, headless test suite:

```bash
cd agent-desk
QT_QPA_PLATFORM=offscreen AGENT_DESK_AUTOSTART=0 PYTHONPATH=src .venv/bin/python -m pytest tests -q
```

Tests never call live services. Fixtures isolate `AGENT_DESK_HOME` and point `AGENT_DESK_HERMES_RUNTIME_HOME` at an empty folder. Stubs replace network and model calls; tests that use a stub client or provider are labelled in the matrix below.

Compile, lint, format, and type checks:

```bash
python -m compileall -q src tests
ruff check .
ruff format --check .
mypy src
```

CI runs `ruff check .`, `ruff format --check .`, `mypy src`, and the full headless pytest suite with `QT_QPA_PLATFORM=offscreen` on Python 3.12 for pushes and pull requests. See [.github/workflows/ci.yml](../.github/workflows/ci.yml).

## Linux packaging

Both packaging scripts are idempotent and write only under `dist/`:

- **Debian package**: `packaging/build-deb.sh` uses `dpkg-deb` to build `dist/agent-desk_<version>_<arch>.deb`. It installs source under `/opt/agent-desk`, adds an `/usr/bin/agent-desk` wrapper, the desktop entry, icon, docs, and depends on distro packages for Python 3, PySide6, httpx, PyYAML, and Qt runtime libraries.
- **AppImage recipe**: `packaging/build-appimage.sh` stages `dist/AgentDesk.AppDir` with the app, the local `.venv`, `packaging/AppRun`, desktop entry, and icon. If `appimagetool` is on `PATH` (or `APPIMAGETOOL` is set), it builds `dist/agent-desk-<version>-<arch>.AppImage`; otherwise it leaves the AppDir ready and explains how to finish. Build on the oldest distro you target, because the staged environment uses the local Python interpreter.

Neither script was run as part of the live verification matrix; both pass `bash -n`.

## Screenshot assets

`docs/screenshots/*.webp` were converted from the original 1480x940 (Setup 940x880) offscreen PNG captures at WebP quality 86. Total size dropped from 1,359,613 bytes (1.36 MB) to 586,756 bytes (0.56 MB), 56.8% smaller. Image dimensions are unchanged. See [screenshots.md](screenshots.md).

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
| Automated tests | **Passing** | 19 tests passed at the time of the live run (contracts, backend, fixture extraction, offscreen UI). The suite was expanded afterward with dedicated Hermes, provider, store, Bridge, workspace, and UI flow tests; run `pytest` for the current count. |

Both live tests in this round used a fresh isolated test home and alternate localhost ports 8660/8661, because the installed app was open on the default ports 8650/8651. The installed app's gateways and data were not touched.

## Known limitations

- Hermes 1.0.7 often does not report `served_model` or `worker` on completed runs; the UI shows "not reported by Hermes" / "worker not reported" instead of guessing.
- New top-level files created outside the project's existing top-level entries may be refused by the Bridge write scope, because `BRIDGE_WRITE_ALLOW` is computed from the project's entries when the Bridge starts. Existing entries and nested files work.
- The separate-gateway design relies on Hermes's one-gateway-per-host check being tied to `HERMES_HOME`; a future Hermes release may change that.
- `.desktop` launching depends on a desktop session with a working Qt platform plugin. The tested paths are the launcher script and offscreen Qt.
- The screenshots were not viewed on a physical monitor.
- Agent Desk never commits, pushes, deploys, or publishes without your action. There is no auto-update mechanism.
