from __future__ import annotations

import json

import httpx
import pytest
import yaml

from agent_desk import hermes
from agent_desk.contracts import CODING, PERSONAL, ServiceCheck
from agent_desk.hermes import (
    HermesClient,
    HermesError,
    HermesStreamLost,
    HermesTransportError,
    detect_hermes_capabilities,
    normalize_hermes_event,
    redact_text,
)
from agent_desk.paths import read_env_file


class FakeResponse:
    def __init__(self, status=200, payload=None, *, text=None, content=None, bad_json=False):
        self.status_code = status
        self._payload = payload
        self._bad = bad_json
        self.text = text if text is not None else ("" if payload is None else json.dumps(payload))
        self.content = content if content is not None else self.text.encode()

    def json(self):
        if self._bad or self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeHTTP:
    responses: list = []
    requests: list = []
    stream_responses: list = []
    stream_requests: list = []

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @classmethod
    def reset(cls):
        cls.responses = []
        cls.requests = []
        cls.stream_responses = []
        cls.stream_requests = []

    def request(self, method, url, json=None, params=None, headers=None):
        FakeHTTP.requests.append({"method": method, "url": url, "json": json, "params": params, "headers": headers, "kwargs": self.kwargs})
        item = FakeHTTP.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def stream(self, method, url, headers=None, params=None):
        FakeHTTP.stream_requests.append({"method": method, "url": url, "headers": headers, "params": params, "kwargs": self.kwargs})
        item = FakeHTTP.stream_responses.pop(0)
        if isinstance(item, Exception):
            raise item

        class Ctx:
            def __enter__(self_inner):
                return item

            def __exit__(self_inner, *exc):
                return False

        return Ctx()


class StreamResponse:
    def __init__(self, status=200, lines=(), payload=None, text=None, raise_error=None):
        self.status_code = status
        self._lines = list(lines)
        self._payload = payload
        self.text = text if text is not None else (json.dumps(payload) if payload is not None else "")
        self._raise = raise_error

    def iter_lines(self):
        for line in self._lines:
            yield line
        if self._raise is not None:
            raise self._raise

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


@pytest.fixture
def http(monkeypatch):
    FakeHTTP.reset()
    monkeypatch.setattr(hermes.httpx, "Client", FakeHTTP)
    yield FakeHTTP
    FakeHTTP.reset()


def client() -> HermesClient:
    return HermesClient("http://127.0.0.1:9999/", "secret-key", timeout=5.0)


def test_request_headers_success_empty_and_invalid_json(http):
    http.responses = [
        FakeResponse(200, {"features": {"run_submission": True}}),
        FakeResponse(204, content=b""),
        FakeResponse(200, bad_json=True, content=b"{"),
    ]
    c = client()
    assert c.base_url == "http://127.0.0.1:9999"
    assert c.capabilities() == {"features": {"run_submission": True}}
    first = http.requests[0]
    assert first["method"] == "GET" and first["url"] == "http://127.0.0.1:9999/v1/capabilities"
    assert first["headers"]["Authorization"] == "Bearer secret-key"
    assert first["headers"]["Content-Type"] == "application/json"
    assert first["kwargs"]["timeout"] == 8.0
    assert c.delete_job("job-1") == {}
    with pytest.raises(HermesError, match="non-JSON"):
        c.capabilities()


@pytest.mark.parametrize(
    ("response", "message", "status", "code"),
    [
        (FakeResponse(401, {"error": {"message": "Unauthorized", "code": "BAD_KEY"}}), "Unauthorized", 401, "BAD_KEY"),
        (FakeResponse(500, {"error": "exploded", "code": "E500"}), "exploded", 500, "E500"),
        (FakeResponse(404, text="missing page"), "missing page", 404, ""),
        (FakeResponse(400, {"detail": "bad request"}), "bad request", 400, ""),
    ],
)
def test_request_http_error_mapping(http, response, message, status, code):
    http.responses = [response]
    with pytest.raises(HermesError) as info:
        client().get_run("run-1")
    assert message in str(info.value)
    assert info.value.status == status
    assert info.value.code == code


