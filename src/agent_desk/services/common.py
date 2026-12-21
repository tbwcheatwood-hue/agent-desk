"""Shared constants and helpers for the service domain modules."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

PERSONAL_PORT = 8650
CODING_PORT = 8651
MEMORY_DELIMITER = "\n§\n"
NOT_REPORTED = "Not reported"
ACTIVE_RUN_STATUSES = {
    "intent",
    "submitting",
    "acceptance_unknown",
    "queued",
    "running",
    "waiting_for_approval",
    "reconnecting",
    "stop_requested",
}
TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}
READ_ONLY_BRIDGE_TOOLS = frozenset(
    {
        "bridge_health",
        "ide_list_projects",
        "ide_list_files",
        "ide_read_file",
        "ide_search_text",
        "ide_symbols",
        "ide_diagnostics",
        "ide_git_status",
        "ide_git_diff",
        "ide_list_tasks",
        "ide_read_output",
        "lm_studio_models",
        "ide_patch_preview",
        "build_plan",
        "build_adapters",
    }
)
WRITE_BRIDGE_TOOLS = frozenset({"ide_patch_apply", "ide_patch_undo", "ide_write_file"})
CHECK_BRIDGE_TOOLS = frozenset({"build_run"})


def workspace_port(workspace: str) -> int:
    env_var = "AGENT_DESK_PERSONAL_PORT" if workspace == "personal" else "AGENT_DESK_CODING_PORT"
    default = PERSONAL_PORT if workspace == "personal" else CODING_PORT
    raw = os.environ.get(env_var, "").strip()
    if raw:
        try:
            port = int(raw)
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
    return default


def _local_tz() -> str:
    try:
        name = Path("/etc/timezone").read_text(encoding="utf-8").strip()
        if name:
            return name
    except OSError:
        pass
    try:
        from zoneinfo import ZoneInfo  # noqa: F401

        local = datetime.now().astimezone().tzinfo
        key = getattr(local, "key", None)
        if key:
            return str(key)
    except Exception:  # noqa: BLE001
        pass
    return "UTC"


def _short(text: str, limit: int = 70) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


def _strip_mcp_prefix(name: str) -> str:
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        return parts[2] if len(parts) == 3 else name
    return name


def _files_from_preview(result: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    raw_files = result.get("files")
    if not isinstance(raw_files, list):
        raw_files = []
    if not raw_files and isinstance(result.get("changes"), list):
        raw_files = [c.get("path") for c in result["changes"] if isinstance(c, dict)]
    names: list[str] = []
    meta: list[dict[str, Any]] = []
    for item in raw_files:
        if isinstance(item, str):
            names.append(item)
            meta.append({"path": item})
        elif isinstance(item, dict):
            path = str(item.get("path") or item.get("file") or "")
            if path:
                names.append(path)
                meta.append({k: v for k, v in item.items() if isinstance(v, (str, int, float, bool)) or v is None})
    return names, meta


__all__ = [
    "ACTIVE_RUN_STATUSES",
    "CHECK_BRIDGE_TOOLS",
    "CODING_PORT",
    "MEMORY_DELIMITER",
    "NOT_REPORTED",
    "PERSONAL_PORT",
    "READ_ONLY_BRIDGE_TOOLS",
    "TERMINAL_RUN_STATUSES",
    "WRITE_BRIDGE_TOOLS",
    "_files_from_preview",
    "_local_tz",
    "_short",
    "_strip_mcp_prefix",
    "workspace_port",
]
