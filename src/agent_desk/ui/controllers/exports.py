"""Artifact export helpers used by the main window."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any


def _safe_component(value: str, fallback: str) -> str:
    clean = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(value or fallback))
    return clean or fallback


def artifact_export_path(exports_root: Path, artifact: dict[str, Any]) -> Path:
    export_dir = exports_root / "artifacts"
    export_dir.mkdir(parents=True, exist_ok=True)
    safe = _safe_component(str(artifact.get("kind") or "artifact"), "artifact")
    ident = str(artifact.get("id") or "artifact")[:40]
    return export_dir / f"{safe}-{ident}.md"


def artifact_export_markdown(artifact: dict[str, Any]) -> str:
    title = str(artifact.get("title") or "Artifact")
    body = [
        f"# {title}",
        "",
        f"- workspace: {artifact.get('workspace')}",
        f"- kind: {artifact.get('kind')}",
        f"- verified: {'yes — real successful check' if artifact.get('verified') else 'no'}",
        f"- run: {artifact.get('run_id')}",
        f"- created: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(artifact.get('created_at') or time.time()))}",
        f"- file: {artifact.get('path') or '—'}",
        "",
        "## Content",
        "",
        str(artifact.get("content") or "(no inline content; see file path above)"),
        "",
    ]
    return "\n".join(body)


def export_artifact(artifact: dict[str, Any], exports_root: Path) -> Path:
    target = artifact_export_path(exports_root, artifact)
    target.write_text(artifact_export_markdown(artifact), encoding="utf-8")
    return target
