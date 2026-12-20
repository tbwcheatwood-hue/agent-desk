"""Minimal local stdio MCP client for Tim's MCP Bridge + real handshake probes."""

from __future__ import annotations

import json
import os
import select
import subprocess
import time
from pathlib import Path
from typing import Any

from .contracts import ServiceCheck

PROTOCOL_VERSION = "2025-11-25"
EXPECTED_READ_TOOLS = ("bridge_health", "ide_read_file", "ide_list_files", "ide_search_text")
DENIED_WRITE_PATH = ".agent-desk-denied-probe.tmp"


class BridgeError(RuntimeError):
    pass


class MCPStdioClient:
    """Newline-delimited JSON-RPC over stdio, with one deadline per step."""

    def __init__(self, launcher: str, env: dict[str, str], timeout: float = 20.0):
        self.launcher = launcher
        self.env = env
        self.timeout = timeout
        self.proc: subprocess.Popen[str] | None = None
        self._next_id = 0

    def __enter__(self) -> "MCPStdioClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def start(self) -> None:
        if not Path(self.launcher).is_file():
            raise BridgeError(f"Bridge launcher not found: {self.launcher}. Install Tim's MCP Bridge or choose its launcher in Setup.")
        if not os.access(self.launcher, os.X_OK):
            raise BridgeError(f"Bridge launcher is not executable: {self.launcher}")
        clean_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", str(Path.home())),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONUNBUFFERED": "1",
        }
        clean_env.update(self.env)
        self.proc = subprocess.Popen(
            [self.launcher],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=clean_env,
            start_new_session=True,
        )

    def _send(self, payload: dict[str, Any]) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _read_response(self, req_id: int, timeout: float) -> dict[str, Any]:
        assert self.proc and self.proc.stdout
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeError(f"Bridge did not answer request {req_id} within {timeout:.0f}s")
            ready, _, _ = select.select([self.proc.stdout], [], [], remaining)
            if not ready:
                continue
            line = self.proc.stdout.readline()
            if line == "":
                stderr = ""
                try:
                    if self.proc.stderr:
                        stderr = self.proc.stderr.read()[-500:]
                except OSError:
                    pass
                raise BridgeError("Bridge closed stdout before answering." + (f" {stderr.strip()}" if stderr.strip() else ""))
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == req_id:
                if "error" in msg:
                    err = msg["error"]
                    raise BridgeError(f"Bridge JSON-RPC error: {err.get('message') if isinstance(err, dict) else err}")
                result = msg.get("result")
                return result if isinstance(result, dict) else {"value": result}

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        return self._read_response(req_id, timeout if timeout is not None else self.timeout)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self, client_name: str = "agent-desk", client_version: str = "0.1.0") -> dict[str, Any]:
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": client_version},
            },
            timeout=min(self.timeout, 20.0),
        )
        self.notify("notifications/initialized", {})
        return result

    def list_tools(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        result: dict[str, Any] = {}
        for _ in range(20):
            params: dict[str, Any] = {"cursor": cursor} if cursor else {}
            result = self.request("tools/list", params)
            batch = result.get("tools") or []
            if isinstance(batch, list):
                tools.extend(t for t in batch if isinstance(t, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools, result

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
        content = result.get("content") if isinstance(result, dict) else None
        text_parts = []
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    text_parts.append(str(part.get("text", "")))
        text = "\n".join(text_parts).strip()
        parsed: Any = None
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if isinstance(parsed, dict):
            if result.get("isError"):
                parsed.setdefault("ok", False)
            return parsed
        return {"ok": not bool(result.get("isError")), "text": text, "isError": bool(result.get("isError"))}

    def close(self) -> None:
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), 15)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), 9)
                except OSError:
                    proc.kill()
        self.proc = None


