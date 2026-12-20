from __future__ import annotations

import json
import os
import stat
import types

import pytest

from agent_desk.contracts import CODING, PERSONAL
from agent_desk.workspace import ScopeError, validate_project_root


def test_workspaces_are_isolated(desk):
    personal = desk.scope(PERSONAL)
    coding = desk.scope(CODING)
    assert personal.port == 8650 and coding.port == 8651
    assert personal.profile_home != coding.profile_home
    assert personal.profile_home.endswith("/homes/personal")
    assert coding.profile_home.endswith("/homes/coding")
    assert personal.project_root is None and coding.project_root is None
    assert personal.enabled_tools == ["conversation", "memory", "skills", "schedules"]
    assert coding.enabled_tools == []


def test_personal_cannot_approve_project(desk, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    with pytest.raises(ScopeError):
        desk.approve_project(PERSONAL, str(project))


def test_project_validation_rejects_home_and_root(desk, tmp_path):
    with pytest.raises(ScopeError):
        validate_project_root("/")
    with pytest.raises(ScopeError):
        validate_project_root(str(os.path.expanduser("~")))
    with pytest.raises(ScopeError):
        validate_project_root(str(tmp_path / "missing"))
    good = tmp_path / "good"
    good.mkdir()
    assert validate_project_root(good) == good.resolve()


def test_demo_project_modes_and_tool_scope(desk):
    profile = desk.demo_project()
    assert profile.checks == ["test"]
    scope = desk.scope(CODING)
    assert scope.project_root == profile.root
    assert scope.enabled_checks == ["test"]
    assert scope.mode == "ask"
    assert "ide_read_file" in scope.enabled_tools
    assert "ide_patch_apply" not in scope.enabled_tools and "build_run" not in scope.enabled_tools
    assert not scope.writes_enabled

    desk.set_enabled_checks(CODING, [])
    desk.set_mode(CODING, "build")
    scope = desk.scope(CODING)
    assert scope.enabled_checks == []
    assert not scope.writes_enabled, "Build with no approved check must not enable writes"

    desk.set_enabled_checks(CODING, ["test", "evil-check"])
    desk.set_mode(CODING, "plan")
    scope = desk.scope(CODING)
    assert scope.enabled_checks == ["test"]
    assert "ide_patch_apply" not in scope.enabled_tools
    assert not scope.writes_enabled

    desk.set_mode(CODING, "build")
    scope = desk.scope(CODING)
    assert scope.writes_enabled
    for tool in ("ide_patch_preview", "ide_patch_apply", "ide_patch_undo", "build_run"):
        assert tool in scope.enabled_tools


def test_provider_selection_is_independent_and_keys_not_in_settings(desk, monkeypatch):
    desk.select_provider(PERSONAL, "lmstudio", "local-model")
    desk.select_provider(CODING, "borg", "qwen/qwen4-35b-a3b")
    assert desk.settings.provider(PERSONAL) == "lmstudio"
    assert desk.settings.model(PERSONAL) == "local-model"
    assert desk.settings.provider(CODING) == "borg"
    with pytest.raises(ValueError):
        desk.select_provider(CODING, "unknown", "x")

    desk.set_openai_key(CODING, "sk-test-secret-session", remember=False)
    key, source = desk.registry.openai_key(CODING)
    assert key == "sk-test-secret-session" and "session" in source
    other, _ = desk.registry.openai_key(PERSONAL)
    assert other != key
    assert "sk-test-secret" not in desk.paths.settings_file.read_text(encoding="utf-8")

    desk.set_openai_key(PERSONAL, "sk-test-remembered", remember=True)
    env_path = desk.paths.profile_home(PERSONAL) / ".env"
    assert env_path.exists()
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert "sk-test-remembered" in env_path.read_text(encoding="utf-8")
    assert "sk-test-remembered" not in desk.paths.settings_file.read_text(encoding="utf-8")
    assert (
        "sk-test-remembered" not in (desk.paths.profile_home(CODING) / ".env").read_text(encoding="utf-8")
        if (desk.paths.profile_home(CODING) / ".env").exists()
        else True
    )
    desk.clear_openai_key(PERSONAL)
    assert desk.registry.openai_key(PERSONAL)[0] == ""


def test_memory_approval_and_sharing_are_real_files(desk):
    personal_mem = desk.paths.profile_home(PERSONAL) / "memories" / "MEMORY.md"
    coding_mem = desk.paths.profile_home(CODING) / "memories" / "MEMORY.md"
    entry = desk.propose_memory(PERSONAL, "Prefers short answers before noon", "stated by user", shared=True)
    assert personal_mem.read_text(encoding="utf-8") == "", "Pending memory must not be written before approval"
    desk.approve_memory(entry.id)
    assert "Prefers short answers before noon" in personal_mem.read_text(encoding="utf-8")
    assert coding_mem.read_text(encoding="utf-8") == ""
    desk.set_memory_sharing(True)
    assert "Prefers short answers before noon" in coding_mem.read_text(encoding="utf-8")
    desk.set_memory_sharing(False)
    assert coding_mem.read_text(encoding="utf-8") == ""
    rejected = desk.propose_memory(PERSONAL, "Do not remember this")
    desk.reject_memory(rejected.id)
    assert "Do not remember this" not in personal_mem.read_text(encoding="utf-8")
    desk.delete_memory(entry.id)
    assert personal_mem.read_text(encoding="utf-8") == ""
    assert stat.S_IMODE(personal_mem.stat().st_mode) == 0o600


def test_skill_install_and_verified_result(desk, monkeypatch):
    skill = desk.save_skill(
        name="Readiness Checker",
        description="Checks readiness",
        instructions="Always reply SKILL READY.",
        version="1.0.0",
        fixture={"prompt": "Reply with exactly: SKILL READY", "expected_contains": ["SKILL READY"]},
    )
    installed = desk.install_skill(skill.id)
    assert installed.status == "installed"
    for ws in (PERSONAL, CODING):
        path = desk.paths.profile_home(ws) / "skills" / skill.slug / "SKILL.md"
        assert path.exists()
        assert "Always reply SKILL READY." in path.read_text(encoding="utf-8")
    calls = []

    def fake_chat(self, workspace, provider_id, model, messages, **kwargs):
        calls.append((workspace, provider_id, model, messages))
        return {"content": "SKILL READY", "latency_ms": 12.0, "served_model": model}

    monkeypatch.setattr(type(desk.registry), "chat", fake_chat)
    verified = desk.verify_skill(skill.id, PERSONAL)
    assert verified.status == "verified"
    assert verified.last_verified_result.startswith("PASS in 12 ms")
    assert calls and calls[0][0] == PERSONAL

    desk.delete_skill(skill.id)
    for ws in (PERSONAL, CODING):
        assert not (desk.paths.profile_home(ws) / "skills" / skill.slug / "SKILL.md").exists()


def test_handoff_copies_only_reviewed_brief(desk):
    conv = desk.new_conversation(PERSONAL, "Week planning")
    desk.store.add_message(conv.session_id, "user", "PRIVATE-SOURCE-SECRET-98765")
    desk.store.add_message(conv.session_id, "assistant", "Noted privately.")
    desk.store.add_message(conv.session_id, "user", "Plan my week in five steps")
    desk.store.add_message(conv.session_id, "assistant", "Here is the five-step plan.")
    shared = desk.propose_memory(PERSONAL, "Likes concise checklists", shared=True)
    desk.approve_memory(shared.id)

    draft = desk.build_handoff(PERSONAL, conv.session_id)
    assert draft["recent_goal"] == "Plan my week in five steps"
    assert draft["latest_result"] == "Here is the five-step plan."
    assert "Likes concise checklists" in draft["approved_memory"]
    draft["approved_memory"] = []
    handoff = desk.save_handoff(draft, "Focus on mornings", send=True)
    assert handoff.target_workspace == CODING
    target = desk.store.get_conversation(handoff.target_conversation_id)
    assert target is not None and target.workspace == CODING
    msgs = desk.messages(handoff.target_conversation_id)
    assert len(msgs) == 1
    content = msgs[0]["content"]
    assert "Plan my week in five steps" in content and "Focus on mornings" in content
    assert "PRIVATE-SOURCE-SECRET-98765" not in content
    assert "Likes concise checklists" not in content, "Memory turned off in the handoff must not cross"

    draft2 = desk.build_handoff(PERSONAL, conv.session_id)
    draft_only = desk.save_handoff(draft2, "", send=False)
    assert desk.messages(draft_only.target_conversation_id) == []


def test_parse_tool_content_unwraps_hermes_envelopes(desk):
    payload = {"ok": True, "patch_id": "p1", "unified_diff": "+x"}
    for content in (
        json.dumps({"result": json.dumps(payload)}),
        f'<untrusted_tool_result source="mcp__tim_bridge__ide_patch_preview">\n{json.dumps({"result": json.dumps(payload)})}\n</untrusted_tool_result>',
    ):
        assert desk._parse_tool_content(content) == payload


def test_post_process_extracts_change_check_and_artifacts(desk):
    profile = desk.demo_project()
    desk.set_mode(CODING, "build")
    scope = desk.scope(CODING)
    conv = desk.new_conversation(CODING, "Fix test")

    def wrapped(name: str, result: dict) -> str:
        return (
            f'<untrusted_tool_result source="mcp__tim_bridge__{name}">{json.dumps({"result": json.dumps(result)})}</untrusted_tool_result>'
        )

    def call(call_id: str, name: str, args: dict) -> dict:
        return {
            "id": call_id,
            "function": {
                "name": "tool_call",
                "arguments": json.dumps({"calls": [{"name": f"mcp__tim_bridge__{name}", "arguments": args}]}),
            },
        }

    session = [
        {"role": "user", "content": "Fix the failing test"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [call("c1", "ide_patch_preview", {"changes": [{"path": "src/habit.js", "old": "x", "new": "y"}]})],
        },
        {
            "role": "tool",
            "tool_call_id": "c1",
            "content": wrapped(
                "ide_patch_preview",
                {
                    "ok": True,
                    "patch_id": "patch-abc",
                    "unified_diff": "--- a/src/habit.js\n+++ b/src/habit.js\n@@ -1 +1 @@\n-x\n+y",
                    "files": [{"path": "src/habit.js"}],
                },
            ),
        },
        {"role": "assistant", "content": "", "tool_calls": [call("c2", "ide_patch_apply", {"patch_id": "patch-abc", "approve": True})]},
        {
            "role": "tool",
            "tool_call_id": "c2",
            "content": wrapped(
                "ide_patch_apply", {"ok": True, "patch_id": "patch-abc", "applied": True, "files": [{"path": "src/habit.js"}]}
            ),
        },
        {"role": "assistant", "content": "", "tool_calls": [call("c3", "build_run", {"project": ".", "operation": "test"})]},
        {
            "role": "tool",
            "tool_call_id": "c3",
            "content": wrapped(
                "build_run",
                {
                    "ok": True,
                    "operation": "test",
                    "outcome": "ok",
                    "exit_code": 0,
                    "run_id": "bridge-run-1",
                    "stdout": "2 tests pass",
                    "stderr": "",
                    "plan": {"command": ["node", "--test"]},
                },
            ),
        },
        {"role": "assistant", "content": "Fixed src/habit.js; test passes."},
    ]
    desk.store.create_run("run-abc", conv.session_id, CODING, "running", "qwen", "borg", "build", profile.root)
    fake = types.SimpleNamespace(session_messages=lambda sid: session)
    desk.client = lambda ws: fake  # type: ignore[method-assign]

    desk._post_process_run(scope, conv.session_id, "run-abc", 0, "Fixed src/habit.js; test passes.", "completed")

    changes = desk.changes(CODING, conv.session_id)
    assert len(changes) == 1
    change = changes[0]
    assert change["status"] == "applied" and change["patch_id"] == "patch-abc"
    assert change["files"] == ["src/habit.js"] and "--- a/src/habit.js" in change["diff"]

    artifacts = desk.artifacts(CODING, conv.session_id)
    by_kind = {}
    for a in artifacts:
        by_kind.setdefault(a["kind"], []).append(a)
    assert by_kind["diff"][0]["verified"] is False
    check = by_kind["check_result"][0]
    assert check["verified"] is True
    assert check["meta"]["exit_code"] == 0 and check["meta"]["operation"] == "test"
    assert "2 tests pass" in check["content"]
    assert by_kind["final_answer"][0]["verified"] is False
    kinds = [e["kind"] for e in desk.store.list_events_for_conversation(conv.session_id)]
    assert "change.proposed" in kinds and "change.applied" in kinds and "check.completed" in kinds
