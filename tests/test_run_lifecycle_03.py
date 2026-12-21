from __future__ import annotations

import json
import os
import types

import pytest

from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest, ReadGrant, ServiceCheck
from agent_desk.hermes import HermesError, HermesStreamLost, HermesTransportError, detect_hermes_capabilities
from agent_desk.supervisor import RunSupervisor


def _wrapped(name: str, result: dict) -> str:
    return f'<untrusted_tool_result source="mcp__tim_bridge__{name}">{json.dumps({"result": json.dumps(result)})}</untrusted_tool_result>'


def _tool_call(call_id: str, name: str, args: dict) -> dict:
    return {
        "id": call_id,
        "function": {
            "name": "tool_call",
            "arguments": json.dumps({"calls": [{"name": f"mcp__tim_bridge__{name}", "arguments": args}]}),
        },
    }


def _ready_check() -> ServiceCheck:
    return ServiceCheck(service="hermes", label="Hermes", ok=True, state="live", detail="ok")


def test_start_run_http_rejection_vs_transport_drop_with_idempotent_replay(desk, monkeypatch):
    monkeypatch.setattr(desk, "ensure_ready", lambda ws, **kw: _ready_check())
    conv = desk.new_conversation(PERSONAL, "Test submit")

    # 1. Explicit HTTP rejection -> failed with outcome_known=1.
    class RejectClient:
        def session_messages(self, sid):
            return []

        def patch_session(self, sid, title):
            return {}

        def submit_run(self, **kwargs):
            raise HermesError("Bad model", status=400, code="BAD_MODEL")

    desk.client = lambda ws: RejectClient()  # type: ignore[method-assign]
    rejected = desk.start_run(PERSONAL, conv.session_id, "Hello")
    assert rejected["status"] == "failed" and rejected["outcome_known"] == 1
    assert "Bad model" in rejected["error"]

    # 2. Dropped response -> acceptance_unknown -> idempotent replay with exact same key!
    conv2 = desk.new_conversation(PERSONAL, "Replay")
    seen_keys: list[str] = []

    class DropThenReplayClient:
        def __init__(self):
            self.calls = 0

        def capabilities(self):
            return {
                "features": {
                    "run_submission": True,
                    "run_events_sse": True,
                    "run_status": True,
                    "run_stop": True,
                    "run_approval_response": True,
                    "runs_idempotency": {"supported": True, "durable": True},
                }
            }

        def list_jobs(self):
            return []

        def session_messages(self, sid):
            return []

        def patch_session(self, sid, title):
            return {}

        def submit_run(self, **kwargs):
            self.calls += 1
            seen_keys.append(kwargs["idempotency_key"])
            if self.calls == 1:
                raise HermesTransportError("connection reset mid-response")
            return {"run_id": "remote-replayed-1", "execution_generation": 1}

        def get_run(self, run_id):
            return {"run_id": run_id, "status": "running", "pending_controls": []}

        def stream_run(self, run_id, *, last_seq=None):
            yield {"event": "message.delta", "seq": 1, "delta": "Hi"}
            yield {"event": "run.completed", "seq": 2, "output": "Replayed answer"}

    fake = DropThenReplayClient()
    desk.client = lambda ws: fake  # type: ignore[method-assign]
    final = desk.start_run(PERSONAL, conv2.session_id, "Do work")
    assert len(seen_keys) == 2 and seen_keys[0] == seen_keys[1]
    assert final["remote_run_id"] == "remote-replayed-1"
    assert final["status"] == "completed" and final["output"] == "Replayed answer"
    assert final["ttfo_ms"] is not None
    assert desk.store.get_run_owner(PERSONAL) is None
    ev_kinds = [e["kind"] for e in desk.store.list_events(final["id"])]
    assert "submitted" in ev_kinds and "acceptance_unknown" in ev_kinds and "reattached" in ev_kinds and "finished" in ev_kinds


