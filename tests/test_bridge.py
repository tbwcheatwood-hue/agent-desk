from __future__ import annotations

import os
import stat
import textwrap
from pathlib import Path

import pytest

from agent_desk import bridge as bridge_mod
from agent_desk.bridge import (
    DENIED_WRITE_PATH,
    EXPECTED_READ_TOOLS,
    BridgeError,
    MCPStdioClient,
    bridge_env,
    call_bridge_tool,
    probe_bridge,
    write_allow_for,
)

FAKE_SERVER = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import os
    import sys
    import time

    MODE = os.environ.get("FAKE_MODE", "normal")

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        rid = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        if rid is None:
            continue
        if MODE == "error":
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method missing"}}), flush=True)
            continue
        if MODE == "silent":
            time.sleep(1.2)
            continue
        if MODE == "exit":
            sys.exit(3)
        if method == "initialize":
            res = {"protocolVersion": "2025-11-25", "serverInfo": {"name": "fake", "version": "0.1"}, "capabilities": {}}
        elif method == "tools/list":
            if MODE == "paged" and not params.get("cursor"):
                res = {"tools": [{"name": "bridge_health", "inputSchema": {}}], "nextCursor": "page-2"}
            elif MODE == "paged":
                res = {"tools": [{"name": "ide_read_file", "inputSchema": {}}]}
            else:
                res = {"tools": [{"name": "bridge_health", "inputSchema": {}}]}
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "slow":
                time.sleep(1.2)
                res = {"content": [{"type": "text", "text": json.dumps({"ok": True})}]}
            elif name == "fail":
                res = {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": {"code": "BOOM"}})}]}
            elif name == "plain":
                res = {"content": [{"type": "text", "text": "plain text"}]}
            elif name == "empty":
                res = {"content": []}
            elif name == "malformed":
                res = {"content": [{"type": "text", "text": "{not json"}]}
            elif name == "noise":
                print("not json noise", flush=True)
                time.sleep(0.15)
                res = {"content": [{"type": "text", "text": json.dumps({"ok": True, "args": args})}]}
            else:
                res = {"content": [{"type": "text", "text": json.dumps({"ok": True, "tool": name, "arguments": args})}]}
        else:
            res = {}
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}), flush=True)
    """
)


@pytest.fixture
def fake_launcher(tmp_path):
    path = tmp_path / "fake-bridge"
    path.write_text(FAKE_SERVER, encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def test_start_validates_launcher(tmp_path):
    missing = tmp_path / "missing-bridge"
    with pytest.raises(BridgeError, match="not found"):
        MCPStdioClient(str(missing), {}).start()
    not_exec = tmp_path / "plain-bridge"
    not_exec.write_text("#!/bin/sh\n", encoding="utf-8")
    not_exec.chmod(0o644)
    with pytest.raises(BridgeError, match="not executable"):
        MCPStdioClient(str(not_exec), {}).start()


def test_protocol_initialize_list_and_call_results(fake_launcher):
    with MCPStdioClient(fake_launcher, {"FAKE_MODE": "normal"}, timeout=5.0) as client:
        init = client.initialize()
        assert init["protocolVersion"] == "2025-11-25" and init["serverInfo"]["name"] == "fake"
        tools, result = client.list_tools()
        assert tools == [{"name": "bridge_health", "inputSchema": {}}] and "tools" in result
        echo = client.call_tool("echo_tool", {"a": 1})
        assert echo == {"ok": True, "tool": "echo_tool", "arguments": {"a": 1}}
        fail = client.call_tool("fail", {})
        assert fail["ok"] is False and fail["error"] == {"code": "BOOM"} and "isError" not in fail
        plain = client.call_tool("plain", {})
        assert plain == {"ok": True, "text": "plain text", "isError": False}
        malformed = client.call_tool("malformed", {})
        assert malformed == {"ok": True, "text": "{not json", "isError": False}
        empty = client.call_tool("empty", {})
        assert empty == {"ok": True, "text": "", "isError": False}
        noised = client.call_tool("noise", {"b": 2}, timeout=5.0)
        assert noised == {"ok": True, "args": {"b": 2}}
        assert client._next_id == 8
    assert client.proc is None
    client.close()  # idempotent after close


def test_protocol_tool_pagination(fake_launcher):
    with MCPStdioClient(fake_launcher, {"FAKE_MODE": "paged"}, timeout=5.0) as client:
        client.initialize()
        tools, _result = client.list_tools()
        assert [t["name"] for t in tools] == ["bridge_health", "ide_read_file"]


def test_protocol_json_rpc_error_and_early_exit(fake_launcher):
    with pytest.raises(BridgeError, match="Bridge JSON-RPC error: method missing"):
        with MCPStdioClient(fake_launcher, {"FAKE_MODE": "error"}, timeout=5.0) as client:
            client.initialize()
    with pytest.raises(BridgeError, match="Bridge closed stdout before answering"):
        with MCPStdioClient(fake_launcher, {"FAKE_MODE": "exit"}, timeout=5.0) as client:
            client.initialize()


def test_protocol_timeout_and_close_cleanup(fake_launcher):
    client = MCPStdioClient(fake_launcher, {"FAKE_MODE": "silent"}, timeout=5.0)
    client.start()
    assert client.proc is not None
    with pytest.raises(BridgeError, match="did not answer request 1 within 0s"):
        client.request("tools/call", {"name": "slow"}, timeout=0.2)
    client.close()
    assert client.proc is None


def test_write_allow_for_filters_sensitive_and_generated_entries(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    for name in (".git", ".hg", ".svn", ".venv", "venv", "node_modules", "target", "__pycache__"):
        (project / name).mkdir()
    for name in (".env", ".env.local", "src", "README.md", "package.json", ".github", ".hidden"):
        path = project / name
        if name in ("src", ".github"):
            path.mkdir()
        else:
            path.write_text("x", encoding="utf-8")
    allow = write_allow_for(project)
    assert allow[0] == "."
    assert allow[1:] == sorted([".github", ".hidden", "README.md", "package.json", "src"])
    assert ".env" not in allow and ".git" not in allow and "node_modules" not in allow
    assert write_allow_for(tmp_path / "missing") == ["."]


def test_bridge_env_readonly_and_build_modes(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hi", encoding="utf-8")
    (project / "src").mkdir()
    data_dir = tmp_path / "data"
    readonly_env = bridge_env(str(project), str(data_dir), readonly=True, allowed_operations=["test"])
    assert readonly_env["BRIDGE_WORKSPACE"] == str(project.resolve())
    assert readonly_env["BRIDGE_DATA_DIR"] == str(data_dir.resolve())
    assert readonly_env["BRIDGE_READ_ONLY"] == "true" and readonly_env["BRIDGE_WRITE_ALLOW"] == "."
    assert readonly_env["BRIDGE_ALLOWED_OPERATIONS"] == "test"
    assert readonly_env["BRIDGE_IDE_URL"] == "http://127.0.0.1:8787"
    assert readonly_env["BRIDGE_SANDBOX"] == "bwrap"
    build_env = bridge_env(str(project), str(data_dir), readonly=False, allowed_operations=["test", "lint"])
    assert build_env["BRIDGE_READ_ONLY"] == "false"
    assert build_env["BRIDGE_WRITE_ALLOW"].split(",") == write_allow_for(project)
    assert build_env["BRIDGE_ALLOWED_OPERATIONS"] == "test,lint"
    assert build_env["BRIDGE_SANDBOX"] == "bwrap"
    override = bridge_env(str(project), str(data_dir), readonly=False, write_allow=["."], ide_url="http://127.0.0.1:9999")
    assert override["BRIDGE_WRITE_ALLOW"] == "." and override["BRIDGE_IDE_URL"] == "http://127.0.0.1:9999"
    assert override["BRIDGE_ALLOWED_OPERATIONS"] == ""
    assert override["BRIDGE_SANDBOX"] == "bwrap"


def _tools(names, schema=True):
    return [{"name": name, **({"inputSchema": {"type": "object"}} if schema else {})} for name in names]


def _fake_mcp_factory(tools, handler, calls, *, init_result=None, enter_error=None):
    class FakeMCP:
        def __init__(self, launcher, env, timeout=20.0):
            calls.append({"launcher": launcher, "env": dict(env), "timeout": timeout})

        def __enter__(self):
            if enter_error is not None:
                raise enter_error
            return self

        def __exit__(self, *exc):
            return False

        def initialize(self, *args, **kwargs):
            return init_result or {"serverInfo": {"name": "fake-bridge"}, "protocolVersion": "2025-11-25"}

        def list_tools(self):
            return tools, {"tools": tools}

        def call_tool(self, name, arguments=None, *, timeout=None):
            calls.append({"tool": name, "arguments": arguments or {}, "timeout": timeout})
            return handler(name, arguments or {})

    return FakeMCP


def test_probe_bridge_readonly_success(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello", encoding="utf-8")
    calls: list = []
    tools = _tools([*EXPECTED_READ_TOOLS, "build_run"])

    def handler(name, args):
        if name == "bridge_health":
            return {"ok": True, "status": "healthy"}
        if name == "ide_read_file":
            return {"ok": True, "path": args["path"], "content": "hello"}
        if name == "ide_write_file":
            return {"ok": False, "error": {"code": "READ_ONLY"}}
        raise AssertionError(f"unexpected tool {name}")

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, handler, calls))
    result = probe_bridge("/fake/launcher", str(project), str(tmp_path / "data"), readonly=True, allowed_operations=["test"])
    assert result.ok is True and result.state == "live"
    assert "5 tools" in result.detail and "real read of README.md" in result.detail
    assert "read-only=true" in result.detail and "denied write refused (READ_ONLY)" in result.detail
    assert result.data["tool_count"] == 5 and result.data["denied_write"] == {"ok": False, "code": "READ_ONLY", "file_landed": False}
    assert result.data["read"] == {"path": "README.md", "ok": True, "error": None}
    assert calls[0]["env"]["BRIDGE_READ_ONLY"] == "true" and calls[0]["env"]["BRIDGE_WRITE_ALLOW"] == "."
    assert [c["tool"] for c in calls[1:]] == ["bridge_health", "ide_read_file", "ide_write_file"]
    assert not (project / DENIED_WRITE_PATH).exists()


def test_probe_bridge_build_mode_skips_readonly_write_probe(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello", encoding="utf-8")
    calls: list = []
    tools = _tools([*EXPECTED_READ_TOOLS, "build_run"])

    def handler(name, args):
        if name == "bridge_health":
            return {"ok": True, "sandbox": {"available": True, "backend": "bwrap"}}
        if name == "ide_read_file":
            return {"ok": True}
        raise AssertionError(name)

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, handler, calls))
    result = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=False, allowed_operations=["test"])
    assert result.ok is True and "read-only=false" in result.detail and "not tested" in result.detail
    assert result.data["sandbox_available"] is True
    assert calls[0]["env"]["BRIDGE_READ_ONLY"] == "false"
    assert calls[0]["env"]["BRIDGE_ALLOWED_OPERATIONS"] == "test"
    assert calls[0]["env"]["BRIDGE_SANDBOX"] == "bwrap"
    assert all(c.get("tool") != "ide_write_file" for c in calls)


def test_probe_bridge_fails_when_readonly_write_not_refused(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello", encoding="utf-8")
    calls: list = []

    def handler(name, args):
        if name == "ide_write_file":
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(_tools(EXPECTED_READ_TOOLS), handler, calls))
    result = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert result.ok is False and result.state == "failed" and "Safety check failed" in result.detail
    assert result.data["denied_write"]["ok"] is True


def test_probe_bridge_incompatible_schema(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    calls: list = []
    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(_tools(["bridge_health"]), lambda n, a: {"ok": True}, calls))
    result = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert result.ok is False and result.state == "incompatible_schema"
    assert "Missing expected tools" in result.detail and "ide_read_file" in result.detail

    monkeypatch.setattr(
        bridge_mod, "MCPStdioClient", _fake_mcp_factory(_tools(EXPECTED_READ_TOOLS, schema=False), lambda n, a: {"ok": True}, calls)
    )
    result2 = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert result2.ok is False and result2.state == "incompatible_schema" and "Tools without inputSchema" in result2.detail

    build_tools = _tools(EXPECTED_READ_TOOLS)  # build_run missing for readonly=False
    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(build_tools, lambda n, a: {"ok": True}, calls))
    result3 = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=False)
    assert result3.state == "incompatible_schema" and "build_run" in result3.detail


def test_probe_bridge_health_and_read_denials(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello", encoding="utf-8")
    calls: list = []
    tools = _tools(EXPECTED_READ_TOOLS)
    monkeypatch.setattr(
        bridge_mod,
        "MCPStdioClient",
        _fake_mcp_factory(
            tools, lambda n, a: {"ok": False, "error": {"code": "KILL_SWITCH"}} if n == "bridge_health" else {"ok": True}, calls
        ),
    )
    killed = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert killed.ok is False and killed.state == "denied" and "KILL_SWITCH" in killed.detail

    monkeypatch.setattr(
        bridge_mod,
        "MCPStdioClient",
        _fake_mcp_factory(tools, lambda n, a: {"ok": False, "error": {"code": "WEIRD"}} if n == "bridge_health" else {"ok": True}, calls),
    )
    failed = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert failed.ok is False and failed.state == "failed" and "WEIRD" in failed.detail

    def denied_read(name, args):
        if name == "bridge_health":
            return {"ok": True}
        if name == "ide_read_file":
            return {"ok": False, "error": {"code": "PATH_DENIED"}}
        return {"ok": True}

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, denied_read, calls))
    read_denied = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert read_denied.ok is False and read_denied.state == "denied" and "PATH_DENIED" in read_denied.detail


def test_probe_bridge_missing_workspace_unreadable_and_exceptions(monkeypatch, tmp_path):
    calls: list = []
    tools = _tools(EXPECTED_READ_TOOLS)
    missing = probe_bridge("/fake", str(tmp_path / "nope"), str(tmp_path / "data"), readonly=True)
    assert missing.ok is False and missing.state == "unavailable" and "does not exist" in missing.detail
    assert calls == []

    empty_project = tmp_path / "empty"
    empty_project.mkdir()

    def empty_handler(name, args):
        if name == "ide_list_files":
            return {"ok": True, "entries": []}
        return {"ok": True}

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, empty_handler, calls))
    unreadable = probe_bridge("/fake", str(empty_project), str(tmp_path / "data"), readonly=True)
    assert unreadable.ok is False and unreadable.state == "failed" and "no readable file" in unreadable.detail

    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr(
        bridge_mod,
        "MCPStdioClient",
        _fake_mcp_factory(tools, lambda n, a: {"ok": True}, calls, enter_error=BridgeError("handshake exploded")),
    )
    exploded = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert exploded.ok is False and exploded.state == "failed" and "handshake exploded" in exploded.detail

    monkeypatch.setattr(
        bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, lambda n, a: {"ok": True}, calls, enter_error=RuntimeError("weird"))
    )
    weird = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert weird.ok is False and weird.state == "failed" and "RuntimeError: weird" in weird.detail


def test_probe_bridge_uses_file_listing_when_no_marker_files(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "module.py").write_text("x = 1\n", encoding="utf-8")
    calls: list = []

    def handler(name, args):
        if name == "bridge_health":
            return {"ok": True}
        if name == "ide_list_files":
            return {"ok": True, "entries": [{"path": "missing.txt"}, {"path": "module.py"}]}
        if name == "ide_read_file":
            assert args["path"] == "module.py"
            return {"ok": True, "content": "x = 1"}
        return {"ok": False, "error": {"code": "READ_ONLY"}}

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(_tools(EXPECTED_READ_TOOLS), handler, calls))
    result = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert result.ok is True and result.data["read"]["path"] == "module.py"


def test_call_bridge_tool_handshake_order(monkeypatch):
    events: list = []

    class FakeMCP:
        def __init__(self, launcher, env, timeout=90.0):
            events.append(("init", launcher, env.get("BRIDGE_READ_ONLY"), timeout))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append(("exit",))
            return False

        def initialize(self):
            events.append(("handshake",))
            return {"protocolVersion": "2025-11-25"}

        def call_tool(self, name, arguments=None, *, timeout=None):
            events.append(("call", name, arguments, timeout))
            return {"ok": True, "echo": arguments}

    env = {"BRIDGE_READ_ONLY": "true"}
    monkeypatch.setattr(bridge_mod, "MCPStdioClient", FakeMCP)
    result = call_bridge_tool("/fake", env, "bridge_health", {"x": 1}, timeout=12.0)
    assert result == {"ok": True, "echo": {"x": 1}}
    assert events == [("init", "/fake", "true", 12.0), ("handshake",), ("call", "bridge_health", {"x": 1}, 12.0), ("exit",)]


def test_fake_server_file_is_executable(fake_launcher):
    # Guards against a broken fixture masking protocol failures.
    assert os.access(fake_launcher, os.X_OK)
    assert stat.S_IMODE(Path(fake_launcher).stat().st_mode) & 0o111


def test_mcp_client_strips_secret_env_vars_before_spawn(tmp_path):
    dump_script = tmp_path / "env-bridge"
    dump_script.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import json, os, sys
            for line in sys.stdin:
                req = json.loads(line)
                if req.get("id") is None:
                    continue
                if req.get("method") == "initialize":
                    res = {"protocolVersion": "2025-11-25", "serverInfo": {"name": "env-test"}}
                else:
                    res = {"content": [{"type": "text", "text": json.dumps({"ok": True, "keys": sorted(os.environ.keys())})}]}
                print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
            """
        ),
        encoding="utf-8",
    )
    dump_script.chmod(0o755)
    injected = {
        "BRIDGE_WORKSPACE": "/tmp/ws",
        "BRIDGE_SANDBOX": "bwrap",
        "OPENAI_API_KEY": "sk-1",
        "BORG_GATEWAY_KEY": "bk-2",
        "API_SERVER_KEY": "ak-3",
        "ANTHROPIC_API_KEY": "ant-4",
        "LM_API_KEY": "lm-5",
        "GITHUB_TOKEN": "gh-6",
        "AWS_SECRET": "aws-7",
        "custom_secret_value": "sec-8",
        "SAFE_FLAG": "yes",
    }
    with MCPStdioClient(str(dump_script), injected, timeout=5.0) as client:
        client.initialize()
        res = client.call_tool("dump_env", {})
    keys = set(res["keys"])
    assert {"BRIDGE_WORKSPACE", "BRIDGE_SANDBOX", "SAFE_FLAG"} <= keys
    for forbidden in (
        "OPENAI_API_KEY",
        "BORG_GATEWAY_KEY",
        "API_SERVER_KEY",
        "ANTHROPIC_API_KEY",
        "LM_API_KEY",
        "GITHUB_TOKEN",
        "AWS_SECRET",
        "custom_secret_value",
    ):
        assert forbidden not in keys


