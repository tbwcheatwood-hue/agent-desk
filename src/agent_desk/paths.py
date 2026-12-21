"""Application paths, workspace settings, and profile runtime links."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contracts import CODING, CODING_MODES, PERSONAL, WORKSPACES

APP_NAME = "Agent Desk"
APP_VERSION = "0.3.0"
DEFAULT_MODEL = "qwen/qwen4-35b-a3b"


def _atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@dataclass
class AppPaths:
    root: Path

    @classmethod
    def default(cls) -> "AppPaths":
        env = os.environ.get("AGENT_DESK_HOME")
        root = Path(env).expanduser() if env else Path.home() / ".local" / "share" / "agent-desk"
        return cls(root=root.resolve())

    def ensure(self) -> None:
        for p in (
            self.root,
            self.homes_dir,
            self.bridge_dir,
            self.projects_dir,
            self.exports_dir,
            self.worktrees_dir,
            self.backups_dir,
            self.supervisor_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)
            try:
                p.chmod(0o700)
            except OSError:
                pass
        for ws in WORKSPACES:
            home = self.profile_home(ws)
            home.mkdir(parents=True, exist_ok=True)
            try:
                home.chmod(0o700)
            except OSError:
                pass
            for sub in ("memories", "skills", "cron", "sessions", "logs"):
                (home / sub).mkdir(exist_ok=True)
            memory_file = home / "memories" / "MEMORY.md"
            if not memory_file.exists():
                _atomic_write(memory_file, "", 0o600)
            self._prepare_runtime(home)
            (self.bridge_dir / ws).mkdir(exist_ok=True)

    @staticmethod
    def _runtime_source_home() -> Path:
        return Path(os.environ.get("AGENT_DESK_HERMES_RUNTIME_HOME", "~/.hermes")).expanduser()

    def _prepare_runtime(self, home: Path) -> None:
        """Let a profile home borrow the installed Hermes runtime without syncing it again.

        The profile home is a real Hermes data root (never under a ``profiles/``
        folder, which would make Hermes treat it as a named profile of another
        root). Hermes PM state is per data root, so each home gets its own small
        install-state folder: ``facts.json`` and ``inputs`` are copied, while the
        heavy read-only ``environments`` and ``pm-runtime`` folders are linked to
        the installed runtime. That makes the launch check see a current install
        rooted at this home and avoids rebuilding Python dependencies or
        republishing the shared Hermes launcher. All Hermes data (config, .env,
        sessions, memory, skills, cron) still lives only in this home.
        """
        source_home = self._runtime_source_home()
        for name in ("tools", "runtime"):
            src = source_home / name
            dst = home / name
            if src.exists() and not dst.exists():
                try:
                    dst.symlink_to(src, target_is_directory=True)
                except OSError:
                    pass
        src_installs = source_home / "installs"
        if not src_installs.is_dir():
            return
        for key_dir in src_installs.iterdir():
            if not key_dir.is_dir() or not (key_dir / "facts.json").is_file():
                continue
            dst_key = home / "installs" / key_dir.name
            (dst_key / "bootstrap").mkdir(parents=True, exist_ok=True)
            (dst_key / "locks").mkdir(parents=True, exist_ok=True)
            (dst_key / "leases").mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(key_dir / "facts.json", dst_key / "facts.json")
            except OSError:
                pass
            inputs_src = key_dir / "inputs"
            inputs_dst = dst_key / "inputs"
            if inputs_src.is_dir() and not inputs_dst.exists():
                try:
                    shutil.copytree(inputs_src, inputs_dst, symlinks=True)
                except OSError:
                    pass
            boot_src = key_dir / "bootstrap" / "default.json"
            boot_dst = dst_key / "bootstrap" / "default.json"
            if boot_src.is_file() and not boot_dst.exists():
                try:
                    shutil.copy2(boot_src, boot_dst)
                except OSError:
                    pass
            for name in ("environments", "pm-runtime"):
                src = key_dir / name
                dst = dst_key / name
                if src.exists() and not dst.exists():
                    try:
                        dst.symlink_to(src, target_is_directory=True)
                    except OSError:
                        pass

    @property
    def settings_file(self) -> Path:
        return self.root / "settings.json"

    @property
    def db_file(self) -> Path:
        return self.root / "agent_desk.db"

    @property
    def homes_dir(self) -> Path:
        return self.root / "homes"

    @property
    def bridge_dir(self) -> Path:
        return self.root / "bridge"

    @property
    def projects_dir(self) -> Path:
        return self.root / "projects"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def worktrees_dir(self) -> Path:
        return self.root / "worktrees"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def supervisor_dir(self) -> Path:
        return self.root / "supervisor"

    def profile_home(self, workspace: str) -> Path:
        return self.homes_dir / workspace


@dataclass
class WorkspaceSettings:
    project_root: str | None = None
    mode: str = "personal"
    enabled_checks: list[str] = field(default_factory=list)
    local_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": self.project_root,
            "mode": self.mode,
            "enabled_checks": list(self.enabled_checks),
            "local_only": bool(self.local_only),
        }


DEFAULT_SETTINGS: dict[str, Any] = {
    "version": 1,
    "workspaces": {
        PERSONAL: {"project_root": None, "mode": "personal", "enabled_checks": [], "local_only": False},
        CODING: {"project_root": None, "mode": "ask", "enabled_checks": [], "local_only": False},
    },
    "selected_provider": {PERSONAL: "borg", CODING: "borg"},
    "selected_model": {PERSONAL: DEFAULT_MODEL, CODING: DEFAULT_MODEL},
    "hermes_bin": "~/.local/bin/hermes",
    "bridge_launcher": "~/.local/bin/tim-mcp-bridge",
    "lm_swarm_config": str(Path(__file__).resolve().parents[3] / "lm-swarm.toml")
    if (Path(__file__).resolve().parents[3] / "lm-swarm.toml").exists()
    else str(Path.home() / "JAWBS" / "lm-swarm.toml"),
    "memory_shared_with_coding": False,
    "onboarding_done": False,
}


class Settings:
    """Small JSON settings store. It never stores provider API keys."""

    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.data = json.loads(json.dumps(DEFAULT_SETTINGS))
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.paths.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        merged = json.loads(json.dumps(DEFAULT_SETTINGS))
        for key, value in raw.items():
            if key in ("workspaces", "selected_provider", "selected_model") and isinstance(value, dict):
                for sub, subval in value.items():
                    if sub in merged[key] and isinstance(subval, dict) and isinstance(merged[key][sub], dict):
                        merged[key][sub].update(subval)
                    elif sub in merged[key]:
                        merged[key][sub] = subval
            else:
                merged[key] = value
        self.data = merged

    def save(self) -> None:
        _atomic_write(self.paths.settings_file, json.dumps(self.data, indent=2, sort_keys=True), 0o600)

    def workspace(self, workspace: str) -> WorkspaceSettings:
        raw = self.data["workspaces"].get(workspace, {})
        mode = raw.get("mode", "personal")
        if workspace == PERSONAL:
            mode = "personal"
        elif mode not in CODING_MODES:
            mode = "ask"
        ws = WorkspaceSettings(
            project_root=raw.get("project_root") or None,
            mode=mode,
            enabled_checks=list(raw.get("enabled_checks") or []),
            local_only=bool(raw.get("local_only", False)),
        )
        return ws

    def set_workspace(self, workspace: str, ws: WorkspaceSettings) -> None:
        raw = ws.to_dict()
        if workspace == PERSONAL:
            raw["mode"] = "personal"
            raw["project_root"] = None
            raw["enabled_checks"] = []
        elif raw["mode"] not in CODING_MODES:
            raw["mode"] = "ask"
        raw["local_only"] = bool(raw.get("local_only", False))
        self.data["workspaces"][workspace] = raw
        self.save()

    def local_only(self, workspace: str) -> bool:
        return bool(self.workspace(workspace).local_only)

    def set_local_only(self, workspace: str, enabled: bool) -> None:
        ws = self.workspace(workspace)
        ws.local_only = bool(enabled)
        self.set_workspace(workspace, ws)

    def provider(self, workspace: str) -> str:
        return str(self.data["selected_provider"].get(workspace) or "borg")

    def model(self, workspace: str) -> str:
        return str(self.data["selected_model"].get(workspace) or DEFAULT_MODEL)

    def set_selection(self, workspace: str, provider: str, model: str) -> None:
        self.data["selected_provider"][workspace] = provider
        self.data["selected_model"][workspace] = model
        self.save()

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def write_env_file(path: Path, values: dict[str, str]) -> None:
    lines = [f"{k}={v}" for k, v in sorted(values.items()) if v is not None]
    _atomic_write(path, "\n".join(lines) + "\n", 0o600)


def update_env_file(path: Path, updates: dict[str, str | None]) -> None:
    values = read_env_file(path)
    for key, value in updates.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = str(value)
    write_env_file(path, values)
