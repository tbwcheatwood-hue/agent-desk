#!/usr/bin/env bash
# Smoke-test packaged Linux artifacts under dist/ without touching the user's home.
# Usage: scripts/smoke_package.sh [--appimage-only | --deb-only] [dist-dir]
set -euo pipefail

MODE="both"
DIST_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --appimage-only)
      MODE="appimage"
      shift
      ;;
    --deb-only)
      MODE="deb"
      shift
      ;;
    -h|--help)
      sed -n '2,3p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    --)
      shift
      if [[ $# -gt 0 && -z "$DIST_ARG" ]]; then
        DIST_ARG="$1"
        shift
      fi
      ;;
    -*)
      echo "smoke_package: unknown flag: $1 (use --appimage-only, --deb-only, or --help)" >&2
      exit 2
      ;;
    *)
      if [[ -n "$DIST_ARG" ]]; then
        echo "smoke_package: unexpected extra argument: $1" >&2
        exit 2
      fi
      DIST_ARG="$1"
      shift
      ;;
  esac
done

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
DIST="$(cd "${DIST_ARG:-$ROOT_DIR/dist}" && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/agent-desk-package-smoke.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

shopt -s nullglob

check_deb() {
  local DEBS=("$DIST"/agent-desk_*.deb)
  if [[ ${#DEBS[@]} -eq 0 ]]; then
    echo "smoke_package: no .deb found under $DIST" >&2
    exit 1
  fi
  local DEB="${DEBS[0]}"

  echo "Checking Debian package: $DEB"
  dpkg-deb --info "$DEB" >/dev/null
  local CONTENTS
  CONTENTS="$(dpkg-deb --contents "$DEB")"
  grep -q '/opt/agent-desk/src/agent_desk/app.py' <<<"$CONTENTS"
  grep -q '/usr/bin/agent-desk' <<<"$CONTENTS"
  dpkg-deb -x "$DEB" "$TMP/deb"
  test -x "$TMP/deb/usr/bin/agent-desk"
  test -f "$TMP/deb/usr/share/applications/agent-desk.desktop"
  if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$TMP/deb/usr/share/applications/agent-desk.desktop"
  fi
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import httpx, yaml' >/dev/null 2>&1; then
    PYTHONPATH="$TMP/deb/opt/agent-desk/src" python3 -m agent_desk.app --version
  else
    echo "Skipping extracted .deb runtime check (system Python lacks httpx/PyYAML)."
  fi
}

check_appimage() {
  local APPIMAGES=("$DIST"/agent-desk-*.AppImage)
  if [[ ${#APPIMAGES[@]} -eq 0 ]]; then
    echo "smoke_package: no AppImage found under $DIST" >&2
    exit 1
  fi
  local APPIMAGE="${APPIMAGES[0]}"

  echo "Checking AppImage: $APPIMAGE"
  chmod +x "$APPIMAGE"
  (
    cd "$TMP"
    "$APPIMAGE" --appimage-extract >/dev/null
  )
  test -x "$TMP/squashfs-root/AppRun"
  "$TMP/squashfs-root/AppRun" --version
  local SMOKE_HOME="$TMP/home"
  mkdir -p "$SMOKE_HOME"
  set +e
  PYTHONPATH= AGENT_DESK_HOME="$SMOKE_HOME" AGENT_DESK_AUTOSTART=0 QT_QPA_PLATFORM=offscreen timeout 5 \
    "$TMP/squashfs-root/AppRun" --home "$SMOKE_HOME" --no-autostart >"$TMP/appimage-startup.log" 2>&1
  local CODE=$?
  set -e
  if [[ "$CODE" -ne 124 ]]; then
    echo "smoke_package: AppRun offscreen startup exited with $CODE (expected timeout 124)" >&2
    tail -20 "$TMP/appimage-startup.log" >&2 || true
    exit 1
  fi
  if grep -qE 'Traceback \(most recent call last\)|ModuleNotFoundError:|ImportError:' "$TMP/appimage-startup.log"; then
    echo "smoke_package: AppRun offscreen startup log contains a Python traceback or import error" >&2
    tail -40 "$TMP/appimage-startup.log" >&2 || true
    exit 1
  fi

  local BUNDLED_PY
  BUNDLED_PY="$(find "$TMP/squashfs-root/usr/python/bin" -maxdepth 1 \( -type f -o -type l \) -name 'python3.*' ! -name '*-config' 2>/dev/null | sort | head -n 1)"
  if [[ -z "$BUNDLED_PY" || ! -x "$BUNDLED_PY" ]]; then
    echo "smoke_package: bundled Python runtime missing under squashfs-root/usr/python/bin" >&2
    exit 1
  fi
  local SUP_HOME="$TMP/sup-home"
  local SUP_RUNTIME="$TMP/sup-runtime"
  mkdir -p "$SUP_HOME" "$SUP_RUNTIME"
  env -i \
    PATH=/usr/bin:/bin \
    HOME="$TMP" \
    LANG=C.UTF-8 \
    PYTHONNOUSERSITE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$TMP/squashfs-root/usr/lib/python-packages" \
    AGENT_DESK_HOME="$SUP_HOME" \
    AGENT_DESK_HERMES_RUNTIME_HOME="$SUP_RUNTIME" \
    EXPECTED_PKG_ROOT="$TMP/squashfs-root/usr/lib/python-packages" \
    "$BUNDLED_PY" - <<'PY'
import json, os, signal, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import agent_desk
from agent_desk.contracts import CODING
from agent_desk.paths import AppPaths
from agent_desk.service import Service

expected_root = Path(os.environ["EXPECTED_PKG_ROOT"]).resolve()
pkg_path = Path(agent_desk.__file__).resolve()
assert pkg_path.is_relative_to(expected_root), f"Expected bundled package under {expected_root}, got {pkg_path}"

home = Path(os.environ["AGENT_DESK_HOME"])
remote_run_id = "run_appimage_sup"
session_id = "desk-coding-appimage-sup"
local_run_id = "deskrun-appimage-sup"
lock = threading.Lock()
approved = threading.Event()
status = {"value": "waiting_for_approval"}
pending = [{
    "kind": "approval",
    "prompt_id": "p-write-1",
    "execution_generation": 1,
    "tool": "ide_patch_apply",
    "command": json.dumps({"patch_id": "patch-ai-1", "approve": True}),
    "description": "Apply patch",
    "choices": ["once", "deny"],
}]

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return
    def _send_json(self, code, payload):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/v1/capabilities":
            self._send_json(200, {
                "platform": "hermes-agent",
                "features": {
                    "run_submission": True, "run_events_sse": True, "run_status": True,
                    "run_stop": True, "run_approval_response": True,
                    "runs_idempotency": {"supported": True, "durable": True},
                },
                "endpoints": {
                    "runs": {"method": "POST", "path": "/v1/runs"},
                    "run_status": {"method": "GET", "path": "/v1/runs/{run_id}"},
                    "run_events": {"method": "GET", "path": "/v1/runs/{run_id}/events"},
                    "run_approval": {"method": "POST", "path": "/v1/runs/{run_id}/approval"},
                    "run_stop": {"method": "POST", "path": "/v1/runs/{run_id}/stop"},
                },
            })
        elif parsed.path == f"/v1/runs/{remote_run_id}":
            with lock:
                self._send_json(200, {
                    "run_id": remote_run_id, "status": status["value"],
                    "execution_generation": 1, "pending_controls": list(pending),
                })
        elif parsed.path == f"/api/sessions/{session_id}/messages":
            self._send_json(200, {"data": []})
        elif parsed.path == f"/v1/runs/{remote_run_id}/events":
            qs = parse_qs(parsed.query)
            last_seq = int(self.headers.get("Last-Event-ID") or (qs.get("last_seq") or ["-1"])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if last_seq < 1:
                frame = {"seq": 1, "event": "approval.request", "prompt_id": "p-write-1",
                         "execution_generation": 1, "tool": "ide_patch_apply",
                         "command": json.dumps({"patch_id": "patch-ai-1", "approve": True}),
                         "description": "Apply patch", "choices": ["once", "deny"]}
                self.wfile.write(f"id: 1\ndata: {json.dumps(frame)}\n\n".encode("utf-8"))
                self.wfile.flush()
            if not approved.wait(timeout=15.0):
                return
            with lock:
                status["value"] = "completed"
            if last_seq < 2:
                frame = {"seq": 2, "event": "run.completed", "output": "AppImage supervisor finished.", "model": "fixture"}
                self.wfile.write(f"id: 2\ndata: {json.dumps(frame)}\n\n".encode("utf-8"))
                self.wfile.flush()
        else:
            self._send_json(404, {"error": {"message": "not found"}})
    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == f"/v1/runs/{remote_run_id}/approval":
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            with lock:
                pending.clear()
                status["value"] = "running"
                approved.set()
            self._send_json(200, {"ok": True, "choice": body.get("choice")})
        else:
            self._send_json(404, {"error": {"message": "not found"}})

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
port = int(server.server_address[1])
os.environ["AGENT_DESK_CODING_PORT"] = str(port)
os.environ["AGENT_DESK_PERSONAL_PORT"] = str(port + 1)

pid = 0
try:
    svc = Service(AppPaths(home))
    svc.store.create_conversation(CODING, session_id, "AppImage supervisor smoke")
    svc.store.create_run_intent(
        run_id=local_run_id, conversation_id=session_id, workspace=CODING,
        submission_key="sub-ai-1", status="waiting_for_approval",
        requested_model="fixture", requested_provider="borg", mode="build",
        scope_snapshot={"workspace": CODING, "mode": "build", "provider": "borg", "model": "fixture"},
        prompt="Smoke detached supervisor", submit_payload={"input": "Smoke detached supervisor"},
    )
    svc.store.update_run(local_run_id, remote_run_id=remote_run_id, execution_generation=1)
    assert svc.store.acquire_run_owner(CODING, local_run_id, "ui-tok", os.getpid())
    handoff = svc.handoff_to_supervisor(CODING, local_run_id)
    assert handoff["ok"] is True, handoff
    pid = int(handoff["pid"])
    assert pid != os.getpid() and os.getsid(pid) == pid
    svc.store.release_run_owner(CODING, "ui-tok")

    write_aid = f"{local_run_id}:p-write-1"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and svc.store.get_approval(write_aid) is None:
        time.sleep(0.05)
    req = svc.store.get_approval(write_aid)
    assert req is not None and req.status == "pending", f"Expected pending write approval, got {req}"

    fresh = Service(AppPaths(home))
    fresh.decide_approval(write_aid, "once")

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            reaped, _ = os.waitpid(pid, os.WNOHANG)
            if reaped == pid:
                break
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
            time.sleep(0.05)
        except ProcessLookupError:
            break
    else:
        raise AssertionError(f"Bundled supervisor PID {pid} did not exit in time")

    log_path = fresh.paths.supervisor_dir / f"{CODING}-{local_run_id}.log"
    log_text = log_path.read_text(encoding="utf-8")
    assert "Traceback" not in log_text, log_text
    outcome = json.loads(log_text.strip().splitlines()[-1])
    assert outcome["ok"] is True and outcome["status"] == "completed", outcome
    assert fresh.store.get_run(local_run_id)["status"] == "completed"
    assert fresh.store.get_run_owner(CODING) is None
    assert not (fresh.paths.supervisor_dir / f"{CODING}.pid").exists()
    print("AppImage detached supervisor smoke: OK")
finally:
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    server.shutdown()
    server.server_close()
PY
}

case "$MODE" in
  appimage) check_appimage ;;
  deb) check_deb ;;
  both)
    check_deb
    check_appimage
    ;;
esac

echo "smoke_package: OK ($MODE)"