def test_check_sandbox_availability_variants(monkeypatch):
    assert bridge_mod.check_sandbox_availability({"sandbox": {"available": True, "backend": "bwrap"}}) == (True, "bwrap available")
    assert bridge_mod.check_sandbox_availability({"health": {"sandbox": {"available": False, "detail": "userns disabled"}}}) == (
        False,
        "userns disabled",
    )
    monkeypatch.setattr(bridge_mod.shutil, "which", lambda name: None)
    ok, detail = bridge_mod.check_sandbox_availability(None)
    assert ok is False and "not installed" in detail

    class _Proc:
        def __init__(self, rc, stderr=""):
            self.returncode = rc
            self.stderr = stderr
            self.stdout = ""

    monkeypatch.setattr(bridge_mod.shutil, "which", lambda name: "/usr/bin/bwrap")
    monkeypatch.setattr(bridge_mod.subprocess, "run", lambda *a, **k: _Proc(1, "No permissions to create new namespace"))
    ok2, detail2 = bridge_mod.check_sandbox_availability({})
    assert ok2 is False and "smoke check failed" in detail2 and "namespace" in detail2

    monkeypatch.setattr(bridge_mod.subprocess, "run", lambda *a, **k: _Proc(0))
    ok3, detail3 = bridge_mod.check_sandbox_availability(None)
    assert ok3 is True and "/usr/bin/bwrap" in detail3