def test_uncertain_submission_without_idempotency_never_resubmits(desk, monkeypatch):
    monkeypatch.setattr(desk, "ensure_ready", lambda ws, **kw: _ready_check())
    conv = desk.new_conversation(PERSONAL, "No idem")
    submit_calls = []

    class NoIdemClient:
        def __init__(self):
            self.submitted = False

        def capabilities(self):
            return {"features": {"run_submission": True, "runs_idempotency": {"supported": False}}}

        def list_jobs(self):
            return []

        def session_messages(self, sid):
            return [{"role": "user", "content": "Run once only"}] if self.submitted else []

        def patch_session(self, sid, title):
            return {}

        def submit_run(self, **kwargs):
            self.submitted = True
            submit_calls.append(kwargs["idempotency_key"])
            raise HermesTransportError("timed out after sending")

    fake = NoIdemClient()
    desk.client = lambda ws: fake  # type: ignore[method-assign]
    run = desk.start_run(PERSONAL, conv.session_id, "Run once only")
    assert len(submit_calls) == 1
    assert run["status"] == "acceptance_unknown" and run["outcome_known"] == 0
    assert "does not advertise runs_idempotency" in run["error"]
    assert "matching user prompt" in run["error"]


def test_sse_replay_deduplicates_events_and_handles_truncated_buffer(desk):
    conv = desk.new_conversation(PERSONAL, "Replay SSE")
    local_id = "deskrun-replay1"
    desk.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=PERSONAL,
        submission_key="k1",
        status="running",
        requested_model="m",
        requested_provider="borg",
        mode="personal",
        scope_snapshot={"workspace": PERSONAL, "mode": "personal", "port": 8650},
    )
    desk.store.update_run(local_id, remote_run_id="rem-1", last_event_seq=2)
    seen_last_seq: list[int | None] = []
    polled = []

    class ReplayClient:
        def get_run(self, run_id):
            polled.append(run_id)
            return {"run_id": run_id, "status": "waiting_for_approval", "execution_generation": 3, "pending_controls": []}

        def stream_run(self, run_id, *, last_seq=None):
            seen_last_seq.append(last_seq)
            yield {"event": "replay.truncated", "seq": 3}
            yield {"event": "tool.started", "seq": 4, "tool": "todo", "tool_call_id": "c1"}
            yield {"event": "tool.started", "seq": 4, "tool": "todo", "tool_call_id": "c1"}
            yield {"event": "run.completed", "seq": 5, "output": "Done"}

    desk.client = lambda ws: ReplayClient()  # type: ignore[method-assign]
    result = desk.attach_run(local_id)
    assert seen_last_seq == [2]
    assert polled  # replay.truncated triggered get_run reconciliation
    assert result["status"] == "completed" and result["last_event_seq"] == 5
    seq4_events = [e for e in desk.store.list_events(local_id) if e["seq"] == 4]
    assert len(seq4_events) == 1
    assert len([m for m in desk.messages(conv.session_id) if m["role"] == "assistant"]) == 1


def test_stream_drop_transitions_to_reconnecting_then_settles_without_cancelling(desk):
    conv = desk.new_conversation(PERSONAL, "Drop SSE")
    local_id = "deskrun-drop1"
    desk.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=PERSONAL,
        submission_key="k2",
        status="running",
        requested_model="m",
        requested_provider="borg",
        mode="personal",
        scope_snapshot={"workspace": PERSONAL, "mode": "personal", "port": 8650},
    )
    desk.store.update_run(local_id, remote_run_id="rem-drop")

    class DropClient:
        def get_run(self, run_id):
            return {"run_id": run_id, "status": "completed", "output": "Recovered from poll"}

        def stream_run(self, run_id, *, last_seq=None):
            raise HermesStreamLost("socket closed")

    desk.client = lambda ws: DropClient()  # type: ignore[method-assign]
    final = desk._follow_run(local_id)
    assert final["status"] == "completed" and final["output"] == "Recovered from poll"
    kinds = [e["kind"] for e in desk.store.list_events(local_id)]
    assert "reconnecting" in kinds and "cancelled" not in kinds


