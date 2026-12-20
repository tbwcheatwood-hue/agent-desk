from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_desk.contracts import (
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    Handoff,
    MemoryEntry,
    RunEvent,
    SkillEntry,
)
from agent_desk.store import Store, _dumps, _loads


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "desk.db")


def raw(store: Store) -> sqlite3.Connection:
    conn = sqlite3.connect(store.path, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def test_loads_and_dumps_helpers():
    assert _loads('{"a": 1}', {}) == {"a": 1}
    assert _loads("[1, 2]", []) == [1, 2]
    assert _loads("[1, 2]", {}) == [1, 2]
    assert _loads({"already": True}, {}) == {"already": True}
    assert _loads("not json", {"fallback": True}) == {"fallback": True}
    assert _loads("", []) == []
    assert _loads(None, {}) == {}
    assert _loads(123, {}) == {}
    assert json.loads(_dumps({"x": object()}))["x"].startswith("<object object")


def test_schema_initialization_is_idempotent_and_complete(tmp_path):
    path = tmp_path / "desk.db"
    store = Store(path)
    tables = {r[0] for r in raw(store).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "conversations",
        "messages",
        "runs",
        "events",
        "approvals",
        "artifacts",
        "changes",
        "memory",
        "skills",
        "handoffs",
        "schedule_log",
    } <= tables
    conv = store.create_conversation("coder", "s1", "Keep me")
    store.add_message(conv.session_id, "user", "hello")
    reopened = Store(path)
    assert reopened.get_conversation("s1").title == "Keep me"
    assert len(reopened.list_messages("s1")) == 1
    mode = raw(reopened).execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"


def test_conversation_crud_upsert_and_listing(store):
    created = store.create_conversation("personal", "s1", "First")
    assert created.workspace == "personal" and created.title == "First" and created.created_at > 0
    again = store.create_conversation("personal", "s1", "Ignored duplicate")
    assert again.title == "First"
    store.create_conversation("coding", "c1", "Coding chat")
    assert [c.session_id for c in store.list_conversations("personal")] == ["s1"]
    assert [c.session_id for c in store.list_conversations("coding")] == ["c1"]
    store.update_conversation("s1", title="Renamed", updated_at=123.0, last_model="qwen", last_provider="borg", workspace="hack")
    updated = store.get_conversation("s1")
    assert updated.title == "Renamed" and updated.updated_at == 123.0 and updated.last_model == "qwen" and updated.last_provider == "borg"
    assert updated.workspace == "personal"
    store.update_conversation("s1", ignored_field="x")
    assert store.get_conversation("s1").title == "Renamed"
    store.update_conversation("missing", title="nothing")
    assert store.get_conversation("missing") is None
    imported = store.upsert_conversation("coding", "c2", "Imported")
    assert imported.title == "Imported"
    unchanged = store.upsert_conversation("coding", "c2", "Better title")
    assert unchanged.title == "Imported"  # existing explicit titles are preserved
    store.create_conversation("coding", "c3", "New conversation")
    assert store.upsert_conversation("coding", "c3", "Generated title").title == "Generated title"
    assert store.upsert_conversation("coding", "c3", "Later title").title == "Generated title"
    assert store.upsert_conversation("coding", "c3", "").workspace == "coding"
    fallback = store.upsert_conversation("coding", "c4", "")
    assert fallback.title == "Imported conversation"


def test_messages_ordering_and_corrupt_meta(store):
    store.create_conversation("personal", "s1")
    store.add_message("s1", "user", "first")
    second = store.add_message("s1", "assistant", "second", "run-1", {"status": "completed", "nested": {"a": 1}})
    messages = store.list_messages("s1")
    assert [m["content"] for m in messages] == ["first", "second"]
    assert messages[1]["meta"] == {"status": "completed", "nested": {"a": 1}}
    assert messages[1]["run_id"] == "run-1" and isinstance(second, int)
    with raw(store) as conn:
        conn.execute("UPDATE messages SET meta='{bad json' WHERE id=?", (second,))
    assert store.list_messages("s1")[1]["meta"] == {}
    assert store.list_messages("missing") == []


def test_runs_events_and_corrupt_event_data(store):
    store.create_conversation("coding", "s1")
    created = store.create_run("r1", "s1", "coding", "running", "qwen", "borg", "build", "/tmp/project")
    assert created["status"] == "running" and created["mode"] == "build" and created["project_root"] == "/tmp/project"
    store.create_run("r2", "s1", "coding", "completed", "qwen", "borg", "ask")
    store.update_run(
        "r1",
        status="completed",
        served_model="qwen",
        worker="w1",
        latency_ms=12.5,
        ended_at=99.0,
        error="",
        stop_requested=1,
        outcome_known=1,
        output="done",
    )
    store.update_run("r1", project_root="/ignored", bogus="x")
    run = store.get_run("r1")
    assert run["status"] == "completed" and run["served_model"] == "qwen" and run["output"] == "done" and run["stop_requested"] == 1
    assert run["project_root"] == "/tmp/project"
    assert store.get_run("missing") is None
    assert store.latest_run("s1")["id"] in {"r1", "r2"}
    assert {r["id"] for r in store.list_runs("s1")} == {"r1", "r2"}
    store.update_run("r1")  # no fields is a no-op

    ev1 = RunEvent(run_id="r1", session_id="s1", workspace="coding", kind="running", summary="started", data={"a": 1}, seq=1)
    store.add_event(ev1)
    store.add_event(
        {"run_id": "r1", "session_id": "s1", "workspace": "coding", "kind": "finished", "summary": "done", "data": {"out": "ok"}}
    )
    events = store.list_events("r1")
    assert [e["kind"] for e in events] == ["running", "finished"]
    assert events[0]["data"] == {"a": 1} and events[0]["seq"] == 1 and events[1]["timestamp"] > 0
    with raw(store) as conn:
        conn.execute("UPDATE events SET data='not-json' WHERE kind='finished'")
    assert store.list_events("r1")[1]["data"] == {}
    store.create_run("r3", "s2", "coding", "running", "m", "p")
    store.add_event(RunEvent(run_id="r3", session_id="s2", workspace="coding", kind="running"))
    assert [e["run_id"] for e in store.list_events_for_conversation("s1")] == ["r1", "r1"]
    assert store.list_events("missing") == []


def test_approvals_create_update_filters_and_corrupt_choices(store):
    req = ApprovalRequest(
        id="a1",
        run_id="r1",
        session_id="s1",
        workspace="coding",
        request_id="p1",
        tool="ide_read_file",
        action="read",
        preview="preview",
        description="desc",
        choices=["once", "session", "deny"],
        execution_generation=2,
        created_at=100.0,
    )
    store.create_approval(req)
    store.create_approval({"id": "a2", "run_id": "r2", "session_id": "s2", "workspace": "personal", "created_at": 101.0})
    assert store.list_approvals(run_id="r1")[0].tool == "ide_read_file"
    assert len(store.list_approvals(workspace="personal")) == 1
    assert len(store.list_approvals(pending_only=True)) == 2
    store.update_approval("a1", status="approved", decision="once", decided_at=110.0, request_id="p1b", execution_generation=3)
    store.update_approval("a1", created_at=1.0, ignored="x")
    updated = store.get_approval("a1")
    assert updated.status == "approved" and updated.decision == "once" and updated.decided_at == 110.0
    assert updated.request_id == "p1b" and updated.execution_generation == 3 and updated.created_at == 100.0
    assert [a.id for a in store.list_approvals(pending_only=True)] == ["a2"]
    store.update_approval("a2", choices=["deny"])
    assert store.get_approval("a2").choices == ["deny"]
    store.update_approval("a1")
    assert store.get_approval("a1").status == "approved"
    with raw(store) as conn:
        conn.execute("UPDATE approvals SET choices='{broken' WHERE id='a1'")
    assert store.get_approval("a1").choices == ["once", "deny"]
    assert store.get_approval("missing") is None
    # INSERT OR REPLACE semantics for approvals
    store.create_approval(ApprovalRequest(id="a1", run_id="r1", session_id="s1", workspace="coding", tool="new"))
    assert store.get_approval("a1").tool == "new" and store.get_approval("a1").status == "pending"


def test_artifacts_crud_filters_and_corrupt_meta(store):
    art1 = ArtifactRef(
        id="art1",
        workspace="coding",
        session_id="s1",
        run_id="r1",
        kind="check_result",
        title="test ok",
        content="stdout",
        verified=True,
        meta={"exit_code": 0},
        created_at=100.0,
    )
    store.add_artifact(art1)
    store.add_artifact(
        ArtifactRef(
            id="art2", workspace="coding", session_id="s2", run_id="r2", kind="diff", title="diff", verified=False, created_at=200.0
        )
    )
    store.add_artifact(
        {"id": "art3", "workspace": "personal", "session_id": "p1", "run_id": "rp", "kind": "final_answer", "title": "answer"}
    )
    coding = store.list_artifacts("coding")
    assert [a["id"] for a in coding] == ["art2", "art1"]
    assert coding[1]["verified"] is True and coding[1]["meta"] == {"exit_code": 0}
    assert [a["id"] for a in store.list_artifacts("coding", conversation_id="s1")] == ["art1"]
    assert [a["id"] for a in store.list_artifacts("coding", run_id="r2")] == ["art2"]
    assert [a["id"] for a in store.list_artifacts("personal")] == ["art3"]
    with raw(store) as conn:
        conn.execute("UPDATE artifacts SET meta='bad', verified=0 WHERE id='art1'")
    loaded = store.list_artifacts("coding", conversation_id="s1")[0]
    assert loaded["meta"] == {} and loaded["verified"] is False
    store.add_artifact(
        ArtifactRef(id="art1", workspace="coding", session_id="s1", run_id="r1", kind="diff", title="replaced", verified=False)
    )
    assert store.list_artifacts("coding", conversation_id="s1")[0]["title"] == "replaced"


def test_changes_crud_find_by_patch_and_corrupt_json(store):
    change = ChangeRef(
        id="ch1",
        workspace="coding",
        session_id="s1",
        run_id="r1",
        patch_id="patch-1",
        diff="+x",
        files=["a.py"],
        status="proposed",
        meta={"k": 1},
        created_at=100.0,
    )
    store.add_change(change)
    store.add_change(
        {
            "id": "ch2",
            "workspace": "coding",
            "session_id": "s2",
            "run_id": "r2",
            "patch_id": "patch-2",
            "files": ["b.py"],
            "status": "applied",
            "created_at": 200.0,
        }
    )
    assert [c["id"] for c in store.list_changes("coding")] == ["ch2", "ch1"]
    assert [c["id"] for c in store.list_changes("coding", conversation_id="s1")] == ["ch1"]
    assert store.find_change_by_patch("patch-1")["files"] == ["a.py"]
    assert store.find_change_by_patch("patch-2")["status"] == "applied"
    assert store.find_change_by_patch("") is None and store.find_change_by_patch("missing") is None
    store.update_change("ch1", status="applied", files=["a.py", "b.py"], meta={"k": 2}, request_id="ignored")
    updated = store.find_change_by_patch("patch-1")
    assert updated["status"] == "applied" and updated["files"] == ["a.py", "b.py"] and updated["meta"] == {"k": 2}
    store.update_change("ch1")
    with raw(store) as conn:
        conn.execute("UPDATE changes SET files='bad', meta='{bad' WHERE id='ch1'")
    corrupt = store.find_change_by_patch("patch-1")
    assert corrupt["files"] == [] and corrupt["meta"] == {}
    store.add_change(ChangeRef(id="ch1", workspace="coding", session_id="s1", run_id="r1", patch_id="patch-3", status="proposed"))
    assert store.find_change_by_patch("patch-3")["id"] == "ch1"


def test_memory_crud_filters_and_updates(store):
    store.add_memory(
        MemoryEntry(
            id="m1",
            workspace="personal",
            content="likes tea",
            reason="r",
            source="s",
            shared=True,
            status="approved",
            created_at=100.0,
            approved_at=110.0,
        )
    )
    store.add_memory({"id": "m2", "workspace": "personal", "content": "pending fact", "created_at": 200.0})
    store.add_memory({"id": "m3", "workspace": "coding", "content": "coding fact"})
    assert {m.id for m in store.list_memory()} == {"m1", "m2", "m3"}
    assert [m.id for m in store.list_memory(workspace="personal")] == ["m2", "m1"]
    assert [m.id for m in store.list_memory(workspace="personal", statuses=["approved"])] == ["m1"]
    m1 = store.get_memory("m1")
    assert m1.shared is True and m1.approved_at == 110.0 and m1.status == "approved"
    assert store.get_memory("missing") is None
    store.update_memory("m1", shared=False, status="pending", approved_at=None, content="updated")
    updated = store.get_memory("m1")
    assert updated.shared is False and updated.status == "pending" and updated.approved_at is None and updated.content == "updated"
    store.update_memory("m1", workspace="coding", unknown=1)
    assert store.get_memory("m1").workspace == "personal"
    store.update_memory("m1")
    store.add_memory(MemoryEntry(id="m1", workspace="personal", content="replaced", reason="", source="", status="rejected"))
    assert store.get_memory("m1").content == "replaced" and store.get_memory("m1").status == "rejected"


def test_skills_crud_json_roundtrip_and_corrupt_fields(store):
    skill = SkillEntry(
        id="sk1",
        name="Checker",
        slug="checker",
        version="1.0.0",
        description="d",
        instructions="do it",
        required_tools=["ide_read_file"],
        permission_scope="read-only",
        source="user",
        status="installed",
        fixture={"prompt": "hello", "expected_contains": ["READY"]},
        last_verified_at=50.0,
        last_verified_result="PASS",
        created_at=10.0,
        updated_at=20.0,
    )
    store.add_skill(skill)
    assert store.get_skill("sk1").required_tools == ["ide_read_file"]
    assert store.get_skill("sk1").fixture == {"prompt": "hello", "expected_contains": ["READY"]}
    store.add_skill({"id": "sk2", "name": "Draft", "slug": "draft", "created_at": 5.0, "updated_at": 5.0})
    listed = store.list_skills()
    assert [s.id for s in listed] == ["sk1", "sk2"]  # updated_at desc
    assert store.get_skill("sk2").version == "0.1.0" and store.get_skill("missing") is None
    store.update_skill("sk1", status="verified", required_tools=["a", "b"], fixture={"prompt": "p"}, ignored="x")
    updated = store.get_skill("sk1")
    assert updated.status == "verified" and updated.required_tools == ["a", "b"] and updated.fixture == {"prompt": "p"}
    assert updated.updated_at >= 20.0
    explicit = store.update_skill("sk1", updated_at=777.0)
    assert store.get_skill("sk1").updated_at == 777.0 and explicit is None
    with raw(store) as conn:
        conn.execute("UPDATE skills SET required_tools='bad', fixture='{bad' WHERE id='sk1'")
    corrupt = store.get_skill("sk1")
    assert corrupt.required_tools == [] and corrupt.fixture == {}
    store.delete_skill("sk1")
    assert store.get_skill("sk1") is None
    store.delete_skill("missing")  # no-op


def test_handoffs_schedule_log_and_corrupt_results(store):
    handoff = Handoff(
        id="h1",
        source_workspace="personal",
        target_workspace="coding",
        source_conversation_id="p1",
        target_conversation_id="c1",
        brief="brief",
        notes="notes",
        files=["notes.md"],
        created_at=100.0,
    )
    store.add_handoff(handoff)
    store.add_handoff(
        {
            "id": "h2",
            "source_workspace": "coding",
            "target_workspace": "personal",
            "source_conversation_id": "c2",
            "target_conversation_id": "p2",
            "brief": "b2",
            "created_at": 200.0,
        }
    )
    assert [h.id for h in store.list_handoffs()] == ["h2", "h1"]
    assert store.list_handoffs()[1].files == ["notes.md"]
    with raw(store) as conn:
        conn.execute("UPDATE handoffs SET files='bad' WHERE id='h1'")
    assert store.list_handoffs()[1].files == []

    store.add_schedule_log("personal", "job-1", "created", {"a": 1})
    store.add_schedule_log("personal", "job-1", "delivered", {"ok": True})
    store.add_schedule_log("coding", "job-2", "deleted", {})
    logs = store.list_schedule_log("job-1")
    assert [entry["action"] for entry in logs] == ["delivered", "created"]
    assert logs[0]["result"] == {"ok": True}
    all_logs = store.list_schedule_log()
    assert len(all_logs) == 3 and all_logs[0]["job_id"] == "job-2"
    with raw(store) as conn:
        conn.execute("UPDATE schedule_log SET result='bad' WHERE job_id='job-2'")
    assert store.list_schedule_log("job-2")[0]["result"] == {}


def test_concurrent_writes_are_serialized_safely(store):
    store.create_conversation("personal", "s1")

    def write_many(worker: int) -> int:
        count = 0
        for i in range(6):
            store.add_message("s1", "user", f"w{worker}-{i}")
            store.add_event(
                RunEvent(
                    run_id=f"r-{worker}", session_id="s1", workspace="personal", kind="running", summary=f"{worker}-{i}", data={"i": i}
                )
            )
            count += 1
        return count

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(write_many, range(4)))
    assert results == [6, 6, 6, 6]
    assert len(store.list_messages("s1")) == 24
    events = []
    for worker in range(4):
        events.extend(store.list_events(f"r-{worker}"))
    assert len(events) == 24