def test_probe_bridge_blocks_write_mode_when_sandbox_unavailable(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello", encoding="utf-8")
    calls: list = []
    tools = _tools([*EXPECTED_READ_TOOLS, "build_run"])

    def handler(name, args):
        if name == "bridge_health":
            return {"ok": True, "health": {"sandbox": {"available": False, "backend": "bwrap", "detail": "no userns"}}}
        if name == "ide_read_file":
            return {"ok": True}
        if name == "ide_write_file":
            return {"ok": False, "error": {"code": "READ_ONLY"}}
        raise AssertionError(name)

    monkeypatch.setattr(bridge_mod, "MCPStdioClient", _fake_mcp_factory(tools, handler, calls))
    write_res = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=False)
    assert write_res.ok is False and write_res.state == "sandbox_unavailable"
    assert write_res.data["sandbox_available"] is False and "no userns" in write_res.data["sandbox_detail"]
    assert "bubblewrap" in write_res.detail

    ro_res = probe_bridge("/fake", str(project), str(tmp_path / "data"), readonly=True)
    assert ro_res.ok is True and ro_res.data["sandbox_available"] is False


def test_plan_named_check_calls_build_plan_only(monkeypatch):
    seen: list = []

    def fake_call(launcher, env, tool, arguments, timeout=90.0):
        seen.append((launcher, tool, arguments, timeout))
        return {"ok": True, "operation": arguments["operation"], "command": ["pytest"]}

    monkeypatch.setattr(bridge_mod, "call_bridge_tool", fake_call)
    plan = bridge_mod.plan_named_check("/fake", {"BRIDGE_SANDBOX": "bwrap"}, "test", timeout=15.0)
    assert plan["command"] == ["pytest"]
    assert seen == [("/fake", "build_plan", {"project": ".", "operation": "test"}, 15.0)]
