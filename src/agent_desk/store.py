"""SQLite persistence for Agent Desk. One database, one schema, no service registry."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .contracts import (
    CHECK_BRIDGE_TOOLS,
    WRITE_BRIDGE_TOOLS,
    ApprovalRequest,
    ArtifactRef,
    ChangeRef,
    Handoff,
    MemoryEntry,
    ReadGrant,
    RunEvent,
    ScheduleReceipt,
    SessionRef,
    SkillEntry,
    WorktreeRef,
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

CREATE TABLE IF NOT EXISTS schema_migrations (
    name TEXT PRIMARY KEY,
    applied_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS legacy_tool_permissions_backup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_id INTEGER,
    workspace TEXT NOT NULL,
    tool TEXT NOT NULL,
    scope TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    backed_up_at REAL NOT NULL,
    backup_file TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS read_grants (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    canonical_project_root TEXT NOT NULL DEFAULT '',
    worktree_root TEXT NOT NULL DEFAULT '',
    allowed_paths TEXT NOT NULL DEFAULT '[]',
    tools TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    revoked_at REAL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_read_grants_workspace ON read_grants(workspace, status, expires_at);

CREATE TABLE IF NOT EXISTS worktrees (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    canonical_root TEXT NOT NULL,
    worktree_path TEXT NOT NULL,
    base_commit TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_worktrees_session ON worktrees(workspace, session_id, status);

CREATE TABLE IF NOT EXISTS schedule_receipts (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    job_id TEXT NOT NULL,
    job_name TEXT NOT NULL DEFAULT '',
    firing_id TEXT NOT NULL,
    firing_id_authoritative INTEGER NOT NULL DEFAULT 0,
    scheduled_at TEXT NOT NULL DEFAULT '',
    actual_run_at TEXT NOT NULL DEFAULT '',
    run_outcome TEXT NOT NULL DEFAULT 'unknown',
    delivery_status TEXT NOT NULL DEFAULT 'not_applicable',
    result_summary TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    delivery_error TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    coverage_note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    raw TEXT NOT NULL DEFAULT '{}',
    UNIQUE(workspace, job_id, firing_id)
);
CREATE INDEX IF NOT EXISTS idx_schedule_receipts_workspace ON schedule_receipts(workspace, created_at DESC);

CREATE TABLE IF NOT EXISTS hidden_sessions (
    workspace TEXT NOT NULL,
    session_id TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    hidden_at REAL NOT NULL,
    remote_deleted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(workspace, session_id)
);

CREATE TABLE IF NOT EXISTS run_owners (
    workspace TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    owner_token TEXT NOT NULL,
    owner_pid INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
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
    def _ensure_columns(conn: sqlite3.Connection, table: str, specs: list[tuple[str, str]]) -> None:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, definition in specs:
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")

    @staticmethod
    def _write_backup_file(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True, ensure_ascii=False, default=str)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _migrate(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(conn, "conversations", [("archived", "INTEGER NOT NULL DEFAULT 0")])
        self._ensure_columns(
            conn,
            "runs",
            [
                ("submission_key", "TEXT NOT NULL DEFAULT ''"),
                ("remote_run_id", "TEXT NOT NULL DEFAULT ''"),
                ("scope_snapshot", "TEXT NOT NULL DEFAULT '{}'"),
                ("prompt", "TEXT NOT NULL DEFAULT ''"),
                ("submit_payload", "TEXT NOT NULL DEFAULT '{}'"),
                ("last_event_seq", "INTEGER NOT NULL DEFAULT -1"),
                ("execution_generation", "INTEGER"),
                ("owner_pid", "INTEGER"),
                ("owner_token", "TEXT NOT NULL DEFAULT ''"),
                ("pre_message_count", "INTEGER NOT NULL DEFAULT 0"),
                ("ttfo_ms", "REAL"),
                ("worktree_id", "TEXT NOT NULL DEFAULT ''"),
            ],
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_submission_key ON runs(submission_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_remote_run_id ON runs(remote_run_id)")

        self._ensure_columns(conn, "events", [("event_key", "TEXT NOT NULL DEFAULT ''")])
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_run_key ON events(run_id, event_key) WHERE event_key != ''")

        self._ensure_columns(conn, "messages", [("message_key", "TEXT NOT NULL DEFAULT ''")])
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_conv_key ON messages(conversation_id, message_key) WHERE message_key != ''"
        )

        self._ensure_columns(
            conn,
            "approvals",
            [
                ("kind", "TEXT NOT NULL DEFAULT 'tool'"),
                ("canonical_project_root", "TEXT NOT NULL DEFAULT ''"),
                ("worktree_root", "TEXT NOT NULL DEFAULT ''"),
                ("affected_files", "TEXT NOT NULL DEFAULT '[]'"),
                ("patch_id", "TEXT NOT NULL DEFAULT ''"),
                ("expected_base_hashes", "TEXT NOT NULL DEFAULT '{}'"),
                ("patch_diff_hash", "TEXT NOT NULL DEFAULT ''"),
                ("check_operation", "TEXT NOT NULL DEFAULT ''"),
                ("check_command", "TEXT NOT NULL DEFAULT ''"),
                ("sandbox_policy", "TEXT NOT NULL DEFAULT '{}'"),
                ("scope_summary", "TEXT NOT NULL DEFAULT ''"),
                ("requested_at", "REAL NOT NULL DEFAULT 0"),
                ("decision_state", "TEXT NOT NULL DEFAULT 'pending'"),
                ("ack_state", "TEXT NOT NULL DEFAULT 'not_sent'"),
                ("ack_at", "REAL"),
                ("ack_detail", "TEXT NOT NULL DEFAULT ''"),
                ("execution_state", "TEXT NOT NULL DEFAULT 'not_run'"),
                ("executed_at", "REAL"),
                ("execution_detail", "TEXT NOT NULL DEFAULT ''"),
                ("grant_id", "TEXT NOT NULL DEFAULT ''"),
            ],
        )

        # One-time migration: archive broad 0.2 tool permissions so they never
        # silently become active 0.3 permissions.
        mig_name = "003_migrate_legacy_permissions"
        applied = conn.execute("SELECT 1 FROM schema_migrations WHERE name=?", (mig_name,)).fetchone()
        if applied is None:
            now = time.time()
            rows = conn.execute("SELECT id, workspace, tool, scope, session_id, created_at FROM tool_permissions ORDER BY id").fetchall()
            backup_path_str = ""
            if rows:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                backup_path = self.path.parent / "backups" / f"permissions-v02-{stamp}.json"
                items = [
                    {
                        "original_id": int(r["id"]),
                        "workspace": str(r["workspace"]),
                        "tool": str(r["tool"]),
                        "scope": str(r["scope"]),
                        "session_id": str(r["session_id"]),
                        "created_at": float(r["created_at"]),
                    }
                    for r in rows
                ]
                self._write_backup_file(backup_path, {"version": "0.2.0", "backed_up_at": now, "permissions": items})
                backup_path_str = str(backup_path)
                for item in items:
                    conn.execute(
                        "INSERT INTO legacy_tool_permissions_backup(original_id, workspace, tool, scope, session_id, created_at, backed_up_at, backup_file) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (
                            item["original_id"],
                            item["workspace"],
                            item["tool"],
                            item["scope"],
                            item["session_id"],
                            item["created_at"],
                            now,
                            backup_path_str,
                        ),
                    )
                conn.execute("DELETE FROM tool_permissions")
            conn.execute("INSERT INTO schema_migrations(name, applied_at) VALUES (?,?)", (mig_name, now))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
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

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        run_id: str | None = None,
        meta: dict | None = None,
        *,
        message_key: str = "",
    ) -> int:
        now = time.time()
        with self._connect() as conn:
            if message_key:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO messages(conversation_id, role, content, run_id, created_at, meta, message_key) VALUES (?,?,?,?,?,?,?)",
                    (conversation_id, role, content, run_id, now, _dumps(meta or {}), message_key),
                )
                if cur.rowcount == 0:
                    existing = conn.execute(
                        "SELECT id FROM messages WHERE conversation_id=? AND message_key=?",
                        (conversation_id, message_key),
                    ).fetchone()
                    return int(existing["id"]) if existing else 0
            else:
                cur = conn.execute(
                    "INSERT INTO messages(conversation_id, role, content, run_id, created_at, meta, message_key) VALUES (?,?,?,?,?,?,?)",
                    (conversation_id, role, content, run_id, now, _dumps(meta or {}), ""),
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

    def create_run_intent(
        self,
        *,
        run_id: str,
        conversation_id: str,
        workspace: str,
        submission_key: str,
        status: str,
        requested_model: str,
        requested_provider: str,
        mode: str = "",
        project_root: str | None = None,
        scope_snapshot: dict[str, Any] | None = None,
        prompt: str = "",
        submit_payload: dict[str, Any] | None = None,
        pre_message_count: int = 0,
        worktree_id: str = "",
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs("
                "id, conversation_id, workspace, status, requested_model, requested_provider, started_at, mode, project_root, "
                "submission_key, remote_run_id, scope_snapshot, prompt, submit_payload, last_event_seq, pre_message_count, worktree_id"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    conversation_id,
                    workspace,
                    status,
                    requested_model,
                    requested_provider,
                    now,
                    mode,
                    project_root,
                    submission_key,
                    "",
                    _dumps(scope_snapshot or {}),
                    prompt,
                    _dumps(submit_payload or {}),
                    -1,
                    int(pre_message_count),
                    worktree_id,
                ),
            )
        return self.get_run(run_id) or {}

    @staticmethod
    def _run_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["scope_snapshot"] = _loads(d.get("scope_snapshot"), {})
        d["submit_payload"] = _loads(d.get("submit_payload"), {})
        return d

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
            "submission_key",
            "remote_run_id",
            "scope_snapshot",
            "prompt",
            "submit_payload",
            "last_event_seq",
            "execution_generation",
            "owner_pid",
            "owner_token",
            "pre_message_count",
            "ttfo_ms",
            "worktree_id",
        }
        updates = {k: (_dumps(v) if k in ("scope_snapshot", "submit_payload") else v) for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE runs SET {sets} WHERE id=? OR (remote_run_id != '' AND remote_run_id=?)", [*updates.values(), run_id, run_id]
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE id=? OR (remote_run_id != '' AND remote_run_id=?) LIMIT 1",
                (run_id, run_id),
            ).fetchone()
        return self._run_dict(row) if row else None

    def get_run_by_submission_key(self, submission_key: str) -> dict[str, Any] | None:
        if not submission_key:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE submission_key=? LIMIT 1", (submission_key,)).fetchone()
        return self._run_dict(row) if row else None

    def latest_run(self, conversation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE conversation_id=? ORDER BY started_at DESC LIMIT 1", (conversation_id,)).fetchone()
        return self._run_dict(row) if row else None

    def list_runs(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM runs WHERE conversation_id=? ORDER BY started_at DESC", (conversation_id,)).fetchall()
        return [self._run_dict(r) for r in rows]

    def list_active_runs(self, workspace: str | None = None) -> list[dict[str, Any]]:
        clauses = ["status NOT IN ('completed', 'failed', 'cancelled', 'outcome_unknown', 'unknown')"]
        args: list[Any] = []
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM runs WHERE {' AND '.join(clauses)} ORDER BY started_at", args).fetchall()
        return [self._run_dict(r) for r in rows]

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def acquire_run_owner(self, workspace: str, run_id: str, owner_token: str, owner_pid: int) -> bool:
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM run_owners WHERE workspace=?", (workspace,)).fetchone()
            if row is not None and row["owner_token"] != owner_token:
                existing_run = conn.execute("SELECT status FROM runs WHERE id=?", (row["run_id"],)).fetchone()
                existing_pid = int(row["owner_pid"] or 0)
                active_status = existing_run is not None and existing_run["status"] not in (
                    "completed",
                    "failed",
                    "cancelled",
                    "outcome_unknown",
                    "unknown",
                )
                holder_alive = existing_pid == owner_pid or self._pid_alive(existing_pid)
                if active_status and holder_alive:
                    conn.rollback()
                    return False
            conn.execute(
                "INSERT INTO run_owners(workspace, run_id, owner_token, owner_pid, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(workspace) DO UPDATE SET run_id=excluded.run_id, owner_token=excluded.owner_token, "
                "owner_pid=excluded.owner_pid, updated_at=excluded.updated_at",
                (workspace, run_id, owner_token, int(owner_pid), now),
            )
            conn.execute(
                "UPDATE runs SET owner_token=?, owner_pid=? WHERE id=?",
                (owner_token, int(owner_pid), run_id),
            )
            conn.commit()
            return True

    def transfer_run_owner(self, workspace: str, run_id: str, new_token: str, *, new_pid: int = 0) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO run_owners(workspace, run_id, owner_token, owner_pid, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(workspace) DO UPDATE SET run_id=excluded.run_id, owner_token=excluded.owner_token, "
                "owner_pid=excluded.owner_pid, updated_at=excluded.updated_at",
                (workspace, run_id, new_token, int(new_pid), now),
            )
            conn.execute(
                "UPDATE runs SET owner_token=?, owner_pid=? WHERE id=?",
                (new_token, int(new_pid), run_id),
            )
            conn.commit()

    def release_run_owner(self, workspace: str, owner_token: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM run_owners WHERE workspace=? AND owner_token=?", (workspace, owner_token))

    def get_run_owner(self, workspace: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM run_owners WHERE workspace=?", (workspace,)).fetchone()
        return dict(row) if row else None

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

    def add_event(self, event: RunEvent | dict[str, Any], *, event_key: str = "") -> int:
        ev = event.to_dict() if isinstance(event, RunEvent) else dict(event)
        seq = int(ev.get("seq") or 0)
        key = event_key or str(ev.get("event_key") or "")
        with self._connect() as conn:
            if key:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO events(run_id, session_id, workspace, seq, kind, timestamp, tool, tool_call_id, summary, data, event_key) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ev["run_id"],
                        ev["session_id"],
                        ev["workspace"],
                        seq,
                        ev["kind"],
                        float(ev.get("timestamp") or time.time()),
                        ev.get("tool") or "",
                        ev.get("tool_call_id") or "",
                        ev.get("summary") or "",
                        _dumps(ev.get("data") or {}),
                        key,
                    ),
                )
                inserted_id = int(cur.lastrowid or 0) if cur.rowcount else 0
                if cur.rowcount == 0:
                    existing = conn.execute(
                        "SELECT id FROM events WHERE run_id=? AND event_key=?",
                        (ev["run_id"], key),
                    ).fetchone()
                    inserted_id = int(existing["id"]) if existing else 0
            else:
                cur = conn.execute(
                    "INSERT INTO events(run_id, session_id, workspace, seq, kind, timestamp, tool, tool_call_id, summary, data, event_key) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ev["run_id"],
                        ev["session_id"],
                        ev["workspace"],
                        seq,
                        ev["kind"],
                        float(ev.get("timestamp") or time.time()),
                        ev.get("tool") or "",
                        ev.get("tool_call_id") or "",
                        ev.get("summary") or "",
                        _dumps(ev.get("data") or {}),
                        "",
                    ),
                )
                inserted_id = int(cur.lastrowid or 0)
            if seq > 0:
                conn.execute(
                    "UPDATE runs SET last_event_seq=? WHERE id=? AND last_event_seq<?",
                    (seq, ev["run_id"], seq),
                )
            return inserted_id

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
        created = float(a.get("created_at") or time.time())
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO approvals("
                "id, run_id, session_id, workspace, request_id, tool, action, preview, description, choices, "
                "execution_generation, status, created_at, decided_at, decision, error, "
                "kind, canonical_project_root, worktree_root, affected_files, patch_id, expected_base_hashes, "
                "patch_diff_hash, check_operation, check_command, sandbox_policy, scope_summary, requested_at, "
                "decision_state, ack_state, ack_at, ack_detail, execution_state, executed_at, execution_detail, grant_id"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    created,
                    a.get("decided_at"),
                    a.get("decision") or "",
                    a.get("error") or "",
                    a.get("kind") or "tool",
                    a.get("canonical_project_root") or "",
                    a.get("worktree_root") or "",
                    _dumps(a.get("affected_files") or []),
                    a.get("patch_id") or "",
                    _dumps(a.get("expected_base_hashes") or {}),
                    a.get("patch_diff_hash") or "",
                    a.get("check_operation") or "",
                    a.get("check_command") or "",
                    _dumps(a.get("sandbox_policy") or {}),
                    a.get("scope_summary") or "",
                    float(a.get("requested_at") or created),
                    a.get("decision_state") or "pending",
                    a.get("ack_state") or "not_sent",
                    a.get("ack_at"),
                    a.get("ack_detail") or "",
                    a.get("execution_state") or "not_run",
                    a.get("executed_at"),
                    a.get("execution_detail") or "",
                    a.get("grant_id") or "",
                ),
            )

    def update_approval(self, approval_id: str, **fields: Any) -> None:
        json_cols = {"choices", "affected_files", "expected_base_hashes", "sandbox_policy"}
        allowed = {
            "status",
            "decided_at",
            "decision",
            "error",
            "execution_generation",
            "request_id",
            "choices",
            "kind",
            "canonical_project_root",
            "worktree_root",
            "affected_files",
            "patch_id",
            "expected_base_hashes",
            "patch_diff_hash",
            "check_operation",
            "check_command",
            "sandbox_policy",
            "scope_summary",
            "requested_at",
            "decision_state",
            "ack_state",
            "ack_at",
            "ack_detail",
            "execution_state",
            "executed_at",
            "execution_detail",
            "grant_id",
        }
        updates = {k: (_dumps(v) if k in json_cols else v) for k, v in fields.items() if k in allowed}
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

    # -- saved tool permissions (deprecated in 0.3; read-only grants replace broad grants) --
    def add_tool_permission(self, workspace: str, tool: str, scope: str, session_id: str = "") -> dict[str, Any]:
        if scope not in ("session", "always"):
            raise ValueError("Tool permission scope must be 'session' or 'always'.")
        if tool in WRITE_BRIDGE_TOOLS or tool in CHECK_BRIDGE_TOOLS:
            raise ValueError(f"Standing permissions are not allowed for write or check tool '{tool}'.")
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
        keys = set(row.keys())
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
            kind=row["kind"] if "kind" in keys else "tool",
            canonical_project_root=row["canonical_project_root"] if "canonical_project_root" in keys else "",
            worktree_root=row["worktree_root"] if "worktree_root" in keys else "",
            affected_files=_loads(row["affected_files"], []) if "affected_files" in keys else [],
            patch_id=row["patch_id"] if "patch_id" in keys else "",
            expected_base_hashes=_loads(row["expected_base_hashes"], {}) if "expected_base_hashes" in keys else {},
            patch_diff_hash=row["patch_diff_hash"] if "patch_diff_hash" in keys else "",
            check_operation=row["check_operation"] if "check_operation" in keys else "",
            check_command=row["check_command"] if "check_command" in keys else "",
            sandbox_policy=_loads(row["sandbox_policy"], {}) if "sandbox_policy" in keys else {},
            scope_summary=row["scope_summary"] if "scope_summary" in keys else "",
            requested_at=row["requested_at"] if "requested_at" in keys else row["created_at"],
            decision_state=row["decision_state"] if "decision_state" in keys else "pending",
            ack_state=row["ack_state"] if "ack_state" in keys else "not_sent",
            ack_at=row["ack_at"] if "ack_at" in keys else None,
            ack_detail=row["ack_detail"] if "ack_detail" in keys else "",
            execution_state=row["execution_state"] if "execution_state" in keys else "not_run",
            executed_at=row["executed_at"] if "executed_at" in keys else None,
            execution_detail=row["execution_detail"] if "execution_detail" in keys else "",
            grant_id=row["grant_id"] if "grant_id" in keys else "",
        )

    def list_legacy_permissions_backup(self, workspace: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if workspace:
                rows = conn.execute(
                    "SELECT * FROM legacy_tool_permissions_backup WHERE workspace=? ORDER BY backed_up_at DESC, id DESC",
                    (workspace,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM legacy_tool_permissions_backup ORDER BY backed_up_at DESC, id DESC").fetchall()
        return [dict(r) for r in rows]

    # -- task-scoped read grants ----------------------------------------------------
    def add_read_grant(self, grant: ReadGrant | dict[str, Any]) -> None:
        g = grant.to_dict() if isinstance(grant, ReadGrant) else dict(grant)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO read_grants("
                "id, workspace, run_id, session_id, canonical_project_root, worktree_root, "
                "allowed_paths, tools, created_at, expires_at, revoked_at, status"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    g["id"],
                    g["workspace"],
                    g.get("run_id") or "",
                    g.get("session_id") or "",
                    g.get("canonical_project_root") or "",
                    g.get("worktree_root") or "",
                    _dumps(g.get("allowed_paths") or []),
                    _dumps(g.get("tools") or []),
                    float(g.get("created_at") or time.time()),
                    float(g.get("expires_at") or 0.0),
                    g.get("revoked_at"),
                    g.get("status") or "active",
                ),
            )

    @staticmethod
    def _read_grant(row: sqlite3.Row) -> ReadGrant:
        return ReadGrant(
            id=row["id"],
            workspace=row["workspace"],
            run_id=row["run_id"],
            session_id=row["session_id"],
            canonical_project_root=row["canonical_project_root"],
            worktree_root=row["worktree_root"],
            allowed_paths=_loads(row["allowed_paths"], []),
            tools=_loads(row["tools"], []),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
            status=row["status"],
        )

    def get_read_grant(self, grant_id: str) -> ReadGrant | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM read_grants WHERE id=?", (grant_id,)).fetchone()
        return self._read_grant(row) if row else None

    def list_read_grants(
        self,
        *,
        workspace: str | None = None,
        run_id: str | None = None,
        session_id: str | None = None,
        active_only: bool = False,
    ) -> list[ReadGrant]:
        clauses: list[str] = []
        args: list[Any] = []
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        if run_id:
            clauses.append("run_id=?")
            args.append(run_id)
        if session_id:
            clauses.append("session_id=?")
            args.append(session_id)
        if active_only:
            clauses.append("status='active' AND revoked_at IS NULL AND expires_at>?")
            args.append(time.time())
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM read_grants{where} ORDER BY created_at DESC", args).fetchall()
        return [self._read_grant(r) for r in rows]

    def revoke_read_grant(self, grant_id: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE read_grants SET status='revoked', revoked_at=? WHERE id=? AND status='active'",
                (now, grant_id),
            )
        return cur.rowcount > 0

    def expire_read_grants_for_run(self, run_id: str) -> int:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE read_grants SET status='expired', revoked_at=COALESCE(revoked_at, ?) WHERE run_id=? AND status='active'",
                (now, run_id),
            )
        return int(cur.rowcount)

    # -- disposable worktrees -------------------------------------------------------
    def upsert_worktree(self, wt: WorktreeRef | dict[str, Any]) -> None:
        w = wt.to_dict() if isinstance(wt, WorktreeRef) else dict(wt)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO worktrees(id, workspace, session_id, run_id, canonical_root, worktree_path, base_commit, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    w["id"],
                    w["workspace"],
                    w["session_id"],
                    w.get("run_id") or "",
                    w["canonical_root"],
                    w["worktree_path"],
                    w.get("base_commit") or "",
                    w.get("status") or "active",
                    float(w.get("created_at") or time.time()),
                ),
            )

    @staticmethod
    def _worktree(row: sqlite3.Row) -> WorktreeRef:
        return WorktreeRef(
            id=row["id"],
            workspace=row["workspace"],
            session_id=row["session_id"],
            run_id=row["run_id"],
            canonical_root=row["canonical_root"],
            worktree_path=row["worktree_path"],
            base_commit=row["base_commit"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def get_worktree(self, worktree_id: str) -> WorktreeRef | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM worktrees WHERE id=?", (worktree_id,)).fetchone()
        return self._worktree(row) if row else None

    def get_active_worktree_for_session(self, workspace: str, session_id: str) -> WorktreeRef | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM worktrees WHERE workspace=? AND session_id=? AND status='active' ORDER BY created_at DESC LIMIT 1",
                (workspace, session_id),
            ).fetchone()
        return self._worktree(row) if row else None

    def list_worktrees(self, workspace: str | None = None, *, active_only: bool = False) -> list[WorktreeRef]:
        clauses: list[str] = []
        args: list[Any] = []
        if workspace:
            clauses.append("workspace=?")
            args.append(workspace)
        if active_only:
            clauses.append("status='active'")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM worktrees{where} ORDER BY created_at DESC", args).fetchall()
        return [self._worktree(r) for r in rows]

    def update_worktree(self, worktree_id: str, **fields: Any) -> None:
        allowed = {"run_id", "base_commit", "status"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._connect() as conn:
            conn.execute(f"UPDATE worktrees SET {sets} WHERE id=?", [*updates.values(), worktree_id])

    # -- schedule inbox receipts ----------------------------------------------------
    def upsert_schedule_receipt(self, receipt: ScheduleReceipt | dict[str, Any]) -> ScheduleReceipt:
        r = receipt.to_dict() if isinstance(receipt, ScheduleReceipt) else dict(receipt)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO schedule_receipts("
                "id, workspace, job_id, job_name, firing_id, firing_id_authoritative, scheduled_at, actual_run_at, "
                "run_outcome, delivery_status, result_summary, error, delivery_error, session_id, coverage_note, "
                "created_at, updated_at, raw"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(workspace, job_id, firing_id) DO UPDATE SET "
                "job_name=excluded.job_name, "
                "firing_id_authoritative=MAX(schedule_receipts.firing_id_authoritative, excluded.firing_id_authoritative), "
                "scheduled_at=CASE WHEN excluded.scheduled_at != '' THEN excluded.scheduled_at ELSE schedule_receipts.scheduled_at END, "
                "actual_run_at=CASE WHEN excluded.actual_run_at != '' THEN excluded.actual_run_at ELSE schedule_receipts.actual_run_at END, "
                "run_outcome=excluded.run_outcome, "
                "delivery_status=excluded.delivery_status, "
                "result_summary=CASE WHEN excluded.result_summary != '' THEN excluded.result_summary ELSE schedule_receipts.result_summary END, "
                "error=excluded.error, "
                "delivery_error=excluded.delivery_error, "
                "session_id=CASE WHEN excluded.session_id != '' THEN excluded.session_id ELSE schedule_receipts.session_id END, "
                "coverage_note=excluded.coverage_note, "
                "updated_at=excluded.updated_at, "
                "raw=excluded.raw",
                (
                    r["id"],
                    r["workspace"],
                    r["job_id"],
                    r.get("job_name") or "",
                    r["firing_id"],
                    1 if r.get("firing_id_authoritative") else 0,
                    r.get("scheduled_at") or "",
                    r.get("actual_run_at") or "",
                    r.get("run_outcome") or "unknown",
                    r.get("delivery_status") or "not_applicable",
                    r.get("result_summary") or "",
                    r.get("error") or "",
                    r.get("delivery_error") or "",
                    r.get("session_id") or "",
                    r.get("coverage_note") or "",
                    float(r.get("created_at") or now),
                    float(r.get("updated_at") or now),
                    _dumps(r.get("raw") or {}),
                ),
            )
            row = conn.execute(
                "SELECT * FROM schedule_receipts WHERE workspace=? AND job_id=? AND firing_id=?",
                (r["workspace"], r["job_id"], r["firing_id"]),
            ).fetchone()
        assert row is not None
        return self._schedule_receipt(row)

    @staticmethod
    def _schedule_receipt(row: sqlite3.Row) -> ScheduleReceipt:
        return ScheduleReceipt(
            id=row["id"],
            workspace=row["workspace"],
            job_id=row["job_id"],
            job_name=row["job_name"],
            firing_id=row["firing_id"],
            firing_id_authoritative=bool(row["firing_id_authoritative"]),
            scheduled_at=row["scheduled_at"],
            actual_run_at=row["actual_run_at"],
            run_outcome=row["run_outcome"],
            delivery_status=row["delivery_status"],
            result_summary=row["result_summary"],
            error=row["error"],
            delivery_error=row["delivery_error"],
            session_id=row["session_id"],
            coverage_note=row["coverage_note"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            raw=_loads(row["raw"], {}),
        )

    def list_schedule_receipts(self, workspace: str, *, job_id: str | None = None, limit: int = 200) -> list[ScheduleReceipt]:
        clauses = ["workspace=?"]
        args: list[Any] = [workspace]
        if job_id:
            clauses.append("job_id=?")
            args.append(job_id)
        args.append(max(1, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM schedule_receipts WHERE {' AND '.join(clauses)} ORDER BY created_at DESC, updated_at DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._schedule_receipt(r) for r in rows]

    # -- hidden sessions (local hide marker respected by imports) -------------------
    def mark_session_hidden(self, workspace: str, session_id: str, *, reason: str = "hidden_local", remote_deleted: bool = False) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO hidden_sessions(workspace, session_id, reason, hidden_at, remote_deleted) VALUES (?,?,?,?,?) "
                "ON CONFLICT(workspace, session_id) DO UPDATE SET reason=excluded.reason, hidden_at=excluded.hidden_at, "
                "remote_deleted=MAX(hidden_sessions.remote_deleted, excluded.remote_deleted)",
                (workspace, session_id, reason, now, 1 if remote_deleted else 0),
            )

    def unmark_session_hidden(self, workspace: str, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM hidden_sessions WHERE workspace=? AND session_id=?", (workspace, session_id))
        return cur.rowcount > 0

    def is_session_hidden(self, workspace: str, session_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM hidden_sessions WHERE workspace=? AND session_id=?",
                (workspace, session_id),
            ).fetchone()
        return row is not None

    def list_hidden_sessions(self, workspace: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM hidden_sessions WHERE workspace=? ORDER BY hidden_at DESC",
                (workspace,),
            ).fetchall()
        return [
            {
                "workspace": r["workspace"],
                "session_id": r["session_id"],
                "reason": r["reason"],
                "hidden_at": r["hidden_at"],
                "remote_deleted": bool(r["remote_deleted"]),
            }
            for r in rows
        ]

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
