"""Optional GitHub release check. Never installs or downloads anything."""

from __future__ import annotations

import time
from typing import Any

import httpx

DEFAULT_REPO = "tbwcheatwood-hue/agent-desk"


def version_key(text: str) -> tuple[int, ...]:
    """Turn tags such as ``v0.2.0`` into a comparable integer tuple."""
    clean = str(text or "").strip().lstrip("vV")
    base = clean.split("-", 1)[0]
    parts: list[int] = []
    for piece in base.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer(latest: str, current: str) -> bool:
    a, b = list(version_key(latest)), list(version_key(current))
    width = max(len(a), len(b))
    a += [0] * (width - len(a))
    b += [0] * (width - len(b))
    return tuple(a) > tuple(b)


def check_latest_release(current_version: str, *, repo: str = DEFAULT_REPO, timeout: float = 8.0) -> dict[str, Any]:
    """Ask GitHub for the newest published release. Returns data; never raises."""
    checked_at = time.time()
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    result: dict[str, Any] = {
        "ok": False,
        "current": current_version,
        "latest": "",
        "update_available": False,
        "url": "",
        "name": "",
        "notes": "",
        "error": "",
        "checked_at": checked_at,
    }
    try:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"agent-desk/{current_version}",
        }
        with httpx.Client(headers=headers, timeout=httpx.Timeout(timeout, connect=3.0), follow_redirects=True) as client:
            response = client.get(url)
        if response.status_code == 404:
            result["error"] = "No published release was found."
            return result
        if response.status_code >= 400:
            result["error"] = f"GitHub returned HTTP {response.status_code}."
            return result
        payload = response.json()
        if not isinstance(payload, dict):
            result["error"] = "GitHub returned an unexpected release payload."
            return result
        tag = str(payload.get("tag_name") or "").strip()
        if not tag:
            result["error"] = "The latest release has no version tag."
            return result
        latest = tag.lstrip("vV")
        result.update(
            {
                "ok": True,
                "latest": latest,
                "update_available": is_newer(latest, current_version),
                "url": str(payload.get("html_url") or ""),
                "name": str(payload.get("name") or tag),
                "notes": str(payload.get("body") or "")[:4000],
            }
        )
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        result["error"] = f"Update check failed: {type(exc).__name__}: {exc}"
    return result
