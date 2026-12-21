"""Approved project scope, project detection, and the disposable coding demo."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .contracts import PERSONAL


class ScopeError(ValueError):
    """The selected directory cannot be an approved project root."""


@dataclass
class ProjectProfile:
    root: str
    name: str
    toolchains: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    markers: list[str] = field(default_factory=list)
    adapter_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_project_root(path: str | Path) -> Path:
    """Reject the home directory, filesystem root, and non-directories.

    Agent Desk never picks a project silently, and it never authorizes the whole
    home directory or the JAWBS checkout as a Bridge workspace.
    """
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError as exc:
        raise ScopeError(f"Project folder does not exist: {path}") from exc
    if not p.is_dir():
        raise ScopeError(f"Project path is not a folder: {p}")
    home = Path.home().resolve()
    if p == home or p == Path("/") or p == Path("/home"):
        raise ScopeError("Choose one project folder, not the home directory or filesystem root.")
    if p == home.parent:
        raise ScopeError("Choose one project folder, not the users directory.")
    if ".git" in p.parts and p.name == ".git":
        raise ScopeError("Choose the project folder, not its .git directory.")
    return p


def detect_project(root: str | Path) -> ProjectProfile:
    p = Path(root).resolve()
    toolchains: list[str] = []
    checks: list[str] = []
    markers: list[str] = []

    # Python
    py_markers = [m for m in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini", "tox.ini") if (p / m).is_file()]
    if py_markers:
        toolchains.append("Python")
        markers.extend(py_markers)
        py_test = (
            (p / "tests").is_dir()
            or (p / "pytest.ini").is_file()
            or any(
                "pytest" in (p / m).read_text(encoding="utf-8", errors="ignore")
                for m in ("pyproject.toml", "setup.cfg", "tox.ini")
                if (p / m).is_file()
            )
        )
        if py_test:
            checks.append("test")
        py_text = "\n".join(
            (p / m).read_text(encoding="utf-8", errors="ignore") for m in ("pyproject.toml", "setup.cfg") if (p / m).is_file()
        )
        if "ruff" in py_text or (p / "ruff.toml").is_file() or (p / ".ruff.toml").is_file():
            checks.append("lint")
        if "mypy" in py_text or "pyright" in py_text:
            checks.append("type_check")
        if "[build-system]" in py_text or (p / "setup.py").is_file():
            checks.append("build")

    # JavaScript / TypeScript
    if (p / "package.json").is_file():
        try:
            pkg = json.loads((p / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pkg = {}
        raw_scripts = pkg.get("scripts")
        scripts: dict[str, Any] = raw_scripts if isinstance(raw_scripts, dict) else {}
        toolchains.append("TypeScript" if (p / "tsconfig.json").is_file() else "JavaScript")
        markers.append("package.json")
        for script, check in (
            ("test", "test"),
            ("lint", "lint"),
            ("build", "build"),
            ("typecheck", "type_check"),
            ("type-check", "type_check"),
        ):
            if script in scripts and check not in checks:
                checks.append(check)

    # Rust
    if (p / "Cargo.toml").is_file():
        toolchains.append("Rust")
        markers.append("Cargo.toml")
        for check in ("test", "build", "lint"):
            if check not in checks:
                checks.append(check)

    note = ""
    if not toolchains:
        note = "No supported toolchain marker found. The Bridge may still discover tasks."
    if f"{os.sep}.git" not in str(p) and not (p / ".git").exists():
        note = (note + " " if note else "") + "Not a Git checkout; change review uses Bridge patch previews."
    return ProjectProfile(root=str(p), name=p.name, toolchains=toolchains, checks=checks, markers=markers, adapter_note=note.strip())


def create_demo_project(parent: str | Path) -> ProjectProfile:
    """Create a small, broken zero-dependency Node app for the first coding demo.

    The project lives under Agent Desk's own data folder, never in a user repo.
    Node's built-in test runner is used so the check needs no package downloads.
    """
    base = Path(parent).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    root = base / "desk_demo_habit_tracker"
    marker = root / ".agent-desk-demo"
    if root.exists() and not marker.exists():
        raise ScopeError(f"Refusing to overwrite an existing non-demo folder: {root}")
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "test").mkdir(parents=True, exist_ok=True)
    marker.write_text("Created by Agent Desk for the disposable coding demo.\n", encoding="utf-8")
    (root / "package.json").write_text(
        '{\n  "name": "desk-demo-habit-tracker",\n  "version": "0.1.0",\n  "private": true,\n'
        '  "type": "module",\n  "scripts": { "test": "node --test" }\n}\n',
        encoding="utf-8",
    )
    (root / "src" / "habit.js").write_text(
        "/** Tiny habit tracker used by the Agent Desk coding demo. */\n"
        "export function completionRate(done, total) {\n"
        "  if (total === 0) return 0;\n"
        "  return Math.round((done / (total - 1)) * 100) / 100;\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "test" / "habit.test.js").write_text(
        'import test from "node:test";\nimport assert from "node:assert/strict";\n'
        'import { completionRate } from "../src/habit.js";\n\n'
        'test("completion rate for half done", () => {\n'
        "  assert.equal(completionRate(2, 4), 0.5);\n});\n\n"
        'test("completion rate when none done", () => {\n'
        "  assert.equal(completionRate(0, 4), 0);\n});\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# Habit tracker demo\n\nRun the tests with `npm test` (Node's built-in test runner). The completion-rate test currently fails.\n",
        encoding="utf-8",
    )
    # A disposable Git repo gives a real status/diff baseline without touching user repos.
    git_dir = root / ".git"
    if not git_dir.exists():
        import subprocess

        subprocess.run(["git", "init", "-q"], cwd=root, check=False, timeout=10)
        subprocess.run(["git", "add", "package.json", "src", "test", "README.md"], cwd=root, check=False, timeout=10)
        subprocess.run(
            ["git", "-c", "user.name=Agent Desk Demo", "-c", "user.email=desk-demo@localhost", "commit", "-q", "-m", "Broken demo app"],
            cwd=root,
            check=False,
            timeout=10,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return detect_project(root)


def tool_caps(
    workspace: str,
    mode: str,
    project_root: str | None,
    *,
    sandbox_available: bool | None = None,
) -> tuple[list[str], list[str]]:
    """Return (read tools, write tools) for a workspace mode."""
    if workspace == PERSONAL:
        return [], []
    read = [
        "bridge_health",
        "ide_list_projects",
        "ide_list_files",
        "ide_read_file",
        "ide_search_text",
        "ide_symbols",
        "ide_diagnostics",
        "ide_git_status",
        "ide_git_diff",
        "ide_list_tasks",
        "ide_read_output",
        "lm_studio_models",
        "ide_patch_preview",
        "build_plan",
        "build_adapters",
    ]
    write: list[str] = []
    if mode == "build":
        write = ["ide_patch_apply", "ide_patch_undo"]
        if sandbox_available is not False:
            write.append("build_run")
    return read, write
