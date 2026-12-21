from __future__ import annotations

import stat

import pytest

from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest, ArtifactRef, ChangeRef, RunEvent
from agent_desk.hermes import HermesError


class ApprovalClient:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def respond_approval(self, run_id, choice, *, request_id="", execution_generation=None):
        self.calls.append((run_id, choice, request_id, execution_generation))
        if self.fail:
            raise HermesError("runtime refused")
        return {"ok": True, "choice": choice}

    def get_run(self, run_id):
        return {}


def _approval(desk, approval_id="a1", run_id="r1", session_id="s1", workspace=CODING, tool="ide_read_file", created_at=100.0):
    desk.store.create_approval(
        ApprovalRequest(
            id=approval_id,
            run_id=run_id,
            session_id=session_id,
            workspace=workspace,
            request_id="prompt-1",
            tool=tool,
            action="read file",
            description="Read the file",
            choices=["once", "session", "always", "deny"],
            execution_generation=1,
            created_at=created_at,
        )
    )


def test_tool_permissions_crud_matching_and_revoke(desk):
    store = desk.store
    session = store.add_tool_permission(CODING, "ide_read_file", "session", "s1")
    again = store.add_tool_permission(CODING, "ide_read_file", "session", "s1")
    assert again["id"] == session["id"]
    always = store.add_tool_permission(CODING, "ide_git_status", "always")
    assert always["session_id"] == ""
    assert len(store.list_tool_permissions(CODING)) == 2
    assert len(store.list_tool_permissions(PERSONAL)) == 0
    assert store.find_tool_permission(CODING, "ide_read_file", "s1")["scope"] == "session"
    assert store.find_tool_permission(CODING, "ide_read_file", "s2") is None
    assert store.find_tool_permission(CODING, "ide_git_status", "s2")["scope"] == "always"
    assert store.find_tool_permission(PERSONAL, "ide_git_status", "s2") is None
    assert store.clear_session_tool_permissions("s1") == 1
    assert store.find_tool_permission(CODING, "ide_read_file", "s1") is None
    assert store.revoke_tool_permission(always["id"]) is True
    assert store.revoke_tool_permission(always["id"]) is False
    with pytest.raises(ValueError):
        store.add_tool_permission(CODING, "x", "forever")
    for denied_tool in ("ide_patch_apply", "ide_patch_undo", "ide_write_file", "build_run"):
        with pytest.raises(ValueError, match="Standing permissions are not allowed"):
            store.add_tool_permission(CODING, denied_tool, "always")
        with pytest.raises(ValueError, match="Standing permissions are not allowed"):
            store.add_tool_permission(CODING, denied_tool, "session", "s1")


def test_decide_approval_records_session_and_always_grants_and_sends_once(desk, monkeypatch):
    fake = ApprovalClient()
    desk.client = lambda ws: fake  # type: ignore[method-assign]
    _approval(desk, "a-session", session_id="s1", tool="ide_read_file")
    result = desk.decide_approval("a-session", "session")
    assert result.status == "approved" and result.decision == "session"
    assert fake.calls == [("r1", "once", "prompt-1", 1)]
    grant = desk.find_tool_permission(CODING, "ide_read_file", "s1")
    assert grant["scope"] == "session" and grant["session_id"] == "s1"
    assert desk.find_tool_permission(CODING, "ide_read_file", "other") is None
    events = desk.store.list_events("r1")
    decided_event = next(e for e in reversed(events) if e["kind"] == "approval_decided")
    ack_event = events[-1]
    assert decided_event["data"]["choice"] == "session"
    assert decided_event["data"]["hermes_choice"] == "once" and decided_event["data"]["permission"]["scope"] == "session"
    assert ack_event["kind"] == "approval_acknowledged" and ack_event["data"]["choice"] == "session"

    _approval(desk, "a-always", tool="ide_git_status")
    result2 = desk.decide_approval("a-always", "always")
    assert result2.decision == "always"
    assert fake.calls[-1][1] == "once"
    assert desk.find_tool_permission(CODING, "ide_git_status", "any-session")["scope"] == "always"

    _approval(desk, "a-write-refused", tool="ide_patch_apply")
    with pytest.raises(HermesError, match="forbidden") as exc_info:
        desk.decide_approval("a-write-refused", "always")
    assert exc_info.value.code == "broad_grant_forbidden"
    assert desk.find_tool_permission(CODING, "ide_patch_apply", "any-session") is None

    _approval(desk, "a-check-refused", tool="build_run")
    with pytest.raises(HermesError, match="forbidden") as exc_info2:
        desk.decide_approval("a-check-refused", "session")
    assert exc_info2.value.code == "broad_grant_forbidden"
    assert desk.find_tool_permission(CODING, "build_run", "s1") is None

    _approval(desk, "a-once", tool="ide_patch_preview")
    desk.decide_approval("a-once", "once")
    assert desk.find_tool_permission(CODING, "ide_patch_preview", "s1") is None
    _approval(desk, "a-deny", tool="ide_git_diff")
    denied = desk.decide_approval("a-deny", "deny")
    assert denied.status == "denied" and denied.decision == "deny"
    assert fake.calls[-1][1] == "deny"


