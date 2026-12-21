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
├── packaging/                     desktop template, AppRun, requirements-appimage.txt, .deb and AppImage build scripts
├── scripts/                       live_verify.py (opt-in live checks), smoke_package.sh (--appimage-only / --deb-only)
├── assets/agent-desk.svg
├── pyproject.toml                 metadata, dev extras, ruff/mypy/pytest config
├── CHANGELOG.md                   release history
├── .github/workflows/ci.yml       verify + package-appimage (ubuntu-24.04) + package-deb (debian:trixie)
├── .github/workflows/release.yml  tag release: verify, both packages, checksums, GitHub Release
├── docs/                          architecture, providers, development, verification, troubleshooting, screenshots
├── src/agent_desk/
│   ├── contracts.py               WorkspaceScope, ProviderRoute, SessionRef, ToolCapability,
│   │                              RunEvent, ApprovalRequest, ArtifactRef, ChangeRef, WorktreeRef,
│   │                              ReadGrant, HermesCapabilities, ScheduleReceipt, MemoryEntry,
│   │                              SkillEntry, ScheduleEntry, Handoff
│   ├── paths.py                   AppPaths, Settings, profile home runtime borrowing, env files
│   ├── store.py                   SQLite schema, intent ledger, receipts, hidden sessions, grants, CRUD
│   ├── providers.py               provider routes, strict Local-only policy, live checks, chat, redaction
│   ├── bridge.py                  stdio MCP client, Bridge env/write allowlist, sandbox probe
│   ├── workspace.py               project validation/detection, Node demo, tool capability map
│   ├── worktrees.py               disposable Git worktrees, snapshots, base-hash verification, patch export
│   ├── hermes.py                  Runs/Jobs/Sessions client, capabilities, SSE replay, event normalization, gateway manager
│   ├── supervisor.py              detached single-owner RunSupervisor for UI-less run continuation
│   ├── service.py                 compatibility facade re-exporting Service and helpers
│   ├── services/                  domain modules: common, context, runs, approvals, artifacts,
│   │                              conversations, extraction, runtime, setup, diagnostics, memory,
│   │                              skills, schedules, handoff, workspaces
│   ├── updates.py                 GitHub Releases update check (no auto-install)
│   ├── release_notes.py           bundled release notes for What's new
│   ├── app.py                     QApplication entry point and CLI
│   └── ui/
│       ├── theme.py               ink-slate palette, copper active, cool green verified, QSS
│       ├── widgets.py             logo, badges with non-color prefixes, bubbles, empty state, workers
│       ├── controllers/           run lifecycle/approvals, provider selection, artifact export, handoff
│       ├── dialogs/               setup, approval, memory, skills, schedules/inbox, handoff,
│       │                          permissions/audit, route_inspector, release notes/shortcuts
│       ├── views/                 run_deck (4-stage cockpit), conversation, timeline, changes
│       │                          (file-by-file diff), artifacts, inspector panels
│       └── main_window.py         window shell, multi-workspace run slots, walk-away close, navigation
└── tests/                         contracts, backend, store, providers, hermes, bridge, workspace,
                                   recovery, permissions, updates, 0.3 feature suites, offscreen UI tests,
                                   and test_release_gates_03.py (6 end-to-end release gates)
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

CI has three jobs on pushes and pull requests:

- **verify** (`ubuntu-24.04`): `ruff check .`, `ruff format --check .`, `mypy src`, and the full headless pytest suite with `QT_QPA_PLATFORM=offscreen` on Python 3.12 (shared Qt runtime libraries only).
- **package-appimage** (`ubuntu-24.04`, primary): installs ONLY shared Qt runtime libraries, `desktop-file-utils`, `curl`, and `uv` (no `python3-pyside6.qtwidgets`), downloads pinned `appimagetool` `1.9.0`, builds the self-contained AppImage from pinned Python 3.12.16 and `packaging/requirements-appimage.txt`, runs `./scripts/smoke_package.sh --appimage-only dist`, and uploads `agent-desk-appimage`.
- **package-deb** (`container: debian:trixie`): installs `python3-pyside6.qtwidgets`, `python3-httpx`, `python3-yaml`, `dpkg`, `desktop-file-utils`, and shared Qt runtime libraries, builds `./packaging/build-deb.sh`, installs `apt-get install -y ./dist/agent-desk_*.deb`, verifies `agent-desk --version` and offscreen startup (exit 124, no traceback), runs `./scripts/smoke_package.sh --deb-only dist`, and uploads `agent-desk-deb`.

The tag-triggered `.github/workflows/release.yml` runs the same `verify`, `package-appimage`, and `package-deb` jobs, and only after all three pass does the `release` job download both artifacts, generate `SHA256SUMS`, and publish with `gh release create`. See [.github/workflows/ci.yml](../.github/workflows/ci.yml) and [.github/workflows/release.yml](../.github/workflows/release.yml).

## Linux packaging

| Format | Status | Target distributions |
| --- | --- | --- |
| **Bundled AppImage** (`packaging/build-appimage.sh`) | Primary | **Ubuntu 24.04** and modern x86_64 glibc Linux desktops. Does not require distro PySide6 packages. |
| **Debian package `.deb`** (`packaging/build-deb.sh`) | Secondary (distro-dependent) | Verified **only** on distributions that ship `python3-pyside6.qtwidgets` and pass install + launch (CI uses **`debian:trixie`**). **Not Ubuntu 24.04** (use the AppImage on Ubuntu 24.04). |

Both packaging scripts are idempotent and write only under `dist/`:

