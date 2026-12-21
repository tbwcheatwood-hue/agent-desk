"""Task-scoped read grants, approval enrichment, freshness checks, and execution tracking."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any

from ..bridge import check_sandbox_availability
from ..contracts import CODING, ApprovalRequest, ReadGrant, RunEvent, WorkspaceScope
from ..hermes import redact_text
from ..workspace import ScopeError
from ..worktrees import compute_worktree_diff, verify_expected_base_hashes
from .common import CHECK_BRIDGE_TOOLS, READ_ONLY_BRIDGE_TOOLS, WRITE_BRIDGE_TOOLS
from .context import ServiceContext

_MAX_READ_GRANT_TTL = 24 * 60 * 60.0
_PATH_ARG_KEYS = ("path", "file", "directory", "dir", "root")
_PATH_LIST_KEYS = ("paths", "files")


def _parse_action_args(action: str) -> dict[str, Any]:
    raw = (action or "").strip()
    if not raw or not raw.startswith("{"):
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_paths(args: dict[str, Any], affected_files: list[str] | None = None) -> list[str]:
    if affected_files:
        return [str(p) for p in affected_files if p]
    found: list[str] = []
    seen: set[str] = set()
    for key in _PATH_ARG_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip() and val not in seen:
            seen.add(val)
            found.append(val)
    for key in _PATH_LIST_KEYS:
        val = args.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip() and item not in seen:
                    seen.add(item)
                    found.append(item)
    return found


def _normalize_grant_path(root: Path, raw_path: str) -> str:
    text = (raw_path or "").strip()
    if not text or "\x00" in text:
        raise ScopeError(f"Invalid read grant path: {raw_path!r}")
    p = Path(text)
    if p.is_absolute():
        resolved = p.resolve(strict=False)
    else:
        if ".." in p.parts:
            raise ScopeError(f"Read grant path must not traverse outside the project root: {raw_path}")
        resolved = (root / p).resolve(strict=False)
    if not resolved.is_relative_to(root):
        raise ScopeError(f"Read grant path escapes project root: {raw_path}")
    rel = resolved.relative_to(root)
    return "." if rel == Path(".") else rel.as_posix()


def _is_path_within(root: Path, allowed_resolved: list[Path], candidate: str) -> bool:
    if not candidate or "\x00" in candidate:
        return False
    p = Path(candidate)
    if p.is_absolute():
        cand_resolved = p.resolve(strict=False)
    else:
        if ".." in p.parts:
            return False
        cand_resolved = (root / p).resolve(strict=False)
    if not cand_resolved.is_relative_to(root):
        return False
    return any(cand_resolved == ap or cand_resolved.is_relative_to(ap) for ap in allowed_resolved)


def _diff_hash(diff: str) -> str:
    return hashlib.sha256(diff.encode("utf-8")).hexdigest() if diff else ""


def _command_text(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(x) for x in value).strip()
    return str(value or "").strip()


class ApprovalMixin(ServiceContext):
    # -- task-scoped read grants ----------------------------------------------------
    def create_read_grant(
        self,
        workspace: str,
        run_id: str,
        session_id: str,
        allowed_paths: list[str],
        *,
        tools: list[str] | None = None,
        ttl_seconds: float = 1800.0,
    ) -> ReadGrant:
        """Create a time-bounded, path-scoped grant limited to read-only Coding tools."""
        if workspace != CODING:
            raise ScopeError("Read grants are only supported in the Coding workspace.")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if tools is None:
            chosen_tools = sorted(READ_ONLY_BRIDGE_TOOLS)
        else:
            invalid = [t for t in tools if t not in READ_ONLY_BRIDGE_TOOLS]
            if invalid:
                raise ValueError(f"Non-read-only tools cannot be added to a read grant: {', '.join(invalid)}.")
            chosen_tools = sorted(set(tools))
            if not chosen_tools:
                raise ValueError("At least one read-only tool must be specified.")
        if not allowed_paths:
            raise ValueError("allowed_paths must contain at least one path.")

        scope = self.scope(CODING)
        canonical_root = scope.canonical_project_root or scope.project_root or ""
        if not canonical_root:
            raise ScopeError("Approve a project before creating a read grant.")

        wt = self.store.get_active_worktree_for_session(CODING, session_id) if session_id else None
        worktree_root = ""
        if wt is not None and wt.canonical_root == canonical_root and Path(wt.worktree_path).is_dir():
            worktree_root = wt.worktree_path
        active_root = Path(worktree_root or canonical_root).resolve()

        normalized: list[str] = []
        seen: set[str] = set()
        for raw_path in allowed_paths:
            norm = _normalize_grant_path(active_root, raw_path)
            if norm not in seen:
                seen.add(norm)
                normalized.append(norm)

        now = time.time()
        capped_ttl = min(float(ttl_seconds), _MAX_READ_GRANT_TTL)
        grant = ReadGrant(
            id=f"rgrant-{uuid.uuid4().hex[:12]}",
            workspace=CODING,
            run_id=run_id,
            session_id=session_id,
            canonical_project_root=canonical_root,
            worktree_root=worktree_root,
            allowed_paths=normalized,
            tools=chosen_tools,
            created_at=now,
            expires_at=now + capped_ttl,
            revoked_at=None,
            status="active",
        )
        self.store.add_read_grant(grant)
        return grant

    def revoke_read_grant(self, grant_id: str) -> bool:
        return self.store.revoke_read_grant(grant_id)

    def list_read_grants(
        self,
        workspace: str | None = None,
        *,
        run_id: str | None = None,
        session_id: str | None = None,
        active_only: bool = False,
    ) -> list[ReadGrant]:
        return self.store.list_read_grants(workspace=workspace, run_id=run_id, session_id=session_id, active_only=active_only)

    def expire_read_grants_for_run(self, run_id: str) -> int:
        return self.store.expire_read_grants_for_run(run_id)

    def match_read_grant(self, req: ApprovalRequest) -> ReadGrant | None:
        """Return an active unexpired ReadGrant covering ``req``, or None."""
        if req.workspace != CODING or req.tool not in READ_ONLY_BRIDGE_TOOLS:
            return None
        args = _parse_action_args(req.action)
        candidate_paths = _extract_paths(args, req.affected_files)
        grants = self.store.list_read_grants(workspace=CODING, active_only=True)
        for grant in grants:
            run_match = bool(req.run_id) and grant.run_id == req.run_id
            session_match = bool(req.session_id) and grant.session_id == req.session_id and not grant.run_id
            if not (run_match or session_match):
                continue
            if req.tool not in grant.tools:
                continue
            if req.canonical_project_root and grant.canonical_project_root and req.canonical_project_root != grant.canonical_project_root:
                continue
            if req.worktree_root and grant.worktree_root and req.worktree_root != grant.worktree_root:
                continue
            root_str = grant.worktree_root or grant.canonical_project_root
            if not root_str:
                continue
            root = Path(root_str).resolve()
            if not candidate_paths:
                if "." in grant.allowed_paths:
                    return grant
                continue
            allowed_resolved = [(root / ap).resolve(strict=False) for ap in grant.allowed_paths]
            if all(_is_path_within(root, allowed_resolved, cp) for cp in candidate_paths):
                return grant
        return None

    # -- enrichment, freshness & Stage 4 execution tracking -------------------------
    def enrich_approval_request(
        self,
        req: ApprovalRequest,
        scope_snapshot: dict[str, Any] | WorkspaceScope | None,
        *,
        latest_change: dict[str, Any] | None = None,
        check_plan: dict[str, Any] | None = None,
    ) -> ApprovalRequest:
        """Classify and enrich an ApprovalRequest with scope, diff/plan metadata, and plain-language summary."""
        if isinstance(scope_snapshot, WorkspaceScope):
            snap = scope_snapshot.to_dict()
        elif isinstance(scope_snapshot, dict):
            snap = dict(scope_snapshot)
        else:
            snap = {}

        if req.tool in WRITE_BRIDGE_TOOLS:
            req.kind = "write"
        elif req.tool in CHECK_BRIDGE_TOOLS:
            req.kind = "check"
        elif req.tool in READ_ONLY_BRIDGE_TOOLS:
            req.kind = "read"
        else:
            req.kind = "tool"

        if req.kind in ("write", "check"):
            req.choices = ["once", "deny"]

        req.canonical_project_root = req.canonical_project_root or str(snap.get("canonical_project_root") or snap.get("project_root") or "")
        req.worktree_root = req.worktree_root or str(snap.get("worktree_root") or "")
        req.requested_at = req.requested_at or req.created_at or time.time()

        args = _parse_action_args(req.action)
        if req.worktree_root:
            target_desc = f"disposable Git worktree ({req.worktree_root})"
            boundary_note = (
                " This modifies the disposable worktree rather than your main checkout; "
                "a worktree keeps changes reversible and is not a security boundary."
            )
        elif req.canonical_project_root:
            target_desc = f"project checkout ({req.canonical_project_root})"
            boundary_note = " This modifies your project checkout directly."
        else:
            target_desc = "unapproved workspace"
            boundary_note = ""

        if req.kind == "write":
            patch_id = str(args.get("patch_id") or (latest_change or {}).get("patch_id") or req.patch_id or "")
            req.patch_id = patch_id
            change = latest_change
            if change is None and patch_id:
                change = self.store.find_change_by_patch(patch_id)
            if isinstance(change, dict):
                files = [str(f) for f in (change.get("files") or []) if f]
                if files:
                    req.affected_files = files
                raw_meta = change.get("meta")
                meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
                base_hashes = meta.get("expected_base_hashes")
                if isinstance(base_hashes, dict) and not req.expected_base_hashes:
                    req.expected_base_hashes = {str(k): (None if v is None else str(v)) for k, v in base_hashes.items()}
                diff = str(change.get("diff") or "")
                if diff:
                    if not req.preview:
                        req.preview = diff
                    req.patch_diff_hash = str(meta.get("patch_diff_hash") or _diff_hash(diff))
            if not req.affected_files:
                req.affected_files = _extract_paths(args)
            if not req.patch_diff_hash and req.preview:
                req.patch_diff_hash = _diff_hash(req.preview)
            file_list = (
                ", ".join(req.affected_files[:5]) + (f" (+{len(req.affected_files) - 5} more)" if len(req.affected_files) > 5 else "")
                if req.affected_files
                else "files in patch"
            )
            patch_note = f" (patch {patch_id[:12]})" if patch_id else ""
            req.scope_summary = f"Write action '{req.tool}'{patch_note} targeting {file_list} in {target_desc}.{boundary_note}"

        elif req.kind == "check":
            plan = check_plan if isinstance(check_plan, dict) else {}
            op = str(args.get("operation") or plan.get("operation") or req.check_operation or "")
            req.check_operation = op
            cmd = _command_text(plan.get("command") or plan.get("cmd") or req.check_command)
            if cmd:
                req.check_command = cmd
            sandbox_avail = snap.get("sandbox_available")
            if sandbox_avail is None:
                sandbox_avail = plan.get("sandbox_available")
            req.sandbox_policy = {
                "backend": "bwrap",
                "network": "disabled",
                "secrets_filtered": True,
                "available": sandbox_avail,
            }
            cmd_note = f" Command: {req.check_command}." if req.check_command else ""
            warn = " Warning: bubblewrap is unavailable; execution will be blocked." if sandbox_avail is False else ""
            req.scope_summary = (
                f"Runs named check '{op or 'unknown'}' in {target_desc} inside bubblewrap "
                f"(network disabled, secret env vars filtered).{cmd_note}{warn}"
            )

        elif req.kind == "read":
            paths = _extract_paths(args, req.affected_files)
            req.affected_files = paths
            shown = (
                ", ".join(paths[:5]) + (f" (+{len(paths) - 5} more)" if len(paths) > 5 else "") if paths else "project listing / metadata"
            )
            req.scope_summary = f"Read-only tool '{req.tool}' inspecting {shown} in {target_desc}. Does not modify files."

        else:
            req.scope_summary = f"Tool '{req.tool}' requested in {target_desc}."

        return req

    def validate_approval_freshness(self, req: ApprovalRequest) -> tuple[bool, str, dict[str, Any] | None]:
        """Verify a patch or check approval is still valid right before execution."""
        if req.tool == "ide_patch_apply":
            target_root = req.worktree_root or req.canonical_project_root
            if req.expected_base_hashes and target_root:
                ok, stale_paths = verify_expected_base_hashes(Path(target_root), req.expected_base_hashes)
                if not ok:
                    msg = (
                        f"Patch approval is stale because base file(s) changed since preview: {', '.join(stale_paths)}. "
                        "Re-preview the patch before approving."
                    )
                    self.store.update_approval(
                        req.id,
                        status="stale",
                        decision_state="stale",
                        execution_state="stale_rejected",
                        error=msg,
                    )
                    change = self.store.find_change_by_patch(req.patch_id) if req.patch_id else None
                    refreshed_diff = compute_worktree_diff(Path(target_root), stale_paths)
                    refreshed_change: dict[str, Any] | None = None
                    if change is not None:
                        meta = dict(change.get("meta") or {})
                        meta.update(
                            {
                                "stale_paths": stale_paths,
                                "refreshed_diff": refreshed_diff,
                                "stale_at": time.time(),
                            }
                        )
                        updated_diff = refreshed_diff or str(change.get("diff") or "")
                        self.store.update_change(change["id"], status="stale", diff=updated_diff, meta=meta)
                        refreshed_change = {**change, "status": "stale", "diff": updated_diff, "meta": meta}
                    self.store.add_event(
                        RunEvent(
                            run_id=req.run_id,
                            session_id=req.session_id,
                            workspace=req.workspace,
                            kind="approval_stale",
                            tool=req.tool,
                            summary=msg,
                            data={"approval_id": req.id, "patch_id": req.patch_id, "stale_paths": stale_paths},
                        ),
                        event_key=f"approval_stale:{req.id}",
                    )
                    return False, msg, refreshed_change
            return True, "", None

        if req.tool == "build_run":
            policy = req.sandbox_policy if isinstance(req.sandbox_policy, dict) else {}
            avail = policy.get("available")
            detail = ""
            if avail is None:
                avail, detail = check_sandbox_availability()
            if avail is False:
                reason = f"Required sandbox (bubblewrap) is unavailable; refusing build_run. {detail}".strip()
                self.store.update_approval(
                    req.id,
                    status="stale",
                    decision_state="stale",
                    execution_state="stale_rejected",
                    error=reason,
                )
                return False, reason, None
            if not req.check_operation:
                reason = "Check approval is missing an operation name; refusing build_run."
                self.store.update_approval(
                    req.id,
                    status="denied",
                    decision_state="denied",
                    execution_state="stale_rejected",
                    error=reason,
                )
                return False, reason, None
            run = self.store.get_run(req.run_id) if req.run_id else None
            raw_snap = run.get("scope_snapshot") if isinstance(run, dict) else None
            snap: dict[str, Any] = raw_snap if isinstance(raw_snap, dict) else {}
            if "enabled_checks" in snap:
                enabled = [str(c) for c in (snap.get("enabled_checks") or [])]
                if req.check_operation not in enabled:
                    reason = f"Check '{req.check_operation}' is not in the run's approved enabled_checks ({', '.join(enabled) or 'none'})."
                    self.store.update_approval(
                        req.id,
                        status="stale",
                        decision_state="stale",
                        execution_state="stale_rejected",
                        error=reason,
                    )
                    return False, reason, None
            if req.check_command:
                args = _parse_action_args(req.action)
                arg_cmd = _command_text(args.get("command") or args.get("cmd"))
                raw_planned = snap.get("check_commands")
                planned_cmds: dict[str, Any] = raw_planned if isinstance(raw_planned, dict) else {}
                snap_cmd = _command_text(planned_cmds.get(req.check_operation))
                if (arg_cmd and arg_cmd != req.check_command) or (snap_cmd and snap_cmd != req.check_command):
                    reason = f"Planned command for check '{req.check_operation}' changed since approval; refusing build_run."
                    self.store.update_approval(
                        req.id,
                        status="stale",
                        decision_state="stale",
                        execution_state="stale_rejected",
                        error=reason,
                    )
                    return False, reason, None
            return True, "", None

        return True, "", None

    def record_approval_execution(
        self,
        run_id: str,
        tool: str,
        tool_call_id: str = "",
        *,
        patch_id: str = "",
        operation: str = "",
        ok: bool,
        detail: str = "",
    ) -> None:
        """Record Stage 4 execution result independently of the approval decision."""
        approvals = [
            a
            for a in self.store.list_approvals(run_id=run_id)
            if a.tool == tool and a.status in ("approved", "allowed") and a.execution_state not in ("executed", "failed")
        ]
        if not approvals:
            return
        if patch_id:
            exact = [a for a in approvals if a.patch_id == patch_id]
            approvals = exact if exact else [a for a in approvals if not a.patch_id]
        if operation:
            exact = [a for a in approvals if a.check_operation == operation]
            approvals = exact if exact else [a for a in approvals if not a.check_operation]
        if not approvals:
            return
        target = approvals[-1]
        self.store.update_approval(
            target.id,
            execution_state="executed" if ok else "failed",
            executed_at=time.time(),
            execution_detail=redact_text(detail[:500]),
        )

    def legacy_permissions_backup(self, workspace: str | None = None) -> list[dict[str, Any]]:
        """Return archived 0.2 standing tool permissions that were not carried into 0.3."""
        return self.store.list_legacy_permissions_backup(workspace)
