#!/usr/bin/env python3
"""Opt-in live verification for Agent Desk providers and Tim's MCP Bridge.

This script never touches the default Agent Desk home or your projects. Provider
checks use a temporary home and only run for providers named on the command
line. The Bridge check uses a disposable demo project under a temp directory.

Examples:
    python scripts/live_verify.py --provider lmstudio
    python scripts/live_verify.py --provider borg --lm-swarm-config ~/JAWBS/lm-swarm.toml
    python scripts/live_verify.py --bridge ~/.local/bin/tim-mcp-bridge
    OPENAI_API_KEY=... python scripts/live_verify.py --provider openai --model gpt-4o-mini

Results are honest: PASS means the real live call worked, FAIL means a real
call failed, and SKIP means the external service, credential, or option is
absent. Provider checks perform a tiny real completion request and may consume
a small amount of provider capacity.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent_desk.bridge import MCPStdioClient, bridge_env  # noqa: E402
from agent_desk.paths import AppPaths, Settings  # noqa: E402
from agent_desk.providers import ProviderRegistry  # noqa: E402
from agent_desk.workspace import create_demo_project  # noqa: E402

PROVIDERS = ("borg", "lmstudio", "ollama", "openai")
RESULTS: list[tuple[str, str, str]] = []


def record(status: str, area: str, detail: str) -> None:
    RESULTS.append((status, area, detail))
    print(f"{status:4}  {area}: {detail}", flush=True)


def verify_provider(name: str, model: str | None, lm_swarm_config: str | None, timeout: float) -> None:
    area = f"provider:{name}"
    try:
        with tempfile.TemporaryDirectory(prefix="agent-desk-live-provider-") as td:
            paths = AppPaths(Path(td) / "home")
            paths.root.mkdir(parents=True, exist_ok=True)
            settings = Settings(paths)
            if lm_swarm_config:
                settings.set("lm_swarm_config", str(Path(lm_swarm_config).expanduser()))
            registry = ProviderRegistry(paths, settings)
            route = registry.test_provider(name, "personal", model, completion=True, completion_timeout=timeout)
            detail = route.detail or route.error or "no detail"
            if not route.configured:
                record("SKIP", area, detail)
            elif route.live and route.completion_ok:
                record("PASS", area, detail)
            elif "No service is listening" in detail:
                record("SKIP", area, detail)
            else:
                record("FAIL", area, detail)
    except Exception as exc:  # noqa: BLE001 - a live check must report a real failure
        record("FAIL", area, f"{type(exc).__name__}: {exc}")


def verify_bridge(launcher: str | None, timeout: float) -> None:
    area = "bridge:preview/apply/undo"
    if not launcher:
        record("SKIP", area, "pass --bridge /path/to/tim-mcp-bridge to run the live preview/apply/undo check")
        return
    path = Path(launcher).expanduser()
    if not path.is_file() or not os.access(path, os.X_OK):
        record("SKIP", area, f"Bridge launcher not found or not executable: {path}")
        return
    try:
        with tempfile.TemporaryDirectory(prefix="agent-desk-live-bridge-") as td:
            root = Path(td)
            profile = create_demo_project(root / "projects")
            source = Path(profile.root) / "src" / "habit.js"
            original = source.read_bytes()
            original_text = original.decode("utf-8")
            if "total - 1" not in original_text:
                record("FAIL", area, "demo project did not contain the expected broken completion-rate line")
                return
            new_content = original_text.replace("total - 1", "total")
            env = bridge_env(profile.root, str(root / "bridge"), readonly=False, allowed_operations=["test"])
            patch_id = ""
            with MCPStdioClient(str(path), env, timeout=timeout) as client:
                client.initialize()
                health = client.call_tool("bridge_health", {}, timeout=timeout)
                if not health.get("ok"):
                    record("FAIL", area, f"bridge_health failed: {health.get('error') or health}")
                    return
                preview = client.call_tool(
                    "ide_patch_preview",
                    {"changes": [{"path": "src/habit.js", "new_content": new_content}]},
                    timeout=timeout,
                )
                patch_id = str(preview.get("patch_id") or "")
                if not preview.get("ok") or not patch_id:
                    record("FAIL", area, f"ide_patch_preview failed: {preview.get('error') or preview}")
                    return
                applied = client.call_tool("ide_patch_apply", {"patch_id": patch_id, "approve": True}, timeout=timeout)
                if not applied.get("ok") or applied.get("status") != "applied":
                    record("FAIL", area, f"ide_patch_apply failed: {applied.get('error') or applied}")
                    return
                if source.read_bytes() == original:
                    record("FAIL", area, "ide_patch_apply reported success but src/habit.js did not change")
                    return
            # Agent Desk's Undo button starts a fresh Bridge stdio process. The
            # applied patch record must still be available in the same data dir.
            with MCPStdioClient(str(path), env, timeout=timeout) as client:
                client.initialize()
                undone = client.call_tool("ide_patch_undo", {"patch_id": patch_id, "approve": True}, timeout=timeout)
                if not undone.get("ok") or undone.get("status") != "undone":
                    record("FAIL", area, f"ide_patch_undo failed in a new Bridge session: {undone.get('error') or undone}")
                    return
            if source.read_bytes() != original:
                record("FAIL", area, "ide_patch_undo reported success but src/habit.js was not restored byte-for-byte")
                return
            record("PASS", area, f"preview, apply, and undo restored src/habit.js byte-for-byte (patch {patch_id})")
    except Exception as exc:  # noqa: BLE001 - a live check must report a real failure
        record("FAIL", area, f"{type(exc).__name__}: {exc}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--provider",
        action="append",
        choices=PROVIDERS,
        default=[],
        help="Provider to test with /models and a tiny real completion (repeatable).",
    )
    parser.add_argument("--model", help="Optional model name for provider completion checks.")
    parser.add_argument("--lm-swarm-config", help="Path to the lm-swarm TOML config for the Borg gateway key.")
    parser.add_argument("--bridge", help="Path to Tim's MCP Bridge launcher for the live preview/apply/undo check.")
    parser.add_argument("--timeout", type=float, default=45.0, help="Per-request timeout in seconds (default: 45).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.provider and not args.bridge:
        record("SKIP", "all", "no live checks selected; pass --provider NAME and/or --bridge PATH")
    for name in args.provider:
        verify_provider(name, args.model, args.lm_swarm_config, args.timeout)
    if args.bridge:
        verify_bridge(args.bridge, args.timeout)
    counts = {status: sum(1 for s, _, _ in RESULTS if s == status) for status in ("PASS", "FAIL", "SKIP")}
    print(f"Summary: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['SKIP']} SKIP", flush=True)
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
