"""Shared constants and helpers for the service domain modules."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

PERSONAL_PORT = 8650
CODING_PORT = 8651
MEMORY_DELIMITER = "\n§\n"
TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}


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
    "CODING_PORT",
    "MEMORY_DELIMITER",
    "PERSONAL_PORT",
    "TERMINAL_RUN_STATUSES",
    "_files_from_preview",
    "_local_tz",
    "_short",
    "_strip_mcp_prefix",
]
