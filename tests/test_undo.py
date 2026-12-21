from __future__ import annotations

import json
import time

import pytest

from agent_desk.contracts import CODING
from agent_desk.services import artifacts as artifacts_mod
from agent_desk.workspace import ScopeError


def _change(desk, *, change_id="chg1", patch_id="patch-abcdef"):
    profile = desk.demo_project()
    desk.set_mode(CODING, "build")
    conv = desk.new_conversation(CODING, "Fix test")
    desk.store.add_change(
        {
            "id": change_id,
            "workspace": CODING,
            "session_id": conv.session_id,
            "run_id": "run-1",
            "patch_id": patch_id,
            "diff": "--- a/src/habit.js\n+++ b/src/habit.js\n",
            "files": ["src/habit.js"],
            "status": "applied",
            "created_at": time.time(),
        }
    )
    return conv, profile


def test_undo_success_records_event_and_verified_artifact(desk, monkeypatch):
    conv, _ = _change(desk)
    calls = []

    def fake_call(launcher, env, name, args, timeout=60.0):
        calls.append((name, args, env.get("BRIDGE_PROJECT_PATH")))
        return {"ok": True, "patch_id": "patch-abcdef", "files": ["src/habit.js"]}

    monkeypatch.setattr(artifacts_mod, "call_bridge_tool", fake_call)
    result = desk.undo_change("chg1")
    assert result["ok"] is True and calls[0][0] == "ide_patch_undo" and calls[0][1]["approve"] is True
    change = desk.changes(CODING, conv.session_id)[0]
    assert change["status"] == "undone"
    arts = [a for a in desk.artifacts(CODING, conv.session_id) if a["kind"] == "change_undo"]
    assert len(arts) == 1 and arts[0]["verified"] is True
    assert "Patch undo" in arts[0]["title"] and "patch-abcdef" in arts[0]["title"]
    content = json.loads(arts[0]["content"])
    assert content["ok"] is True and content["patch_id"] == "patch-abcdef"
    events = desk.store.list_events("run-1")
    assert events[-1]["kind"] == "change.reverted" and events[-1]["data"]["ok"] is True


def test_undo_bridge_failure_records_unverified_artifact_and_keeps_status(desk, monkeypatch):
    conv, _ = _change(desk)
    monkeypatch.setattr(
        artifacts_mod,
        "call_bridge_tool",
        lambda *a, **k: {"ok": False, "error": "refused sk-secret-1234567890"},
    )
    result = desk.undo_change("chg1")
    assert result["ok"] is False
    assert desk.changes(CODING, conv.session_id)[0]["status"] == "applied"
    art = [a for a in desk.artifacts(CODING, conv.session_id) if a["kind"] == "change_undo"][0]
    assert art["verified"] is False and "sk-secret-1234567890" not in art["content"] and "<redacted>" in art["content"]
    assert art["meta"]["error"] and "sk-secret" not in art["meta"]["error"]
    event = desk.store.list_events("run-1")[-1]
    assert event["kind"] == "change.revert_failed" and event["data"]["ok"] is False
    assert "sk-secret" not in event["data"]["error"] and "sk-secret" not in event["summary"]


def test_undo_exception_records_artifact_and_reraises(desk, monkeypatch):
    conv, _ = _change(desk)
    monkeypatch.setattr(artifacts_mod, "call_bridge_tool", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bridge down")))
    with pytest.raises(RuntimeError, match="bridge down"):
        desk.undo_change("chg1")
    assert desk.changes(CODING, conv.session_id)[0]["status"] == "applied"
    art = [a for a in desk.artifacts(CODING, conv.session_id) if a["kind"] == "change_undo"][0]
    assert art["verified"] is False and "bridge down" in art["content"]
    assert desk.store.list_events("run-1")[-1]["kind"] == "change.revert_failed"


def test_undo_validation_errors(desk):
    with pytest.raises(ScopeError, match="Unknown change"):
        desk.undo_change("missing")
    conv, _ = _change(desk, change_id="chg-nopatch", patch_id="")
    with pytest.raises(ScopeError, match="no Bridge patch id"):
        desk.undo_change("chg-nopatch")
    desk.set_mode(CODING, "ask")
    desk.store.add_change(
        {"id": "chg-ask", "workspace": CODING, "session_id": conv.session_id, "run_id": "r", "patch_id": "p1", "status": "applied"}
    )
    with pytest.raises(ScopeError, match="Switch to Build mode"):
        desk.undo_change("chg-ask")


def test_undo_targets_worktree_marks_checks_out_of_date_and_exports_patch(desk, monkeypatch, tmp_path):
    import stat

    conv, profile = _change(desk, change_id="chg-wt", patch_id="patch-wt-123")
    wt_dir = tmp_path / "wt-copy"
    wt_dir.mkdir()
    desk.store.add_change(
        {
            "id": "chg-wt",
            "workspace": CODING,
            "session_id": conv.session_id,
            "run_id": "run-wt",
            "patch_id": "patch-wt-123",
            "diff": "--- a/src/habit.js\n+++ b/src/habit.js\n@@ -1 +1 @@\n-old\n+new\n",
            "files": ["src/habit.js"],
            "status": "applied",
            "created_at": time.time(),
            "meta": {"worktree_root": str(wt_dir)},
        }
    )
    seen_env: list[dict[str, str]] = []
    marked: list[tuple[str, str, str, str]] = []

    def fake_call(launcher, env, name, args, timeout=60.0):
        seen_env.append(dict(env))
        return {"ok": True}

    def fake_mark(workspace, session_id, reason, *, run_id=""):
        marked.append((workspace, session_id, reason, run_id))
        return 1

    monkeypatch.setattr(artifacts_mod, "call_bridge_tool", fake_call)
    monkeypatch.setattr(desk, "mark_checks_out_of_date", fake_mark)
    res = desk.undo_change("chg-wt")
    assert res["ok"] is True
    assert seen_env[0]["BRIDGE_WORKSPACE"] == str(wt_dir.resolve())
    assert seen_env[0]["BRIDGE_WORKSPACE"] != profile.root
    assert marked == [(CODING, conv.session_id, "Patch patch-wt-123 was undone.", "run-wt")]

    exported = desk.export_change_patch("chg-wt")
    assert exported.exists() and exported.parent == desk.paths.exports_dir / "patches"
    assert stat.S_IMODE(exported.stat().st_mode) == 0o600
    assert "-old\n+new" in exported.read_text(encoding="utf-8")

    # Refuses to fall back to the main checkout if the recorded worktree vanished.
    wt_dir.rmdir()
    with pytest.raises(ScopeError, match="Refusing to undo against the main checkout"):
        desk.undo_change("chg-wt")