@pytest.mark.parametrize(
    ("exc", "fragment"),
    [
        (httpx.ConnectError("refused"), "is not reachable"),
        (httpx.ReadTimeout("slow"), "did not answer GET /v1/runs/r1 in time"),
        (httpx.RemoteProtocolError("broken"), "Hermes request failed: RemoteProtocolError"),
    ],
)
def test_request_transport_error_mapping(http, exc, fragment):
    http.responses = [exc]
    with pytest.raises(HermesTransportError) as info:
        client().get_run("r1")
    assert fragment in str(info.value)
    assert info.value.status is None


def test_submit_run_body_and_idempotency_header(http):
    http.responses = [
        FakeResponse(200, {"run_id": "run-1"}),
        FakeResponse(200, {"run_id": "run-2"}),
        FakeResponse(200, {"run_id": "run-3"}),
    ]
    c = client()
    assert (
        c.submit_run(input_text="hello", session_id="s1", model="qwen", provider="borg", instructions="be brief", idempotency_key="idem-1")[
            "run_id"
        ]
        == "run-1"
    )
    body = http.requests[0]
    assert body["method"] == "POST" and body["url"].endswith("/v1/runs")
    assert body["json"] == {"input": "hello", "session_id": "s1", "model": "qwen", "provider": "custom:borg", "instructions": "be brief"}
    assert body["headers"]["Idempotency-Key"] == "idem-1"
    assert body["kwargs"]["timeout"] == 30.0
    c.submit_run(input_text="x", session_id="s1", model="m", provider="custom:openai")
    second = http.requests[1]
    assert second["json"]["provider"] == "custom:openai" and "instructions" not in second["json"]
    assert second["headers"]["Idempotency-Key"]
    c.submit_run(input_text="x", session_id="s1", model="m", provider="lmstudio", idempotency_key="fixed")
    assert http.requests[2]["json"]["provider"] == "custom:lmstudio"


def test_approval_respond_bodies(http):
    http.responses = [FakeResponse(200, {"ok": True}) for _ in range(3)]
    c = client()
    c.respond_approval("r1", "once", request_id="prompt-1", execution_generation=2)
    c.respond_approval("r1", "deny", request_id="prompt-1")
    c.respond_approval("r1", "once")
    bodies = [r["json"] for r in http.requests]
    assert bodies[0] == {"request_id": "prompt-1", "execution_generation": 2, "choice": "once"}
    assert bodies[1] == {"choice": "deny", "request_id": "prompt-1"}
    assert bodies[2] == {"choice": "once"}
    assert all(r["url"].endswith("/v1/runs/r1/approval") for r in http.requests)
    assert http.requests[0]["kwargs"]["timeout"] == 15.0


def test_session_run_and_discovery_wrappers(http):
    http.responses = [
        FakeResponse(200, {"data": [{"id": "s1"}]}),
        FakeResponse(200, {"data": [{"role": "user", "content": "hi"}]}),
        FakeResponse(200, {"ok": True}),
        FakeResponse(200, {"id": "r1", "status": "running"}),
        FakeResponse(200, {"status": "stopping"}),
        FakeResponse(200, {"data": [{"name": "todo"}]}),
        FakeResponse(200, [{"name": "skill-a"}]),
        FakeResponse(200, ["raw-list"]),
        FakeResponse(200, {"odd": True}),
    ]
    c = client()
    assert c.list_sessions(limit=7) == [{"id": "s1"}]
    assert http.requests[-1]["params"] == {"limit": 7} and http.requests[-1]["url"].endswith("/api/sessions")
    assert c.session_messages("s1", include_compacted=True) == [{"role": "user", "content": "hi"}]
    assert http.requests[-1]["params"] == {"include_compacted": "true"} and http.requests[-1]["url"].endswith("/api/sessions/s1/messages")
    assert c.patch_session("s1", "T" * 200) == {"ok": True}
    assert http.requests[-1]["method"] == "PATCH" and http.requests[-1]["json"] == {"title": "T" * 120}
    assert c.get_run("r1")["status"] == "running" and http.requests[-1]["url"].endswith("/v1/runs/r1")
    assert c.stop_run("r1") == {"status": "stopping"}
    assert http.requests[-1]["method"] == "POST" and http.requests[-1]["json"] == {} and http.requests[-1]["kwargs"]["timeout"] == 10.0
    assert c.toolsets() == [{"name": "todo"}]
    assert c.skills() == [{"name": "skill-a"}]
    assert c.skills() == ["raw-list"]  # list payload passes through
    assert c.list_jobs() is None  # missing "jobs" key returns None


