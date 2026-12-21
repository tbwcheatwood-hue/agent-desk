from __future__ import annotations

import stat
import time

import httpx
import pytest

from agent_desk import providers, release_notes, updates
from agent_desk.contracts import CODING, PERSONAL, ApprovalRequest, ArtifactRef


class FakeResp:
    def __init__(self, status=200, payload=None, *, bad_json=False):
        self.status_code = status
        self._payload = payload
        self._bad = bad_json

    def json(self):
        if self._bad or self._payload is None:
            raise ValueError("bad json")
        return self._payload


class FakeHTTP:
    responses: list = []
    calls: list = []
    init_kwargs: list = []

    def __init__(self, **kwargs):
        FakeHTTP.init_kwargs.append(kwargs)
        self.headers = kwargs.get("headers")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        FakeHTTP.calls.append({"method": "GET", "url": url, "headers": dict(self.headers or {})})
        item = FakeHTTP.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, json=None):
        FakeHTTP.calls.append({"method": "POST", "url": url, "body": json, "headers": dict(self.headers or {})})
        item = FakeHTTP.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake_http(monkeypatch):
    FakeHTTP.responses = []
    FakeHTTP.calls = []
    FakeHTTP.init_kwargs = []
    monkeypatch.setattr(providers.httpx, "Client", FakeHTTP)
    monkeypatch.setattr(updates.httpx, "Client", FakeHTTP)
    return FakeHTTP


def test_version_key_and_is_newer():
    assert updates.version_key("v0.2.0") == (0, 2, 0)
    assert updates.version_key("0.10.0-beta") == (0, 10, 0)
    assert updates.version_key("") == (0,)
    assert updates.is_newer("v0.3.0", "0.2.0") is True
    assert updates.is_newer("0.2.0", "0.2.0") is False
    assert updates.is_newer("0.2", "0.2.0") is False
    assert updates.is_newer("0.1.9", "0.2.0") is False
    assert updates.is_newer("1.0", "0.9.9") is True


def test_check_latest_release_success_and_truncation(fake_http):
    body = "release notes " * 500
    fake_http.responses = [
        FakeResp(200, {"tag_name": "v0.3.0", "name": "Agent Desk 0.3.0", "html_url": "https://example/release", "body": body})
    ]
    result = updates.check_latest_release("0.2.0")
    assert result["ok"] is True and result["latest"] == "0.3.0" and result["update_available"] is True
    assert result["url"] == "https://example/release" and result["name"] == "Agent Desk 0.3.0"
    assert len(result["notes"]) == 4000 and result["current"] == "0.2.0" and result["error"] == ""
    assert result["checked_at"] > 0
    call = fake_http.calls[0]
    assert call["url"] == "https://api.github.com/repos/tbwcheatwood-hue/agent-desk/releases/latest"
    assert "agent-desk/0.2.0" in call["headers"]["User-Agent"]
    assert fake_http.init_kwargs[0]["follow_redirects"] is True

    fake_http.responses = [FakeResp(200, {"tag_name": "0.2.0", "html_url": "u"})]
    same = updates.check_latest_release("0.2.0")
    assert same["ok"] is True and same["latest"] == "0.2.0" and same["update_available"] is False
    fake_http.responses = [FakeResp(200, {"tag_name": "v0.1.9"})]
    assert updates.check_latest_release("0.2.0")["update_available"] is False


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (FakeResp(404), "No published release"),
        (FakeResp(500), "HTTP 500"),
        (FakeResp(200, bad_json=True), "ValueError"),
        (FakeResp(200, ["not", "dict"]), "unexpected release payload"),
        (FakeResp(200, {"name": "no tag"}), "no version tag"),
        (httpx.ConnectError("offline"), "ConnectError"),
        (httpx.ReadTimeout("slow"), "ReadTimeout"),
    ],
)
def test_check_latest_release_errors_never_raise(fake_http, response, fragment):
    fake_http.responses = [response]
    result = updates.check_latest_release("0.2.0")
    assert result["ok"] is False and result["update_available"] is False and result["latest"] == ""
    assert fragment in result["error"] and result["current"] == "0.2.0"


