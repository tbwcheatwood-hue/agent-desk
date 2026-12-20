"""Post-run transcript extraction for diffs, applied patches, checks, and artifacts."""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..contracts import ArtifactRef, ChangeRef, RunEvent, WorkspaceScope
from .common import _files_from_preview, _short
from .context import ServiceContext


class ExtractionMixin(ServiceContext):
    @staticmethod
    def _tool_source(content: Any) -> str:
        if isinstance(content, str):
            m = re.search(r'<untrusted_tool_result\s+source="([^"]+)"', content)
            if m:
                return m.group(1)
        return ""

    @staticmethod
    def _parse_tool_content(content: Any) -> Any:
        if isinstance(content, (dict, list)):
            return content
        if not isinstance(content, str):
            return None
        text = content.strip()
        if not text:
            return None
        # Hermes wraps MCP results as:
        #   <untrusted_tool_result source="mcp__tim_bridge__x">... {"result": "<json>"}</untrusted_tool_result>
        m = re.search(r"<untrusted_tool_result[^>]*>(.*?)</untrusted_tool_result>", text, flags=re.S)
        if m:
            text = m.group(1).strip()
        obj: Any = None
        for _ in range(3):
            if isinstance(text, str):
                try:
                    obj = json.loads(text)
                except ValueError:
                    start, end = text.find("{"), text.rfind("}")
                    if 0 <= start < end:
                        try:
                            obj = json.loads(text[start : end + 1])
                        except ValueError:
                            obj = None
                    else:
                        obj = None
            else:
                obj = text
            # The API server adds one more {"result": "..."} envelope around MCP output.
            if isinstance(obj, dict) and isinstance(obj.get("result"), str):
                text = obj["result"]
                continue
            if isinstance(obj, dict) and set(obj.keys()) <= {"result", "structuredContent", "isError"} and "result" in obj:
                text = obj["result"]
                continue
            break
        return obj

    def _post_process_run(self, scope: WorkspaceScope, session_id: str, run_id: str, pre_count: int, output: str, status: str) -> None:
        workspace = scope.workspace
        client = self.client(workspace)
        messages = client.session_messages(session_id) or []
        fresh = messages[pre_count:] if pre_count <= len(messages) else messages
        call_map: dict[str, list[tuple[str, Any]]] = {}
        for m in fresh:
            if not isinstance(m, dict):
                continue
            for call in m.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                raw_fn = call.get("function")
                fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else {}
                name = str(fn.get("name") or call.get("name") or "")
                args = fn.get("arguments") if "arguments" in fn else call.get("arguments")
                parsed_args: Any = args
                if isinstance(args, str):
                    try:
                        parsed_args = json.loads(args)
                    except ValueError:
                        parsed_args = args
                inner_calls: list[tuple[str, Any]] = []
                # Hermes batches MCP calls behind a generic ``tool_call`` function
                # with {"calls": [{"name": ..., "arguments": {...}}]}.
                if name == "tool_call" and isinstance(parsed_args, dict) and isinstance(parsed_args.get("calls"), list):
                    for inner in parsed_args["calls"]:
                        if isinstance(inner, dict) and inner.get("name"):
                            inner_calls.append((self._logical_tool_name(str(inner["name"])), inner.get("arguments")))
                elif name:
                    inner_calls.append((self._logical_tool_name(name), parsed_args))
                if call.get("id") and inner_calls:
                    call_map.setdefault(str(call["id"]), []).extend(inner_calls)

        def add_event(kind: str, tool: str, summary: str, data: dict[str, Any]) -> None:
            self.store.add_event(
                RunEvent(
                    run_id=run_id,
                    session_id=session_id,
                    workspace=workspace,
                    kind=kind,
                    tool=tool,
                    summary=summary,
                    data=data,
                    timestamp=time.time(),
                )
            )

        for m in fresh:
            if not isinstance(m, dict) or m.get("role") != "tool":
                continue
            call_id = str(m.get("tool_call_id") or "")
            pending_calls = call_map.get(call_id) or []
            if pending_calls:
                name, args = pending_calls.pop(0)
            else:
                source = self._tool_source(m.get("content"))
                name, args = (self._logical_tool_name(source) if source else "unknown_tool"), None
            result = self._parse_tool_content(m.get("content"))
            if not isinstance(result, dict):
                continue
            ok = bool(result.get("ok", False))
            if name == "ide_patch_preview" and ok and result.get("patch_id"):
                patch_id = str(result["patch_id"])
                diff = str(result.get("unified_diff") or result.get("diff") or result.get("patch") or "")
                if not diff and isinstance(result.get("files"), list):
                    diff = "\n".join(str(f.get("diff")) for f in result["files"] if isinstance(f, dict) and f.get("diff"))
                files, file_meta = _files_from_preview(result)
                if not files and isinstance(args, dict):
                    files = [str(c.get("path")) for c in (args.get("changes") or []) if isinstance(c, dict) and c.get("path")]
                change_id = f"change-{patch_id}"
                change = ChangeRef(
                    id=change_id,
                    workspace=workspace,
                    session_id=session_id,
                    run_id=run_id,
                    patch_id=patch_id,
                    diff=diff,
                    files=files,
                    status="proposed",
                    created_at=time.time(),
                    meta={
                        "files": file_meta,
                        "raw_keys": sorted(result.keys()),
                        "call_id": call_id,
                        "summary": str(result.get("summary") or result.get("message") or ""),
                    },
                )
                self.store.add_change(change)
                self.store.add_artifact(
                    ArtifactRef(
                        id=f"diff-{patch_id}",
                        workspace=workspace,
                        session_id=session_id,
                        run_id=run_id,
                        kind="diff",
                        title=f"Proposed diff — {', '.join(files[:3]) or 'patch'}",
                        content=diff,
                        verified=False,
                        meta={"patch_id": patch_id, "files": files, "change_id": change_id},
                    )
                )
                add_event(
                    "change.proposed",
                    name,
                    f"Patch preview created for {', '.join(files) or 'files'} (patch {patch_id[:12]}).",
                    {"patch_id": patch_id, "files": files, "change_id": change_id},
                )
            elif name == "ide_patch_apply":
                patch_id = str(result.get("patch_id") or (args.get("patch_id") if isinstance(args, dict) else "") or "")
                if ok:
                    target = self.store.find_change_by_patch(patch_id)
                    files = list(target["files"]) if target else []
                    if not files and isinstance(result.get("files"), list):
                        files = [str(f.get("path") if isinstance(f, dict) else f) for f in result["files"]]
                    if target is None:
                        change = ChangeRef(
                            id=f"change-{patch_id or uuid.uuid4().hex[:8]}",
                            workspace=workspace,
                            session_id=session_id,
                            run_id=run_id,
                            patch_id=patch_id,
                            diff="",
                            files=files,
                            status="applied",
                            created_at=time.time(),
                        )
                        self.store.add_change(change)
                        change_id = change.id
                    else:
                        change_id = target["id"]
                        meta = dict(target["meta"])
                        meta["apply_result"] = {k: v for k, v in result.items() if k not in ("diff", "content")}
                        self.store.update_change(change_id, status="applied", files=files, meta=meta)
                    add_event(
                        "change.applied",
                        name,
                        f"Patch {patch_id[:12] or ''} applied by Tim's MCP Bridge.",
                        {
                            "patch_id": patch_id,
                            "change_id": change_id,
                            "files": files,
                            "result": {k: v for k, v in result.items() if k not in ("diff", "content")},
                        },
                    )
                else:
                    add_event(
                        "change.apply_failed",
                        name,
                        f"Patch apply did not succeed: {(result.get('error') or {}).get('message') if isinstance(result.get('error'), dict) else 'Bridge refused the apply'}.",
                        {"patch_id": patch_id, "error": result.get("error")},
                    )
            elif name == "ide_patch_undo":
                patch_id = str(result.get("patch_id") or (args.get("patch_id") if isinstance(args, dict) else "") or "")
                if ok:
                    target = self.store.find_change_by_patch(patch_id)
                    if target:
                        self.store.update_change(target["id"], status="undone")
                    add_event("change.reverted", name, f"Patch {patch_id[:12]} undone by Tim's MCP Bridge.", {"patch_id": patch_id})
            elif name == "build_run":
                operation = str(result.get("operation") or (args.get("operation") if isinstance(args, dict) else "") or "check")
                outcome = str(result.get("outcome") or ("passed" if ok else "failed"))
                exit_code = result.get("exit_code")
                bridge_run_id = str(result.get("run_id") or uuid.uuid4().hex[:12])
                passed = ok and outcome.lower() in ("passed", "pass", "ok", "success") and (exit_code in (0, None))
                verified = bool(passed and not result.get("error"))
                raw_produced = result.get("artifacts")
                produced: list[Any] = raw_produced if isinstance(raw_produced, list) else []
                artifact_summary = []
                for a in produced:
                    if isinstance(a, dict):
                        artifact_summary.append({k: a.get(k) for k in ("path", "exists", "bytes", "sha256")})
                content_obj = {
                    "operation": operation,
                    "outcome": outcome,
                    "exit_code": exit_code,
                    "passed": passed,
                    "command": (result.get("plan") or {}).get("command") if isinstance(result.get("plan"), dict) else None,
                    "stdout": str(result.get("stdout") or "")[:6000],
                    "stderr": str(result.get("stderr") or "")[:6000],
                    "diagnostics": result.get("diagnostics"),
                    "artifacts": artifact_summary,
                    "sandbox": result.get("sandbox"),
                    "budget": result.get("budget"),
                    "run_id": bridge_run_id,
                }
                content = json.dumps(content_obj, indent=2, ensure_ascii=False)
                self.store.add_artifact(
                    ArtifactRef(
                        id=f"check-{bridge_run_id}-{operation}",
                        workspace=workspace,
                        session_id=session_id,
                        run_id=run_id,
                        kind="check_result",
                        title=f"{operation} check — {outcome}" + (f" (exit {exit_code})" if exit_code is not None else ""),
                        content=content,
                        verified=verified,
                        meta={
                            "operation": operation,
                            "outcome": outcome,
                            "exit_code": exit_code,
                            "bridge_run_id": bridge_run_id,
                            "passed": passed,
                            "verified": verified,
                        },
                    )
                )
                for idx, a in enumerate(produced):
                    if not isinstance(a, dict) or not a.get("path"):
                        continue
                    apath = str(a["path"])
                    resolved = Path(apath)
                    if not resolved.is_absolute():
                        candidates = [Path(scope.project_root or "") / apath, Path(scope.bridge_workspace or "") / apath]
                        for cand in candidates:
                            if cand.exists():
                                resolved = cand
                                break
                    exists = bool(a.get("exists")) and resolved.exists()
                    if not exists:
                        continue
                    self.store.add_artifact(
                        ArtifactRef(
                            id=f"output-{bridge_run_id}-{idx}",
                            workspace=workspace,
                            session_id=session_id,
                            run_id=run_id,
                            kind="build_output",
                            title=f"{operation} output — {apath}",
                            path=str(resolved),
                            verified=True,
                            content="",
                            meta={"operation": operation, "bytes": a.get("bytes"), "sha256": a.get("sha256"), "exists": True},
                        )
                    )
                summary = f"Check '{operation}' {'passed' if passed else 'did not pass'} (outcome {outcome}, exit {exit_code})."
                add_event("check.completed" if passed else "check.failed", name, summary, content_obj)
            elif name in ("ide_read_file",) and result.get("truncated"):
                pass

        if output:
            first = output.splitlines()[0] if output.splitlines() else ""
            label = "Final answer" if status == "completed" else "Partial answer"
            self.store.add_artifact(
                ArtifactRef(
                    id=f"answer-{run_id}",
                    workspace=workspace,
                    session_id=session_id,
                    run_id=run_id,
                    kind="final_answer",
                    title=f"{label} — {_short(first, 64)}",
                    content=output,
                    verified=False,
                    meta={"run_id": run_id, "run_status": status},
                )
            )

    def _extract_memory_proposals(self, workspace: str, session_id: str, run_id: str, output: str) -> None:
        if not output:
            return
        for m in re.finditer(r"<memory-proposal(?:\s+shared=\"(true|false)\")?>(.*?)</memory-proposal>", output, flags=re.S | re.I):
            content = " ".join(m.group(2).split()).strip()
            if not content or len(content) < 4:
                continue
            existing = [e for e in self.store.list_memory(workspace=None) if e.content == content]
            if existing:
                continue
            self.propose_memory(
                workspace,
                content,
                f"Proposed by the agent in run {run_id}.",
                shared=(m.group(1) or "false").lower() == "true",
                source=session_id,
            )
