from __future__ import annotations

import sqlite3
import stat
import time

import pytest

from agent_desk.contracts import CODING, PERSONAL, ArtifactRef, ChangeRef, RunEvent
from agent_desk.store import Store


def test_store_conversation_search_archive_rename_and_activity_cleanup(tmp_path):
    store = Store(tmp_path / "desk.db")
    store.create_conversation("coding", "s1", "Alpha plan")
    store.create_conversation("coding", "s2", "100% done")
    store.add_message("s2", "user", "contains needle text")
    store.create_conversation("coding", "s3", "Old")
    store.add_message("s1", "user", "hello")

    assert [c.session_id for c in store.list_conversations("coding", query="alpha")] == ["s1"]
    assert [c.session_id for c in store.list_conversations("coding", query="needle")] == ["s2"]
    assert [c.session_id for c in store.list_conversations("coding", query="100%")] == ["s2"]
    assert store.list_conversations("coding", query="%")[0].session_id == "s2"
    assert store.list_conversations("coding", query="_") == []
    renamed = store.rename_conversation("s1", "  New   Title  ")
    assert renamed.title == "New Title"
    with pytest.raises(ValueError):
        store.rename_conversation("s1", "   ")
    assert store.rename_conversation("missing", "Title") is None
    archived = store.set_conversation_archived("s1", True)
    assert archived.archived is True
    assert "s1" not in [c.session_id for c in store.list_conversations("coding")]
    assert "s1" in [c.session_id for c in store.list_conversations("coding", include_archived=True)]
    assert store.set_conversation_archived("missing", True) is None
    assert store.get_conversation("s1").archived is True

    old = time.time() - 40 * 86400
    store.create_run("old-run", "s3", CODING, "completed", "m", "p")
    store.add_event(RunEvent(run_id="old-run", session_id="s3", workspace=CODING, kind="finished", timestamp=old))
    store.add_event(RunEvent(run_id="old-run", session_id="s3", workspace=CODING, kind="finished"))
    store.add_artifact(
        ArtifactRef(id="old-art", workspace=CODING, session_id="s3", run_id="old-run", kind="answer", title="old", created_at=old)
    )
    store.add_artifact(ArtifactRef(id="new-art", workspace=CODING, session_id="s3", run_id="old-run", kind="answer", title="new"))
    store.add_change(ChangeRef(id="old-chg", workspace=CODING, session_id="s3", run_id="old-run", created_at=old))
    store.add_change(ChangeRef(id="new-chg", workspace=CODING, session_id="s3", run_id="old-run"))
    preview = store.delete_activity_before(CODING, time.time() - 30 * 86400, dry_run=True)
    assert preview == {"events": 1, "artifacts": 1, "changes": 1}
    assert len(store.list_events("old-run")) == 2
    deleted = store.delete_activity_before(CODING, time.time() - 30 * 86400)
    assert deleted == preview
    assert [e["id"] for e in store.list_events("old-run")] and len(store.list_events("old-run")) == 1
    assert [a["id"] for a in store.list_artifacts(CODING)] == ["new-art"]
    assert [c["id"] for c in store.list_changes(CODING)] == ["new-chg"]


def test_store_migrates_conversations_without_archived_column(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE conversations (session_id TEXT PRIMARY KEY, workspace TEXT NOT NULL, title TEXT NOT NULL, "
            "created_at REAL NOT NULL, updated_at REAL NOT NULL, last_model TEXT NOT NULL DEFAULT '', last_provider TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "INSERT INTO conversations(session_id, workspace, title, created_at, updated_at) VALUES ('old','personal','Old chat',1.0,2.0)"
        )
    store = Store(path)
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(conversations)").fetchall()}
    assert "archived" in columns
    conv = store.get_conversation("old")
    assert conv is not None and conv.title == "Old chat" and conv.archived is False
    assert store.set_conversation_archived("old", True).archived is True


def test_service_conversation_management_and_export(desk):
    conv = desk.new_conversation(PERSONAL, "Planning notes")
    desk.store.add_message(conv.session_id, "user", "Use key sk-supersecret123456 in the plan")
    desk.store.add_message(conv.session_id, "assistant", "Noted.")
    renamed = desk.rename_conversation(conv.session_id, "Weekly plan")
    assert renamed.title == "Weekly plan"
    with pytest.raises(ValueError):
        desk.rename_conversation(conv.session_id, "")
    with pytest.raises(ValueError):
        desk.rename_conversation("missing", "Title")
    archived = desk.archive_conversation(conv.session_id, True)
    assert archived.archived is True
    assert desk.list_conversations(PERSONAL) == []
    assert desk.list_conversations(PERSONAL, include_archived=True)[0].session_id == conv.session_id
    assert desk.list_conversations(PERSONAL, include_archived=True, query="plan")[0].session_id == conv.session_id
    with pytest.raises(ValueError):
        desk.archive_conversation("missing", True)

    path = desk.export_conversation(conv.session_id)
    assert path.exists() and path.parent == desk.paths.exports_dir / "conversations"
    text = path.read_text(encoding="utf-8")
    assert "# Weekly plan" in text and "Noted." in text and "personal" in text
    assert "sk-supersecret123456" not in text and "<redacted>" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(ValueError):
        desk.export_conversation("missing")

    assert desk.clear_old_activity(PERSONAL, 30, dry_run=True) == {"events": 0, "artifacts": 0, "changes": 0}
    with pytest.raises(ValueError):
        desk.clear_old_activity("unknown")
    with pytest.raises(ValueError):
        desk.clear_old_activity(PERSONAL, 0)
    assert desk.delete_conversation(conv.session_id) is True
    assert desk.conversation(conv.session_id) is None
    assert desk.delete_conversation(conv.session_id) is False


def test_service_clear_old_activity_counts_and_deletes(desk):
    conv = desk.new_conversation(CODING, "Old work")
    old = time.time() - 45 * 86400
    desk.store.create_run("r-old", conv.session_id, CODING, "completed", "m", "p")
    desk.store.add_event(RunEvent(run_id="r-old", session_id=conv.session_id, workspace=CODING, kind="finished", timestamp=old))
    desk.store.add_artifact(
        ArtifactRef(id="a-old", workspace=CODING, session_id=conv.session_id, run_id="r-old", kind="answer", title="old", created_at=old)
    )
    desk.store.add_change(ChangeRef(id="c-old", workspace=CODING, session_id=conv.session_id, run_id="r-old", created_at=old))
    desk.store.add_event(RunEvent(run_id="r-old", session_id=conv.session_id, workspace=CODING, kind="finished"))
    assert desk.clear_old_activity(CODING, 30, dry_run=True) == {"events": 1, "artifacts": 1, "changes": 1}
    assert len(desk.artifacts(CODING, conv.session_id)) == 1
    assert desk.clear_old_activity(CODING, 30) == {"events": 1, "artifacts": 1, "changes": 1}
    assert desk.artifacts(CODING, conv.session_id) == []
    assert desk.changes(CODING, conv.session_id) == []
    assert len(desk.store.list_events("r-old")) == 1
