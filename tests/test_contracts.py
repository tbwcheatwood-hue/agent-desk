from __future__ import annotations

import time

from agent_desk import contracts
from agent_desk.contracts import (
    ApprovalRequest,
    ArtifactRef,
    ProviderRoute,
    RunEvent,
    SessionRef,
    ToolCapability,
    WorkspaceScope,
    hermes_provider,
)


def test_named_contracts_exist():
    for name in ("WorkspaceScope", "ProviderRoute", "SessionRef", "ToolCapability", "RunEvent", "ApprovalRequest", "ArtifactRef"):
        assert hasattr(contracts, name), name


def test_workspace_scope_write_enablement():
    read_only = WorkspaceScope(
        "coding", "Coding", "Ask", "/tmp/h", 8651, mode="ask", project_root="/tmp/p", checks=["test"], enabled_checks=["test"]
    )
    assert read_only.read_only
    assert not read_only.writes_enabled
    plan = WorkspaceScope(
        "coding", "Coding", "Plan", "/tmp/h", 8651, mode="plan", project_root="/tmp/p", checks=["test"], enabled_checks=["test"]
    )
    assert plan.read_only and not plan.writes_enabled
    no_checks = WorkspaceScope(
        "coding", "Coding", "Build", "/tmp/h", 8651, mode="build", project_root="/tmp/p", checks=["test"], enabled_checks=[]
    )
    assert not no_checks.writes_enabled
    no_project = WorkspaceScope(
        "coding", "Coding", "Build", "/tmp/h", 8651, mode="build", project_root=None, checks=["test"], enabled_checks=["test"]
    )
    assert not no_project.writes_enabled
    build = WorkspaceScope(
        "coding", "Coding", "Build", "/tmp/h", 8651, mode="build", project_root="/tmp/p", checks=["test"], enabled_checks=["test"]
    )
    assert not build.read_only and build.writes_enabled
    personal = WorkspaceScope("personal", "Personal", "Personal", "/tmp/hp", 8650)
    assert personal.read_only and not personal.writes_enabled


def test_run_event_defaults_and_serialization():
    before = time.time()
    ev = RunEvent(run_id="r1", session_id="s1", workspace="personal", kind="running", summary="hello")
    assert ev.timestamp >= before
    data = ev.to_dict()
    assert data["kind"] == "running" and data["timestamp"] == ev.timestamp
    assert hermes_provider("borg") == "custom:borg"


def test_other_contracts_round_trip():
    assert ProviderRoute("borg", "Borg", "local_gateway", "http://127.0.0.1:8080/v1").to_dict()["id"] == "borg"
    assert SessionRef("personal", "s1").to_dict()["workspace"] == "personal"
    assert ToolCapability("ide_read_file", "bridge").to_dict()["read_only"] is True
    assert ApprovalRequest("a1", "r1", "s1", "coding").to_dict()["choices"] == ["once", "deny"]
    art = ArtifactRef("x", "coding", "s1", "r1", "check_result", "test — ok", verified=True)
    assert art.to_dict()["verified"] is True
