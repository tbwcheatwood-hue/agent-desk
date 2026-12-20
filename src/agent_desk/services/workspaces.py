"""Workspace scope, project approval, mode, and named-check policy."""

from __future__ import annotations

from ..contracts import CODING, CODING_MODES, PERSONAL, WORKSPACES, WorkspaceScope
from ..paths import WorkspaceSettings
from ..workspace import ProjectProfile, ScopeError, create_demo_project, detect_project, tool_caps, validate_project_root
from .common import CODING_PORT, PERSONAL_PORT
from .context import ServiceContext


class WorkspaceMixin(ServiceContext):
    def scope(self, workspace: str) -> WorkspaceScope:
        if workspace not in WORKSPACES:
            raise ValueError(f"Unknown workspace: {workspace}")
        ws = self.settings.workspace(workspace)
        if workspace == PERSONAL:
            return WorkspaceScope(
                workspace=PERSONAL,
                label="Personal",
                scope_label="Personal assistant · no repository, no Bridge",
                profile_home=str(self.paths.profile_home(PERSONAL)),
                port=PERSONAL_PORT,
                mode="personal",
                enabled_tools=["conversation", "memory", "skills", "schedules"],
            )
        project = ws.project_root
        mode = ws.mode if ws.mode in CODING_MODES else "ask"
        bridge_workspace = None
        profile: ProjectProfile | None = None
        if project:
            try:
                root = validate_project_root(project)
                project = str(root)
                profile = detect_project(root)
                bridge_workspace = str(root)
            except ScopeError:
                project = None
                bridge_workspace = None
        available = profile.checks if profile else []
        selected = [c for c in ws.enabled_checks if c in available]
        read_tools, write_tools = tool_caps(CODING, mode, project)
        enabled_tools = (read_tools + write_tools) if project else []
        scope_label = f"Coding · {mode.title()} · {profile.name if profile else 'no project approved'}"
        return WorkspaceScope(
            workspace=CODING,
            label="Coding",
            scope_label=scope_label,
            profile_home=str(self.paths.profile_home(CODING)),
            port=CODING_PORT,
            mode=mode,
            project_root=project,
            project_name=profile.name if profile else None,
            toolchains=profile.toolchains if profile else [],
            checks=available,
            enabled_checks=selected,
            bridge_workspace=bridge_workspace,
            enabled_tools=enabled_tools,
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
