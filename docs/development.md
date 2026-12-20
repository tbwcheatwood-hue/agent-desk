# Development and testing

## Requirements

- Linux desktop with Python 3.11+ (built and tested with Python 3.14).
- Hermes installed at `~/.hermes` with `~/.local/bin/hermes` (v1.0.7 tested).
- Tim's MCP Bridge installed at `~/.local/bin/tim-mcp-bridge` for Coding.
- At least one model backend: Temu Borg gateway, LM Studio, Ollama, or an OpenAI API key. See [providers.md](providers.md).
- Python packages: `PySide6`, `httpx`, `PyYAML`. Dev extras: `pytest`, `pytest-qt`, `ruff`, `mypy`.
- Packaging only: `uv` (downloads a standalone Python runtime and installs dependencies into the AppDir) and `appimagetool` (to finish the AppImage). `dpkg-deb` and `desktop-file-utils` are needed for the `.deb` build on Debian/Ubuntu.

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
├── packaging/                     desktop template, AppRun, .deb and self-contained AppImage build scripts
├── scripts/                       live_verify.py (opt-in live checks), smoke_package.sh
├── assets/agent-desk.svg
├── pyproject.toml                 metadata, dev extras, ruff/mypy/pytest config
├── CHANGELOG.md                   release history
├── .github/workflows/ci.yml       verify + Linux package build/smoke jobs
├── .github/workflows/release.yml  tag release: verify, build, checksums, GitHub Release
├── docs/                          architecture, providers, development, verification, troubleshooting, screenshots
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
│   ├── services/                  domain modules: runs, recovery, conversations, changes/artifacts,
│   │                              setup checks, diagnostics, memory, skills, schedules, handoff,
│   │                              tool permissions, updates
│   ├── updates.py                 GitHub Releases update check (no auto-install)
│   ├── release_notes.py           bundled release notes for What's new
│   ├── app.py                     QApplication entry point and CLI
│   └── ui/
│       ├── theme.py               ink-slate palette, copper active, cool green verified, QSS
│       ├── widgets.py             logo, badges, message bubbles, empty state, background worker,
│       │                          shared scroll/monospace helpers
│       ├── controllers/           run lifecycle/approvals, provider selection, artifact export, handoff
│       ├── dialogs/               compatibility package re-exporting all dialog modules
│       │                          (setup, approval, memory, skills, schedules, handoff,
│       │                          permissions/audit, release notes/shortcuts)
│       ├── views/                 conversation, timeline, changes (file-by-file diff), artifacts,
│       │                          inspector panels
│       └── main_window.py         window shell, layout, navigation, and controller wiring
└── tests/                         contracts, backend, store, providers, hermes, bridge,
                                   workspace, recovery, permissions, updates, and offscreen UI tests
