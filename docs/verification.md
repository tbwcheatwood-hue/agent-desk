# Live verification

Agent Desk separates offline automated tests from live checks against the installed services. Offline tests mock network and model calls. A live check is only recorded after a real command or UI action succeeds. Never mark an area live tested from code inspection or a mock.

## Safety rules

- Use a temporary Agent Desk home for every live test. Do not reuse `~/.local/share/agent-desk`; real conversations, memories, and Hermes homes live there.
- Close the installed Agent Desk app before starting live runs. Agent Desk binds Hermes gateways on `127.0.0.1:8650` (Personal) and `127.0.0.1:8651` (Coding). Two instances cannot own those ports.
- Never touch projects you care about. Use **Use demo project** (a disposable Node.js demo under the temporary home) for Coding runs.
- The Bridge undo test in `scripts/live_verify.py` also uses a disposable demo project under `/tmp`. It does not read your default home or projects.
- Do not ask Agent Desk to commit, push, deploy, or publish.
- Provider checks can consume a small amount of provider capacity. Run them only for providers you select explicitly. There is no silent fallback.

## Automated live checks

`scripts/live_verify.py` runs opt-in live checks with honest `PASS`, `FAIL`, and `SKIP` results. With no arguments it skips everything. It never touches the default Agent Desk home.

```bash
cd agent-desk
# Real Bridge preview, apply, and undo on a temp demo project:
PYTHONPATH=src .venv/bin/python scripts/live_verify.py --bridge ~/.local/bin/tim-mcp-bridge

# Provider checks only when you explicitly choose the provider:
PYTHONPATH=src .venv/bin/python scripts/live_verify.py --provider lmstudio
PYTHONPATH=src .venv/bin/python scripts/live_verify.py --provider borg --lm-swarm-config ~/JAWBS/lm-swarm.toml
OPENAI_API_KEY=sk-... PYTHONPATH=src .venv/bin/python scripts/live_verify.py --provider openai --model gpt-4o-mini
PYTHONPATH=src .venv/bin/python scripts/live_verify.py --provider ollama
```

Result meanings:

- **PASS**: the real service answered and the check did what it claimed.
- **FAIL**: the real service was reachable/configured but the live action failed.
- **SKIP**: the service, launcher, or credential is absent. The script does not guess or fake a pass.

The script exits non-zero only when a check returns `FAIL`.

### Recorded live evidence — 2026-12-20

Command:

```bash
PYTHONPATH=src .venv/bin/python scripts/live_verify.py --bridge ~/.local/bin/tim-mcp-bridge
```

Result:

```text
PASS  bridge:preview/apply/undo: preview, apply, and undo restored src/habit.js byte-for-byte (patch patch-1797753199-74dd66c1)
Summary: 1 PASS, 0 FAIL, 0 SKIP
```

Environment: Tim's MCP Bridge `1.0.0`, disposable Node.js demo project under `/tmp`, `BRIDGE_READ_ONLY=false`, `BRIDGE_ALLOWED_OPERATIONS=test`. The script staged one patch, applied it, confirmed `src/habit.js` changed, then started a fresh Bridge process and called `ide_patch_undo`, which restored the file byte-for-byte. This is the same restart/session boundary used by Agent Desk's Undo action.

## Manual UI checklist

Use a fresh temporary home and keep the installed app closed:

```bash
cd agent-desk
tmp="$(mktemp -d /tmp/agent-desk-live.XXXXXX)"
./bin/agent-desk --home "$tmp" --no-autostart
```

Run `ss -ltn` first to confirm nothing else owns ports `8650` and `8651`. The original 2026-12-20 live UI runs used alternate ports `8660` and `8661` so the installed app's gateways were not disturbed.

For each row, record the date, command or clicks, and the real result. Do not mark an area live tested if your environment lacks the service or credential.