- **AppImage**: `packaging/build-appimage.sh` downloads a pinned standalone Python runtime (`AGENT_DESK_PYTHON_SERIES`, default `3.12.16`, falling back to `AGENT_DESK_PYTHON_VERSION`) with `uv`, installs Agent Desk (`--no-deps`) plus pinned dependencies from `packaging/requirements-appimage.txt` into `usr/lib/python-packages`, and stages `dist/AgentDesk.AppDir` with `packaging/AppRun`. It does not copy the local `.venv` or depend on the host Python at runtime. `AppRun` selects the bundled runtime from `usr/python/bin`. Use `--stage-only` to stop before `appimagetool`; otherwise `appimagetool` must be on `PATH` (or `APPIMAGETOOL` must point to it). Set `AGENT_DESK_STANDALONE_PYTHON` to an unpacked standalone Python root, `AGENT_DESK_UV` to a `uv` binary, or `ARCH` for another architecture. `uv` is required in all cases to install dependencies.
- **Debian package**: `packaging/build-deb.sh` uses `dpkg-deb` to build `dist/agent-desk_<version>_<arch>.deb`. It installs source under `/opt/agent-desk`, adds an `/usr/bin/agent-desk` wrapper, desktop entry, icon, docs, changelog, and depends on distro packages for Python 3, PySide6 (`python3-pyside6.qtwidgets | python3-pyside6`), httpx, PyYAML, and Qt runtime libraries. It validates the generated desktop file when `desktop-file-validate` is available.

Local build and smoke commands:

```bash
APPIMAGETOOL=/path/to/appimagetool ./packaging/build-appimage.sh
./scripts/smoke_package.sh --appimage-only dist

./packaging/build-deb.sh
./scripts/smoke_package.sh --deb-only dist
```

`scripts/smoke_package.sh` accepts `--appimage-only`, `--deb-only`, or defaults to both. For `.deb` it checks metadata/contents, extracts, validates `.desktop`, and runs `--version` when system Python has `httpx`/`PyYAML`. For AppImage it extracts via `--appimage-extract`, runs `AppRun --version`, verifies offscreen startup stays alive for 5 seconds (exit 124), and checks the startup log for Python tracebacks or import errors.

Packaging evidence:
- In 0.2.0 (2026-12-20, Ubuntu, Python 3.14 host), `.deb` and self-contained AppImage built locally and passed `scripts/smoke_package.sh dist` (AppDir ~355 MB uncompressed, AppImage ~101 MB).
- In 0.3.0, `packaging/requirements-appimage.txt` was compiled with `uv 0.14.0` (`--python-version 3.12`, resolving against `cpython-3.12.16-linux-x86_64-gnu`), and the split `package-appimage` (`ubuntu-24.04`) / `package-deb` (`debian:trixie`) CI and release workflows were validated syntactically (`yaml.safe_load` and `bash -n`). These 0.3.0 GitHub Actions jobs have **not** been observed running on GitHub yet.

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
| Automated tests | **Run locally and CI-configured** | Covers contracts, backend, store, providers, Hermes, Bridge, workspace, recovery, conversations, diagnostics, permissions, updates, controllers, diff parsing, 0.3 feature suites (`test_run_lifecycle_03.py`, `test_approvals_worktrees_03.py`, `test_personal_inbox_03.py`, `test_route_inspector_03.py`, `test_run_deck_ui_03.py`), and `test_release_gates_03.py` (6 release gates via loopback HTTP/SSE fixture servers, disposable Git repos, and offscreen Qt). |
| 0.3 release gates (idempotent replay, restart recovery, stale worktree mutation, read-grant revocation & workspace isolation, durable inbox / verified remote delete, Route Inspector & strict Local-only redaction) | **Fixture/offscreen tested** | Exercised in `tests/test_release_gates_03.py` against local `ThreadingHTTPServer` loopback HTTP/SSE fixtures, real disposable Git repos, temp `AGENT_DESK_HOME`, and offscreen Qt widgets. Not yet live tested against an updated Hermes server or paid/external providers. |
| 0.3 split Linux CI packaging (`package-appimage` on `ubuntu-24.04`, `package-deb` on `debian:trixie`) | **CI-configured (not yet observed on GitHub)** | Workflows validated with `yaml.safe_load`; scripts validated with `bash -n`; `packaging/requirements-appimage.txt` generated with `uv pip compile --python-version 3.12`. Full CI runs have not been observed on GitHub yet. |

Both live tests in this round used a fresh isolated test home and alternate localhost ports 8660/8661, because the installed app was open on the default ports 8650/8651. The installed app's gateways and data were not touched.

## Known limitations

- Hermes 1.0.7 often does not report `served_model` or `worker` on completed runs; the UI shows "not reported by Hermes" / "worker not reported" instead of guessing.
- New top-level files created outside the project's existing top-level entries may be refused by the Bridge write scope, because `BRIDGE_WRITE_ALLOW` is computed from the project's entries when the Bridge starts. Existing entries and nested files work.
- The separate-gateway design relies on Hermes's one-gateway-per-host check being tied to `HERMES_HOME`; a future Hermes release may change that.
- `.desktop` launching depends on a desktop session with a working Qt platform plugin. The tested paths are the launcher script and offscreen Qt.
- The screenshots were not viewed on a physical monitor.
- The AppImage bundles a standalone Python runtime and PySide6-Essentials; build it on the oldest glibc distribution you target.
- Agent Desk never commits, pushes, deploys, or publishes without your action. The update check is optional and only reports a newer GitHub release; it does not download or install updates.