def test_session_get_delete_and_resolve_unknown_wrappers(http):
    http.responses = [
        FakeResponse(200, {"session": {"id": "s1"}}),
        FakeResponse(200, {"deleted": True}),
        FakeResponse(200, {"resolved": True}),
    ]
    c = client()
    assert c.get_session("s1") == {"session": {"id": "s1"}}
    assert http.requests[-1]["method"] == "GET" and http.requests[-1]["url"].endswith("/api/sessions/s1")
    assert c.delete_session("s1") == {"deleted": True}
    assert http.requests[-1]["method"] == "DELETE" and http.requests[-1]["url"].endswith("/api/sessions/s1")
    assert c.resolve_unknown_run("r1", "adm-1", 3) == {"resolved": True}
    req = http.requests[-1]
    assert req["method"] == "POST" and req["url"].endswith("/v1/runs/r1/resolve-unknown")
    assert req["json"] == {"admission_id": "adm-1", "execution_generation": 3}


def test_stream_run_sends_last_seq_header_and_query_param(http):
    http.stream_responses = [StreamResponse(200, lines=['data: {"event": "run.completed", "seq": 8}', ""])]
    events = list(client().stream_run("r1", last_seq=7))
    assert events == [{"event": "run.completed", "seq": 8}]
    sreq = http.stream_requests[0]
    assert sreq["headers"]["Last-Event-ID"] == "7"
    assert sreq["params"] == {"last_seq": "7"}


def test_detect_hermes_capabilities_and_new_events(http):
    http.responses = [
        FakeResponse(
            200,
            {
                "version": "1.2.3",
                "features": {
                    "run_submission": True,
                    "run_events_sse": True,
                    "run_status": True,
                    "run_stop": True,
                    "run_approval_response": True,
                    "runs_idempotency": {"supported": True, "durable": False},
                    "run_unknown_resolution": False,
                },
                "endpoints": {"session_delete": False},
            },
        ),
        FakeResponse(200, {"jobs": []}),
    ]
    caps = detect_hermes_capabilities(client())
    assert caps.version == "1.2.3"
    assert caps.runs_idempotency is True and caps.runs_idempotency_durable is False
    assert caps.run_unknown_resolution is False and caps.session_delete is False
    assert caps.sse_replay is True and caps.jobs_api is True
    assert caps.jobs_firing_history == "latest_only"
    assert caps.can_keep_running_without_ui is True
    assert any("latest firing" in msg for msg in caps.limitations)
    assert any("not marked durable" in msg for msg in caps.limitations)

    base = {"run_id": "r1", "session_id": "s1", "workspace": CODING}
    assert normalize_hermes_event({"event": "reasoning.thought", "text": "hidden"}, **base) is None
    trunc = normalize_hermes_event({"event": "replay.truncated", "seq": 5}, **base)
    assert trunc.kind == "runtime_event" and "truncated" in trunc.summary and trunc.seq == 5
    stopping = normalize_hermes_event({"event": "run.stopping", "seq": 6}, **base)
    assert stopping.kind == "stop_requested" and stopping.seq == 6
    waiting = normalize_hermes_event({"event": "run.waiting_for_approval", "seq": 7}, **base)
    assert waiting.kind == "runtime_event" and waiting.seq == 7


