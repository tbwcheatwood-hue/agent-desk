from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from agent_desk import bridge as bridge_mod
from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest, ChangeRef
from agent_desk.service import Service
from agent_desk.services.approvals import ApprovalMixin
from agent_desk.workspace import ScopeError, tool_caps
from agent_desk.worktrees import (
    compute_worktree_diff,
    create_disposable_worktree,
    export_worktree_patch,
    git_head_commit,
    is_git_repo,
    remove_disposable_worktree,
    verify_expected_base_hashes,
    worktree_snapshot,
)


class _ApprovalService(ApprovalMixin, Service):
    pass


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _init_git_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=path, check=True)
    (path / "src").mkdir()
    (path / "src" / "app.py").write_text("value = 1\n", encoding="utf-8")
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return git_head_commit(path)


@pytest.fixture
def approval_desk(tmp_path, monkeypatch):
    home = tmp_path / "desk-home"
    runtime = tmp_path / "empty-hermes-runtime"
    runtime.mkdir()
    monkeypatch.setenv("AGENT_DESK_HOME", str(home))
    monkeypatch.setenv("AGENT_DESK_HERMES_RUNTIME_HOME", str(runtime))
    svc = _ApprovalService()
    yield svc
    try:
        svc.stop_gateways()
    except Exception:
        pass


def test_disposable_worktree_lifecycle_isolation_and_removal(tmp_path):
    repo = tmp_path / "repo"
    base_commit = _init_git_repo(repo)
    worktrees_dir = tmp_path / "worktrees"
    assert is_git_repo(repo) is True
    assert len(base_commit) >= 7

    non_git = tmp_path / "plain"
    non_git.mkdir()
    assert is_git_repo(non_git) is False
    assert git_head_commit(non_git) == ""
    with pytest.raises(ScopeError, match="not a Git repository"):
        create_disposable_worktree(non_git, worktrees_dir, "bad")

    empty_git = tmp_path / "empty-git"
    empty_git.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=empty_git, check=True)
    assert is_git_repo(empty_git) is True
    assert git_head_commit(empty_git) == ""
    with pytest.raises(ScopeError, match="no commits"):
        create_disposable_worktree(empty_git, worktrees_dir, "empty")

    wt_path, returned_commit = create_disposable_worktree(repo, worktrees_dir, "../bad label/with spaces!")
    assert returned_commit == base_commit
    assert wt_path.parent == worktrees_dir.resolve()
    assert ".." not in wt_path.name and "/" not in wt_path.name
    assert (wt_path / "src" / "app.py").read_text(encoding="utf-8") == "value = 1\n"

    # Edits and new files in the disposable worktree never touch canonical checkout.
    (wt_path / "src" / "app.py").write_text("value = 999\n", encoding="utf-8")
    (wt_path / "extra.txt").write_text("scratch\n", encoding="utf-8")
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "value = 1\n"
    assert not (repo / "extra.txt").exists()

    assert remove_disposable_worktree(repo, repo) is False
    assert remove_disposable_worktree(repo, wt_path) is True
    assert not wt_path.exists()
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "value = 1\n"


def test_worktree_snapshot_determinism_skip_large_and_non_git(tmp_path):
    repo = tmp_path / "repo"
    head = _init_git_repo(repo)
    clean_a = worktree_snapshot(repo)
    clean_b = worktree_snapshot(repo)
    assert clean_a["head_commit"] == head
    assert clean_a["dirty"] is False
    assert clean_a["changed_files"] == []
    assert clean_a["tree_fingerprint"] == clean_b["tree_fingerprint"]
    assert clean_a["snapshot_id"] == clean_b["snapshot_id"]
    assert clean_a["snapshot_id"].startswith(head[:12] + "-")

    (repo / "src" / "app.py").write_text("value = 2\n", encoding="utf-8")
    (repo / "new.txt").write_text("hello\n", encoding="utf-8")
    dirty = worktree_snapshot(repo)
    assert dirty["dirty"] is True
    assert dirty["changed_files"] == ["new.txt", "src/app.py"]
    assert dirty["tree_fingerprint"] != clean_a["tree_fingerprint"]

    # Non-git snapshot ignores heavy/generated dirs and skips files > 5 MB.
    folder = tmp_path / "nogit"
    folder.mkdir()
    (folder / "node_modules").mkdir()
    (folder / "node_modules" / "skip.js").write_text("x", encoding="utf-8")
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "skip.pyc").write_bytes(b"123")
    (folder / ".venv").mkdir()
    (folder / ".venv" / "skip.py").write_text("x", encoding="utf-8")
    (folder / "keep.txt").write_text("ok\n", encoding="utf-8")
    big = folder / "big.bin"
    with big.open("wb") as fh:
        fh.seek(5 * 1024 * 1024 + 10)
        fh.write(b"z")
    snap = worktree_snapshot(folder)
    assert snap["head_commit"] == ""
    assert snap["dirty"] is False
    assert snap["snapshot_id"].startswith("nogit-")
    assert snap["changed_files"] == ["big.bin", "keep.txt"]
    assert snap["truncated"] is False

    # Truncation over 500 files.
    many = tmp_path / "many"
    many.mkdir()
    for i in range(505):
        (many / f"f{i:03d}.txt").write_text("a", encoding="utf-8")
    many_snap = worktree_snapshot(many)
    assert many_snap["truncated"] is True
    assert len(many_snap["changed_files"]) == 500


