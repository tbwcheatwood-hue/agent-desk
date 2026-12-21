from __future__ import annotations

from agent_desk.contracts import CODING, ApprovalRequest


class FakeClient:
    def __init__(self, state=None, error=None, messages=None):
        self.state = state
        self.error = error
        self.messages = messages or []

    def get_run(self, run_id):
        if self.error is not None:
            raise self.error
        return self.state

    def session_messages(self, session_id):
        return self.messages


def test_recover_unknown_run_denies_approvals_and_returns_retry_text(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Interrupted")
    desk.store.create_run("run-live", conv.session_id, CODING, "running", "qwen", "borg", "build", "/tmp/project")
    desk.store.add_message(conv.session_id, "user", "Fix the bug", "run-live")
    desk.store.create_approval(
        ApprovalRequest(id="a1", run_id="run-live", session_id=conv.session_id, workspace=CODING, tool="ide_patch_apply")
    )
    desk.client = lambda ws: FakeClient(error=ConnectionRefusedError("offline"))  # type: ignore[method-assign]

    recovered = desk.recover_interrupted_runs()
    assert len(recovered) == 1
    entry = recovered[0]
    assert entry["id"] == "run-live" and entry["session_id"] == conv.session_id and entry["workspace"] == CODING
    assert entry["status"] == "outcome_unknown" and entry["previous_status"] == "running"
    assert entry["reattachable"] is False
    assert entry["retry_text"] == "Fix the bug"
    assert "stopped before Hermes reported a final status" in entry["error"]

    run = desk.store.get_run("run-live")
    assert run["status"] == "outcome_unknown" and run["outcome_known"] == 0 and run["ended_at"] is not None
    approval = desk.store.get_approval("a1")
    assert approval.status == "denied" and approval.decision == "deny" and approval.decided_at is not None
    assert "restart" in approval.error
    events = desk.store.list_events("run-live")
    assert events[-1]["kind"] == "outcome_unknown" and events[-1]["data"]["recovered"] is True
    assert events[-1]["data"]["denied_approvals"] == 1
    assistant = [m for m in desk.messages(conv.session_id) if m["role"] == "assistant"]
    assert len(assistant) == 1 and assistant[0]["meta"]["recovered"] is True
    assert "outcome is unknown" in assistant[0]["content"]
    assert desk.recover_interrupted_runs() == []


def test_recover_maps_terminal_remote_status_and_keeps_output(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Finished while closed")
    desk.store.create_run("run-done", conv.session_id, CODING, "running", "qwen", "borg", "ask")
    desk.store.add_message(conv.session_id, "user", "Summarize", "run-done")
    desk.client = lambda ws: FakeClient(  # type: ignore[method-assign]
        state={"status": "completed", "output": "Finished text", "runtime": {"model": "qwen", "worker": "w1"}}
    )

    recovered = desk.recover_interrupted_runs()
    assert recovered[0]["status"] == "completed" and recovered[0]["reattachable"] is False
    run = desk.store.get_run("run-done")
    assert run["status"] == "completed" and run["outcome_known"] == 1 and run["output"] == "Finished text"
    assert run["served_model"] == "qwen" and run["worker"] == "w1"
    assistant = [m for m in desk.messages(conv.session_id) if m["role"] == "assistant"]
    assert assistant[0]["content"] == "Finished text" and assistant[0]["meta"]["status"] == "completed"
    assert desk.recover_interrupted_runs() == []


def test_recover_failed_remote_status_and_reattachable_running_run(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Failed remote")
    desk.store.create_run("run-fail", conv.session_id, CODING, "running", "qwen", "borg", "ask")
    desk.client = lambda ws: FakeClient(state={"status": "failed", "error": "model crashed"})  # type: ignore[method-assign]
    entry = desk.recover_interrupted_runs()[0]
    assert entry["status"] == "failed" and entry["reattachable"] is False and "model crashed" in entry["error"]
    assert desk.store.get_run("run-fail")["error"] == "model crashed"

    conv2 = desk.new_conversation(CODING, "Still running remote")
    desk.store.create_run("run-still", conv2.session_id, CODING, "running", "qwen", "borg", "ask")
    desk.client = lambda ws: FakeClient(state={"status": "running"})  # type: ignore[method-assign]
    entry2 = desk.recover_interrupted_runs()[0]
    assert entry2["status"] == "reconnecting" and entry2["reattachable"] is True
    assert entry2["remote_run_id"] == "run-still"


def test_recover_local_run_and_existing_assistant_message_not_duplicated(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Local only")
    desk.store.create_run("local-abc", conv.session_id, CODING, "running", "qwen", "borg", "ask")
    desk.store.add_message(conv.session_id, "assistant", "existing", "local-abc")
    called = []

    def fail_client(ws):
        called.append(ws)
        raise AssertionError("local run must not call Hermes")

    desk.client = fail_client  # type: ignore[method-assign]
    entry = desk.recover_interrupted_runs()[0]
    assert entry["status"] == "outcome_unknown" and called == []
    assistant = [m for m in desk.messages(conv.session_id) if m["role"] == "assistant"]
    assert [m["content"] for m in assistant] == ["existing"]