def test_jobs_wrappers(http):
    http.responses = [
        FakeResponse(200, {"jobs": [{"id": "j1"}]}),
        FakeResponse(200, {"job": {"id": "j1", "state": "scheduled"}}),
        FakeResponse(200, {"job": {"id": "j2", "repeat": {"times": 1}}}),
        FakeResponse(200, {"job": {"id": "j2", "state": "paused"}}),
        FakeResponse(200, {"job": {"id": "j2", "state": "paused"}}),
        FakeResponse(200, {"job": {"id": "j2", "state": "scheduled"}}),
        FakeResponse(200, {"job": {"id": "j2", "state": "running"}}),
        FakeResponse(200, {"deleted": True}),
        FakeResponse(200, {"ignored": True}),
    ]
    c = client()
    assert c.list_jobs() == [{"id": "j1"}]
    assert http.requests[-1]["params"] == {"include_disabled": "true"}
    assert c.get_job("j1")["state"] == "scheduled"
    job = c.create_job(name="n", prompt="p", schedule="in 5m", timezone="UTC", deliver="local", repeat=1)
    assert job["repeat"] == {"times": 1}
    assert http.requests[-1]["json"] == {
        "name": "n",
        "prompt": "p",
        "schedule": "in 5m",
        "timezone": "UTC",
        "deliver": "local",
        "repeat": 1,
    }
    assert c.update_job("j2", state="paused")["state"] == "paused"
    assert http.requests[-1]["method"] == "PATCH" and http.requests[-1]["json"] == {"state": "paused"}
    assert c.pause_job("j2")["state"] == "paused"
    assert c.resume_job("j2")["state"] == "scheduled"
    assert c.run_job("j2")["state"] == "running"
    assert c.delete_job("j2") == {"deleted": True}
    assert c.get_job("j2") is None  # missing job key returns None


def test_stream_run_parses_sse_and_errors(monkeypatch):
    FakeHTTP.reset()
    monkeypatch.setattr(hermes.httpx, "Client", FakeHTTP)
    lines = [
        'data: {"event": "run.started"}',
        "",
        ": keepalive",
        'data: {"event": "message.delta",',
        'data:  "delta": "hi"}',
        "",
        "data: not-json",
        "",
        "data: [1, 2]",
        "",
        'data: {"event": "run.completed"}',
        "",
    ]
    FakeHTTP.stream_responses = [
        StreamResponse(200, lines=lines),
        StreamResponse(403, payload={"error": {"message": "Forbidden", "code": "NOPE"}}),
        StreamResponse(200, lines=[], raise_error=httpx.ReadError("lost")),
    ]
    c = client()
    events = list(c.stream_run("r1"))
    assert events == [{"event": "run.started"}, {"event": "message.delta", "delta": "hi"}, {"event": "run.completed"}]
    assert FakeHTTP.stream_requests[0]["url"] == "http://127.0.0.1:9999/v1/runs/r1/events"
    assert FakeHTTP.stream_requests[0]["headers"]["Authorization"] == "Bearer secret-key"
    with pytest.raises(HermesError) as info:
        list(c.stream_run("r1"))
    assert info.value.status == 403 and info.value.code == "NOPE" and "Forbidden" in str(info.value)
    with pytest.raises(HermesStreamLost, match="ReadError"):
        list(c.stream_run("r1"))


def test_stream_run_connect_error(monkeypatch):
    class FailingHTTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def stream(self, *args, **kwargs):
            raise httpx.ConnectError("refused")

    monkeypatch.setattr(hermes.httpx, "Client", FailingHTTP)
    with pytest.raises(HermesStreamLost, match="ConnectError"):
        list(client().stream_run("r1"))