def write_allow_for(workspace_root: str | Path) -> list[str]:
    """Write allowlist for a workspace that is exactly one approved project.

    Tim's MCP Bridge checks ``build_run`` against the literal entry ``"."`` and
    checks patch/file writes against the first path component. The workspace is
    the approved project itself, so every non-protected top-level entry belongs
    to the same approved project. ``"."`` covers the project root for the build
    runner; the top-level names let the agent patch files inside this project
    and nothing outside it.
    """
    root = Path(workspace_root).resolve()
    skip = {".git", ".hg", ".svn", ".venv", "venv", "node_modules", "target", "__pycache__"}
    names = ["."]
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            name = entry.name
            if name in skip or name.startswith(".env"):
                continue
            names.append(name)
    except OSError:
        pass
    return names


def bridge_env(
    workspace_root: str,
    data_dir: str,
    *,
    readonly: bool,
    allowed_operations: list[str] | None = None,
    ide_url: str = "http://127.0.0.1:8787",
    write_allow: list[str] | None = None,
) -> dict[str, str]:
    root = str(Path(workspace_root).resolve())
    if readonly:
        allow = "."  # unused while read-only; never advertise write scope
    else:
        allow = ",".join(write_allow if write_allow is not None else write_allow_for(root))
    env = {
        "BRIDGE_WORKSPACE": root,
        "BRIDGE_DATA_DIR": str(Path(data_dir).resolve()),
        "BRIDGE_READ_ONLY": "true" if readonly else "false",
        "BRIDGE_WRITE_ALLOW": allow,
        "BRIDGE_ALLOWED_OPERATIONS": ",".join(allowed_operations or []),
        "BRIDGE_IDE_URL": ide_url,
    }
    return env


def call_bridge_tool(launcher: str, env: dict[str, str], tool: str, arguments: dict[str, Any], timeout: float = 90.0) -> dict[str, Any]:
    """Open one real stdio session, handshake, call one tool, and close."""
    with MCPStdioClient(launcher, env, timeout=timeout) as client:
        client.initialize()
        return client.call_tool(tool, arguments, timeout=timeout)


