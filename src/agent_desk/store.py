"""SQLite persistence for Agent Desk. One database, one schema, no service registry."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from .contracts import (
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    Handoff,
    MemoryEntry,
    RunEvent,
    SessionRef,
    SkillEntry,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    session_id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_model TEXT NOT NULL DEFAULT '',
    last_provider TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_conversations_workspace ON conversations(workspace, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    run_id TEXT,
    created_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    workspace TEXT NOT NULL,
    status TEXT NOT NULL,
    requested_model TEXT NOT NULL DEFAULT '',
    requested_provider TEXT NOT NULL DEFAULT '',
    served_model TEXT NOT NULL DEFAULT '',
    worker TEXT NOT NULL DEFAULT 'worker not reported',
    latency_ms REAL,
    started_at REAL NOT NULL,
    ended_at REAL,
    error TEXT NOT NULL DEFAULT '',
    stop_requested INTEGER NOT NULL DEFAULT 0,
    outcome_known INTEGER NOT NULL DEFAULT 1,
    output TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    project_root TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_conversation ON runs(conversation_id, started_at DESC);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    workspace TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    timestamp REAL NOT NULL,
    tool TEXT NOT NULL DEFAULT '',
    tool_call_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    workspace TEXT NOT NULL,
    request_id TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    preview TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    choices TEXT NOT NULL DEFAULT '["once","deny"]',
    execution_generation INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    decided_at REAL,
    decision TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_approvals_run ON approvals(run_id, created_at);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    path TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_session ON artifacts(workspace, session_id, created_at);

CREATE TABLE IF NOT EXISTS changes (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    patch_id TEXT NOT NULL DEFAULT '',
    diff TEXT NOT NULL DEFAULT '',
    files TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'proposed',
    created_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_changes_session ON changes(workspace, session_id, created_at);

CREATE TABLE IF NOT EXISTS memory (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    content TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    shared INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    approved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_memory_workspace ON memory(workspace, status, created_at);

CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL DEFAULT '0.1.0',
    description TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    required_tools TEXT NOT NULL DEFAULT '[]',
    permission_scope TEXT NOT NULL DEFAULT 'workspace-only',
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    fixture TEXT NOT NULL DEFAULT '{}',
    last_verified_at REAL,
    last_verified_result TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS handoffs (
    id TEXT PRIMARY KEY,
    source_workspace TEXT NOT NULL,
    target_workspace TEXT NOT NULL,
    source_conversation_id TEXT NOT NULL,
    target_conversation_id TEXT NOT NULL,
    brief TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    files TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace TEXT NOT NULL,
    job_id TEXT NOT NULL,
    action TEXT NOT NULL,
    fired_at REAL NOT NULL,
    result TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS tool_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace TEXT NOT NULL,
    tool TEXT NOT NULL,
    scope TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE(workspace, tool, scope, session_id)
);
CREATE INDEX IF NOT EXISTS idx_tool_permissions_workspace ON tool_permissions(workspace, created_at DESC);
"""