def test_normalize_runtime_lifecycle_events():
    base = {"run_id": "r1", "session_id": "s1", "workspace": CODING}
    delta = normalize_hermes_event({"event": "message.delta", "delta": "hello", "timestamp": 100, "seq": 3}, **base)
    assert delta.kind == "message_delta" and delta.summary == "hello" and delta.timestamp == 100.0 and delta.seq == 3
    assert normalize_hermes_event({"event": "reasoning.available", "text": "secret"}, **base) is None
    commentary = normalize_hermes_event({"event": "message.interim", "text": "working"}, **base)
    assert commentary.kind == "commentary" and commentary.summary == "working"
    for name, expected in (
        ("run.queued", "Hermes accepted the run."),
        ("run.started", "Hermes accepted the run."),
        ("run.running", "Hermes is running the goal."),
    ):
        ev = normalize_hermes_event({"event": name}, **base)
        assert ev.kind == "running" and ev.summary == expected
    finished = normalize_hermes_event({"event": "run.completed", "output": "ok"}, **base)
    assert finished.kind == "finished" and finished.summary == "Hermes finished the run."
    cancelled = normalize_hermes_event({"event": "run.cancelled"}, **base)
    assert cancelled.kind == "cancelled"
    failed = normalize_hermes_event({"event": "run.failed", "turn_exit_reason": "budget"}, **base)
    assert failed.kind == "failed" and failed.summary == "budget"
    interrupted = normalize_hermes_event({"event": "run.interrupted"}, **base)
    assert interrupted.kind == "failed"
    unknown = normalize_hermes_event({"event": "something.new", "x": 1}, **base)
    assert unknown.kind == "runtime_event" and unknown.summary == "Hermes event: something.new"
    blank = normalize_hermes_event({"type": ""}, **base)
    assert blank.kind == "runtime_event" and "unknown" in blank.summary


def test_normalize_tool_approval_and_helper_events():
    base = {"run_id": "r1", "session_id": "s1", "workspace": CODING}
    started = normalize_hermes_event({"event": "tool.started", "tool": "ide_read_file", "preview": "reading", "tool_call_id": "c1"}, **base)
    assert (
        started.kind == "tool_proposed"
        and started.tool == "ide_read_file"
        and started.summary == "reading"
        and started.tool_call_id == "c1"
    )
    default_start = normalize_hermes_event({"event": "tool.started"}, **base)
    assert default_start.tool == "tool" and default_start.summary == "tool proposed"
    ok = normalize_hermes_event({"event": "tool.completed", "tool": "build_run", "duration": 1.5}, **base)
    assert ok.kind == "tool_completed" and ok.summary == "build_run completed in 1.5s"
    bad = normalize_hermes_event({"event": "tool.completed", "tool": "build_run", "duration": 0.4, "error": "exit 1"}, **base)
    assert bad.kind == "tool_failed" and bad.summary == "build_run failed after 0.4s"

    approval = normalize_hermes_event(
        {
            "event": "approval.request",
            "prompt_id": "prompt-abc",
            "execution_generation": 4,
            "command": "MCP tool 'ide_patch_apply' wants to run. Arguments: {}",
            "description": "Server 'tim-bridge' is configured 'trust: untrusted'.",
            "choices": ["once", "deny"],
        },
        **base,
    )
    assert approval.kind == "approval_pending" and approval.tool == "ide_patch_apply"
    assert approval.data["prompt_id"] == "prompt-abc" and approval.data["execution_generation"] == 4
    assert approval.summary.startswith("Server 'tim-bridge'")

    by_desc = normalize_hermes_event({"event": "approval.request", "description": "Approve to run 'build_run' once, or deny."}, **base)
    assert by_desc.tool == "build_run"
    explicit = normalize_hermes_event(
        {"event": "approval.request", "tool": "custom-tool", "command": "MCP tool 'other' wants to run."}, **base
    )
    assert explicit.tool == "custom-tool"
    unknown = normalize_hermes_event({"event": "approval.request", "description": "Please decide."}, **base)
    assert unknown.tool == "workspace action"
    blank = normalize_hermes_event({"event": "approval.request"}, **base)
    assert blank.tool == "workspace action" and blank.summary == "Approval requested"

    decided = normalize_hermes_event({"event": "approval.settled", "choice": "once"}, **base)
    assert decided.kind == "approval_decided" and decided.summary == "Approval decision recorded: once"
    settled = normalize_hermes_event({"event": "approval.responded"}, **base)
    assert settled.kind == "approval_decided" and "settled" in settled.summary

    sub_start = normalize_hermes_event({"event": "subagent.start", "goal": "check tests"}, **base)
    assert sub_start.kind == "tool_proposed" and sub_start.tool == "subagent" and sub_start.summary == "check tests"
    sub_done = normalize_hermes_event({"event": "subagent.done", "summary": "all good"}, **base)
    assert sub_done.kind == "tool_completed" and sub_done.summary == "all good"
    cancel = normalize_hermes_event({"event": "request.cancel"}, **base)
    assert cancel.kind == "runtime_event" and cancel.summary == "Hermes event: request.cancel"