def probe_bridge(
    launcher: str,
    workspace_root: str,
    data_dir: str,
    *,
    readonly: bool,
    allowed_operations: list[str] | None = None,
    read_path: str | None = None,
    test_denied_write: bool = True,
) -> ServiceCheck:
    """Real handshake, real read, and a denied write in the approved scope."""
    t0 = time.perf_counter()
    root = Path(workspace_root).resolve()
    if not root.is_dir():
        return ServiceCheck(
            service="bridge",
            label="Tim's MCP Bridge",
            ok=False,
            state="unavailable",
            detail=f"Approved workspace does not exist: {root}",
            checked_at=time.time(),
        )
    env = bridge_env(str(root), data_dir, readonly=readonly, allowed_operations=allowed_operations)
    data: dict[str, Any] = {"workspace": str(root), "readonly": readonly, "allowed_operations": allowed_operations or []}
    try:
        with MCPStdioClient(launcher, env, timeout=20.0) as client:
            init = client.initialize()
            tools, list_result = client.list_tools()
            names = [str(t.get("name")) for t in tools]
            data["server"] = init.get("serverInfo") or {}
            data["protocol"] = init.get("protocolVersion") or ""
            data["tool_count"] = len(names)
            data["tools"] = names
            missing_schema = [t.get("name") for t in tools if not isinstance(t.get("inputSchema"), dict)]
            missing_expected = [n for n in EXPECTED_READ_TOOLS if n not in names]
            if not readonly and "build_run" not in names:
                missing_expected.append("build_run")
            if missing_schema or missing_expected:
                return ServiceCheck(
                    service="bridge",
                    label="Tim's MCP Bridge",
                    ok=False,
                    state="incompatible_schema",
                    detail=(
                        "Bridge answered, but its tool schema does not match Agent Desk."
                        + (f" Tools without inputSchema: {', '.join(map(str, missing_schema[:5]))}." if missing_schema else "")
                        + (f" Missing expected tools: {', '.join(missing_expected)}." if missing_expected else "")
                    ),
                    checked_at=time.time(),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    data=data,
                )
            health = client.call_tool("bridge_health", {})
            data["health"] = health
            if not health.get("ok", False):
                err = health.get("error") or {}
                code = err.get("code") if isinstance(err, dict) else ""
                return ServiceCheck(
                    service="bridge",
                    label="Tim's MCP Bridge",
                    ok=False,
                    state="denied" if code in ("KILL_SWITCH", "PATH_DENIED", "READ_ONLY") else "failed",
                    detail=f"Bridge handshake passed, but bridge_health failed: {code or health.get('text', '')}",
                    checked_at=time.time(),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    data=data,
                )

            # Real read from the approved project only.
            candidate = read_path
            if not candidate:
                for name in ("README.md", "pyproject.toml", "package.json", "Cargo.toml"):
                    if (root / name).is_file():
                        candidate = name
                        break
            if not candidate:
                files = client.call_tool("ide_list_files", {"directory": ".", "depth": 2})
                data["list_files"] = files
                entries = (files.get("entries") or files.get("files") or []) if isinstance(files, dict) else []
                for entry in entries:
                    p = entry.get("path") if isinstance(entry, dict) else str(entry)
                    if p and not p.endswith("/") and (root / p).is_file():
                        candidate = p
                        break
            read_ok = False
            if candidate:
                res = client.call_tool("ide_read_file", {"path": candidate})
                data["read"] = {"path": candidate, "ok": bool(res.get("ok")), "error": res.get("error")}
                read_ok = bool(res.get("ok"))
                if not read_ok:
                    err = res.get("error") or {}
                    code = err.get("code") if isinstance(err, dict) else ""
                    if code in ("PATH_DENIED", "READ_ONLY", "APPROVAL_REQUIRED"):
                        return ServiceCheck(
                            service="bridge",
                            label="Tim's MCP Bridge",
                            ok=False,
                            state="denied",
                            detail=f"Handshake passed, but the test read of {candidate} was denied ({code}).",
                            checked_at=time.time(),
                            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                            data=data,
                        )
            if not read_ok:
                return ServiceCheck(
                    service="bridge",
                    label="Tim's MCP Bridge",
                    ok=False,
                    state="failed",
                    detail="Handshake passed, but no readable file was found in the approved project.",
                    checked_at=time.time(),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    data=data,
                )

            # Denied write: read-only bridge must refuse it and leave no file behind.
            if test_denied_write and readonly:
                denied = client.call_tool(
                    "ide_write_file", {"path": DENIED_WRITE_PATH, "content": "should not be written", "approve": False}
                )
                err = denied.get("error") or {}
                code = err.get("code") if isinstance(err, dict) else ""
                landed = (root / DENIED_WRITE_PATH).exists()
                data["denied_write"] = {"ok": bool(denied.get("ok")), "code": code, "file_landed": landed}
                if denied.get("ok") or landed or code not in ("READ_ONLY", "APPROVAL_REQUIRED", "WRITE_SCOPE"):
                    return ServiceCheck(
                        service="bridge",
                        label="Tim's MCP Bridge",
                        ok=False,
                        state="failed",
                        detail=f"Safety check failed: a read-only write was not refused cleanly (code={code or 'none'}, file_landed={landed}).",
                        checked_at=time.time(),
                        latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                        data=data,
                    )
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ServiceCheck(
                service="bridge",
                label="Tim's MCP Bridge",
                ok=True,
                state="live",
                detail=(
                    f"Live handshake passed: {len(names)} tools, real read of {candidate}, "
                    f"read-only={str(readonly).lower()}, denied write refused ({data.get('denied_write', {}).get('code', 'not tested')})."
                ),
                checked_at=time.time(),
                latency_ms=latency,
                data=data,
            )
    except BridgeError as exc:
        return ServiceCheck(
            service="bridge",
            label="Tim's MCP Bridge",
            ok=False,
            state="failed",
            detail=str(exc),
            checked_at=time.time(),
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            data=data,
        )
    except Exception as exc:  # noqa: BLE001 - an honest failed check
        return ServiceCheck(
            service="bridge",
            label="Tim's MCP Bridge",
            ok=False,
            state="failed",
            detail=f"Bridge probe failed: {type(exc).__name__}: {exc}",
            checked_at=time.time(),
            data=data,
        )