def test_verify_expected_base_hashes_and_traversal_guards(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("alpha", encoding="utf-8")
    (root / "b.txt").write_text("beta", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link = root / "link.txt"
    link.symlink_to(outside)

    a_hash = _sha256_bytes(b"alpha")
    ok, stale = verify_expected_base_hashes(root, {"a.txt": a_hash, "new.txt": None, "also_new.txt": ""})
    assert ok is True and stale == []

    # Content mismatch, missing expected file, unexpected created file.
    (root / "a.txt").write_text("changed", encoding="utf-8")
    (root / "new.txt").write_text("appeared", encoding="utf-8")
    ok2, stale2 = verify_expected_base_hashes(
        root,
        {
            "a.txt": a_hash,
            "gone.txt": _sha256_bytes(b"x"),
            "new.txt": None,
            "link.txt": _sha256_bytes(b"secret"),
            "../secret.txt": _sha256_bytes(b"secret"),
            str(outside): _sha256_bytes(b"secret"),
        },
    )
    assert ok2 is False
    assert set(stale2) == {"a.txt", "gone.txt", "new.txt", "link.txt", "../secret.txt", str(outside)}

    # Symlink present where absent expected must also fail.
    broken = root / "broken-link"
    broken.symlink_to(tmp_path / "does-not-exist")
    ok3, stale3 = verify_expected_base_hashes(root, {"broken-link": None, "link.txt": ""})
    assert ok3 is False and set(stale3) == {"broken-link", "link.txt"}


def test_compute_worktree_diff_and_export_patch(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "src" / "app.py").write_text("value = 42\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("new\n", encoding="utf-8")

    diff = compute_worktree_diff(repo)
    assert "-value = 1" in diff and "+value = 42" in diff
    assert "# Untracked files:" in diff and "untracked.txt" in diff

    filtered = compute_worktree_diff(repo, ["src/app.py"])
    assert "+value = 42" in filtered and "untracked.txt" not in filtered
    assert compute_worktree_diff(repo, ["../outside"]) == ""

    # Diff cap at 200 KB.
    (repo / "src" / "app.py").write_text("x" * (250 * 1024), encoding="utf-8")
    capped = compute_worktree_diff(repo, ["src/app.py"])
    assert len(capped.encode("utf-8")) <= 200 * 1024
    assert "truncated at 200 KB" in capped

    exports = tmp_path / "exports"
    patch_file = export_worktree_patch(repo, exports, "my/patch.diff")
    assert patch_file.parent == exports.resolve() / "patches"
    assert patch_file.name == "my-patch.diff"
    assert stat.S_IMODE(patch_file.stat().st_mode) == 0o600
    assert "app.py" in patch_file.read_text(encoding="utf-8")

    fallback_file = export_worktree_patch(tmp_path / "missing", exports, "fallback", fallback_diff="--- a/x\n+++ b/x\n")
    assert fallback_file.read_text(encoding="utf-8") == "--- a/x\n+++ b/x\n"
    assert stat.S_IMODE(fallback_file.stat().st_mode) == 0o600


def test_workspace_scope_worktree_port_local_only_and_sandbox(approval_desk, tmp_path, monkeypatch):
    repo = tmp_path / "proj"
    head = _init_git_repo(repo)
    approval_desk.approve_project(CODING, str(repo))
    approval_desk.set_mode(CODING, "build")
    approval_desk.settings.set_local_only(CODING, True)
    monkeypatch.setenv("AGENT_DESK_CODING_PORT", "9876")
    monkeypatch.setattr(bridge_mod, "_SANDBOX_CACHE", None)
    monkeypatch.setattr(bridge_mod.shutil, "which", lambda name: None)

    conv = approval_desk.new_conversation(CODING, "Worktree chat")
    wt = approval_desk.ensure_worktree_for_session(conv.session_id, run_id="run-wt-1")
    assert wt is not None and wt.base_commit == head
    assert Path(wt.worktree_path).is_dir()
    events = approval_desk.store.list_events("run-wt-1")
    assert any(e["kind"] == "worktree_created" for e in events)

    # Reuses existing active worktree for the same session.
    wt_again = approval_desk.ensure_worktree_for_session(conv.session_id)
    assert wt_again is not None and wt_again.id == wt.id

    sc = approval_desk.scope(CODING, session_id=conv.session_id)
    assert sc.port == 9876
    assert sc.local_only is True
    assert sc.is_git_repo is True
    assert sc.canonical_project_root == str(repo.resolve())
    assert sc.worktree_root == wt.worktree_path
    assert sc.worktree_base_commit == head
    assert sc.bridge_workspace == wt.worktree_path
    assert sc.sandbox_available is False
    assert "build_run" not in sc.enabled_tools
    assert "ide_patch_apply" in sc.enabled_tools

    assert "build_run" not in tool_caps(CODING, "build", str(repo), sandbox_available=False)[1]
    assert "build_run" in tool_caps(CODING, "build", str(repo), sandbox_available=True)[1]

    # Non-Git folder and Personal never create worktrees.
    non_git = tmp_path / "plain"
    non_git.mkdir()
    approval_desk.approve_project(CODING, str(non_git))
    assert approval_desk.ensure_worktree_for_session("s-plain") is None
    assert approval_desk.scope(PERSONAL).worktree_root is None


def test_read_grant_lifecycle_matching_and_guards(approval_desk, tmp_path):
    repo = tmp_path / "proj"
    _init_git_repo(repo)
    (repo / "src2").mkdir()
    (repo / "src2" / "other.py").write_text("x", encoding="utf-8")
    approval_desk.approve_project(CODING, str(repo))
    conv = approval_desk.new_conversation(CODING, "Grant chat")
    wt = approval_desk.ensure_worktree_for_session(conv.session_id)
    assert wt is not None

    with pytest.raises(ScopeError, match="Coding workspace"):
        approval_desk.create_read_grant(PERSONAL, "r1", conv.session_id, ["."])
    with pytest.raises(ValueError, match="Non-read-only"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, ["src"], tools=["ide_patch_apply"])
    with pytest.raises(ValueError, match="Non-read-only"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, ["src"], tools=["build_run"])
    with pytest.raises(ScopeError, match="traverse"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, ["../outside"])
    with pytest.raises(ScopeError, match="escapes"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, ["/etc/hosts"])
    with pytest.raises(ValueError, match="positive"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, ["src"], ttl_seconds=0)
    with pytest.raises(ValueError, match="at least one path"):
        approval_desk.create_read_grant(CODING, "r1", conv.session_id, [])

    grant = approval_desk.create_read_grant(
        CODING,
        "run-1",
        conv.session_id,
        ["src", "README.md"],
        tools=["ide_read_file", "ide_search_text"],
        ttl_seconds=999999.0,  # capped at 24h
    )
    assert grant.worktree_root == wt.worktree_path
    assert grant.expires_at - grant.created_at <= 86400.0 + 1.0

    ok_req = ApprovalRequest(
        id="a1",
        run_id="run-1",
        session_id=conv.session_id,
        workspace=CODING,
        tool="ide_read_file",
        action=json.dumps({"path": "src/app.py"}),
    )
    matched = approval_desk.match_read_grant(ok_req)
    assert matched is not None and matched.id == grant.id

    # Sibling prefix, write tool, wrong tool, wrong run, traversal, no-path without "." must NOT match.
    for bad_req in (
        ApprovalRequest(
            id="b1",
            run_id="run-1",
            session_id=conv.session_id,
            workspace=CODING,
            tool="ide_read_file",
            action=json.dumps({"path": "src2/other.py"}),
        ),
        ApprovalRequest(
            id="b2",
            run_id="run-1",
            session_id=conv.session_id,
            workspace=CODING,
            tool="ide_patch_apply",
            action=json.dumps({"path": "src/app.py"}),
        ),
        ApprovalRequest(
            id="b3",
            run_id="run-1",
            session_id=conv.session_id,
            workspace=CODING,
            tool="ide_git_status",
            action=json.dumps({"path": "src/app.py"}),
        ),
        ApprovalRequest(
            id="b4",
            run_id="run-other",
            session_id=conv.session_id,
            workspace=CODING,
            tool="ide_read_file",
            action=json.dumps({"path": "src/app.py"}),
        ),
        ApprovalRequest(
            id="b5",
            run_id="run-1",
            session_id=conv.session_id,
            workspace=CODING,
            tool="ide_read_file",
            action=json.dumps({"path": "../etc/passwd"}),
        ),
        ApprovalRequest(id="b6", run_id="run-1", session_id=conv.session_id, workspace=CODING, tool="ide_search_text", action=""),
    ):
        assert approval_desk.match_read_grant(bad_req) is None, bad_req.id

    # "." grant allows unparseable/no-path read-only requests.
    dot_grant = approval_desk.create_read_grant(CODING, "run-2", conv.session_id, ["."], tools=["ide_git_status"])
    assert (
        approval_desk.match_read_grant(
            ApprovalRequest(id="d1", run_id="run-2", session_id=conv.session_id, workspace=CODING, tool="ide_git_status", action="")
        )
        == dot_grant
    )

    assert approval_desk.expire_read_grants_for_run("run-1") == 1
    assert approval_desk.match_read_grant(ok_req) is None
    assert approval_desk.revoke_read_grant(dot_grant.id) is True
    assert approval_desk.list_read_grants(CODING, active_only=True) == []


def test_enrich_freshness_and_execution_tracking(approval_desk, tmp_path):
    repo = tmp_path / "proj"
    _init_git_repo(repo)
    approval_desk.approve_project(CODING, str(repo))
    approval_desk.set_mode(CODING, "build")
    conv = approval_desk.new_conversation(CODING, "Approval chat")
    wt = approval_desk.ensure_worktree_for_session(conv.session_id, run_id="run-a")
    assert wt is not None

    wt_file = Path(wt.worktree_path) / "src" / "app.py"
    orig_hash = _sha256_bytes(wt_file.read_bytes())
    diff_text = "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n"
    change = {
        "id": "chg-1",
        "workspace": CODING,
        "session_id": conv.session_id,
        "run_id": "run-a",
        "patch_id": "patch-999",
        "diff": diff_text,
        "files": ["src/app.py"],
        "status": "proposed",
        "created_at": time.time(),
        "meta": {"expected_base_hashes": {"src/app.py": orig_hash}, "worktree_root": wt.worktree_path},
    }
    approval_desk.store.add_change(ChangeRef(**change))
    approval_desk.store.create_run_intent(
        run_id="run-a",
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="sub-a",
        status="running",
        requested_model="m",
        requested_provider="p",
        mode="build",
        project_root=str(repo.resolve()),
        scope_snapshot={
            "canonical_project_root": str(repo.resolve()),
            "worktree_root": wt.worktree_path,
            "enabled_checks": ["test"],
            "sandbox_available": True,
        },
    )

    # Enrich write approval: forces once/deny, attaches hashes & worktree disclaimer.
    write_req = ApprovalRequest(
        id="ap-write",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="ide_patch_apply",
        action=json.dumps({"patch_id": "patch-999", "approve": True}),
        choices=["once", "session", "always", "deny"],
        created_at=time.time(),
    )
    approval_desk.enrich_approval_request(
        write_req,
        approval_desk.store.get_run("run-a")["scope_snapshot"],
        latest_change=change,
    )
    assert write_req.kind == "write"
    assert write_req.choices == ["once", "deny"]
    assert write_req.patch_id == "patch-999"
    assert write_req.affected_files == ["src/app.py"]
    assert write_req.expected_base_hashes == {"src/app.py": orig_hash}
    assert write_req.patch_diff_hash == hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
    assert "disposable" in write_req.scope_summary and "not a security boundary" in write_req.scope_summary
    approval_desk.store.create_approval(write_req)

    # Fresh before edit.
    assert approval_desk.validate_approval_freshness(write_req) == (True, "", None)

    # Mid-run edit invalidates approval, refreshes diff, emits idempotent approval_stale event.
    wt_file.write_text("value = 777\n", encoding="utf-8")
    ok, reason, refreshed = approval_desk.validate_approval_freshness(write_req)
    assert ok is False and "src/app.py" in reason
    assert refreshed is not None and refreshed["status"] == "stale"
    assert "+value = 777" in refreshed["meta"]["refreshed_diff"]
    saved = approval_desk.store.get_approval("ap-write")
    assert saved is not None and saved.status == "stale" and saved.execution_state == "stale_rejected"
    assert approval_desk.store.find_change_by_patch("patch-999")["status"] == "stale"
    # Second call does not duplicate the approval_stale event.
    approval_desk.validate_approval_freshness(write_req)
    stale_events = [e for e in approval_desk.store.list_events("run-a") if e["kind"] == "approval_stale"]
    assert len(stale_events) == 1

    # Enrich check approval & validate freshness.
    check_req = ApprovalRequest(
        id="ap-check",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="build_run",
        action=json.dumps({"project": ".", "operation": "test"}),
        choices=["once", "always", "deny"],
        status="approved",
        decision="once",
        created_at=time.time(),
    )
    approval_desk.enrich_approval_request(
        check_req,
        {"canonical_project_root": str(repo.resolve()), "worktree_root": wt.worktree_path, "sandbox_available": True},
        check_plan={"operation": "test", "command": ["pytest", "-q"]},
    )
    assert check_req.kind == "check" and check_req.choices == ["once", "deny"]
    assert check_req.check_operation == "test" and check_req.check_command == "pytest -q"
    assert check_req.sandbox_policy == {"backend": "bwrap", "network": "disabled", "secrets_filtered": True, "available": True}
    assert "bubblewrap" in check_req.scope_summary and "pytest -q" in check_req.scope_summary
    approval_desk.store.create_approval(check_req)
    assert approval_desk.validate_approval_freshness(check_req) == (True, "", None)

    # Disallowed operation fails.
    bad_op = ApprovalRequest(
        id="ap-bad-op",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="build_run",
        check_operation="deploy",
        sandbox_policy={"available": True},
        created_at=time.time(),
    )
    approval_desk.store.create_approval(bad_op)
    ok_op, msg_op, _ = approval_desk.validate_approval_freshness(bad_op)
    assert ok_op is False and "deploy" in msg_op

    # Unavailable sandbox fails.
    no_sb = ApprovalRequest(
        id="ap-no-sb",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="build_run",
        check_operation="test",
        sandbox_policy={"available": False},
        created_at=time.time(),
    )
    approval_desk.store.create_approval(no_sb)
    ok_sb, msg_sb, _ = approval_desk.validate_approval_freshness(no_sb)
    assert ok_sb is False and "bubblewrap" in msg_sb

    # Command mismatch fails.
    cmd_drift = ApprovalRequest(
        id="ap-drift",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="build_run",
        action=json.dumps({"operation": "test", "command": "rm -rf /"}),
        check_operation="test",
        check_command="pytest -q",
        sandbox_policy={"available": True},
        created_at=time.time(),
    )
    approval_desk.store.create_approval(cmd_drift)
    ok_drift, msg_drift, _ = approval_desk.validate_approval_freshness(cmd_drift)
    assert ok_drift is False and "changed" in msg_drift

    # Enrich read approval.
    read_req = ApprovalRequest(
        id="ap-read",
        run_id="run-a",
        session_id=conv.session_id,
        workspace=CODING,
        tool="ide_read_file",
        action=json.dumps({"path": "README.md"}),
    )
    approval_desk.enrich_approval_request(read_req, {"worktree_root": wt.worktree_path})
    assert read_req.kind == "read" and read_req.affected_files == ["README.md"]
    assert "Read-only" in read_req.scope_summary

    # Stage 4 execution tracking updates independently of approval status and redacts secrets.
    approval_desk.record_approval_execution(
        "run-a",
        "build_run",
        "tc-1",
        operation="test",
        ok=True,
        detail="exit 0 Bearer super-secret-token-12345",
    )
    after = approval_desk.store.get_approval("ap-check")
    assert after is not None and after.status == "approved"
    assert after.execution_state == "executed" and after.executed_at is not None
    assert "super-secret-token-12345" not in after.execution_detail and "<redacted>" in after.execution_detail

    # Calling again does not overwrite already-executed record.
    prev_ts = after.executed_at
    approval_desk.record_approval_execution("run-a", "build_run", operation="test", ok=False, detail="later failure")
    after2 = approval_desk.store.get_approval("ap-check")
    assert after2 is not None and after2.execution_state == "executed" and after2.executed_at == prev_ts

    # Verify legacy backup accessor delegates cleanly.
    assert approval_desk.legacy_permissions_backup(CODING) == []
    assert os.path.exists(repo)
