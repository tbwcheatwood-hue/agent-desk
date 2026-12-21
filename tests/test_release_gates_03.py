"""End-to-end release gate regression suite for Agent Desk 0.3.0.

Exercises all six release gates against deterministic loopback HTTP/SSE
``ThreadingHTTPServer`` fixtures (bound to ``127.0.0.1:0``), real disposable
Git repositories, isolated ``AGENT_DESK_HOME`` directories, and offscreen Qt
widgets. No external network, paid provider, or real user home is touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import httpx
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from agent_desk import providers as providers_mod  # noqa: E402
from agent_desk.contracts import (  # noqa: E402
    CODING,
    PERSONAL,
    ApprovalRequest,
    ChangeRef,
    ServiceCheck,
)
from agent_desk.hermes import HermesClient, HermesError  # noqa: E402
from agent_desk.providers import NOT_REPORTED, LocalOnlyPolicyError  # noqa: E402
from agent_desk.service import Service  # noqa: E402
from agent_desk.services.schedules import COVERAGE_LIMIT_NOTE  # noqa: E402
from agent_desk.ui.dialogs.route_inspector import RouteInspectorDialog  # noqa: E402
from agent_desk.ui.dialogs.schedules import SchedulesDialog  # noqa: E402
from agent_desk.ui.main_window import MainWindow  # noqa: E402
from agent_desk.ui.theme import QSS  # noqa: E402
from agent_desk.worktrees import git_head_commit  # noqa: E402

TEST_API_KEY = "test-hermes-key-0123456789"


@pytest.fixture(scope="session", autouse=True)
def _qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(QSS)
    return app


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _init_git_repo(path: Path, *, app_text: str = "value = 1\n") -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "QA User"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "qa@localhost"], cwd=path, check=True)
    (path / "src").mkdir(exist_ok=True)
    (path / "src" / "app.py").write_text(app_text, encoding="utf-8")
    (path / "README.md").write_text("# Fixture Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return git_head_commit(path)


def _wrapped_tool_result(name: str, result: dict[str, Any]) -> str:
    return f'<untrusted_tool_result source="mcp__tim_bridge__{name}">{json.dumps({"result": json.dumps(result)})}</untrusted_tool_result>'


def _tool_call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "function": {
            "name": "tool_call",
            "arguments": json.dumps({"calls": [{"name": f"mcp__tim_bridge__{name}", "arguments": args}]}),
        },
    }


def _new_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Service:
    home = tmp_path / "desk-home"
    runtime = tmp_path / "empty-hermes-runtime"
    runtime.mkdir(exist_ok=True)
    monkeypatch.setenv("AGENT_DESK_HOME", str(home))
    monkeypatch.setenv("AGENT_DESK_HERMES_RUNTIME_HOME", str(runtime))
    return Service()


class _FakeSignal:
    def __init__(self) -> None:
        self.slots: list[Any] = []

    def connect(self, slot: Any) -> None:
        self.slots.append(slot)

    def emit(self, value: Any) -> None:
        for slot in list(self.slots):
            slot(value)


class _FakeThreadWorker(QObject):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.args = args
        self.event = _FakeSignal()
        self.delta = _FakeSignal()
        self.approval = _FakeSignal()
        self.done = _FakeSignal()
        self.failed = _FakeSignal()
        self.started = False

    def start(self) -> None:
        self.started = True

    def wait(self, _timeout: int) -> bool:
        return True


def _wait_for_dialog_workers(dlg: Any, timeout: float = 5.0) -> None:
    app = QApplication.instance() or QApplication([])
    deadline = time.monotonic() + timeout
    while getattr(dlg, "_workers", None) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


# ---------------------------------------------------------------------------
# Loopback HTTP/SSE Hermes fixture server
# ---------------------------------------------------------------------------


class _LoopbackHermesServer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.capabilities_features: dict[str, Any] = {
            "run_submission": True,
            "run_events_sse": True,
            "run_status": True,
            "run_stop": True,
            "run_approval_response": True,
            "runs_idempotency": {"supported": True, "durable": True},
            "session_delete": True,
        }
        self.runs_by_key: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.events_by_run: dict[str, list[dict[str, Any]]] = {}
        self.created_runs = 0
        self.drop_first_submit = False
        self._dropped_once = False
        self.submitted_keys: list[str] = []
        self.approval_posts: list[dict[str, Any]] = []
        self.seen_last_seq: list[str | None] = []
        self.jobs: list[dict[str, Any]] = []
        self.sessions: dict[str, dict[str, Any]] = {}
        self.messages_by_session: dict[str, list[dict[str, Any]]] = {}
        self.delete_mode: str = "verified"  # "verified" | "500" | "still_200"
        self.session_message_calls: list[str] = []

        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

            def _send_json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}

            def _drop_socket(self) -> None:
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    self.connection.close()
                except OSError:
                    pass

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                if path == "/v1/capabilities":
                    with server_ref.lock:
                        features = dict(server_ref.capabilities_features)
                    self._send_json(200, {"version": "fixture-1.0", "features": features})
                    return

                if path == "/api/jobs":
                    with server_ref.lock:
                        jobs = list(server_ref.jobs)
                    self._send_json(200, {"jobs": jobs})
                    return

                if path == "/api/sessions":
                    with server_ref.lock:
                        items = list(server_ref.sessions.values())
                    self._send_json(200, {"data": items})
                    return

                if path.startswith("/api/sessions/") and path.endswith("/messages"):
                    sid = path[len("/api/sessions/") : -len("/messages")]
                    with server_ref.lock:
                        server_ref.session_message_calls.append(sid)
                        msgs = list(server_ref.messages_by_session.get(sid, []))
                    self._send_json(200, {"data": msgs})
                    return

                if path.startswith("/api/sessions/"):
                    sid = path[len("/api/sessions/") :]
                    with server_ref.lock:
                        sess = server_ref.sessions.get(sid)
                    if sess is None:
                        self._send_json(404, {"error": {"message": "Session not found", "code": "not_found"}})
                    else:
                        self._send_json(200, sess)
                    return

                if path.startswith("/v1/runs/") and path.endswith("/events"):
                    rid = path[len("/v1/runs/") : -len("/events")]
                    last_seq = self.headers.get("Last-Event-ID") or (query.get("last_seq") or [None])[0]
                    with server_ref.lock:
                        server_ref.seen_last_seq.append(last_seq)
                        events = list(server_ref.events_by_run.get(rid, []))
                    chunks = [f"data: {json.dumps(ev)}\n\n".encode("utf-8") for ev in events]
                    payload = b"".join(chunks)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if payload:
                        self.wfile.write(payload)
                        self.wfile.flush()
                    return

                if path.startswith("/v1/runs/"):
                    rid = path[len("/v1/runs/") :]
                    with server_ref.lock:
                        run = server_ref.runs.get(rid)
                    if run is None:
                        self._send_json(404, {"error": {"message": "Run not found"}})
                    else:
                        self._send_json(200, run)
                    return

                self._send_json(404, {"error": {"message": f"Unhandled GET {path}"}})

            def do_PATCH(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path.startswith("/api/sessions/"):
                    sid = parsed.path[len("/api/sessions/") :]
                    body = self._read_json()
                    with server_ref.lock:
                        sess = server_ref.sessions.setdefault(sid, {"id": sid, "title": ""})
                        if "title" in body:
                            sess["title"] = body["title"]
                        out = dict(sess)
                    self._send_json(200, out)
                    return
                self._send_json(404, {"error": {"message": f"Unhandled PATCH {parsed.path}"}})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                body = self._read_json()

                if path == "/v1/runs":
                    idem_key = str(self.headers.get("Idempotency-Key") or "")
                    with server_ref.lock:
                        server_ref.submitted_keys.append(idem_key)
                        existing = server_ref.runs_by_key.get(idem_key)
                        if existing is None:
                            server_ref.created_runs += 1
                            rid = f"rem-run-{server_ref.created_runs}"
                            run_doc = {
                                "run_id": rid,
                                "status": "completed",
                                "execution_generation": 1,
                                "pending_controls": [],
                                "output": "Accepted exactly once.",
                            }
                            server_ref.runs_by_key[idem_key] = run_doc
                            server_ref.runs[rid] = run_doc
                            server_ref.events_by_run.setdefault(
                                rid,
                                [
                                    {"event": "message.delta", "seq": 1, "delta": "Accepted "},
                                    {"event": "run.completed", "seq": 2, "output": "Accepted exactly once."},
                                ],
                            )
                            existing = run_doc
                        should_drop = server_ref.drop_first_submit and not server_ref._dropped_once
                        if should_drop:
                            server_ref._dropped_once = True
                    if should_drop:
                        self._drop_socket()
                        return
                    self._send_json(200, {"run_id": existing["run_id"], "execution_generation": existing["execution_generation"]})
                    return

                if path.startswith("/v1/runs/") and path.endswith("/approval"):
                    rid = path[len("/v1/runs/") : -len("/approval")]
                    with server_ref.lock:
                        server_ref.approval_posts.append({"run_id": rid, **body})
                        run = server_ref.runs.get(rid)
                        if run is not None:
                            req_id = str(body.get("request_id") or "")
                            run["pending_controls"] = [
                                c for c in (run.get("pending_controls") or []) if str(c.get("prompt_id") or "") != req_id
                            ]
                    self._send_json(200, {"accepted": True, "choice": body.get("choice")})
                    return

                if path.startswith("/v1/runs/") and path.endswith("/stop"):
                    rid = path[len("/v1/runs/") : -len("/stop")]
                    with server_ref.lock:
                        run = server_ref.runs.get(rid)
                        if run is not None:
                            run["status"] = "cancelled"
                            run["pending_controls"] = []
                    self._send_json(200, {"status": "cancelled"})
                    return

                self._send_json(404, {"error": {"message": f"Unhandled POST {path}"}})

            def do_DELETE(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path.startswith("/api/sessions/"):
                    sid = parsed.path[len("/api/sessions/") :]
                    with server_ref.lock:
                        mode = server_ref.delete_mode
                        if mode == "verified":
                            server_ref.sessions.pop(sid, None)
                    if mode == "500":
                        self._send_json(500, {"error": {"message": "remote delete failed"}})
                        return
                    self._send_json(200, {"deleted": True})
                    return
                self._send_json(404, {"error": {"message": f"Unhandled DELETE {parsed.path}"}})

        class Server(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.httpd = Server(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def client(self) -> HermesClient:
        return HermesClient(self.base_url, TEST_API_KEY, timeout=5.0)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


@pytest.fixture
def hermes_server():
    srv = _LoopbackHermesServer()
    yield srv
    srv.close()


# ---------------------------------------------------------------------------
# Loopback OpenAI-compatible provider fixture server (Gate 6)
# ---------------------------------------------------------------------------


class _LoopbackProviderServer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.models_status = 200
        self.models_payload: Any = {"data": [{"id": "alpha"}, {"id": "beta"}]}
        self.models_headers: dict[str, str] = {}
        self.models_delay = 0.0
        self.completion_status = 200
        self.completion_payload: Any = {"model": "alpha", "choices": [{"message": {"content": "OK"}}]}
        self.completion_headers: dict[str, str] = {}
        self.completion_delay = 0.0
        self.calls: list[dict[str, Any]] = []

        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

            def _send(self, status: int, payload: Any, headers: dict[str, str]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(body)
                    self.wfile.flush()
                except BrokenPipeError:
                    pass

            def do_GET(self) -> None:  # noqa: N802
                with server_ref.lock:
                    server_ref.calls.append({"method": "GET", "path": self.path})
                    delay = server_ref.models_delay
                    status = server_ref.models_status
                    payload = server_ref.models_payload
                    headers = dict(server_ref.models_headers)
                if delay > 0:
                    time.sleep(delay)
                self._send(status, payload, headers)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                with server_ref.lock:
                    server_ref.calls.append({"method": "POST", "path": self.path, "body": raw.decode("utf-8", errors="replace")})
                    delay = server_ref.completion_delay
                    status = server_ref.completion_status
                    payload = server_ref.completion_payload
                    headers = dict(server_ref.completion_headers)
                if delay > 0:
                    time.sleep(delay)
                self._send(status, payload, headers)

        class Server(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.httpd = Server(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def reset_calls(self) -> None:
        with self.lock:
            self.calls.clear()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


@pytest.fixture
def provider_server():
    srv = _LoopbackProviderServer()
    yield srv
    srv.close()


# ---------------------------------------------------------------------------
# Gate 1 — Dropped submit response reconciled with exact same Idempotency-Key
# ---------------------------------------------------------------------------


def test_gate1_dropped_submit_response_reconciles_without_duplicate_run(tmp_path, monkeypatch, hermes_server):
    svc = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc, "ensure_ready", lambda ws, **kw: ServiceCheck(service="hermes", label="Hermes", ok=True, state="live"))
    monkeypatch.setattr(svc, "client", lambda ws: hermes_server.client())
    monkeypatch.setattr(svc.gateways, "client", lambda ws: hermes_server.client())

    try:
        # 1a. Full start_run path: first TCP response dropped before headers -> auto-reconcile replays same key.
        hermes_server.drop_first_submit = True
        conv = svc.new_conversation(PERSONAL, "Gate 1 replay")
        final = svc.start_run(PERSONAL, conv.session_id, "Say accepted once")
        assert hermes_server.created_runs == 1
        assert len(hermes_server.submitted_keys) == 2
        assert hermes_server.submitted_keys[0] == hermes_server.submitted_keys[1]
        assert final["remote_run_id"] == "rem-run-1"
        assert final["status"] == "completed"
        assert final["output"] == "Accepted exactly once."
        kinds = [e["kind"] for e in svc.store.list_events(final["id"])]
        assert "acceptance_unknown" in kinds and "reattached" in kinds

        # 1b. Direct reconcile_uncertain_submission on a persisted acceptance_unknown intent.
        conv2 = svc.new_conversation(PERSONAL, "Gate 1 direct reconcile")
        local_id = "deskrun-gate1-direct"
        idem_key = "idem-gate1-fixed-key"
        # Simulate first POST having reached server before socket closed.
        hermes_server.drop_first_submit = True
        hermes_server._dropped_once = False
        with pytest.raises(HermesError):
            hermes_server.client().submit_run(
                input_text="Direct reconcile",
                session_id=conv2.session_id,
                model="m",
                provider="borg",
                idempotency_key=idem_key,
            )
        assert hermes_server.created_runs == 2

        svc.store.create_run_intent(
            run_id=local_id,
            conversation_id=conv2.session_id,
            workspace=PERSONAL,
            submission_key=idem_key,
            status="acceptance_unknown",
            requested_model="m",
            requested_provider="borg",
            mode="personal",
            prompt="Direct reconcile",
            submit_payload={
                "input": "Direct reconcile",
                "session_id": conv2.session_id,
                "model": "m",
                "provider": "borg",
            },
        )
        reconciled = svc.reconcile_uncertain_submission(local_id)
        assert reconciled["remote_run_id"] == "rem-run-2"
        assert reconciled["status"] == "running"
        assert hermes_server.created_runs == 2  # Zero extra run created!
        assert hermes_server.submitted_keys[-2] == idem_key
        assert hermes_server.submitted_keys[-1] == idem_key
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# Gate 2 — Forced UI close / interruption & reopen
# ---------------------------------------------------------------------------


def test_gate2_interruption_reopen_preserves_approval_idempotency_and_stale_gen(tmp_path, monkeypatch, hermes_server):
    # (a) Before approval: paused waiting_for_approval survives Service close/reopen without denying approval.
    svc1 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc1, "client", lambda ws: hermes_server.client())
    conv = svc1.new_conversation(CODING, "Gate 2 restart")
    local_id = "deskrun-gate2-a"
    remote_id = "rem-gate2-a"
    hermes_server.runs[remote_id] = {
        "run_id": remote_id,
        "status": "waiting_for_approval",
        "execution_generation": 2,
        "pending_controls": [
            {
                "kind": "approval",
                "prompt_id": "p-live",
                "tool": "ide_patch_apply",
                "execution_generation": 2,
                "description": "Apply patch-g2",
                "action": json.dumps({"patch_id": "patch-g2", "approve": True}),
            }
        ],
    }
    svc1.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="sub-gate2-a",
        status="waiting_for_approval",
        requested_model="m",
        requested_provider="borg",
        mode="build",
        scope_snapshot={"workspace": CODING, "mode": "build", "port": hermes_server.port},
    )
    svc1.store.update_run(local_id, remote_run_id=remote_id, execution_generation=2)
    svc1.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:p-live",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="p-live",
            tool="ide_patch_apply",
            patch_id="patch-g2",
            choices=["once", "deny"],
            execution_generation=2,
            status="pending",
        )
    )
    svc1.close()

    svc2 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc2, "client", lambda ws: hermes_server.client())
    try:
        recovered = svc2.recover_interrupted_runs()
        assert len(recovered) == 1
        assert recovered[0]["reattachable"] is True
        assert recovered[0]["status"] == "waiting_for_approval"
        pending = svc2.store.list_approvals(run_id=local_id)
        assert len(pending) == 1
        assert pending[0].status == "pending"  # NOT denied!

        # (b) After approval ack + patch execution: replay SSE events & _post_process_run twice -> idempotent!
        approved = svc2.decide_approval(f"{local_id}:p-live", "once")
        assert approved.decision_state == "approved"
        assert approved.ack_state == "acknowledged"
        assert len(hermes_server.approval_posts) == 1

        hermes_server.messages_by_session[conv.session_id] = [
            {"role": "user", "content": "Patch src/app.py"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("tc-prev", "ide_patch_preview", {"changes": [{"path": "src/app.py"}]})],
            },
            {
                "role": "tool",
                "tool_call_id": "tc-prev",
                "content": _wrapped_tool_result(
                    "ide_patch_preview",
                    {
                        "ok": True,
                        "patch_id": "patch-g2",
                        "unified_diff": "--- a/src/app.py\n+++ b/src/app.py\n-value = 1\n+value = 2\n",
                        "files": [{"path": "src/app.py", "base_sha256": "deadbeef"}],
                    },
                ),
            },
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_tool_call("tc-apply", "ide_patch_apply", {"patch_id": "patch-g2", "approve": True})],
            },
            {
                "role": "tool",
                "tool_call_id": "tc-apply",
                "content": _wrapped_tool_result("ide_patch_apply", {"ok": True, "patch_id": "patch-g2", "files": [{"path": "src/app.py"}]}),
            },
        ]
        hermes_server.runs[remote_id]["status"] = "running"
        hermes_server.events_by_run[remote_id] = [
            {"event": "tool.completed", "seq": 10, "tool": "ide_patch_apply", "tool_call_id": "tc-apply", "patch_id": "patch-g2"},
            {"event": "tool.completed", "seq": 10, "tool": "ide_patch_apply", "tool_call_id": "tc-apply", "patch_id": "patch-g2"},
            {"event": "run.completed", "seq": 11, "output": "Patch applied cleanly."},
        ]
        settled_b = svc2.attach_run(local_id)
        assert settled_b["status"] == "completed"
        scope_b = svc2._scope_from_snapshot(settled_b["scope_snapshot"], CODING)
        svc2._post_process_run(scope_b, conv.session_id, local_id, 0, "Patch applied cleanly.", "completed")
        svc2._post_process_run(scope_b, conv.session_id, local_id, 0, "Patch applied cleanly.", "completed")

        changes = svc2.changes(CODING, conv.session_id)
        assert len([c for c in changes if c.get("patch_id") == "patch-g2"]) == 1
        seq10_events = [e for e in svc2.store.list_events(local_id) if e["seq"] == 10]
        assert len(seq10_events) == 1
        after_app = svc2.store.get_approval(f"{local_id}:p-live")
        assert after_app is not None and after_app.execution_state == "executed"
    finally:
        svc2.close()

    # (c) Before test results arrive: reopen fresh Service + MainWindow, settle terminal run with build_run exit 0,
    #     and verify stale execution_generation approval is rejected & marked stale.
    svc3 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc3, "client", lambda ws: hermes_server.client())
    conv_c = svc3.new_conversation(CODING, "Gate 2 checks")
    local_c = "deskrun-gate2-c"
    remote_c = "rem-gate2-c"
    hermes_server.messages_by_session[conv_c.session_id] = [
        {"role": "user", "content": "Run test check"},
        {"role": "assistant", "content": "", "tool_calls": [_tool_call("tc-chk", "build_run", {"operation": "test"})]},
        {
            "role": "tool",
            "tool_call_id": "tc-chk",
            "content": _wrapped_tool_result(
                "build_run",
                {"ok": True, "operation": "test", "outcome": "passed", "exit_code": 0, "run_id": "br-g2", "duration_ms": 55.0},
            ),
        },
    ]
    hermes_server.runs[remote_c] = {
        "run_id": remote_c,
        "status": "completed",
        "execution_generation": 2,
        "output": "Checks passed.",
        "pending_controls": [],
    }
    svc3.store.create_run_intent(
        run_id=local_c,
        conversation_id=conv_c.session_id,
        workspace=CODING,
        submission_key="sub-gate2-c",
        status="running",
        requested_model="m",
        requested_provider="borg",
        mode="build",
        scope_snapshot={"workspace": CODING, "mode": "build", "port": hermes_server.port},
    )
    svc3.store.update_run(local_c, remote_run_id=remote_c, execution_generation=2)

    # Seed stale-generation approval on another live run to verify rejection without calling POST /approval.
    remote_stale = "rem-gate2-stale"
    local_stale = "deskrun-gate2-stale"
    hermes_server.runs[remote_stale] = {
        "run_id": remote_stale,
        "status": "waiting_for_approval",
        "execution_generation": 2,
        "pending_controls": [{"kind": "approval", "prompt_id": "p-stale-gen", "tool": "build_run", "execution_generation": 2}],
    }
    svc3.store.create_run_intent(
        run_id=local_stale,
        conversation_id=conv_c.session_id,
        workspace=CODING,
        submission_key="sub-gate2-stale",
        status="waiting_for_approval",
        requested_model="m",
        requested_provider="borg",
        mode="build",
        scope_snapshot={"workspace": CODING, "mode": "build", "enabled_checks": ["test"]},
    )
    svc3.store.update_run(local_stale, remote_run_id=remote_stale, execution_generation=1)
    svc3.store.create_approval(
        ApprovalRequest(
            id=f"{local_stale}:p-stale-gen",
            run_id=local_stale,
            session_id=conv_c.session_id,
            workspace=CODING,
            request_id="p-stale-gen",
            tool="build_run",
            check_operation="test",
            sandbox_policy={"available": True},
            choices=["once", "deny"],
            execution_generation=1,
            status="pending",
        )
    )

    window = MainWindow(svc3, auto_start=False)
    try:
        window.show()
        posts_before = len(hermes_server.approval_posts)
        with pytest.raises(HermesError) as exc_info:
            svc3.decide_approval(f"{local_stale}:p-stale-gen", "once")
        assert exc_info.value.code == "stale_generation"
        assert len(hermes_server.approval_posts) == posts_before
        stale_saved = svc3.store.get_approval(f"{local_stale}:p-stale-gen")
        assert stale_saved is not None and stale_saved.status == "stale"

        rec_c = [r for r in svc3.recover_interrupted_runs() if r["id"] == local_c]
        assert len(rec_c) == 1 and rec_c[0]["status"] == "completed"
        # Re-run post-processing again to confirm zero duplicate check artifacts or assistant messages.
        run_c = svc3.store.get_run(local_c)
        assert run_c is not None
        svc3._post_process_run(
            svc3._scope_from_snapshot(run_c["scope_snapshot"], CODING), conv_c.session_id, local_c, 0, "Checks passed.", "completed"
        )

        check_arts = [a for a in svc3.artifacts(CODING, conv_c.session_id) if a["kind"] == "check_result"]
        assert len(check_arts) == 1 and check_arts[0]["verified"] is True
        assistant_msgs = [m for m in svc3.messages(conv_c.session_id) if m.get("run_id") == local_c and m.get("role") == "assistant"]
        assert len(assistant_msgs) == 1
    finally:
        window.close()
        svc3.close()


# ---------------------------------------------------------------------------
# Gate 3 — Mid-run file mutation in disposable worktree
# ---------------------------------------------------------------------------


def test_gate3_mid_run_worktree_mutation_marks_stale_and_protects_primary_checkout(tmp_path, monkeypatch):
    svc = _new_service(tmp_path, monkeypatch)
    try:
        repo = tmp_path / "canonical-repo"
        _init_git_repo(repo, app_text="value = 1\n")
        canonical_file = repo / "src" / "app.py"
        canonical_before = canonical_file.read_bytes()

        svc.approve_project(CODING, str(repo))
        svc.set_mode(CODING, "build")
        conv = svc.new_conversation(CODING, "Gate 3 mutation")
        wt = svc.ensure_worktree_for_session(conv.session_id, run_id="run-g3")
        assert wt is not None

        wt_file = Path(wt.worktree_path) / "src" / "app.py"
        orig_wt_hash = _sha256_bytes(wt_file.read_bytes())
        preview_diff = "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n"
        change = ChangeRef(
            id="chg-g3",
            workspace=CODING,
            session_id=conv.session_id,
            run_id="run-g3",
            patch_id="patch-g3",
            diff=preview_diff,
            files=["src/app.py"],
            status="proposed",
            created_at=time.time(),
            meta={"expected_base_hashes": {"src/app.py": orig_wt_hash}, "worktree_root": wt.worktree_path},
        )
        svc.store.add_change(change)
        req = ApprovalRequest(
            id="ap-g3",
            run_id="run-g3",
            session_id=conv.session_id,
            workspace=CODING,
            request_id="req-g3",
            tool="ide_patch_apply",
            action=json.dumps({"patch_id": "patch-g3", "approve": True}),
            choices=["once", "deny"],
            execution_generation=1,
            created_at=time.time(),
        )
        svc.enrich_approval_request(req, svc.scope(CODING, session_id=conv.session_id), latest_change=change.to_dict())
        svc.store.create_approval(req)

        # Mutate src/app.py inside the disposable worktree directly after preview.
        wt_file.write_text("value = 777\n", encoding="utf-8")

        with pytest.raises(HermesError) as exc_info:
            svc.decide_approval("ap-g3", "once")
        assert exc_info.value.code == "stale_approval"

        saved_app = svc.store.get_approval("ap-g3")
        assert saved_app is not None and saved_app.status == "stale"
        saved_chg = svc.store.find_change_by_patch("patch-g3")
        assert saved_chg is not None and saved_chg["status"] == "stale"
        assert "+value = 777" in saved_chg["meta"]["refreshed_diff"]
        # Canonical primary checkout remains untouched byte-for-byte.
        assert canonical_file.read_bytes() == canonical_before
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# Gate 4 — Read grant revocation, project change & Personal <-> Coding switch
# ---------------------------------------------------------------------------


def test_gate4_grant_revocation_project_change_and_workspace_isolation(tmp_path, monkeypatch):
    import agent_desk.ui.controllers.runs as run_ctrl_mod

    monkeypatch.setattr(run_ctrl_mod, "RunWorker", _FakeThreadWorker)
    svc = _new_service(tmp_path, monkeypatch)
    window = MainWindow(svc, auto_start=False)
    try:
        repo_a = tmp_path / "repo-a"
        repo_b = tmp_path / "repo-b"
        _init_git_repo(repo_a, app_text="repo = 'a'\n")
        _init_git_repo(repo_b, app_text="repo = 'b'\n")

        svc.approve_project(CODING, str(repo_a))
        svc.set_mode(CODING, "build")
        svc.settings.set_selection(CODING, "borg", "qwen-local")
        svc.set_openai_key(PERSONAL, "sk-personalonlykey123456", remember=False)

        personal_conv = svc.new_conversation(PERSONAL, "Private personal chat")
        coding_conv = svc.new_conversation(CODING, "Active coding task")
        wt_a = svc.ensure_worktree_for_session(coding_conv.session_id, run_id="run-g4")
        assert wt_a is not None

        scope_a = svc.scope(CODING, session_id=coding_conv.session_id)
        pinned_snapshot = svc._build_scope_snapshot(scope_a, "borg", "qwen-local", wt=wt_a)
        svc.store.create_run_intent(
            run_id="run-g4",
            conversation_id=coding_conv.session_id,
            workspace=CODING,
            submission_key="sub-g4",
            status="waiting_for_approval",
            requested_model="qwen-local",
            requested_provider="borg",
            mode="build",
            project_root=wt_a.worktree_path,
            scope_snapshot=pinned_snapshot,
            worktree_id=wt_a.id,
        )
        grant = svc.create_read_grant(
            CODING,
            "run-g4",
            coding_conv.session_id,
            ["src"],
            tools=["ide_read_file"],
            ttl_seconds=1800,
        )
        read_req = ApprovalRequest(
            id="ap-g4-read",
            run_id="run-g4",
            session_id=coding_conv.session_id,
            workspace=CODING,
            tool="ide_read_file",
            action=json.dumps({"path": "src/app.py"}),
        )
        assert svc.match_read_grant(read_req) is not None

        window.show()
        window._request_workspace(CODING)
        window._open_conversation(coding_conv.session_id)
        window.run_controller.start(window, CODING, coding_conv.session_id, "Inspect src/app.py")
        slot = window.run_controller.slot(CODING)
        slot.active_run_id = "run-g4"
        slot.run_state = "waiting_for_approval"

        # Switch to Personal mid-run: status strip shows Coding running; no Coding data leaks into Personal.
        window._request_workspace(PERSONAL)
        assert window.workspace == PERSONAL
        assert window.running is False
        assert window.strip_other_ws_btn.isHidden() is False
        assert "Coding:" in window.strip_other_ws_btn.text()
        assert "Waiting for approval" in window.strip_other_ws_btn.text()
        personal_titles = [b.text() for b in window.conv_host.findChildren(QPushButton, "convItem")]
        assert personal_conv.title in personal_titles
        assert coding_conv.title not in personal_titles
        assert svc.registry.openai_key(CODING)[0] == ""
        assert svc.registry.openai_key(PERSONAL)[0] == "sk-personalonlykey123456"

        # Change Coding project_root to repo_b mid-run.
        svc.approve_project(CODING, str(repo_b))

        # Return to Coding and revoke the ReadGrant directly via RunDeckView button.
        window._request_workspace(CODING)
        window._refresh_run_deck()
        revoke_btn = next(
            b for b in window.run_deck_view.goal_host.findChildren(QPushButton) if b.accessibleName() == f"Revoke read grant {grant.id}"
        )
        revoke_btn.click()

        # Grant is revoked; next read no longer matches.
        assert svc.match_read_grant(read_req) is None
        assert svc.list_read_grants(CODING, active_only=True) == []

        # Active Coding run's immutable scope_snapshot remained pinned to repo_a.
        saved_run = svc.store.get_run("run-g4")
        assert saved_run is not None
        snap = saved_run["scope_snapshot"]
        assert snap["canonical_project_root"] == str(repo_a.resolve())
        assert snap["worktree_root"] == wt_a.worktree_path
        assert snap["mode"] == "build"
        assert snap["provider"] == "borg"
        assert snap["model"] == "qwen-local"
    finally:
        window.run_controller.slot(CODING).running = False
        window.run_controller.slot(CODING).active_run_id = None
        window.close()
        svc.close()


# ---------------------------------------------------------------------------
# Gate 5 — Personal durable inbox, local hide marker & verified remote delete
# ---------------------------------------------------------------------------


def test_gate5_durable_inbox_hide_marker_and_verified_remote_delete(tmp_path, monkeypatch, hermes_server):
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    hermes_server.jobs = [
        {
            "id": "j-ok",
            "name": "Morning Digest",
            "execution_id": "exec-g5-ok-01",
            "last_run_at": "2026-06-01T08:00:00Z",
            "last_status": "ok",
            "deliver": "local",
            "result_summary": "All good",
        },
        {
            "id": "j-fail",
            "name": "Nightly Sync",
            "last_run_at": "2026-06-01T23:00:00Z",
            "last_status": "error",
            "deliver": "local",
            "last_error": "upstream timeout",
        },
        {
            "id": "j-deliv-fail",
            "name": "Mail Summary",
            "last_run_at": "2026-06-02T07:00:00Z",
            "last_status": "completed",
            "deliver": "local",
            "last_delivery_error": "mailbox offline",
            "last_failure": {
                "at": "2026-06-01T07:00:00Z",
                "detail": "prior run crashed",
            },
        },
        {
            "id": "j-overdue-nograce",
            "name": "No grace job",
            "next_run_at": past_iso,
            "enabled": True,
            "deliver": "local",
        },
    ]
    hermes_server.sessions = {
        "s-hide": {"id": "s-hide", "title": "Hide locally"},
        "s-del": {"id": "s-del", "title": "Delete remotely"},
    }

    svc1 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc1, "client", lambda ws: hermes_server.client())
    monkeypatch.setattr(svc1.gateways, "client", lambda ws: hermes_server.client())
    first_receipts = svc1.sync_schedule_inbox(PERSONAL)
    # 1 (j-ok) + 1 (j-fail) + 2 (j-deliv-fail completed + prior last_failure) = 4
    assert len(first_receipts) == 4
    svc1.close()

    # Reopen fresh Service on same DB: deduplicated receipts, accurate labels, COVERAGE_LIMIT_NOTE.
    svc2 = _new_service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc2, "client", lambda ws: hermes_server.client())
    monkeypatch.setattr(svc2.gateways, "client", lambda ws: hermes_server.client())
    try:
        second_receipts = svc2.sync_schedule_inbox(PERSONAL)
        assert len(second_receipts) == 4
        assert {r.id for r in second_receipts} == {r.id for r in first_receipts}
        by_key = {(r.job_id, r.run_outcome): r for r in second_receipts}
        assert by_key[("j-ok", "completed")].delivery_status == "delivered"
        assert by_key[("j-ok", "completed")].coverage_note == COVERAGE_LIMIT_NOTE
        assert by_key[("j-fail", "failed")].delivery_status == "not_delivered"
        assert by_key[("j-deliv-fail", "completed")].delivery_status == "delivery_failed"
        assert by_key[("j-deliv-fail", "failed")].actual_run_at == "2026-06-01T07:00:00Z"

        # SchedulesDialog displays Inbox labels & coverage note offscreen.
        dlg = SchedulesDialog(svc2, PERSONAL)
        _wait_for_dialog_workers(dlg)
        try:
            assert COVERAGE_LIMIT_NOTE in dlg.coverage_banner.text()
            assert dlg.inbox_list.count() == 4
        finally:
            dlg.close()

        # Local hide preserves export and prevents re-import.
        assert svc2.import_hermes_sessions(PERSONAL) == 2
        hide_export = svc2.export_conversation("s-hide")
        assert hide_export.exists()
        assert svc2.hide_conversation("s-hide") is True
        assert svc2.conversation("s-hide") is None
        assert hide_export.exists()
        assert svc2.import_hermes_sessions(PERSONAL) == 1
        assert svc2.conversation("s-hide") is None
        assert svc2.conversation("s-del") is not None

        # Remote delete failure: HTTP 500 -> ok=False, local copy intact.
        del_export = svc2.export_conversation("s-del")
        hermes_server.delete_mode = "500"
        res_500 = svc2.delete_conversation_remote("s-del")
        assert res_500["ok"] is False and res_500["verified"] is False
        assert svc2.conversation("s-del") is not None

        # Remote delete unverified: {"deleted": true} but GET still returns 200 -> ok=False, local copy intact.
        hermes_server.delete_mode = "still_200"
        res_200 = svc2.delete_conversation_remote("s-del")
        assert res_200["ok"] is False and res_200["verified"] is False
        assert svc2.conversation("s-del") is not None

        # Remote delete verified: {"deleted": true} + GET returns 404 -> ok=True, export kept.
        hermes_server.delete_mode = "verified"
        res_ok = svc2.delete_conversation_remote("s-del")
        assert res_ok == {"ok": True, "remote_deleted": True, "verified": True}
        assert svc2.conversation("s-del") is None
        assert del_export.exists()
        hidden_rows = svc2.list_hidden_conversations(PERSONAL)
        assert any(r["session_id"] == "s-del" and r["remote_deleted"] is True for r in hidden_rows)
    finally:
        svc2.close()


# ---------------------------------------------------------------------------
# Gate 6 — Route Inspector HTTP fixtures, strict Local-only & redaction
# ---------------------------------------------------------------------------


def test_gate6_route_inspector_fixtures_local_only_and_redaction(tmp_path, monkeypatch, provider_server):
    secret = "sk-gate6supersecret987654321"
    monkeypatch.setenv("BORG_GATEWAY_KEY", secret)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LM_API_KEY", raising=False)

    svc = _new_service(tmp_path, monkeypatch)
    svc.settings.set("lm_swarm_config", str(tmp_path / "missing-swarm.toml"))
    reg = svc.registry

    # Redirect loopback providers (borg, lmstudio, ollama) to the real fixture HTTP server.
    # Keep openai pointing at https://api.openai.com/v1 so Local-only proves zero outbound call.
    orig_base_specs = reg._base_specs

    def _patched_specs(ws: str):
        specs = orig_base_specs(ws)
        for pid in ("borg", "lmstudio", "ollama"):
            specs[pid].base_url = provider_server.base_url
            specs[pid].destination = provider_server.base_url
        return specs

    monkeypatch.setattr(reg, "_base_specs", _patched_specs)

    # Cap httpx.Client timeouts so the real loopback socket timeout test completes quickly.
    orig_client_cls = httpx.Client

    def _short_timeout_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["timeout"] = 0.25
        return orig_client_cls(*args, **kwargs)

    monkeypatch.setattr(providers_mod.httpx, "Client", _short_timeout_client)

    try:
        # 1. Unauthorized (401) with leaked secret in response body -> redacted, no completion sent.
        provider_server.models_status = 401
        provider_server.models_payload = {"error": {"message": f"Invalid key {secret}"}}
        provider_server.reset_calls()
        r401 = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
        assert r401.endpoint_reachable is True
        assert r401.model_listed is False
        assert r401.completion_verified is False
        assert secret not in r401.detail and secret not in r401.error
        assert [c["method"] for c in provider_server.calls] == ["GET"]

        # 1b. HTTP 500 completion error echoing API key -> redacted cleanly.
        provider_server.models_status = 200
        provider_server.models_payload = {"data": [{"id": "alpha"}, {"id": "beta"}]}
        provider_server.completion_status = 500
        provider_server.completion_payload = {"error": {"message": f"Upstream Bearer {secret} api_key={secret}"}}
        r500 = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
        provider_server.completion_status = 200
        provider_server.completion_payload = {"model": "alpha", "choices": [{"message": {"content": "OK"}}]}
        assert secret not in r500.detail and secret not in r500.error
        assert "<redacted>" in r500.detail

        # 2. Timeout on real loopback HTTP completion request.
        provider_server.models_status = 200
        provider_server.models_payload = {"data": [{"id": "alpha"}, {"id": "beta"}]}
        provider_server.completion_delay = 0.6
        provider_server.reset_calls()
        r_to = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
        provider_server.completion_delay = 0.0
        assert r_to.endpoint_reachable is True and r_to.model_listed is True
        assert r_to.completion_verified is False and "timed out" in r_to.detail.lower()

        # 3. Unavailable requested model -> completion NOT sent.
        provider_server.reset_calls()
        r_missing = reg.test_provider("lmstudio", PERSONAL, model="nonexistent-model", completion=True)
        assert r_missing.model_listed is False and r_missing.completion_verified is False
        assert [c["method"] for c in provider_server.calls] == ["GET"]

        # 4. Unexpected served model -> model_mismatch=True.
        provider_server.completion_payload = {"model": "wrong-model", "choices": [{"message": {"content": "OK"}}]}
        provider_server.completion_headers = {"x-borg-worker": "node-qa"}
        r_mismatch = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
        assert r_mismatch.completion_verified is True
        assert r_mismatch.model_mismatch is True
        assert r_mismatch.served_model == "wrong-model"
        assert r_mismatch.worker == "x-borg-worker: node-qa"

        # 5. Missing model & worker -> honest NOT_REPORTED.
        provider_server.completion_payload = {"choices": [{"message": {"content": "OK"}}]}
        provider_server.completion_headers = {}
        r_unrep = reg.test_provider("ollama", PERSONAL, model="alpha", completion=True)
        assert r_unrep.completion_verified is True
        assert r_unrep.served_model == NOT_REPORTED
        assert r_unrep.worker == NOT_REPORTED

        # 6. Strict Local-only policy: blocks OpenAI and unverified Borg with zero fallback;
        #    permits loopback LM Studio/Ollama and attested local Borg.
        svc.settings.set_local_only(PERSONAL, True)
        svc.set_openai_key(PERSONAL, secret, remember=False)
        provider_server.reset_calls()
        with pytest.raises(LocalOnlyPolicyError, match="No fallback provider was called"):
            reg.chat(PERSONAL, "openai", "gpt-4o-mini", [{"role": "user", "content": "hi"}])
        with pytest.raises(LocalOnlyPolicyError):
            reg.chat(PERSONAL, "borg", "alpha", [{"role": "user", "content": "hi"}])
        assert provider_server.calls == []

        provider_server.completion_payload = {"model": "alpha", "choices": [{"message": {"content": "OK"}}]}
        lm_ok = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
        ol_ok = reg.test_provider("ollama", PERSONAL, model="alpha", completion=True)
        assert lm_ok.completion_verified is True and lm_ok.locality_verified is True
        assert ol_ok.completion_verified is True and ol_ok.locality_verified is True

        # Attest local Borg via read-only /models probe returning x-borg-locality: local first.
        provider_server.models_headers = {"x-borg-locality": "local"}
        provider_server.completion_headers = {"x-borg-locality": "local"}
        inspected = reg.test_provider("borg", PERSONAL, model="alpha", completion=False)
        assert inspected.locality_status == "local_verified" and inspected.locality_verified is True
        borg_ok = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
        assert borg_ok.completion_verified is True and borg_ok.locality_status == "local_verified"

        # 7. Redaction across diagnostics, approval exports, conversation exports, and RouteInspectorDialog.
        conv = svc.new_conversation(PERSONAL, "Secret chat")
        svc.store.add_message(conv.session_id, "user", f"My key is {secret}", "run-sec")
        svc.store.create_run("run-sec", conv.session_id, PERSONAL, "failed", "alpha", "borg", "personal", None)
        svc.store.update_run("run-sec", error=f"Bearer {secret}")
        svc.store.create_approval(
            ApprovalRequest(
                id="ap-sec",
                run_id="run-sec",
                session_id=conv.session_id,
                workspace=PERSONAL,
                tool="x",
                description=f"token={secret}",
                action=f"api_key={secret}",
                error=f"Bearer {secret}",
            )
        )
        diag = svc.diagnostics_report()
        assert secret not in diag and "<redacted>" in diag
        app_export = svc.export_approval_history(PERSONAL).read_text(encoding="utf-8")
        assert secret not in app_export and "<redacted>" in app_export
        conv_export = svc.export_conversation(conv.session_id).read_text(encoding="utf-8")
        assert secret not in conv_export and "<redacted>" in conv_export

        # RouteInspectorDialog renders mismatch/redacted detail without exposing the secret.
        r_leak = reg.route(PERSONAL, "borg")
        assert r_leak is not None
        r_leak.detail = f"upstream leaked {secret}"
        r_leak.model_mismatch = True
        r_leak.served_model = "other"
        r_leak.requested_model = "alpha"
        reg._remember(PERSONAL, r_leak)

        dlg = RouteInspectorDialog(svc, PERSONAL)
        dlg.show()
        try:
            assert secret not in dlg._cards["borg"]["detail"].text()
            assert "<redacted>" in dlg._cards["borg"]["detail"].text()
            assert secret not in dlg._cards["openai"]["cred"].text()
        finally:
            dlg.close()
    finally:
        svc.close()