def test_recovery_preserves_live_approval_and_invalidates_stale_generation(desk):
    conv = desk.new_conversation(CODING, "Recover approvals")
    local_id = "deskrun-apprec"
    desk.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="k3",
        status="waiting_for_approval",
        requested_model="m",
        requested_provider="borg",
        mode="build",
        scope_snapshot={"workspace": CODING, "mode": "build", "port": 8651},
    )
    desk.store.update_run(local_id, remote_run_id="rem-apprec", execution_generation=2)
    desk.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:p-live",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="p-live",
            tool="ide_patch_apply",
            execution_generation=2,
        )
    )
    desk.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:p-stale",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="p-stale",
            tool="ide_patch_apply",
            execution_generation=1,
        )
    )

    class RecoverClient:
        def get_run(self, run_id):
            return {
                "run_id": run_id,
                "status": "waiting_for_approval",
                "execution_generation": 2,
                "pending_controls": [
                    {"kind": "approval", "prompt_id": "p-live", "tool": "ide_patch_apply", "execution_generation": 2},
                    {"kind": "approval", "prompt_id": "p-stale", "tool": "ide_patch_apply", "execution_generation": 2},
                    {"kind": "approval", "prompt_id": "p-new", "tool": "build_run", "execution_generation": 2},
                ],
            }

        def session_messages(self, sid):
            return []

    desk.client = lambda ws: RecoverClient()  # type: ignore[method-assign]
    recovered = desk.recover_interrupted_runs()
    assert len(recovered) == 1 and recovered[0]["reattachable"] is True
    assert recovered[0]["status"] == "waiting_for_approval"
    assert desk.store.get_approval(f"{local_id}:p-live").status == "pending"
    stale = desk.store.get_approval(f"{local_id}:p-stale")
    assert stale.status == "stale" and stale.decision_state == "stale" and stale.execution_state == "stale_rejected"
    assert desk.store.get_approval(f"{local_id}:p-new").status == "pending"


def test_decide_approval_security_guards_and_four_stages(desk):
    conv = desk.new_conversation(CODING, "Guards")
    local_id = "deskrun-guard"
    desk.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="kg",
        status="waiting_for_approval",
        requested_model="m",
        requested_provider="borg",
        mode="build",
    )
    desk.store.update_run(local_id, remote_run_id="rem-guard")

    # 1. Refuses session/always on write and check tools.
    for tool in ("ide_patch_apply", "build_run"):
        aid = f"{local_id}:{tool}"
        desk.store.create_approval(
            ApprovalRequest(
                id=aid,
                run_id=local_id,
                session_id=conv.session_id,
                workspace=CODING,
                request_id=f"req-{tool}",
                tool=tool,
                choices=["once", "session", "always", "deny"],
                execution_generation=1,
            )
        )
        for bad_choice in ("session", "always"):
            with pytest.raises(HermesError) as exc:
                desk.decide_approval(aid, bad_choice)
            assert exc.value.code == "broad_grant_forbidden"

    # 2. Refuses missing request_id instead of guessing.
    desk.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:noreq",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="",
            tool="ide_read_file",
            execution_generation=1,
        )
    )
    with pytest.raises(HermesError) as exc:
        desk.decide_approval(f"{local_id}:noreq", "once")
    assert exc.value.code == "missing_request_id"

    # 3. Rejects stale generation without calling respond_approval.
    desk.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:stale",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="req-stale",
            tool="ide_patch_apply",
            execution_generation=1,
        )
    )
    sent = []

    class GenClient:
        def get_run(self, run_id):
            return {
                "pending_controls": [{"kind": "approval", "prompt_id": "req-stale", "execution_generation": 2}],
                "execution_generation": 2,
            }

        def respond_approval(self, run_id, choice, **kwargs):
            sent.append((run_id, choice, kwargs))
            return {"ok": True}

    desk.client = lambda ws: GenClient()  # type: ignore[method-assign]
    with pytest.raises(HermesError) as exc:
        desk.decide_approval(f"{local_id}:stale", "once")
    assert exc.value.code == "stale_generation" and sent == []
    assert desk.store.get_approval(f"{local_id}:stale").status == "stale"

    # 4. Records Stage 2 (decision) and Stage 3 (ack) separately while leaving Stage 4 not_run.
    desk.store.create_approval(
        ApprovalRequest(
            id=f"{local_id}:ok",
            run_id=local_id,
            session_id=conv.session_id,
            workspace=CODING,
            request_id="req-ok",
            tool="ide_patch_apply",
            execution_generation=2,
        )
    )

    class OkClient:
        def get_run(self, run_id):
            return {
                "pending_controls": [{"kind": "approval", "prompt_id": "req-ok", "execution_generation": 2}],
                "execution_generation": 2,
            }

        def respond_approval(self, run_id, choice, **kwargs):
            return {"accepted": True}

    desk.client = lambda ws: OkClient()  # type: ignore[method-assign]
    approved = desk.decide_approval(f"{local_id}:ok", "once")
    assert approved.decision_state == "approved"
    assert approved.ack_state == "acknowledged" and approved.ack_at is not None
    assert approved.execution_state == "not_run"
    assert any(e["kind"] == "approval_acknowledged" for e in desk.store.list_events(local_id))