def test_redact_text_masks_secrets():
    src = "key=sk-abcdefgh12345678 auth: Bearer abcdefghijklmno123 api_key=supersecret 0123456789abcdef0123456789abcdef end"
    out = redact_text(src)
    assert "sk-abcdefgh" not in out and "abcdefghijklmno123" not in out and "supersecret" not in out
    assert "0123456789abcdef0123456789abcdef" not in out
    assert "Bearer <redacted>" in out and "end" in out
    assert redact_text("") == ""


def test_gateway_build_config_personal_and_coding(desk):
    mgr = desk.gateways
    personal_scope = desk.scope(PERSONAL)
    personal_cfg = mgr.build_config(personal_scope)
    assert personal_cfg["model"] == {"default": desk.settings.model(PERSONAL), "provider": "custom:borg"}
    assert personal_cfg["providers"]["borg"]["base_url"] == "http://127.0.0.1:8080/v1"
    assert personal_cfg["platforms"]["api_server"] == {"enabled": True, "host": "127.0.0.1", "port": 8650}
    assert personal_cfg["platform_toolsets"]["api_server"] == ["todo"]
    assert "mcp_servers" not in personal_cfg and personal_cfg["approvals"] == {"mode": "manual"}

    empty_coding = mgr.build_config(desk.scope(CODING))
    assert empty_coding["platform_toolsets"]["api_server"] == ["todo"] and "mcp_servers" not in empty_coding

    profile = desk.demo_project()
    desk.set_enabled_checks(CODING, ["test"])
    desk.set_mode(CODING, "ask")
    ask_scope = desk.scope(CODING)
    ask_cfg = mgr.build_config(ask_scope)
    bridge = ask_cfg["mcp_servers"]["tim-bridge"]
    assert ask_cfg["platform_toolsets"]["api_server"] == ["todo", "tim-bridge"]
    assert bridge["trust"] == "full" and bridge["env"]["BRIDGE_READ_ONLY"] == "true"
    assert bridge["env"]["BRIDGE_WORKSPACE"] == profile.root
    assert bridge["env"]["BRIDGE_WRITE_ALLOW"] == "." and bridge["env"]["BRIDGE_ALLOWED_OPERATIONS"] == ""
    assert "ide_patch_apply" not in bridge["tools"]["include"] and "build_run" not in bridge["tools"]["include"]
    assert "ide_read_file" in bridge["tools"]["include"] and "ide_write_file" not in bridge["tools"]["include"]

    desk.set_mode(CODING, "build")
    build_cfg = mgr.build_config(desk.scope(CODING))
    build_bridge = build_cfg["mcp_servers"]["tim-bridge"]
    assert build_bridge["trust"] == "untrusted"
    assert build_bridge["env"]["BRIDGE_READ_ONLY"] == "false"
    assert build_bridge["env"]["BRIDGE_ALLOWED_OPERATIONS"] == "test"
    assert "ide_patch_apply" in build_bridge["tools"]["include"] and "build_run" in build_bridge["tools"]["include"]
    assert "." in build_bridge["env"]["BRIDGE_WRITE_ALLOW"].split(",")
    assert build_bridge["env"]["BRIDGE_WORKSPACE"] == profile.root