def test_decide_approval_failure_revokes_new_grant_and_keeps_deny(desk, monkeypatch):
    fake = ApprovalClient(fail=True)
    desk.client = lambda ws: fake  # type: ignore[method-assign]
    _approval(desk, "a-fail", tool="ide_read_file")
    with pytest.raises(HermesError):
        desk.decide_approval("a-fail", "always")
    assert desk.list_tool_permissions(CODING) == []
    approval = desk.store.get_approval("a-fail")
    assert approval.status == "pending" and "runtime refused" in approval.error


def test_approval_history_export_and_revocations(desk, monkeypatch):
    fake = ApprovalClient()
    desk.client = lambda ws: fake  # type: ignore[method-assign]
    _approval(desk, "a1", tool="ide_read_file", created_at=100.0)
    desk.decide_approval("a1", "always")
    _approval(desk, "a2", tool="ide_patch_apply", created_at=200.0)
    desk.decide_approval("a2", "deny")
    desk.store.update_approval("a2", error="Bearer secret-token-value-123456")
    history = desk.approval_history(CODING, limit=10)
    assert [a.id for a in history] == ["a2", "a1"]
    path = desk.export_approval_history(CODING)
    assert path.exists() and path.parent == desk.paths.exports_dir / "approvals"
    text = path.read_text(encoding="utf-8")
    assert "ide_read_file" in text and "ide_patch_apply" in text and "always" in text
    assert "secret-token-value" not in text and "<redacted>" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert desk.export_approval_history().exists()


def test_delete_conversation_clears_related_rows_and_session_grants(desk):
    store = desk.store
    keep = desk.new_conversation(CODING, "Keep")
    conv = desk.new_conversation(CODING, "Delete me")
    sid = conv.session_id
    store.add_message(sid, "user", "hi")
    store.create_run("run-del", sid, CODING, "completed", "m", "p")
    store.add_event(RunEvent(run_id="run-del", session_id=sid, workspace=CODING, kind="finished"))
    _approval(desk, "a-del", run_id="run-del", session_id=sid)
    store.add_artifact(ArtifactRef(id="art-del", workspace=CODING, session_id=sid, run_id="run-del", kind="answer", title="x"))
    store.add_change(ChangeRef(id="chg-del", workspace=CODING, session_id=sid, run_id="run-del", status="applied"))
    store.add_tool_permission(CODING, "ide_read_file", "session", sid)
    always = store.add_tool_permission(CODING, "ide_read_file", "always")
    keep_grant = store.add_tool_permission(CODING, "ide_read_file", "session", keep.session_id)

    assert desk.delete_conversation(sid) is True
    assert store.get_conversation(sid) is None
    assert store.list_messages(sid) == []
    assert store.list_events("run-del") == []
    assert store.list_approvals(run_id="run-del") == []
    assert store.list_artifacts(CODING, conversation_id=sid) == []
    assert store.list_changes(CODING, conversation_id=sid) == []
    grants = store.list_tool_permissions(CODING)
    assert {g["id"] for g in grants} == {always["id"], keep_grant["id"]}
    assert desk.delete_conversation(sid) is False
    assert store.get_conversation(keep.session_id) is not None


def test_approval_history_limit(desk):
    _approval(desk, "a1", tool="tool-one", created_at=100.0)
    _approval(desk, "a2", tool="tool-two", created_at=200.0)
    assert [a.id for a in desk.approval_history(CODING, limit=1)] == ["a2"]
    assert desk.find_tool_permission(CODING, "missing", "s1") is None


def test_legacy_v02_permissions_are_backed_up_and_cleared_on_reopen(tmp_path):
    import json
    import sqlite3
    from pathlib import Path

    from agent_desk.store import Store

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE tool_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace TEXT NOT NULL,
            tool TEXT NOT NULL,
            scope TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            UNIQUE(workspace, tool, scope, session_id)
        )
        """
    )
    conn.executemany(
        "INSERT INTO tool_permissions(workspace, tool, scope, session_id, created_at) VALUES (?,?,?,?,?)",
        [
            (CODING, "ide_patch_apply", "always", "", 10.0),
            (CODING, "build_run", "session", "s-old", 20.0),
            (CODING, "ide_read_file", "always", "", 30.0),
        ],
    )
    conn.commit()
    conn.close()

    store = Store(db_path)
    assert store.list_tool_permissions() == []
    assert store.find_tool_permission(CODING, "ide_patch_apply", "s-old") is None
    assert store.find_tool_permission(CODING, "build_run", "s-old") is None
    assert store.find_tool_permission(CODING, "ide_read_file", "s-old") is None

    backup_rows = store.list_legacy_permissions_backup(CODING)
    assert len(backup_rows) == 3
    assert {r["tool"] for r in backup_rows} == {"ide_patch_apply", "build_run", "ide_read_file"}
    backup_file = Path(backup_rows[0]["backup_file"])
    assert backup_file.is_file()
    assert stat.S_IMODE(backup_file.stat().st_mode) == 0o600
    payload = json.loads(backup_file.read_text(encoding="utf-8"))
    assert payload["version"] == "0.2.0"
    assert len(payload["permissions"]) == 3

    reopened = Store(db_path)
    assert reopened.list_tool_permissions() == []
    assert len(reopened.list_legacy_permissions_backup(CODING)) == 3