def test_run_supervisor_ownership_and_approval_policy(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Sup")
    local_id = "deskrun-sup"
    desk.store.create_run_intent(
        run_id=local_id,
        conversation_id=conv.session_id,
        workspace=CODING,
        submission_key="ks",
        status="running",
        requested_model="m",
        requested_provider="borg",
        mode="build",
    )
    # Existing live owner blocks second supervisor.
    assert desk.store.acquire_run_owner(CODING, local_id, "other-token", os.getpid()) is True
    sup = RunSupervisor(desk)
    blocked = sup.run_once(CODING, local_id)
    assert blocked == {"ok": False, "reason": "workspace_already_owned", "workspace": CODING, "run_id": local_id}
    desk.store.release_run_owner(CODING, "other-token")

    # With ownership free: auto-approves only valid read grant, leaves write approval pending!
    decided: list[tuple[str, str]] = []
    monkeypatch.setattr(
        desk,
        "match_read_grant",
        lambda req: (
            ReadGrant("g1", CODING, local_id, conv.session_id, "/p", "/p", ["a.py"], ["ide_read_file"])
            if req.tool == "ide_read_file"
            else None
        ),
    )
    monkeypatch.setattr(desk, "decide_approval", lambda aid, choice, why="": decided.append((aid, choice)))

    def fake_attach(rid, *, approval_precheck=None):
        read_req = ApprovalRequest(id="a-read", run_id=rid, session_id=conv.session_id, workspace=CODING, tool="ide_read_file")
        write_req = ApprovalRequest(id="a-write", run_id=rid, session_id=conv.session_id, workspace=CODING, tool="ide_patch_apply")
        approval_precheck(read_req)
        approval_precheck(write_req)
        return {"id": rid, "status": "waiting_for_approval"}

    monkeypatch.setattr(desk, "attach_run", fake_attach)
    outcome = sup.run_once(CODING, local_id)
    assert outcome["ok"] is True and outcome["status"] == "waiting_for_approval"
    assert decided == [("a-read", "once")]
    assert desk.store.get_run_owner(CODING) is None
    assert not (desk.paths.supervisor_dir / f"{CODING}.pid").exists()


def test_gateway_skips_restart_during_active_run_and_stop_all_keeps_workspace(desk, monkeypatch):
    mgr = desk.gateways
    scope = desk.scope(PERSONAL)
    mgr.active_run_checker = lambda ws: ws == PERSONAL
    live = ServiceCheck(service="hermes", label="Hermes", ok=True, state="live", detail="ok")
    monkeypatch.setattr(mgr, "_live", lambda ws: live)
    monkeypatch.setattr(mgr, "_start", lambda *a, **kw: pytest.fail("must not restart live gateway during active run"))
    monkeypatch.setattr(mgr, "stop", lambda ws: stopped.append(ws))
    stopped: list[str] = []

    res = mgr.ensure(scope, force_restart=True)
    assert res.ok and res.data.get("kept_alive_for_active_run") is True
    assert "not restarted" in res.detail

    mgr.procs = {PERSONAL: object(), CODING: object()}  # type: ignore[dict-item]
    mgr.stop_all(keep_workspaces={PERSONAL})
    assert stopped == [CODING]


def test_gateway_build_config_respects_worktree_and_missing_sandbox(desk):
    profile = desk.demo_project()
    desk.set_mode(CODING, "build")
    desk.set_enabled_checks(CODING, ["test"])
    scope = desk.scope(CODING)
    scope.worktree_root = profile.root
    scope.sandbox_available = False
    cfg = desk.gateways.build_config(scope)
    bridge = cfg["mcp_servers"]["tim-bridge"]
    assert cfg["terminal"]["cwd"] == profile.root
    assert bridge["env"]["BRIDGE_WORKSPACE"] == profile.root
    assert bridge["env"]["BRIDGE_SANDBOX"] == "bwrap"
    assert bridge["env"]["BRIDGE_ALLOWED_OPERATIONS"] == ""
    assert "build_run" not in bridge["tools"]["include"]
    for key in ("OPENAI_API_KEY", "BORG_GATEWAY_KEY", "API_SERVER_KEY", "LM_API_KEY"):
        assert key not in bridge["env"]


def test_extract_live_preview_idempotent_post_process_and_out_of_date_checks(desk):
    profile = desk.demo_project()
    desk.set_mode(CODING, "build")
    scope = desk.scope(CODING)
    conv = desk.new_conversation(CODING, "Extract")
    session = [
        {"role": "user", "content": "Fix"},
        {"role": "assistant", "content": "", "tool_calls": [_tool_call("c1", "build_run", {"operation": "test"})]},
        {
            "role": "tool",
            "tool_call_id": "c1",
            "content": _wrapped(
                "build_run",
                {"ok": True, "operation": "test", "outcome": "passed", "exit_code": 0, "run_id": "br-1", "duration_ms": 42.5},
            ),
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [_tool_call("c2", "ide_patch_preview", {"changes": [{"path": "src/habit.js"}]})],
        },
        {
            "role": "tool",
            "tool_call_id": "c2",
            "content": _wrapped(
                "ide_patch_preview",
                {
                    "ok": True,
                    "patch_id": "patch-xyz",
                    "unified_diff": "--- a/src/habit.js\n+++ b/src/habit.js\n-a\n+b",
                    "files": [{"path": "src/habit.js", "base_sha256": "abc123"}],
                },
            ),
        },
        {"role": "assistant", "content": "", "tool_calls": [_tool_call("c3", "ide_patch_apply", {"patch_id": "patch-xyz"})]},
        {
            "role": "tool",
            "tool_call_id": "c3",
            "content": _wrapped("ide_patch_apply", {"ok": True, "patch_id": "patch-xyz", "files": [{"path": "src/habit.js"}]}),
        },
        {"role": "assistant", "content": "", "tool_calls": [_tool_call("c4", "build_run", {"operation": "test"})]},
        {
            "role": "tool",
            "tool_call_id": "c4",
            "content": _wrapped(
                "build_run",
                {"ok": True, "operation": "test", "outcome": "passed", "exit_code": 0, "run_id": "br-2", "duration": 0.25},
            ),
        },
    ]
    desk.store.create_run("run-ext", conv.session_id, CODING, "running", "m", "borg", "build", profile.root)
    desk.client = lambda ws: types.SimpleNamespace(session_messages=lambda sid: session)  # type: ignore[method-assign]

    preview = desk.extract_live_preview(scope, conv.session_id, "run-ext", 0, patch_id="patch-xyz")
    assert preview is not None and preview["patch_id"] == "patch-xyz"
    assert preview["meta"]["expected_base_hashes"] == {"src/habit.js": "abc123"}
    assert preview["meta"]["patch_diff_hash"]

    desk._post_process_run(scope, conv.session_id, "run-ext", 0, "All done", "completed")
    ev_count_1 = len(desk.store.list_events("run-ext"))
    desk._post_process_run(scope, conv.session_id, "run-ext", 0, "All done", "completed")
    ev_count_2 = len(desk.store.list_events("run-ext"))
    assert ev_count_1 == ev_count_2

    arts = {a["id"]: a for a in desk.artifacts(CODING, conv.session_id)}
    assert arts["check-br-1-test"]["verified"] is False
    assert arts["check-br-1-test"]["meta"]["out_of_date"] is True
    assert arts["check-br-1-test"]["meta"]["source"] == "real"
    assert arts["check-br-1-test"]["meta"]["duration_ms"] == 42.5
    assert arts["check-br-2-test"]["verified"] is True
    assert arts["check-br-2-test"]["meta"]["out_of_date"] is False
    assert arts["check-br-2-test"]["meta"]["duration_ms"] == 250.0


def test_detect_hermes_capabilities_matrix_missing_jobs():
    class CapClient:
        def capabilities(self):
            return {
                "features": {
                    "run_submission": True,
                    "run_events_sse": True,
                    "run_status": True,
                    "run_stop": False,
                    "run_approval_response": False,
                }
            }

        def list_jobs(self):
            raise HermesError("no jobs", status=404)

    caps = detect_hermes_capabilities(CapClient())  # type: ignore[arg-type]
    assert caps.jobs_api is False
    assert caps.can_keep_running_without_ui is False
    assert caps.runs_idempotency is False
    assert any("Jobs API" in lim for lim in caps.limitations)
    assert any("cannot be controlled remotely" in lim for lim in caps.limitations)