def test_service_update_check_and_release_notes(desk, monkeypatch):
    assert desk.current_version() == "0.3.0"
    seen = []
    monkeypatch.setattr(
        "agent_desk.services.diagnostics.check_latest_release",
        lambda version: seen.append(version) or {"ok": True, "current": version, "latest": "0.3.0", "update_available": True},
    )
    result = desk.check_for_update()
    assert seen == ["0.3.0"] and result["latest"] == "0.3.0"
    notes = release_notes.notes_for("0.2.0")
    assert "Run recovery" in notes and "approvals" in notes
    assert release_notes.notes_for("v0.2.0") == notes
    assert "No release notes" in release_notes.notes_for("9.9.9")
    assert "0.2.0" in release_notes.RELEASE_NOTES


def test_diagnostics_report_redacts_secrets_and_writes_file(desk, monkeypatch):
    conv = desk.new_conversation(CODING, "Broken run")
    desk.store.create_run("run-bad", conv.session_id, CODING, "failed", "qwen", "borg", "build", "/tmp/proj")
    desk.store.update_run("run-bad", error="boom sk-supersecret123456789", ended_at=time.time())
    desk.store.add_message(conv.session_id, "user", "hi", "run-bad")
    desk.store.create_approval(
        ApprovalRequest(
            id="a-bad", run_id="run-bad", session_id=conv.session_id, workspace=CODING, tool="x", error="Bearer secret-token-value-123"
        )
    )
    desk.store.add_artifact(
        ArtifactRef(id="art1", workspace=CODING, session_id=conv.session_id, run_id="run-bad", kind="check_result", title="test")
    )
    # Diagnostics must not perform provider network calls.
    monkeypatch.setattr(desk.registry, "test_provider", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    report = desk.diagnostics_report()
    assert "# Agent Desk diagnostics" in report
    assert "0.3.0" in report and "### personal" in report and "### coding" in report
    assert "run-bad" in report and "boom" in report and "failed" in report
    assert "sk-supersecret123456789" not in report
    assert "secret-token-value-123" not in report and "<redacted>" in report
    summary = desk.environment_summary(CODING)
    assert "Agent Desk 0.3.0" in summary and "coding" in summary and "provider=borg" in summary
    desk.set_openai_key(PERSONAL, "sk-summarysecret12345", remember=False)
    assert "sk-summarysecret12345" not in desk.environment_summary(PERSONAL)
    path = desk.write_diagnostics(CODING)
    assert path.exists() and path.parent == desk.paths.exports_dir / "diagnostics"
    assert "coding" in path.name and path.read_text(encoding="utf-8").startswith("# Agent Desk diagnostics")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert desk.write_diagnostics().name.startswith("diagnostics-all-")
    with pytest.raises(ValueError):
        desk.diagnostics_report("nope")
    with pytest.raises(ValueError):
        desk.environment_summary("nope")


def model_resp(*ids):
    return FakeResp(200, {"data": [{"id": model_id} for model_id in ids]})


def test_provider_refresh_route_reprobes_models_only(desk, fake_http):
    reg = desk.registry
    fake_http.responses = [model_resp("alpha")]
    first = reg.test_provider("lmstudio", PERSONAL, completion=False)
    assert first.models == ["alpha"] and reg.route(PERSONAL, "lmstudio").models == ["alpha"]
    fake_http.responses = [model_resp("beta", "gamma")]
    refreshed = reg.refresh_route(PERSONAL, "lmstudio")
    assert refreshed.models == ["beta", "gamma"] and refreshed.live is True
    assert reg.route(PERSONAL, "lmstudio").models == ["beta", "gamma"]
    assert [c["method"] for c in fake_http.calls] == ["GET", "GET"]
    fake_http.responses = [model_resp("delta")]
    routed = desk.refresh_provider_route(PERSONAL, "lmstudio")
    assert routed.models == ["delta"] and len(fake_http.calls) == 3
    with pytest.raises(ValueError):
        reg.refresh_route(PERSONAL, "unknown")
