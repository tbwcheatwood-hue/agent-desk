"""Real detached OS subprocess tests for ``python -m agent_desk.supervisor``."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from agent_desk.contracts import CODING, ChangeRef
from agent_desk.paths import AppPaths
from agent_desk.service import Service
from agent_desk.worktrees import git_head_commit


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _init_git_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=path, check=True)
    (path / "src").mkdir()
    (path / "src" / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return git_head_commit(path)


def _pid_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        reaped, _status = os.waitpid(pid, os.WNOHANG)
        if reaped == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_until(predicate: Any, timeout: float = 10.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class _SupervisorFixtureState:
    def __init__(self, remote_run_id: str, session_id: str, patch_id: str, base_sha: str, new_text: str):
        self.remote_run_id = remote_run_id
        self.session_id = session_id
        self.patch_id = patch_id
        self.base_sha = base_sha
        self.new_text = new_text
        self.lock = threading.Lock()
        self.write_approved = threading.Event()
        self.approval_calls: list[dict[str, Any]] = []
        self.status = "waiting_for_approval"
        self.pending_controls: list[dict[str, Any]] = [
            {
                "kind": "approval",
                "prompt_id": "p-read-1",
                "execution_generation": 1,
                "tool": "ide_read_file",
                "command": json.dumps({"path": "src/app.py"}),
                "description": "Read src/app.py",
                "choices": ["once", "deny"],
            },
            {
                "kind": "approval",
                "prompt_id": "p-write-1",
                "execution_generation": 1,
                "tool": "ide_patch_apply",
                "command": json.dumps({"patch_id": patch_id, "approve": True}),
                "description": "Apply previewed patch",
                "choices": ["once", "deny"],
            },
        ]
        self.messages: list[dict[str, Any]] = [
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call-prev-1",
                        "function": {"name": "ide_patch_preview", "arguments": json.dumps({"changes": [{"path": "src/app.py"}]})},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call-prev-1",
                "content": json.dumps(
                    {
                        "ok": True,
                        "patch_id": patch_id,
                        "unified_diff": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n",
                        "files": [{"path": "src/app.py", "base_sha256": base_sha}],
                    }
                ),
            },
        ]

    def resolve_control(self, prompt_id: str, choice: str) -> None:
        with self.lock:
            self.approval_calls.append({"prompt_id": prompt_id, "choice": choice})
            self.pending_controls = [c for c in self.pending_controls if c["prompt_id"] != prompt_id]
            if prompt_id == "p-write-1" and choice == "once":
                self.status = "running"
                self.messages.extend(
                    [
                        {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call-apply-1",
                                    "function": {
                                        "name": "ide_patch_apply",
                                        "arguments": json.dumps({"patch_id": self.patch_id, "approve": True}),
                                    },
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_call_id": "call-apply-1",
                            "content": json.dumps({"ok": True, "patch_id": self.patch_id, "status": "applied", "files": ["src/app.py"]}),
                        },
                        {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call-check-1",
                                    "function": {"name": "build_run", "arguments": json.dumps({"operation": "test"})},
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_call_id": "call-check-1",
                            "content": json.dumps(
                                {
                                    "ok": True,
                                    "operation": "test",
                                    "outcome": "passed",
                                    "exit_code": 0,
                                    "run_id": "bridge-sup-1",
                                    "stdout": "1 passed",
                                    "stderr": "",
                                    "duration_ms": 42.0,
                                    "sandbox": {"backend": "bwrap", "available": True, "isolated": True, "network": "disabled"},
                                }
                            ),
                        },
                    ]
                )
                self.write_approved.set()


def _start_hermes_fixture(state: _SupervisorFixtureState) -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _write_sse(self, seq: int, payload: dict[str, Any]) -> None:
            body = {**payload, "seq": seq}
            frame = f"id: {seq}\ndata: {json.dumps(body)}\n\n".encode("utf-8")
            self.wfile.write(frame)
            self.wfile.flush()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/v1/capabilities":
                self._send_json(
                    200,
                    {
                        "platform": "hermes-agent",
                        "features": {
                            "run_submission": True,
                            "run_events_sse": True,
                            "run_status": True,
                            "run_stop": True,
                            "run_approval_response": True,
                            "runs_idempotency": {"supported": True, "durable": True},
                        },
                        "endpoints": {
                            "runs": {"method": "POST", "path": "/v1/runs"},
                            "run_status": {"method": "GET", "path": "/v1/runs/{run_id}"},
                            "run_events": {"method": "GET", "path": "/v1/runs/{run_id}/events"},
                            "run_approval": {"method": "POST", "path": "/v1/runs/{run_id}/approval"},
                            "run_stop": {"method": "POST", "path": "/v1/runs/{run_id}/stop"},
                        },
                    },
                )
                return
            if parsed.path == f"/v1/runs/{state.remote_run_id}":
                with state.lock:
                    payload = {
                        "run_id": state.remote_run_id,
                        "status": state.status,
                        "execution_generation": 1,
                        "pending_controls": list(state.pending_controls),
                    }
                self._send_json(200, payload)
                return
            if parsed.path == f"/api/sessions/{state.session_id}/messages":
                with state.lock:
                    msgs = list(state.messages)
                self._send_json(200, {"data": msgs})
                return
            if parsed.path == f"/v1/runs/{state.remote_run_id}/events":
                qs = parse_qs(parsed.query)
                raw_last = self.headers.get("Last-Event-ID") or (qs.get("last_seq") or ["-1"])[0]
                last_seq = int(raw_last)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                events: list[tuple[int, dict[str, Any]]] = [
                    (
                        1,
                        {
                            "event": "approval.request",
                            "prompt_id": "p-read-1",
                            "execution_generation": 1,
                            "tool": "ide_read_file",
                            "command": json.dumps({"path": "src/app.py"}),
                            "description": "Read src/app.py",
                            "choices": ["once", "deny"],
                        },
                    ),
                    (
                        2,
                        {
                            "event": "approval.request",
                            "prompt_id": "p-write-1",
                            "execution_generation": 1,
                            "tool": "ide_patch_apply",
                            "command": json.dumps({"patch_id": state.patch_id, "approve": True}),
                            "description": "Apply previewed patch",
                            "choices": ["once", "deny"],
                        },
                    ),
                ]
                for seq, ev in events:
                    if seq > last_seq:
                        self._write_sse(seq, ev)
                if not state.write_approved.wait(timeout=15.0):
                    return
                with state.lock:
                    state.status = "completed"
                for seq, ev in [
                    (
                        3,
                        {
                            "event": "tool.completed",
                            "tool": "ide_patch_apply",
                            "tool_call_id": "call-apply-1",
                            "patch_id": state.patch_id,
                            "preview": "Patch applied",
                        },
                    ),
                    (
                        4,
                        {
                            "event": "tool.completed",
                            "tool": "build_run",
                            "tool_call_id": "call-check-1",
                            "operation": "test",
                            "preview": "Check passed",
                        },
                    ),
                    (5, {"event": "run.completed", "output": "Patch applied and test passed.", "model": "qwen-local"}),
                ]:
                    if seq > last_seq:
                        self._write_sse(seq, ev)
                return
            self._send_json(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if parsed.path == f"/v1/runs/{state.remote_run_id}/approval":
                pid = str(body.get("request_id") or "")
                choice = str(body.get("choice") or "")
                state.resolve_control(pid, choice)
                self._send_json(200, {"ok": True, "request_id": pid, "choice": choice})
                return
            self._send_json(404, {"error": {"message": "not found"}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, int(server.server_address[1])


def test_detached_supervisor_subprocess_handoff_and_lease_recovery(tmp_path, monkeypatch):
    home = tmp_path / "desk-home"
    runtime = tmp_path / "empty-runtime"
    runtime.mkdir()
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    orig_bytes = (repo / "src" / "app.py").read_bytes()
    base_sha = _sha256(orig_bytes)
    patch_id = "patch-sup-1"
    state = _SupervisorFixtureState("run_remote_sup", "desk-coding-sup", patch_id, base_sha, "value = 2\n")
    server, port = _start_hermes_fixture(state)
    pid = 0
    try:
        monkeypatch.setenv("AGENT_DESK_HOME", str(home))
        monkeypatch.setenv("AGENT_DESK_HERMES_RUNTIME_HOME", str(runtime))
        monkeypatch.setenv("AGENT_DESK_CODING_PORT", str(port))
        monkeypatch.setenv("AGENT_DESK_PERSONAL_PORT", str(port + 1))

        svc = Service(AppPaths(home))
        svc.approve_project(CODING, str(repo))
        svc.set_mode(CODING, "build")
        svc.set_enabled_checks(CODING, ["test"])
        conv = svc.store.create_conversation(CODING, state.session_id, "Supervisor subprocess run")
        wt = svc.ensure_worktree_for_session(conv.session_id, run_id="deskrun-sup-1")
        assert wt is not None
        scope = svc.scope(CODING, session_id=conv.session_id)
        snapshot = svc._build_scope_snapshot(scope, "borg", "qwen-local", wt=wt)
        local_run_id = "deskrun-sup-1"
        svc.store.create_run_intent(
            run_id=local_run_id,
            conversation_id=conv.session_id,
            workspace=CODING,
            submission_key="sub-sup-1",
            status="waiting_for_approval",
            requested_model="qwen-local",
            requested_provider="borg",
            mode="build",
            project_root=wt.worktree_path,
            scope_snapshot=snapshot,
            prompt="Update value to 2 and run test",
            submit_payload={"input": "Update value to 2 and run test"},
            pre_message_count=0,
            worktree_id=wt.id,
        )
        svc.store.update_run(local_run_id, remote_run_id=state.remote_run_id, execution_generation=1)
        svc.store.add_change(
            ChangeRef(
                id=f"change-{patch_id}",
                workspace=CODING,
                session_id=conv.session_id,
                run_id=local_run_id,
                patch_id=patch_id,
                diff="--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n",
                files=["src/app.py"],
                status="proposed",
                meta={"expected_base_hashes": {"src/app.py": base_sha}, "worktree_root": wt.worktree_path},
            )
        )
        svc.create_read_grant(CODING, local_run_id, conv.session_id, ["src/"], ttl_seconds=600)

        # Simulate active UI holding the workspace lease, then hand off to detached supervisor.
        ui_token = "ui-token-1"
        assert svc.store.acquire_run_owner(CODING, local_run_id, ui_token, os.getpid()) is True
        handoff = svc.handoff_to_supervisor(CODING, local_run_id)
        assert handoff["ok"] is True
        pid = int(handoff["pid"])
        assert pid != os.getpid()
        assert os.getsid(pid) == pid

        # Departing UI releasing its old token must NOT clear the transferred lease.
        svc.store.release_run_owner(CODING, ui_token)
        assert svc.store.get_run_owner(CODING) is not None

        pid_file = svc.paths.supervisor_dir / f"{CODING}.pid"
        assert _wait_until(lambda: pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(pid), timeout=8.0)

        # Wait for detached supervisor to auto-approve read grant and pause on write approval.
        assert _wait_until(lambda: any(c["prompt_id"] == "p-read-1" for c in state.approval_calls), timeout=8.0)
        write_aid = f"{local_run_id}:p-write-1"
        assert _wait_until(lambda: svc.store.get_approval(write_aid) is not None, timeout=8.0)

        # Second concurrent supervisor for the same workspace must exit 1 with workspace_already_owned.
        src_root = str(Path(__file__).resolve().parents[1] / "src")
        dup_env = {**os.environ, "AGENT_DESK_HOME": str(home), "PYTHONPATH": src_root}
        dup = subprocess.run(
            [sys.executable, "-m", "agent_desk.supervisor", "--home", str(home), "--workspace", CODING, "--run-id", local_run_id],
            env=dup_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert dup.returncode == 1
        assert json.loads(dup.stdout)["reason"] == "workspace_already_owned"

        # Write approval stays paused (never auto-approved by supervisor).
        write_req = svc.store.get_approval(write_aid)
        assert write_req is not None and write_req.status == "pending"
        assert not any(c["prompt_id"] == "p-write-1" for c in state.approval_calls)

        # Reopen fresh Service pointing at the same SQLite DB and approve the write once.
        reopened = Service(AppPaths(home))
        reopened.decide_approval(write_aid, "once")

        # Detached supervisor finishes streaming, persists result, releases lease, and exits.
        assert _wait_until(lambda: not _pid_exists(pid), timeout=10.0)
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass

        log_path = reopened.paths.supervisor_dir / f"{CODING}-{local_run_id}.log"
        log_text = log_path.read_text(encoding="utf-8")
        assert "Traceback" not in log_text
        outcome = json.loads(log_text.strip().splitlines()[-1])
        assert outcome["ok"] is True and outcome["status"] == "completed"

        final_run = reopened.store.get_run(local_run_id)
        assert final_run is not None and final_run["status"] == "completed"
        assert reopened.store.get_run_owner(CODING) is None
        assert not pid_file.exists()

        # Exactly one record per action; canonical checkout untouched.
        approvals = reopened.store.list_approvals(run_id=local_run_id)
        assert {a.request_id for a in approvals} == {"p-read-1", "p-write-1"}
        assert len(approvals) == 2
        assert reopened.store.get_approval(write_aid).execution_state == "executed"  # type: ignore[union-attr]
        assistant_msgs = [m for m in reopened.messages(conv.session_id) if m["role"] == "assistant"]
        assert len(assistant_msgs) == 1
        changes = reopened.changes(CODING, conv.session_id)
        assert len(changes) == 1 and changes[0]["status"] == "applied"
        checks = [a for a in reopened.artifacts(CODING, conv.session_id) if a["kind"] == "check_result"]
        assert len(checks) == 1 and checks[0]["verified"] is True
        assert (repo / "src" / "app.py").read_bytes() == orig_bytes
    finally:
        if pid and _pid_exists(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        server.shutdown()
        server.server_close()


def test_acquire_run_owner_reclaims_dead_pid_but_blocks_live_pid(desk):
    conv = desk.new_conversation(CODING, "Lease test")
    desk.store.create_run_intent(
        run_id="r-lease-1",
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="sub-lease-1",
        status="running",
        requested_model="m",
        requested_provider="borg",
    )
    # Use a PID known to be absent (spawn and reap a trivial process).
    dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_proc.wait(timeout=5)
    assert desk.store.acquire_run_owner(CODING, "r-lease-1", "tok-dead", dead_proc.pid) is True
    assert desk.store.acquire_run_owner(CODING, "r-lease-1", "tok-new", os.getpid()) is True
    assert desk.store.get_run_owner(CODING)["owner_token"] == "tok-new"

    # Release the live current-process lease before acquiring with the sleeper process.
    desk.store.release_run_owner(CODING, "tok-new")
    # Spawn a real live sleeper holding the lease; a different token must be rejected.
    live_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        assert desk.store.acquire_run_owner(CODING, "r-lease-1", "tok-live", live_proc.pid) is True
        assert desk.store.acquire_run_owner(CODING, "r-lease-1", "tok-intruder", os.getpid()) is False
        assert desk.store.get_run_owner(CODING)["owner_token"] == "tok-live"
    finally:
        live_proc.terminate()
        live_proc.wait(timeout=5)
    # Once the live holder exits, a new owner can reclaim cleanly.
    assert desk.store.acquire_run_owner(CODING, "r-lease-1", "tok-after-exit", os.getpid()) is True
