from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agent_desk.contracts import CODING, PERSONAL
from agent_desk.workspace import (
    ProjectProfile,
    ScopeError,
    create_demo_project,
    detect_project,
    tool_caps,
    validate_project_root,
)


def test_validate_project_root_accepts_real_folder(tmp_path):
    project = tmp_path / "my-project"
    project.mkdir()
    assert validate_project_root(project) == project.resolve()
    assert validate_project_root(str(project)) == project.resolve()


@pytest.mark.parametrize("bad", ["/", "/home"])
def test_validate_project_root_rejects_system_roots(bad):
    with pytest.raises(ScopeError, match="not the home directory or filesystem root"):
        validate_project_root(bad)


def test_validate_project_root_rejects_home_missing_file_and_git(tmp_path, monkeypatch):
    with pytest.raises(ScopeError, match="not the home directory or filesystem root"):
        validate_project_root(str(Path.home()))
    with pytest.raises(ScopeError, match="does not exist"):
        validate_project_root(str(tmp_path / "missing"))
    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(ScopeError, match="not a folder"):
        validate_project_root(file_path)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(ScopeError, match="not its .git directory"):
        validate_project_root(repo / ".git")
    fake_home = tmp_path / "users" / "alice"
    fake_home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    with pytest.raises(ScopeError, match="users directory"):
        validate_project_root(fake_home.parent)


def test_detect_project_python_full_checks(tmp_path):
    project = tmp_path / "pyproj"
    (project / "tests").mkdir(parents=True)
    (project / "ruff.toml").write_text("line-length = 120\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        "[build-system]\nrequires = []\n[tool.pytest.ini_options]\n[tool.ruff]\n[tool.mypy]\n",
        encoding="utf-8",
    )
    profile = detect_project(project)
    assert profile == detect_project(str(project))
    assert profile.root == str(project.resolve()) and profile.name == "pyproj"
    assert profile.toolchains == ["Python"]
    assert profile.checks == ["test", "lint", "type_check", "build"]
    assert profile.markers == ["pyproject.toml"]
    assert "Not a Git checkout" in profile.adapter_note
    (project / ".git").mkdir()
    assert "Not a Git checkout" not in detect_project(project).adapter_note


def test_detect_project_python_requirements_only(tmp_path):
    project = tmp_path / "reqproj"
    project.mkdir()
    (project / "requirements.txt").write_text("pytest\n", encoding="utf-8")
    profile = detect_project(project)
    assert profile.toolchains == ["Python"] and profile.markers == ["requirements.txt"]
    assert profile.checks == []


def test_detect_project_javascript_and_typescript(tmp_path):
    js = tmp_path / "jsapp"
    js.mkdir()
    (js / "package.json").write_text(
        json.dumps({"scripts": {"test": "node --test", "lint": "eslint", "build": "vite build", "typecheck": "tsc --noEmit"}}),
        encoding="utf-8",
    )
    profile = detect_project(js)
    assert profile.toolchains == ["JavaScript"]
    assert profile.checks == ["test", "lint", "build", "type_check"]
    (js / "tsconfig.json").write_text("{}", encoding="utf-8")
    assert detect_project(js).toolchains == ["TypeScript"]


def test_detect_project_invalid_package_json_is_tolerated(tmp_path):
    project = tmp_path / "broken-js"
    project.mkdir()
    (project / "package.json").write_text("{not json", encoding="utf-8")
    profile = detect_project(project)
    assert profile.toolchains == ["JavaScript"] and profile.checks == [] and "package.json" in profile.markers


def test_detect_project_rust_and_mixed_toolchains(tmp_path):
    rust = tmp_path / "rusty"
    rust.mkdir()
    (rust / "Cargo.toml").write_text("[package]\nname = \"x\"\n", encoding="utf-8")
    profile = detect_project(rust)
    assert profile.toolchains == ["Rust"] and profile.checks == ["test", "build", "lint"] and profile.markers == ["Cargo.toml"]

    mixed = tmp_path / "mixed"
    mixed.mkdir()
    (mixed / "pyproject.toml").write_text("[tool.pytest.ini_options]\n[tool.ruff]\n", encoding="utf-8")
    (mixed / "tests").mkdir()
    (mixed / "package.json").write_text(json.dumps({"scripts": {"test": "node --test", "lint": "eslint"}}), encoding="utf-8")
    (mixed / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    mixed_profile = detect_project(mixed)
    assert mixed_profile.toolchains == ["Python", "JavaScript", "Rust"]
    assert mixed_profile.checks == ["test", "lint", "build"]


def test_detect_project_empty_folder(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    profile = detect_project(empty)
    assert profile.toolchains == [] and profile.checks == [] and profile.markers == []
    assert "No supported toolchain marker found" in profile.adapter_note
    assert "Not a Git checkout" in profile.adapter_note


def test_create_demo_project_structure_and_idempotence(tmp_path):
    base = tmp_path / "projects"
    first = create_demo_project(base)
    root = Path(first.root)
    assert root == (base / "desk_demo_habit_tracker").resolve()
    assert first.name == "desk_demo_habit_tracker"
    assert first.checks == ["test"] and first.toolchains == ["JavaScript"]
    for rel in (".agent-desk-demo", "package.json", "src/habit.js", "test/habit.test.js", "README.md"):
        assert (root / rel).is_file(), rel
    pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
    assert pkg["scripts"] == {"test": "node --test"} and pkg["type"] == "module"
    habit = (root / "src" / "habit.js").read_text(encoding="utf-8")
    assert "(total - 1)" in habit, "demo starts with the intentional bug"
    assert "completionRate(2, 4), 0.5" in (root / "test" / "habit.test.js").read_text(encoding="utf-8")
    second = create_demo_project(base)
    assert second.root == first.root and second.checks == first.checks
    assert "(total - 1)" in (root / "src" / "habit.js").read_text(encoding="utf-8")


def test_create_demo_project_refuses_foreign_folder(tmp_path):
    parent = tmp_path / "projects"
    foreign = parent / "desk_demo_habit_tracker"
    foreign.mkdir(parents=True)
    (foreign / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ScopeError, match="Refusing to overwrite"):
        create_demo_project(parent)
    assert (foreign / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert not (foreign / "package.json").exists()


def test_project_profile_and_tool_caps_contracts():
    profile = ProjectProfile(root="/tmp/x", name="x", toolchains=["Python"], checks=["test"])
    assert profile.to_dict()["checks"] == ["test"]
    assert tool_caps(PERSONAL, "build", "/tmp/p") == ([], [])
    read_ask, write_ask = tool_caps(CODING, "ask", "/tmp/p")
    read_plan, write_plan = tool_caps(CODING, "plan", "/tmp/p")
    read_build, write_build = tool_caps(CODING, "build", "/tmp/p")
    assert read_ask == read_plan == read_build
    assert write_ask == write_plan == []
    assert {"ide_read_file", "ide_list_files", "ide_search_text", "ide_patch_preview", "build_plan", "build_adapters"} <= set(read_ask)
    assert write_build == ["ide_patch_apply", "ide_patch_undo", "build_run"]
    assert "ide_write_file" not in read_build + write_build
    assert tool_caps(CODING, "unknown", "/tmp/p")[1] == []
    assert "ide_read_file" in tool_caps(CODING, "ask", None)[0]
