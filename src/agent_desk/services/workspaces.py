"""Workspace scope, project approval, mode, worktree, and named-check policy."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from ..bridge import check_sandbox_availability
from ..contracts import CODING, CODING_MODES, PERSONAL, WORKSPACES, RunEvent, WorkspaceScope, WorktreeRef
from ..paths import WorkspaceSettings
from ..workspace import ProjectProfile, ScopeError, create_demo_project, detect_project, tool_caps, validate_project_root
from ..worktrees import create_disposable_worktree, git_head_commit, is_git_repo
from .common import workspace_port
from .context import ServiceContext


class WorkspaceMixin(ServiceContext):
    def ensure_worktree_for_session(self, session_id: str, *, run_id: str = "") -> WorktreeRef | None:
        """Return or create a disposable Git worktree for a Coding session."""
        ws = self.settings.workspace(CODING)
        if not ws.project_root:
            return None
        try:
            root = validate_project_root(ws.project_root)
        except ScopeError:
            return None
        if not is_git_repo(root) or not git_head_commit(root):
            return None

        existing = self.store.get_active_worktree_for_session(CODING, session_id)
        if existing is not None:
            if existing.canonical_root == str(root) and Path(existing.worktree_path).is_dir():
                if run_id and existing.run_id != run_id:
                    self.store.update_worktree(existing.id, run_id=run_id)
                    existing.run_id = run_id
                return existing
            self.store.update_worktree(existing.id, status="removed")

        wt_path, base_commit = create_disposable_worktree(root, self.paths.worktrees_dir, session_id[-12:] or "session")
        wt = WorktreeRef(
            id=f"wt-{uuid.uuid4().hex[:12]}",
            workspace=CODING,
            session_id=session_id,
            run_id=run_id,
            canonical_root=str(root),
            worktree_path=str(wt_path),
            base_commit=base_commit,
            status="active",
            created_at=time.time(),
        )
        self.store.upsert_worktree(wt)
        if run_id:
            self.store.add_event(
                RunEvent(
                    run_id=run_id,
                    session_id=session_id,
                    workspace=CODING,
                    kind="worktree_created",
                    summary=f"Created disposable Git worktree at {wt_path} (base {base_commit[:12]}).",
                    data={
                        "worktree_id": wt.id,
                        "worktree_path": str(wt_path),
                        "canonical_root": str(root),
                        "base_commit": base_commit,
                    },
                ),
                event_key=f"worktree_created:{wt.id}",
            )
        return wt

    def scope(self, workspace: str, *, session_id: str | None = None) -> WorkspaceScope:
        if workspace not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {workspace}")
        ws = self.settings.workspace(workspace)
        port = workspace_port(workspace)
        local_only = self.settings.local_only(workspace)
        if workspace == PERSONAL:
            return WorkspaceScope(
                workspace=PERSONAL,
                label="Personal",
                scope_label="Personal assistant · no repository, no Bridge",
                profile_home=str(self.paths.profile_home(PERSONAL)),
                port=port,
                mode="personal",
                enabled_tools=["conversation", "memory", "skills", "schedules"],
                local_only=local_only,
            )
        project = ws.project_root
        mode = ws.mode if ws.mode in CODING_MODES else "ask"
        bridge_workspace: str | None = None
        profile: ProjectProfile | None = None
        git_repo = False
        worktree_root: str | None = None
        worktree_base_commit: str | None = None
        sandbox_available: bool | None = None
        sandbox_detail = ""
        if project:
            try:
                root = validate_project_root(project)
                project = str(root)
                profile = detect_project(root)
                git_repo = is_git_repo(root)
                if session_id and git_repo:
                    wt = self.store.get_active_worktree_for_session(CODING, session_id)
                    if wt is not None and wt.canonical_root == project and Path(wt.worktree_path).is_dir():
                        worktree_root = wt.worktree_path
                        worktree_base_commit = wt.base_commit
                bridge_workspace = worktree_root or project
                if mode == "build":
                    sandbox_available, sandbox_detail = check_sandbox_availability(use_cache=True)
            except ScopeError:
                project = None
                bridge_workspace = None
        available = profile.checks if profile else []
        selected = [c for c in ws.enabled_checks if c in available]
        read_tools, write_tools = tool_caps(CODING, mode, project, sandbox_available=sandbox_available)
        enabled_tools = (read_tools + write_tools) if project else []
        scope_label = f"Coding · {mode.title()} · {profile.name if profile else 'no project approved'}"
        return WorkspaceScope(
            workspace=CODING,
            label="Coding",
            scope_label=scope_label,
            profile_home=str(self.paths.profile_home(CODING)),
            port=port,
            mode=mode,
            project_root=project,
            project_name=profile.name if profile else None,
            toolchains=profile.toolchains if profile else [],
            checks=available,
            enabled_checks=selected,
            bridge_workspace=bridge_workspace,
            enabled_tools=enabled_tools,
            canonical_project_root=project,
            worktree_root=worktree_root,
            worktree_base_commit=worktree_base_commit,
            is_git_repo=git_repo,
            local_only=local_only,
            sandbox_available=sandbox_available,
            sandbox_detail=sandbox_detail,
        )

    def workspace_settings(self, workspace: str) -> WorkspaceSettings:
        return self.settings.workspace(workspace)

    # -- projects -------------------------------------------------------------------
    def approve_project(self, workspace: str, path: str) -> ProjectProfile:
        if workspace != CODING:
            raise ScopeError("A project can only be approved in the Coding workspace.")
        root = validate_project_root(path)
        profile = detect_project(root)
        ws = self.settings.workspace(CODING)
        checks = [c for c in ws.enabled_checks if c in profile.checks] or list(profile.checks)
        mode = ws.mode if ws.mode in CODING_MODES else "ask"
        self.settings.set_workspace(CODING, WorkspaceSettings(project_root=str(root), mode=mode, enabled_checks=checks))
        return profile

    def demo_project(self) -> ProjectProfile:
        profile = create_demo_project(self.paths.projects_dir)
        return self.approve_project(CODING, profile.root)

    def set_mode(self, workspace: str, mode: str) -> None:
        if workspace != CODING:
            return
        if mode not in CODING_MODES:
            raise ValueError(f"Unknown coding mode: {mode}")
        ws = self.settings.workspace(CODING)
        self.settings.set_workspace(CODING, WorkspaceSettings(project_root=ws.project_root, mode=mode, enabled_checks=ws.enabled_checks))

    def set_enabled_checks(self, workspace: str, checks: list[str]) -> None:
        if workspace != CODING:
            return
        ws = self.settings.workspace(CODING)
        profile = detect_project(ws.project_root) if ws.project_root else None
        allowed = profile.checks if profile else []
        chosen = [c for c in checks if c in allowed]
        self.settings.set_workspace(CODING, WorkspaceSettings(project_root=ws.project_root, mode=ws.mode, enabled_checks=chosen))