```

Shared contracts are `WorkspaceScope`, `ProviderRoute`, `SessionRef`, `ToolCapability`, `RunEvent`, `ApprovalRequest`, and `ArtifactRef`, plus supporting records for changes, memory, skills, schedules, and handoffs.

## Testing and checks

Run the offline, headless test suite:

```bash
cd agent-desk
QT_QPA_PLATFORM=offscreen AGENT_DESK_AUTOSTART=0 PYTHONPATH=src .venv/bin/python -m pytest tests -q
```

Tests never call live services. Fixtures isolate `AGENT_DESK_HOME` and point `AGENT_DESK_HERMES_RUNTIME_HOME` at an empty folder. Stubs replace network and model calls; tests that use a stub client or provider are labelled in the matrix below.

Live checks are opt-in and separate from pytest. Use `scripts/live_verify.py` for real provider or Bridge checks and follow the safety checklist in [verification.md](verification.md).

Compile, lint, format, and type checks:

```bash
python -m compileall -q src tests
ruff check .
ruff format --check .
mypy src
```

CI has two jobs on pushes and pull requests:

- **verify**: `ruff check .`, `ruff format --check .`, `mypy src`, and the full headless pytest suite with `QT_QPA_PLATFORM=offscreen` on Python 3.12.
- **package**: builds the `.deb` and AppImage on Ubuntu 24.04, checks package contents, installs and smoke-tests the `.deb`, extracts the AppImage and checks `--version` plus offscreen startup, and uploads both artifacts.

The tag-triggered `.github/workflows/release.yml` repeats verification, builds both packages, runs the smoke test, generates `SHA256SUMS`, and publishes the files with `gh release create`. See [.github/workflows/ci.yml](../.github/workflows/ci.yml) and [.github/workflows/release.yml](../.github/workflows/release.yml).

## Linux packaging

Both packaging scripts are idempotent and write only under `dist/`:

- **Debian package**: `packaging/build-deb.sh` uses `dpkg-deb` to build `dist/agent-desk_<version>_<arch>.deb`. It installs source under `/opt/agent-desk`, adds an `/usr/bin/agent-desk` wrapper, desktop entry, icon, docs, changelog, and depends on distro packages for Python 3, PySide6, httpx, PyYAML, and Qt runtime libraries. It validates the generated desktop file when `desktop-file-validate` is available.
- **AppImage**: `packaging/build-appimage.sh` downloads a standalone Python runtime with `uv`, installs Agent Desk plus `PySide6-Essentials`, `httpx`, and `PyYAML` into `usr/lib/python-packages`, and stages `dist/AgentDesk.AppDir` with `packaging/AppRun`. It does not copy the local `.venv` or depend on the host Python at runtime. `AppRun` selects the bundled runtime from `usr/python/bin`. Use `--stage-only` to stop before `appimagetool`; otherwise `appimagetool` must be on `PATH` (or `APPIMAGETOOL` must point to it) or the script exits non-zero. Set `AGENT_DESK_STANDALONE_PYTHON` to an unpacked standalone Python root, `AGENT_DESK_UV` to a `uv` binary, or `ARCH` for another architecture. `uv` is required in all cases to install dependencies.

Local build and smoke commands:

```bash
./packaging/build-deb.sh
APPIMAGETOOL=/path/to/appimagetool ./packaging/build-appimage.sh
./scripts/smoke_package.sh dist
```

`scripts/smoke_package.sh` checks `.deb` metadata/contents and desktop validation, then extracts the AppImage, runs `AppRun --version`, and checks that an offscreen startup stays alive for 5 seconds with a temporary home.

Local verification on 2026-12-20 (Ubuntu, Python 3.14 host): `.deb` built and inspected; self-contained AppDir built (about 355 MB uncompressed, primarily bundled Python and PySide6); AppImage built (about 101 MB); `scripts/smoke_package.sh dist` passed, including AppImage offscreen startup. The GitHub Actions packaging and release jobs were added but not observed running on GitHub yet.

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
| Bridge undo (`ide_patch_preview` → `ide_patch_apply` → `ide_patch_undo`) | **Live tested via script** | `scripts/live_verify.py --bridge ~/.local/bin/tim-mcp-bridge` on 2026-12-20 in a disposable demo project under `/tmp`: Bridge 1.0.0 applied a one-line fix to `src/habit.js`, then a fresh Bridge process called `ide_patch_undo` and restored the file byte-for-byte. The full Hermes Changes-tab Undo button flow was not re-run live; its UI path is covered by headless tests. |
| Memory / Skills / Schedules / Handoff dialogs | **Not clicked through live** | Backend operations are live tested; these dialogs were structurally exercised in tests, not used end-to-end on screen. The new Approvals & permissions, release notes, and shortcut dialogs are also headless tested only. |
| Run recovery after crash or lost connection | **Unit/headless tested only** | Recovery logic uses stored active runs and stub/real Hermes clients in tests; a real interrupted Hermes run has not been live tested yet. See [verification.md](verification.md#manual-ui-checklist). |
| Conversation search/rename/archive/delete/export, old-activity cleanup | **Unit/headless tested only** | Covered by automated store/service/UI tests; not clicked through live. |
| Diagnostics export, permission grants/revoke/audit, provider test/refresh, shortcut/dialog flows | **Unit/headless tested only** | Covered by automated tests with stubs; no live provider completion was run for the top-bar Test action. |
| Update check and release notes | **Unit/headless tested only** | GitHub release lookup is mocked in tests; no real published release was checked yet. Nothing installs automatically. |
| OpenAI, LM Studio, Ollama live completions | **Not live tested** | Implemented with explicit selection and no fallback. OpenAI key storage (session vs profile `.env` 0600) is unit tested with a placeholder key; no real completion was run against these three providers. Ollama was not listening. Use `scripts/live_verify.py --provider NAME` when services and keys are available. |
| Automated tests | **Run locally and in CI** | The expanded suite covers contracts, backend, store, providers, Hermes, Bridge, workspace, fixture extraction, recovery, conversations, diagnostics, permissions, updates, controllers, diff parsing, and headless UI flows. Run `pytest` or CI for the current count. |

Both live tests in this round used a fresh isolated test home and alternate localhost ports 8660/8661, because the installed app was open on the default ports 8650/8651. The installed app's gateways and data were not touched.

## Known limitations

- Hermes 1.0.7 often does not report `served_model` or `worker` on completed runs; the UI shows "not reported by Hermes" / "worker not reported" instead of guessing.
- New top-level files created outside the project's existing top-level entries may be refused by the Bridge write scope, because `BRIDGE_WRITE_ALLOW` is computed from the project's entries when the Bridge starts. Existing entries and nested files work.
- The separate-gateway design relies on Hermes's one-gateway-per-host check being tied to `HERMES_HOME`; a future Hermes release may change that.
- `.desktop` launching depends on a desktop session with a working Qt platform plugin. The tested paths are the launcher script and offscreen Qt.
- The screenshots were not viewed on a physical monitor.
- The AppImage bundles a standalone Python runtime and PySide6-Essentials; build it on the oldest glibc distribution you target.
- Agent Desk never commits, pushes, deploys, or publishes without your action. The update check is optional and only reports a newer GitHub release; it does not download or install updates.