def test_gateway_write_profile_and_api_key(desk):
    mgr = desk.gateways
    home = desk.paths.profile_home(PERSONAL)
    scope = desk.scope(PERSONAL)
    fp1 = mgr._write_profile(scope, "borg-key-1")
    cfg = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    env = read_env_file(home / ".env")
    assert cfg["platforms"]["api_server"]["port"] == 8650
    assert env["API_SERVER_PORT"] == "8650" and env["BORG_GATEWAY_KEY"] == "borg-key-1"
    assert len(env["API_SERVER_KEY"]) >= 16 and env["API_SERVER_ENABLED"] == "true"
    assert (home / "config.yaml").stat().st_mode & 0o777 == 0o600
    assert (home / ".env").stat().st_mode & 0o777 == 0o600
    key = mgr.api_key(PERSONAL)
    assert len(key) == 64 and mgr.api_key(PERSONAL) == key
    assert mgr.api_key(CODING) != key
    assert mgr._write_profile(scope, "borg-key-2") != fp1
    fp3 = mgr._write_profile(scope, "borg-key-2")
    assert fp3 == mgr._write_profile(scope, "borg-key-2")


def test_gateway_ensure_reuses_live_signature_and_restarts(desk, monkeypatch):
    mgr = desk.gateways
    scope = desk.scope(PERSONAL)
    sig = mgr._write_profile(scope, "")
    mgr.signature_path(PERSONAL).write_text(sig, encoding="utf-8")
    live = ServiceCheck(service="hermes", label="Hermes", ok=True, state="live", detail="ok")
    monkeypatch.setattr(mgr, "_live", lambda workspace: live)
    monkeypatch.setattr(mgr, "_start", lambda *a, **kw: pytest.fail("_start must not run for a live matching profile"))
    result = mgr.ensure(scope)
    assert result.ok and mgr.signatures[PERSONAL] == sig

    calls = []

    def fake_start(workspace, sig_arg, *, timeout):
        calls.append((workspace, sig_arg, timeout))
        return live

    monkeypatch.setattr(mgr, "_start", fake_start)
    result = mgr.ensure(scope, force_restart=True)
    assert result.ok and calls == [(PERSONAL, sig, 35.0)]


def test_gateway_start_missing_binary_returns_unavailable(desk, tmp_path):
    mgr = desk.gateways
    desk.settings.set("hermes_bin", str(tmp_path / "no-such-hermes"))
    result = mgr._start(PERSONAL, "sig", timeout=1.0)
    assert result.ok is False and result.state == "unavailable"
    assert "Hermes was not found" in result.detail


def test_gateway_stop_terminates_process_and_cleans_files(desk):
    mgr = desk.gateways
    home = desk.paths.profile_home(PERSONAL)
    pid_file = home / "gateway.pid"
    pid_file.write_text("999999", encoding="utf-8")

    class FakeProc:
        pid = 999999

        def __init__(self):
            self.terminated = False
            self.killed = False
            self.waits = []

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return 0

    class FakeLog:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    proc = FakeProc()
    log = FakeLog()
    mgr.procs[PERSONAL] = proc
    mgr.log_handles[PERSONAL] = log
    mgr.signatures[PERSONAL] = "sig"
    mgr.stop(PERSONAL)
    assert proc.terminated is True and log.closed is True
    assert not pid_file.exists()
    assert PERSONAL not in mgr.procs and PERSONAL not in mgr.signatures and PERSONAL not in mgr.log_handles
    mgr.stop(PERSONAL)  # idempotent when nothing is tracked
    mgr.stop_all()


def test_gateway_stop_from_pidfile_is_conservative(desk):
    mgr = desk.gateways
    home = desk.paths.profile_home(PERSONAL)
    mgr._stop_from_pidfile(PERSONAL)  # no pid file
    (home / "gateway.pid").write_text("not-a-pid", encoding="utf-8")
    mgr._stop_from_pidfile(PERSONAL)  # invalid pid
    (home / "gateway.pid").write_text("999999", encoding="utf-8")
    mgr._stop_from_pidfile(PERSONAL)  # no matching /proc entry; must not raise
    assert (home / "gateway.pid").exists()
