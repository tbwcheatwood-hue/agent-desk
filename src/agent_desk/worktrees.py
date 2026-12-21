"""Disposable Git worktrees, deterministic snapshots, base-hash checks, and patch export.

Note: A disposable Git worktree keeps edits isolated from the user's canonical
checkout so diffs stay reversible. It is not a security boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from .paths import _atomic_write
from .workspace import ScopeError

_SAFE_LABEL_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_HASH_BYTES = 5 * 1024 * 1024
_MAX_SNAPSHOT_FILES = 500
_MAX_DIFF_BYTES = 200 * 1024
_SNAPSHOT_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv"})


def _safe_label(label: str, fallback: str = "wt") -> str:
    cleaned = _SAFE_LABEL_RE.sub("-", (label or "").strip()).strip(".-_")
    cleaned = cleaned[:48].strip(".-_")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned


def _run_git(root: Path, args: list[str], *, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_git_repo(root: str | Path) -> bool:
    """Return True if ``git -C root rev-parse --show-toplevel`` exits 0."""
    try:
        path = Path(root)
        if not path.is_dir():
            return False
        proc = _run_git(path, ["rev-parse", "--show-toplevel"], timeout=10.0)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def git_head_commit(root: str | Path) -> str:
    """Return the stripped HEAD commit SHA, or an empty string."""
    try:
        path = Path(root)
        if not path.is_dir():
            return ""
        proc = _run_git(path, ["rev-parse", "--verify", "HEAD"], timeout=10.0)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def create_disposable_worktree(canonical_root: str | Path, worktrees_dir: str | Path, label: str) -> tuple[Path, str]:
    """Create a detached disposable Git worktree at HEAD without modifying the checkout."""
    canon = Path(canonical_root).expanduser().resolve()
    if not canon.is_dir():
        raise ScopeError(f"Canonical project directory does not exist: {canonical_root}")
    if not is_git_repo(canon):
        raise ScopeError(f"Project is not a Git repository: {canon}")
    base_commit = git_head_commit(canon)
    if not base_commit:
        raise ScopeError(f"Git repository has no commits yet: {canon}")

    safe = _safe_label(label, fallback="wt")
    wt_base = Path(worktrees_dir).expanduser().resolve()
    wt_base.mkdir(parents=True, exist_ok=True)
    wt_path = wt_base / f"{safe}-{uuid.uuid4().hex[:8]}"
    resolved_target = wt_path.resolve(strict=False)
    if not resolved_target.is_relative_to(wt_base) or resolved_target == wt_base:
        raise ScopeError("Refusing to create worktree outside the worktrees directory.")

    try:
        proc = _run_git(canon, ["worktree", "add", "--detach", str(resolved_target), "HEAD"], timeout=30.0)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Failed to run git worktree add: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"git worktree add failed (exit {proc.returncode})" + (f": {detail}" if detail else "."))
    return resolved_target.resolve(), base_commit


def remove_disposable_worktree(canonical_root: str | Path, worktree_path: str | Path) -> bool:
    """Remove a disposable Git worktree and prune stale worktree metadata."""
    canon = Path(canonical_root).expanduser().resolve()
    wt = Path(worktree_path).expanduser().resolve(strict=False)
    if not canon.is_dir() or wt == canon:
        return False
    removed = False
    try:
        proc = _run_git(canon, ["worktree", "remove", "--force", str(wt)], timeout=30.0)
        removed = proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        removed = False
    try:
        _run_git(canon, ["worktree", "prune"], timeout=15.0)
    except (OSError, subprocess.SubprocessError):
        pass
    return removed


def _parse_porcelain_z(raw: str) -> list[str]:
    paths: set[str] = set()
    tokens = raw.split("\x00")
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        path = entry[3:]
        if path:
            paths.add(path)
        if "R" in status or "C" in status:
            if idx < len(tokens) and tokens[idx]:
                paths.add(tokens[idx])
            idx += 1
    return sorted(paths)


def _entry_fingerprint(root: Path, rel_path: str) -> str:
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts or "\x00" in rel_path:
        return "invalid_path"
    candidate = root / rel
    if candidate.is_symlink():
        try:
            target = os.readlink(candidate)
        except OSError:
            target = ""
        return "symlink:" + hashlib.sha256(target.encode("utf-8", errors="replace")).hexdigest()
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root) or resolved == root:
        return "outside_root"
    try:
        st = candidate.lstat()
    except OSError:
        return "deleted"
    if not stat.S_ISREG(st.st_mode):
        return "deleted" if not candidate.exists() else "non_file"
    if st.st_size > _MAX_HASH_BYTES:
        return "skipped_large"
    try:
        return _sha256_file(candidate)
    except OSError:
        return "unreadable"


def worktree_snapshot(root: str | Path) -> dict[str, Any]:
    """Compute a deterministic, read-only snapshot of a Git worktree or folder."""
    root_path = Path(root).expanduser().resolve()
    git_repo = is_git_repo(root_path)
    head = git_head_commit(root_path) if git_repo else ""
    truncated = False
    dirty = False
    all_paths: list[str] = []

    if git_repo:
        try:
            proc = _run_git(root_path, ["status", "--porcelain", "-z", "--untracked-files=all"], timeout=20.0)
            if proc.returncode == 0:
                all_paths = _parse_porcelain_z(proc.stdout)
                dirty = bool(all_paths)
        except (OSError, subprocess.SubprocessError):
            all_paths = []
            dirty = False
    elif root_path.is_dir():
        collected: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = sorted(d for d in dirnames if d not in _SNAPSHOT_SKIP_DIRS)
            base = Path(dirpath)
            for fname in sorted(filenames):
                full = base / fname
                try:
                    rel = full.relative_to(root_path).as_posix()
                except ValueError:
                    continue
                collected.append(rel)
        all_paths = sorted(collected)

    if len(all_paths) > _MAX_SNAPSHOT_FILES:
        truncated = True
        selected = all_paths[:_MAX_SNAPSHOT_FILES]
    else:
        selected = all_paths

    entries = [(rel, _entry_fingerprint(root_path, rel)) for rel in selected]
    payload = json.dumps(
        {"head_commit": head, "entries": entries, "truncated": truncated},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    tree_fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    snapshot_id = f"{head[:12] or 'nogit'}-{tree_fingerprint[:12]}"
    return {
        "head_commit": head,
        "dirty": dirty,
        "changed_files": selected,
        "tree_fingerprint": tree_fingerprint,
        "snapshot_id": snapshot_id,
        "taken_at": time.time(),
        "truncated": truncated,
    }


def verify_expected_base_hashes(root: str | Path, expected_base_hashes: dict[str, str | None]) -> tuple[bool, list[str]]:
    """Verify every recorded path still matches its expected SHA-256 (or absence)."""
    root_path = Path(root).expanduser().resolve()
    stale_paths: list[str] = []
    for rel_path, expected_sha in expected_base_hashes.items():
        if not rel_path or "\x00" in rel_path:
            stale_paths.append(rel_path)
            continue
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            stale_paths.append(rel_path)
            continue
        candidate = root_path / rel
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root_path) or resolved == root_path:
            stale_paths.append(rel_path)
            continue

        if expected_sha is None or expected_sha == "":
            if candidate.exists() or candidate.is_symlink():
                stale_paths.append(rel_path)
            continue

        if candidate.is_symlink():
            stale_paths.append(rel_path)
            continue
        try:
            st = candidate.lstat()
        except OSError:
            stale_paths.append(rel_path)
            continue
        if not stat.S_ISREG(st.st_mode):
            stale_paths.append(rel_path)
            continue
        try:
            actual = _sha256_file(candidate)
        except OSError:
            stale_paths.append(rel_path)
            continue
        if actual.lower() != expected_sha.strip().lower():
            stale_paths.append(rel_path)
    return (len(stale_paths) == 0, stale_paths)


def _cap_utf8(text: str, limit: int = _MAX_DIFF_BYTES) -> str:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= limit:
        return text
    marker = "\n... [diff truncated at 200 KB]\n"
    keep = max(0, limit - len(marker.encode("utf-8")))
    return encoded[:keep].decode("utf-8", errors="ignore") + marker


def compute_worktree_diff(root: str | Path, paths: list[str] | None = None) -> str:
    """Compute unified diff against HEAD plus an untracked file notice, capped at 200 KB."""
    root_path = Path(root).expanduser().resolve()
    if not is_git_repo(root_path):
        return ""
    safe_paths: list[str] = []
    if paths is not None:
        for raw in paths:
            if not raw or "\x00" in raw:
                continue
            rel = Path(raw)
            if rel.is_absolute() or ".." in rel.parts:
                continue
            resolved = (root_path / rel).resolve(strict=False)
            if not resolved.is_relative_to(root_path) or resolved == root_path:
                continue
            safe_paths.append(rel.as_posix())
        if paths and not safe_paths:
            return ""

    head = git_head_commit(root_path)
    diff_args = ["diff", "HEAD"] if head else ["diff"]
    untracked_args = ["ls-files", "--others", "--exclude-standard"]
    if safe_paths:
        diff_args.extend(["--", *safe_paths])
        untracked_args.extend(["--", *safe_paths])

    chunks: list[str] = []
    try:
        proc = _run_git(root_path, diff_args, timeout=20.0)
        if proc.returncode == 0 and proc.stdout:
            chunks.append(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        pass

    try:
        ut_proc = _run_git(root_path, untracked_args, timeout=15.0)
        if ut_proc.returncode == 0 and ut_proc.stdout.strip():
            untracked = [line for line in ut_proc.stdout.splitlines() if line.strip()]
            shown = untracked[:50]
            notice = ["# Untracked files:"] + [f"# - {p}" for p in shown]
            if len(untracked) > len(shown):
                notice.append(f"# ... ({len(untracked) - len(shown)} more)")
            chunks.append("\n".join(notice) + "\n")
    except (OSError, subprocess.SubprocessError):
        pass

    return _cap_utf8("\n".join(chunks))


def export_worktree_patch(root: str | Path, exports_dir: str | Path, name: str, fallback_diff: str = "") -> Path:
    """Write a unified patch file under ``<exports_dir>/patches/<safe_name>.diff`` (mode 0600)."""
    diff = ""
    root_str = str(root).strip()
    if root_str:
        root_path = Path(root_str).expanduser().resolve()
        if root_path.is_dir() and is_git_repo(root_path):
            diff = compute_worktree_diff(root_path)
    if not diff:
        diff = fallback_diff or ""

    base_name = (name or "").strip()
    for suffix in (".diff", ".patch"):
        if base_name.endswith(suffix):
            base_name = base_name[: -len(suffix)]
            break
    safe_name = _safe_label(base_name, fallback="patch")
    target = Path(exports_dir).expanduser().resolve() / "patches" / f"{safe_name}.diff"
    _atomic_write(target, diff, 0o600)
    return target
