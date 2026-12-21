"""Detached run supervisor: keeps one Hermes run alive when the UI closes."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from .contracts import ApprovalRequest
from .hermes import HermesError
from .paths import AppPaths, _atomic_write
from .services.common import CHECK_BRIDGE_TOOLS, WRITE_BRIDGE_TOOLS, _strip_mcp_prefix


class RunSupervisor:
    """Single-owner run follower that persists events and pauses on write approvals."""

    def __init__(self, service: Any):
        self.service = service

    def _handle_approval(self, req: ApprovalRequest) -> None:
        tool = _strip_mcp_prefix(req.tool)
        if tool in WRITE_BRIDGE_TOOLS or tool in CHECK_BRIDGE_TOOLS:
            # Write and check approvals always pause for explicit user approval.
            return
        grant = self.service.match_read_grant(req)
        if grant is None:
            return
        try:
            self.service.decide_approval(
                req.id,
                "once",
                why=f"Auto-approved by task-scoped read grant {grant.id}.",
            )
        except HermesError:
            # Leave the approval pending if the runtime rejects or the grant is stale.
            pass

    def run_once(self, workspace: str, run_id: str, *, owner_token: str = "") -> dict[str, Any]:
        token = owner_token or uuid.uuid4().hex
        pid = os.getpid()
        acquired = self.service.store.acquire_run_owner(workspace, run_id, token, pid)
        if not acquired:
            return {
                "ok": False,
                "reason": "workspace_already_owned",
                "workspace": workspace,
                "run_id": run_id,
            }
        pid_file = self.service.paths.supervisor_dir / f"{workspace}.pid"
        try:
            _atomic_write(pid_file, str(pid), 0o600)
            result = self.service.attach_run(run_id, approval_precheck=self._handle_approval)
            return {
                "ok": True,
                "workspace": workspace,
                "run_id": run_id,
                "status": result.get("status", ""),
                "run": result,
            }
        finally:
            self.service.store.release_run_owner(workspace, token)
            try:
                if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(pid):
                    pid_file.unlink()
            except OSError:
                pass


def spawn_detached_supervisor(paths: AppPaths, workspace: str, run_id: str, *, owner_token: str = "") -> int | None:
    """Spawn a detached supervisor process for one live Hermes run."""
    paths.supervisor_dir.mkdir(parents=True, exist_ok=True)
    log_path = paths.supervisor_dir / f"{workspace}-{run_id}.log"
    src_root = str(Path(__file__).resolve().parents[1])
    env = os.environ.copy()
    env["AGENT_DESK_HOME"] = str(paths.root)
    existing_pp = env.get("PYTHONPATH", "")
    pp_parts = [p for p in existing_pp.split(os.pathsep) if p]
    if src_root not in pp_parts:
        env["PYTHONPATH"] = os.pathsep.join([src_root, *pp_parts])
    cmd = [
        sys.executable,
        "-m",
        "agent_desk.supervisor",
        "--home",
        str(paths.root),
        "--workspace",
        workspace,
        "--run-id",
        run_id,
    ]
    if owner_token:
        cmd.extend(["--owner-token", owner_token])
    fd: int | None = None
    try:
        fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "ab") as log_fh:
            fd = None
            proc = subprocess.Popen(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        return int(proc.pid)
    except OSError:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Desk detached run supervisor")
    parser.add_argument("--home", default="", help="Agent Desk home directory")
    parser.add_argument("--workspace", required=True, help="Workspace name (personal or coding)")
    parser.add_argument("--run-id", required=True, help="Local or remote run id to attach to")
    parser.add_argument("--owner-token", default="", help="Optional transferred workspace owner lease token")
    args = parser.parse_args(argv)

    from .service import Service

    paths = AppPaths(root=Path(args.home).expanduser().resolve()) if args.home else AppPaths.default()
    service = Service(paths=paths)
    outcome = RunSupervisor(service).run_once(args.workspace, args.run_id, owner_token=args.owner_token)
    print(json.dumps(outcome, ensure_ascii=False, default=str))
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