def _loads(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)").fetchall()}
        if "archived" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    # -- conversations / messages -------------------------------------------------
    def create_conversation(self, workspace: str, session_id: str, title: str = "New conversation") -> SessionRef:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO conversations(session_id, workspace, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                (session_id, workspace, title, now, now),
            )
        return self.get_conversation(session_id)  # type: ignore[return-value]

    def upsert_conversation(self, workspace: str, session_id: str, title: str = "", updated_at: float | None = None) -> SessionRef:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO conversations(session_id, workspace, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                    (session_id, workspace, title or "Imported conversation", now, now),
                )
            elif title and (not row["title"] or row["title"] == "New conversation" or row["title"].startswith("Session ")):
                conn.execute("UPDATE conversations SET title=?, updated_at=? WHERE session_id=?", (title, now, session_id))
        return self.get_conversation(session_id)  # type: ignore[return-value]

    @staticmethod
    def _conversation(row: sqlite3.Row) -> SessionRef:
        return SessionRef(
            workspace=row["workspace"],
            session_id=row["session_id"],
            title=row["title"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_model=row["last_model"],
            last_provider=row["last_provider"],
            archived=bool(row["archived"]),
        )

    def get_conversation(self, session_id: str) -> SessionRef | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE session_id=?", (session_id,)).fetchone()
        return self._conversation(row) if row else None

    def list_conversations(self, workspace: str, *, include_archived: bool = False, query: str = "") -> list[SessionRef]:
        clauses = ["workspace=?"]
        args: list[Any] = [workspace]
        if not include_archived:
            clauses.append("archived=0")
        query = (query or "").strip()
        if query:
            clauses.append(
                "(title LIKE ? ESCAPE '\\' OR session_id IN (SELECT conversation_id FROM messages WHERE content LIKE ? ESCAPE '\\'))"
            )
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            args.extend([f"%{escaped}%", f"%{escaped}%"])
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM conversations WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC", args).fetchall()
        return [self._conversation(r) for r in rows]

    def rename_conversation(self, session_id: str, title: str) -> SessionRef | None:
        clean = " ".join((title or "").split()).strip()
        if not clean:
            raise ValueError("Conversation title is empty.")
        with self._connect() as conn:
            cur = conn.execute("UPDATE conversations SET title=?, updated_at=? WHERE session_id=?", (clean[:120], time.time(), session_id))
        return self.get_conversation(session_id) if cur.rowcount else None

    def set_conversation_archived(self, session_id: str, archived: bool = True) -> SessionRef | None:
        with self._connect() as conn:
            cur = conn.execute("UPDATE conversations SET archived=? WHERE session_id=?", (1 if archived else 0, session_id))
        return self.get_conversation(session_id) if cur.rowcount else None

    def delete_conversation(self, session_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM conversations WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM messages WHERE conversation_id=?", (session_id,))
            conn.execute("DELETE FROM events WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM approvals WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM artifacts WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM changes WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM runs WHERE conversation_id=?", (session_id,))
            conn.execute("DELETE FROM tool_permissions WHERE scope='session' AND session_id=?", (session_id,))
            conn.execute("DELETE FROM conversations WHERE session_id=?", (session_id,))
        return True

    def update_conversation(self, session_id: str, **fields: Any) -> None:
        allowed = {"title", "updated_at", "last_model", "last_provider", "archived"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE conversations SET {sets} WHERE session_id=?", [*updates.values(), session_id])

    def add_message(self, conversation_id: str, role: str, content: str, run_id: str | None = None, meta: dict | None = None) -> int:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages(conversation_id, role, content, run_id, created_at, meta) VALUES (?,?,?,?,?,?)",
                (conversation_id, role, content, run_id, now, _dumps(meta or {})),
            )
            conn.execute("UPDATE conversations SET updated_at=? WHERE session_id=?", (now, conversation_id))
            return int(cur.lastrowid or 0)

    def list_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (conversation_id,)).fetchall()
        return [
            {
                "id": r["id"],
                "conversation_id": r["conversation_id"],
                "role": r["role"],
                "content": r["content"],
                "run_id": r["run_id"],
                "created_at": r["created_at"],
                "meta": _loads(r["meta"], {}),
            }
            for r in rows
        ]

    # -- runs / events -------------------------------------------------------------
    def create_run(
        self,
        run_id: str,
        conversation_id: str,
        workspace: str,
        status: str,
        requested_model: str,
        requested_provider: str,
        mode: str = "",
        project_root: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs(id, conversation_id, workspace, status, requested_model, requested_provider, started_at, mode, project_root) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, conversation_id, workspace, status, requested_model, requested_provider, now, mode, project_root),
            )
        return self.get_run(run_id) or {}

    def update_run(self, run_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "served_model",
            "worker",
            "latency_ms",
            "ended_at",
            "error",
            "stop_requested",
            "outcome_known",
            "output",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE runs SET {sets} WHERE id=?", [*updates.values(), run_id])

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_run(self, conversation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE conversation_id=? ORDER BY started_at DESC LIMIT 1", (conversation_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM runs WHERE conversation_id=? ORDER BY started_at DESC", (conversation_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_active_runs(self, workspace: str | None = None) -> list[dict[str, Any]]:
        clauses = ["status NOT IN ('completed', 'failed', 'cancelled')"]
        args: list[Any] = []
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM runs WHERE {' AND '.join(clauses)} ORDER BY started_at", args).fetchall()
        return [dict(r) for r in rows]

    def last_user_message_for_run(self, run_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT content FROM messages WHERE run_id=? AND role='user' ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
        return str(row["content"] or "") if row else ""

    def delete_activity_before(self, workspace: str, cutoff: float, *, dry_run: bool = False) -> dict[str, int]:
        with self._connect() as conn:
            counts = {
                "events": conn.execute("SELECT COUNT(*) FROM events WHERE workspace=? AND timestamp<?", (workspace, cutoff)).fetchone()[0],
                "artifacts": conn.execute(
                    "SELECT COUNT(*) FROM artifacts WHERE workspace=? AND created_at<?", (workspace, cutoff)
                ).fetchone()[0],
                "changes": conn.execute("SELECT COUNT(*) FROM changes WHERE workspace=? AND created_at<?", (workspace, cutoff)).fetchone()[
                    0
                ],
            }
            if not dry_run:
                conn.execute("DELETE FROM events WHERE workspace=? AND timestamp<?", (workspace, cutoff))
                conn.execute("DELETE FROM artifacts WHERE workspace=? AND created_at<?", (workspace, cutoff))
                conn.execute("DELETE FROM changes WHERE workspace=? AND created_at<?", (workspace, cutoff))
        return {k: int(v) for k, v in counts.items()}

    def add_event(self, event: RunEvent | dict[str, Any]) -> int:
        ev = event.to_dict() if isinstance(event, RunEvent) else dict(event)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events(run_id, session_id, workspace, seq, kind, timestamp, tool, tool_call_id, summary, data) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    ev["run_id"],
                    ev["session_id"],
                    ev["workspace"],
                    int(ev.get("seq") or 0),
                    ev["kind"],
                    float(ev.get("timestamp") or time.time()),
                    ev.get("tool") or "",
                    ev.get("tool_call_id") or "",
                    ev.get("summary") or "",
                    _dumps(ev.get("data") or {}),
                ),
            )
            return int(cur.lastrowid or 0)

    def list_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
        return [self._event_dict(r) for r in rows]

    def list_events_for_conversation(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT e.* FROM events e JOIN runs r ON r.id=e.run_id WHERE r.conversation_id=? ORDER BY e.id",
                (conversation_id,),
            ).fetchall()
        return [self._event_dict(r) for r in rows]

    @staticmethod
    def _event_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "session_id": row["session_id"],
            "workspace": row["workspace"],
            "seq": row["seq"],
            "kind": row["kind"],
            "timestamp": row["timestamp"],
            "tool": row["tool"],
            "tool_call_id": row["tool_call_id"],
            "summary": row["summary"],
            "data": _loads(row["data"], {}),
        }

    # -- approvals -----------------------------------------------------------------
    def create_approval(self, req: ApprovalRequest | dict[str, Any]) -> None:
        a = req.to_dict() if isinstance(req, ApprovalRequest) else dict(req)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO approvals(id, run_id, session_id, workspace, request_id, tool, action, preview, description, choices, execution_generation, status, created_at, decided_at, decision, error) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    a["id"],
                    a["run_id"],
                    a["session_id"],
                    a["workspace"],
                    a.get("request_id") or "",
                    a.get("tool") or "",
                    a.get("action") or "",
                    a.get("preview") or "",
                    a.get("description") or "",
                    _dumps(a.get("choices") or ["once", "deny"]),
                    a.get("execution_generation"),
                    a.get("status") or "pending",
                    float(a.get("created_at") or time.time()),
                    a.get("decided_at"),
                    a.get("decision") or "",
                    a.get("error") or "",
                ),
            )

    def update_approval(self, approval_id: str, **fields: Any) -> None:
        allowed = {"status", "decided_at", "decision", "error", "execution_generation", "request_id", "choices"}
        updates = {k: (_dumps(v) if k == "choices" else v) for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE approvals SET {sets} WHERE id=?", [*updates.values(), approval_id])

    def get_approval(self, approval_id: str) -> ApprovalRequest | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        return self._approval(row) if row else None

    def list_approvals(
        self,
        *,
        run_id: str | None = None,
        workspace: str | None = None,
        pending_only: bool = False,
        limit: int | None = None,
        newest_first: bool = False,
    ) -> list[ApprovalRequest]:
        clauses: list[str] = []
        args: list[Any] = []
        if run_id:
            clauses.append("run_id=?")
            args.append(run_id)
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        if pending_only:
            clauses.append("status='pending'")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        order = "DESC" if newest_first else "ASC"
        sql = f"SELECT * FROM approvals{where} ORDER BY created_at {order}"
        if limit is not None and limit > 0:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._approval(r) for r in rows]

    # -- saved tool permissions -----------------------------------------------------
    def add_tool_permission(self, workspace: str, tool: str, scope: str, session_id: str = "") -> dict[str, Any]:
        if scope not in ("session", "always"):
            raise ValueError("Tool permission scope must be 'session' or 'always'.")
        sid = session_id if scope == "session" else ""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO tool_permissions(workspace, tool, scope, session_id, created_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(workspace, tool, scope, session_id) DO UPDATE SET created_at=excluded.created_at",
                (workspace, tool, scope, sid, now),
            )
            row = conn.execute(
                "SELECT * FROM tool_permissions WHERE workspace=? AND tool=? AND scope=? AND session_id=?",
                (workspace, tool, scope, sid),
            ).fetchone()
        assert row is not None
        return dict(row)

    def list_tool_permissions(self, workspace: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if workspace:
                rows = conn.execute(
                    "SELECT * FROM tool_permissions WHERE workspace=? ORDER BY created_at DESC, id DESC", (workspace,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM tool_permissions ORDER BY created_at DESC, id DESC").fetchall()
        return [dict(r) for r in rows]

    def revoke_tool_permission(self, permission_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tool_permissions WHERE id=?", (int(permission_id),))
        return cur.rowcount > 0

    def find_tool_permission(self, workspace: str, tool: str, session_id: str = "") -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tool_permissions WHERE workspace=? AND tool=? "
                "AND (scope='always' OR (scope='session' AND session_id=?)) "
                "ORDER BY CASE scope WHEN 'always' THEN 0 ELSE 1 END, created_at DESC LIMIT 1",
                (workspace, tool, session_id),
            ).fetchone()
        return dict(row) if row else None

    def clear_session_tool_permissions(self, session_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tool_permissions WHERE scope='session' AND session_id=?", (session_id,))
        return int(cur.rowcount)

    @staticmethod
    def _approval(row: sqlite3.Row) -> ApprovalRequest:
        return ApprovalRequest(
            id=row["id"],
            run_id=row["run_id"],
            session_id=row["session_id"],
            workspace=row["workspace"],
            request_id=row["request_id"],
            tool=row["tool"],
            action=row["action"],
            preview=row["preview"],
            description=row["description"],
            choices=_loads(row["choices"], ["once", "deny"]),
            execution_generation=row["execution_generation"],
            status=row["status"],
            created_at=row["created_at"],
            decided_at=row["decided_at"],
            decision=row["decision"],
            error=row["error"],
        )

    # -- artifacts -----------------------------------------------------------------
    def add_artifact(self, art: ArtifactRef | dict[str, Any]) -> None:
        a = art.to_dict() if isinstance(art, ArtifactRef) else dict(art)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO artifacts(id, workspace, session_id, run_id, kind, title, path, content, verified, meta, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    a["id"],
                    a["workspace"],
                    a["session_id"],
                    a["run_id"],
                    a["kind"],
                    a["title"],
                    a.get("path") or "",
                    a.get("content") or "",
                    1 if a.get("verified") else 0,
                    _dumps(a.get("meta") or {}),
                    float(a.get("created_at") or time.time()),
                ),
            )

    def list_artifacts(self, workspace: str, conversation_id: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        clauses, args = ["a.workspace=?"], [workspace]
        if conversation_id:
            clauses.append("a.session_id=?")
            args.append(conversation_id)
        if run_id:
            clauses.append("a.run_id=?")
            args.append(run_id)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT a.* FROM artifacts a WHERE {' AND '.join(clauses)} ORDER BY a.created_at DESC, a.rowid DESC", args
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["verified"] = bool(d["verified"])
            d["meta"] = _loads(d["meta"], {})
            out.append(d)
        return out

    # -- changes -------------------------------------------------------------------
    def add_change(self, change: ChangeRef | dict[str, Any]) -> None:
        c = change.to_dict() if isinstance(change, ChangeRef) else dict(change)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO changes(id, workspace, session_id, run_id, patch_id, diff, files, status, created_at, meta) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    c["id"],
                    c["workspace"],
                    c["session_id"],
                    c["run_id"],
                    c.get("patch_id") or "",
                    c.get("diff") or "",
                    _dumps(c.get("files") or []),
                    c.get("status") or "proposed",
                    float(c.get("created_at") or time.time()),
                    _dumps(c.get("meta") or {}),
                ),
            )

    def update_change(self, change_id: str, **fields: Any) -> None:
        allowed = {"patch_id", "diff", "files", "status", "meta"}
        updates = {k: (_dumps(v) if k in ("files", "meta") else v) for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE changes SET {sets} WHERE id=?", [*updates.values(), change_id])

    def list_changes(self, workspace: str, conversation_id: str | None = None) -> list[dict[str, Any]]:
        clauses, args = ["workspace=?"], [workspace]
        if conversation_id:
            clauses.append("session_id=?")
            args.append(conversation_id)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM changes WHERE {' AND '.join(clauses)} ORDER BY created_at DESC, rowid DESC", args
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["files"] = _loads(d["files"], [])
            d["meta"] = _loads(d["meta"], {})
            out.append(d)
        return out

    def find_change_by_patch(self, patch_id: str) -> dict[str, Any] | None:
        if not patch_id:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM changes WHERE patch_id=? ORDER BY created_at DESC LIMIT 1", (patch_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["files"] = _loads(d["files"], [])
        d["meta"] = _loads(d["meta"], {})
        return d

    # -- memory --------------------------------------------------------------------
    def add_memory(self, entry: MemoryEntry | dict[str, Any]) -> None:
        m = entry.to_dict() if isinstance(entry, MemoryEntry) else dict(entry)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory(id, workspace, content, reason, source, shared, status, created_at, approved_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    m["id"],
                    m["workspace"],
                    m["content"],
                    m.get("reason") or "",
                    m.get("source") or "",
                    1 if m.get("shared") else 0,
                    m.get("status") or "pending",
                    float(m.get("created_at") or time.time()),
                    m.get("approved_at"),
                ),
            )

    def list_memory(self, workspace: str | None = None, statuses: Iterable[str] | None = None) -> list[MemoryEntry]:
        clauses, args = [], []
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        if statuses:
            st = list(statuses)
            clauses.append("status IN (%s)" % ",".join("?" for _ in st))
            args.extend(st)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM memory{where} ORDER BY created_at DESC", args).fetchall()
        return [
            MemoryEntry(
                id=r["id"],
                workspace=r["workspace"],
                content=r["content"],
                reason=r["reason"],
                source=r["source"],
                shared=bool(r["shared"]),
                status=r["status"],
                created_at=r["created_at"],
                approved_at=r["approved_at"],
            )
            for r in rows
        ]

    def get_memory(self, memory_id: str) -> MemoryEntry | None:
        rows = [m for m in self.list_memory() if m.id == memory_id]
        return rows[0] if rows else None

    def update_memory(self, memory_id: str, **fields: Any) -> None:
        allowed = {"content", "reason", "source", "shared", "status", "approved_at"}
        updates = dict(fields)
        if "shared" in updates:
            updates["shared"] = 1 if updates["shared"] else 0
        updates = {k: v for k, v in updates.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE memory SET {sets} WHERE id=?", [*updates.values(), memory_id])

    # -- skills --------------------------------------------------------------------
    def add_skill(self, skill: SkillEntry | dict[str, Any]) -> None:
        s = skill.to_dict() if isinstance(skill, SkillEntry) else dict(skill)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO skills(id, name, slug, version, description, instructions, required_tools, permission_scope, source, status, fixture, last_verified_at, last_verified_result, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    s["id"],
                    s["name"],
                    s["slug"],
                    s.get("version") or "0.1.0",
                    s.get("description") or "",
                    s.get("instructions") or "",
                    _dumps(s.get("required_tools") or []),
                    s.get("permission_scope") or "workspace-only",
                    s.get("source") or "",
                    s.get("status") or "draft",
                    _dumps(s.get("fixture") or {}),
                    s.get("last_verified_at"),
                    s.get("last_verified_result") or "",
                    float(s.get("created_at") or now),
                    float(s.get("updated_at") or now),
                ),
            )

    def list_skills(self) -> list[SkillEntry]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM skills ORDER BY updated_at DESC").fetchall()
        return [self._skill(r) for r in rows]

    def get_skill(self, skill_id: str) -> SkillEntry | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
        return self._skill(row) if row else None

    @staticmethod
    def _skill(row: sqlite3.Row) -> SkillEntry:
        return SkillEntry(
            id=row["id"],
            name=row["name"],
            slug=row["slug"],
            version=row["version"],
            description=row["description"],
            instructions=row["instructions"],
            required_tools=_loads(row["required_tools"], []),
            permission_scope=row["permission_scope"],
            source=row["source"],
            status=row["status"],
            fixture=_loads(row["fixture"], {}),
            last_verified_at=row["last_verified_at"],
            last_verified_result=row["last_verified_result"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def update_skill(self, skill_id: str, **fields: Any) -> None:
        allowed = {
            "name",
            "slug",
            "version",
            "description",
            "instructions",
            "required_tools",
            "permission_scope",
            "source",
            "status",
            "fixture",
            "last_verified_at",
            "last_verified_result",
            "updated_at",
        }
        updates = {k: (_dumps(v) if k in ("required_tools", "fixture") else v) for k, v in fields.items() if k in allowed}
        if "updated_at" not in updates:
            updates["updated_at"] = time.time()
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE skills SET {sets} WHERE id=?", [*updates.values(), skill_id])

    def delete_skill(self, skill_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM skills WHERE id=?", (skill_id,))

    # -- handoffs / schedule log ----------------------------------------------------
    def add_handoff(self, handoff: Handoff | dict[str, Any]) -> None:
        h = handoff.to_dict() if isinstance(handoff, Handoff) else dict(handoff)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO handoffs(id, source_workspace, target_workspace, source_conversation_id, target_conversation_id, brief, notes, files, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    h["id"],
                    h["source_workspace"],
                    h["target_workspace"],
                    h["source_conversation_id"],
                    h["target_conversation_id"],
                    h["brief"],
                    h.get("notes") or "",
                    _dumps(h.get("files") or []),
                    float(h.get("created_at") or time.time()),
                ),
            )

    def list_handoffs(self) -> list[Handoff]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM handoffs ORDER BY created_at DESC").fetchall()
        return [
            Handoff(
                id=r["id"],
                source_workspace=r["source_workspace"],
                target_workspace=r["target_workspace"],
                source_conversation_id=r["source_conversation_id"],
                target_conversation_id=r["target_conversation_id"],
                brief=r["brief"],
                notes=r["notes"],
                files=_loads(r["files"], []),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_schedule_log(self, workspace: str, job_id: str, action: str, result: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO schedule_log(workspace, job_id, action, fired_at, result) VALUES (?,?,?,?,?)",
                (workspace, job_id, action, time.time(), _dumps(result)),
            )

    def list_schedule_log(self, job_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if job_id:
                rows = conn.execute("SELECT * FROM schedule_log WHERE job_id=? ORDER BY id DESC", (job_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM schedule_log ORDER BY id DESC LIMIT 50").fetchall()
        return [
            {
                "id": r["id"],
                "workspace": r["workspace"],
                "job_id": r["job_id"],
                "action": r["action"],
                "fired_at": r["fired_at"],
                "result": _loads(r["result"], {}),
            }
            for r in rows
        ]