| Area | Steps | Expected evidence | Status to record |
| --- | --- | --- | --- |
| Personal live run | Open Personal, pick provider/model, send `Reply with exactly: PERSONAL READY`, wait. | Reply contains `PERSONAL READY`; message saved; final-answer artifact appears. | Date + reply + latency if reported |
| Coding Build end to end | Open Setup → Coding and project, click **Use demo project**, tick `test`, choose Build. Send a request to fix the failing test. Approve each real dialog. | Seven or more approval dialogs (`ide_list_files`, reads, preview, apply, `build_run`), file changes, check exits 0 with 2 passing tests, check artifact is **VERIFIED**. | Count of approvals + exit code + files |
| Coding Ask read-only | Switch Coding to Ask with the demo project. Ask for a source summary. | Real read tools run; no writes; no changes created. | Date + tools seen |
| Live setup checks | Open **Setup & live checks** for both workspaces. Run live checks and one full provider check. | Hermes, provider, and Bridge status reflect real calls. Coding Ask probe denies a write with `READ_ONLY`; Build probe states writes enabled. | Badge states + details |
| Stop while approval pending | Start a Coding Build run, wait for an approval dialog, click **■ Stop run**. | Dialog closes, approval is stored as denied, run ends `cancelled`, no files change. | Run status + approval status |
| Memory | Personal → Memory: create, approve, reject, share toggle. | Approved entries appear in `homes/personal/memories/MEMORY.md`; Coding respects sharing; rejected/pending entries are not written. | File checks |
| Skills | Personal → Skills: create a skill, install, click **Test real example**. | `SKILL.md` installed in both homes; real model reply matches fixture; status `verified`. | Reply text + status |
| Context handoff | Coding conversation → Context handoff → create Personal handoff. | New Personal conversation contains only the reviewed brief, not private source messages or unchecked memory. | Conversation IDs |
| Schedules | Personal → Schedules: create a one-shot `in 2m` job, run once manually, wait for due time. | Hermes job completes; manual and due runs appear in history; repeat count ends `1/1`; no repeated firing. | Job id + timestamps |
| All tool dialogs | Open Memory, Skills, Schedules, Context handoff, Approvals & permissions, What's new, Shortcuts. Use their main controls. | Each dialog renders and closes without errors; actions reflect real service results. | Dialog names + date |
| Bridge undo UI | In Coding Build, apply a patch through a run, then use Changes → Undo patch. | Confirmation appears; Bridge undo succeeds; change status becomes `undone`; timeline/artifact show undo result; file restored. | Patch id + restored files |
| OpenAI / LM Studio / Ollama completions | Run `scripts/live_verify.py --provider NAME` for each provider you have available. | Real `/models` and tiny real completion pass; badge/test result shows served model. | Provider + result |
| Diagnostics | Setup → About or diagnostics action: export report and copy summary. | Report file written under temp home exports; no API keys or tokens appear. | Path + redaction check |
| Update check | Setup → About → Check for updates, with network available. | Shows latest GitHub release or an honest error/skip; does not install anything. | Result text |
| Run recovery | Start a run, then simulate a crash (for example kill the app process while a run/approval is pending) and reopen with the same temp home. | Timeline shows recovery event; pending approval denied; interrupted run marked `unknown` unless Hermes reports a final status; last user message returns to the composer. | Previous/final status + retry text |
| Packaging smoke | Build `.deb` and AppImage per [development.md](development.md#linux-packaging), then run `scripts/smoke_package.sh dist`. | `.deb` contents validated; AppImage extracts and runs `--version`; offscreen startup stays alive for 5 seconds. | Artifact sizes + smoke output |

## Current evidence and gaps

As of 0.2.0:

- **Live tested in an isolated home on 2026-12-20:** Personal run, Coding Build with all approval clicks, Coding Ask, live setup checks, Stop while approval pending, Memory, Skills, Context handoff, Schedules, and the approval dialog (all offscreen). See the matrix in [development.md](development.md#verification-matrix).
- **Live tested via script on 2026-12-20:** Bridge preview/apply/undo (`scripts/live_verify.py --bridge`), including undo from a fresh Bridge process.
- **Not live tested:** real completions on OpenAI, LM Studio, and Ollama (no live keys/services were used); clicking through every non-Setup tool dialog end to end on a physical display; the Changes tab Undo button inside a full Hermes run; update check against a real published release; full crash-recovery run against a real interrupted Hermes run. These remain marked honestly in the matrix until a real run is recorded.
- **Packaged artifacts:** `.deb` and AppImage built and passed `scripts/smoke_package.sh dist` locally on 2026-12-20. The CI packaging job is configured to repeat these checks on Ubuntu 24.04; it had not been observed on GitHub at the time of this record. The AppImage bundles a standalone Python runtime and dependencies; it does not use the local `.venv`.
- **Offscreen only:** UI and screenshots were rendered offscreen, not viewed on a physical monitor.
