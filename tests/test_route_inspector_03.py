from __future__ import annotations

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")

import httpx
import pytest

from agent_desk import providers
from agent_desk.contracts import CODING, PERSONAL, ProviderRoute
from agent_desk.providers import NOT_REPORTED, LocalOnlyPolicyError, ProviderRegistry


class FakeResp:
    def __init__(self, status=200, payload=None, *, text=None, headers=None, bad_json=False):
        self.status_code = status
        self._payload = payload
        self._bad = bad_json
        self.text = text if text is not None else ("" if payload is None else json.dumps(payload))
        self.headers = httpx.Headers(headers or {})

    def json(self):
        if self._bad or self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeClient:
    responses: list = []
    calls: list = []

    def __init__(self, **kwargs):
        self.headers = kwargs.get("headers")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @classmethod
    def reset(cls):
        cls.responses = []
        cls.calls = []

    def _next(self, kind, url, body=None):
        FakeClient.calls.append({"kind": kind, "url": url, "body": body, "headers": dict(self.headers or {})})
        item = FakeClient.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url):
        return self._next("GET", url)

    def post(self, url, json=None):
        return self._next("POST", url, json)


def model_list(*ids: str, headers: dict | None = None) -> FakeResp:
    return FakeResp(200, {"data": [{"id": model_id} for model_id in ids]}, headers=headers)


def completion(content: str = "OK", model: str | None = "served-model", headers: dict | None = None) -> FakeResp:
    payload: dict = {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 3}}
    if model is not None:
        payload["model"] = model
    return FakeResp(200, payload, headers=headers)


@pytest.fixture
def reg(desk, tmp_path, monkeypatch):
    for var in ("BORG_GATEWAY_KEY", "OPENAI_API_KEY", "LM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    FakeClient.reset()
    monkeypatch.setattr(providers.httpx, "Client", FakeClient)
    desk.settings.set("lm_swarm_config", str(tmp_path / "missing-swarm.toml"))
    registry = ProviderRegistry(desk.paths, desk.settings)
    yield registry
    FakeClient.reset()


@pytest.mark.parametrize("status", [401, 403])
def test_unauthorized_marks_endpoint_reachable_only(reg, monkeypatch, status):
    monkeypatch.setenv("BORG_GATEWAY_KEY", "sk-secretkeyvalue123456")
    FakeClient.responses = [FakeResp(status, {"error": {"message": "bad key sk-secretkeyvalue123456"}})]
    route = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
    assert route.endpoint_reachable is True
    assert route.model_listed is False
    assert route.completion_verified is False
    assert route.completion_ok is False
    assert route.live is False
    assert route.ttfo_ms is None
    assert "sk-secretkeyvalue123456" not in route.detail
    assert "sk-secretkeyvalue123456" not in route.error
    assert len(FakeClient.calls) == 1  # No completion dispatched.


def test_timeouts_on_models_and_completion(reg):
    FakeClient.responses = [httpx.ReadTimeout("models timed out")]
    r_models = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
    assert r_models.endpoint_reachable is False
    assert r_models.model_listed is False
    assert r_models.completion_verified is False
    assert r_models.ttfo_ms is None

    FakeClient.responses = [model_list("alpha"), httpx.ReadTimeout("completion timed out")]
    r_comp = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
    assert r_comp.endpoint_reachable is True
    assert r_comp.model_listed is True
    assert r_comp.live is True
    assert r_comp.completion_verified is False
    assert r_comp.completion_ok is False
    assert r_comp.ttfo_ms is None
    assert "timed out" in r_comp.detail


def test_unavailable_requested_model_refuses_completion(reg):
    FakeClient.responses = [model_list("alpha", "beta")]
    route = reg.test_provider("lmstudio", PERSONAL, model="missing-model", completion=True)
    assert route.endpoint_reachable is True
    assert route.model_listed is False
    assert route.live is False
    assert route.completion_verified is False
    assert route.completion_ok is False
    assert route.requested_model == "missing-model"
    assert route.ttfo_ms is None
    assert "missing-model" in route.detail and "not listed" in route.detail
    assert len(FakeClient.calls) == 1
    assert FakeClient.calls[0]["kind"] == "GET"


def test_unexpected_served_model_flags_mismatch(reg):
    FakeClient.responses = [model_list("alpha"), completion("OK", model="different-model", headers={"x-borg-worker": "node-2"})]
    route = reg.test_provider("lmstudio", PERSONAL, model="alpha", completion=True)
    assert route.endpoint_reachable is True
    assert route.model_listed is True
    assert route.completion_verified is True
    assert route.requested_model == "alpha"
    assert route.served_model == "different-model"
    assert route.model_mismatch is True
    assert route.worker == "x-borg-worker: node-2"
    assert route.ttfo_ms is not None and route.ttfo_ms >= 0
    assert "Unexpected served model" in route.detail
    assert "requested alpha, got different-model" in route.detail


def test_missing_model_and_worker_report_not_reported_never_fabricated(reg):
    FakeClient.responses = [model_list("alpha"), completion("OK", model=None, headers={})]
    route = reg.test_provider("ollama", PERSONAL, model="alpha", completion=True)
    assert route.completion_verified is True
    assert route.served_model == NOT_REPORTED
    assert route.worker == NOT_REPORTED
    assert route.model_mismatch is False
    assert route.ttfo_ms is not None and route.ttfo_ms >= 0

    FakeClient.responses = [completion("hi", model="", headers={})]
    res = reg.chat(PERSONAL, "ollama", "alpha", [{"role": "user", "content": "hi"}])
    assert res["served_model"] == NOT_REPORTED
    assert res["worker"] == NOT_REPORTED
    assert res["model_mismatch"] is False
    assert res["ttfo_ms"] == res["latency_ms"]


def test_strict_local_only_blocks_openai_and_unverified_borg_without_fallback(reg, desk, tmp_path):
    desk.settings.set_local_only(PERSONAL, True)
    reg.set_openai_key(PERSONAL, "sk-testkeyvalue987654", remember=False)

    # OpenAI blocked before any HTTP call in both chat() and test_provider(completion=True).
    with pytest.raises(LocalOnlyPolicyError, match="No fallback provider was called"):
        reg.chat(PERSONAL, "openai", "gpt-4o-mini", [{"role": "user", "content": "hi"}])
    assert FakeClient.calls == []

    route_openai = reg.test_provider("openai", PERSONAL, model="gpt-4o-mini", completion=True)
    assert route_openai.completion_verified is False
    assert route_openai.locality_status == "remote_cloud"
    assert route_openai.locality_verified is False
    assert "Strict Local-only policy blocked" in route_openai.error
    assert FakeClient.calls == []

    # Borg missing config -> blocked.
    with pytest.raises(LocalOnlyPolicyError):
        reg.chat(PERSONAL, "borg", "alpha", [{"role": "user", "content": "hi"}])
    route_borg = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
    assert route_borg.completion_verified is False
    assert route_borg.locality_status == "unverified"
    assert FakeClient.calls == []

    # Setup _provider_check reports blocked_local_only.
    desk.settings.set_selection(PERSONAL, "openai", "gpt-4o-mini")
    desk.registry = reg
    _, check = desk._provider_check(PERSONAL, completion=True)
    assert check.ok is False
    assert check.state == "blocked_local_only"
    assert "sk-testkeyvalue987654" not in check.detail

    # Each discovery escape hatch keeps Borg unverified.
    for idx, toml_body in enumerate(
        (
            "[discovery]\nenabled = true\nmanual_peers = []\ntailscale_enabled = false\nallow_non_private = false\n",
            '[discovery]\nenabled = false\nmanual_peers = ["10.0.0.2:8080"]\ntailscale_enabled = false\nallow_non_private = false\n',
            "[discovery]\nenabled = false\nmanual_peers = []\ntailscale_enabled = true\nallow_non_private = false\n",
            "[discovery]\nenabled = false\nmanual_peers = []\ntailscale_enabled = false\nallow_non_private = true\n",
            "[discovery]\nenabled = false\nmanual_peers = []\n",  # Missing explicit flags fails closed.
        )
    ):
        cfg = tmp_path / f"swarm-{idx}.toml"
        cfg.write_text(toml_body, encoding="utf-8")
        desk.settings.set("lm_swarm_config", str(cfg))
        with pytest.raises(LocalOnlyPolicyError):
            reg.enforce_local_only(PERSONAL, "borg")

    # Service facade delegates enforce_local_only.
    with pytest.raises(LocalOnlyPolicyError):
        desk.enforce_local_only(PERSONAL, "borg")
    assert FakeClient.calls == []


def test_strict_local_only_allows_loopback_and_verified_borg_and_rejects_remote_header(reg, desk, tmp_path):
    desk.settings.set_local_only(CODING, True)

    # Direct loopback LM Studio and Ollama are allowed.
    FakeClient.responses = [model_list("alpha"), completion("OK", model="alpha")]
    lm = reg.test_provider("lmstudio", CODING, model="alpha", completion=True)
    assert lm.completion_verified is True and lm.locality_status == "local_verified" and lm.locality_verified is True

    FakeClient.responses = [model_list("llama3"), completion("OK", model="llama3")]
    ol = reg.test_provider("ollama", CODING, model="llama3", completion=True)
    assert ol.completion_verified is True and ol.locality_status == "local_verified" and ol.locality_verified is True

    # Non-loopback LM Studio/Ollama evaluate as unverified.
    remote_lm = ProviderRoute(id="lmstudio", label="LM Studio", kind="local", base_url="http://192.168.1.9:1234/v1")
    status, verified, _ = reg.evaluate_locality(CODING, "lmstudio", remote_lm)
    assert status == "unverified" and verified is False

    # Trusted local Borg config disables all four non-local discovery options.
    safe_cfg = tmp_path / "safe-swarm.toml"
    safe_cfg.write_text(
        "[discovery]\nenabled = false\nmanual_peers = []\ntailscale_enabled = false\nallow_non_private = false\n",
        encoding="utf-8",
    )
    desk.settings.set("lm_swarm_config", str(safe_cfg))
    FakeClient.responses = [model_list("qwen"), completion("OK", model="qwen")]
    borg_cfg = reg.test_provider("borg", CODING, model="qwen", completion=True)
    assert borg_cfg.completion_verified is True and borg_cfg.locality_status == "local_verified"
    assert "safe-swarm.toml" in borg_cfg.locality_detail

    # If Borg reports x-borg-locality: remote, override config and block subsequent calls.
    FakeClient.responses = [model_list("qwen", headers={"x-borg-locality": "remote"})]
    borg_remote = reg.test_provider("borg", CODING, model="qwen", completion=True)
    assert borg_remote.endpoint_reachable is True
    assert borg_remote.completion_verified is False
    assert borg_remote.locality_status == "remote_cloud"
    assert borg_remote.locality_verified is False
    assert len(FakeClient.calls) == 7  # 2 lm + 2 ol + 2 borg_cfg + 1 GET borg_remote (no POST).
    with pytest.raises(LocalOnlyPolicyError):
        reg.chat(CODING, "borg", "qwen", [{"role": "user", "content": "secret"}])

    # With missing config, read-only /models probe returning x-borg-locality: local unlocks completion.
    desk.settings.set("lm_swarm_config", str(tmp_path / "no-config.toml"))
    reg._cache.clear()
    FakeClient.responses = [model_list("qwen", headers={"x-borg-locality": "LOCAL"})]
    inspected = reg.test_provider("borg", CODING, model="qwen", completion=False)
    assert inspected.locality_status == "local_verified" and inspected.locality_verified is True
    FakeClient.responses = [
        model_list("qwen", headers={"x-borg-locality": "local"}),
        completion("OK", model="qwen", headers={"x-borg-locality": "local"}),
    ]
    verified = reg.test_provider("borg", CODING, model="qwen", completion=True)
    assert verified.completion_verified is True and verified.locality_status == "local_verified"


def test_credential_redaction_in_provider_errors(reg, monkeypatch):
    secret = "sk-myverysecretapikey12345"
    monkeypatch.setenv("BORG_GATEWAY_KEY", secret)
    FakeClient.responses = [
        model_list("alpha"),
        FakeResp(500, {"error": {"message": f"Authorization Bearer {secret} failed with api_key={secret}"}}),
    ]
    route = reg.test_provider("borg", PERSONAL, model="alpha", completion=True)
    assert secret not in route.detail
    assert secret not in route.error
    assert "<redacted>" in route.detail

    FakeClient.responses = [FakeResp(500, {"error": {"message": f"leaked {secret}"}})]
    with pytest.raises(RuntimeError) as exc_info:
        reg.chat(PERSONAL, "borg", "alpha", [{"role": "user", "content": "hi"}])
    assert secret not in str(exc_info.value)
    assert "<redacted>" in str(exc_info.value)


def test_route_inspector_dialog_offscreen(desk, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from agent_desk.ui.dialogs.route_inspector import RouteInspectorDialog

    app = QApplication.instance() or QApplication([])
    desk.settings.set("lm_swarm_config", str(tmp_path / "missing.toml"))
    secret = "sk-dialogsecret1234567890"
    desk.set_openai_key(PERSONAL, secret, remember=False)
    desk.settings.set_selection(PERSONAL, "borg", "alpha")

    # Seed a mismatch route with redacted error and missing worker/ttfo.
    desk.registry._remember(
        PERSONAL,
        ProviderRoute(
            id="borg",
            label="Temu Borg gateway",
            kind="local_gateway",
            base_url="http://127.0.0.1:8080/v1",
            destination="http://127.0.0.1:8080/v1",
            configured=True,
            live=True,
            endpoint_reachable=True,
            model_listed=True,
            completion_verified=False,
            requested_model="alpha",
            served_model="beta",
            model_mismatch=True,
            worker=NOT_REPORTED,
            ttfo_ms=None,
            key_source="local lm-swarm.toml gateway_api_key",
            detail=f"error token {secret}",
            locality_status="unverified",
            locality_verified=False,
            locality_detail="Local gateway URL does not prove downstream inference stays local.",
            checked_at=time.time(),
        ),
    )

    calls: list[tuple[str, str, str | None, bool]] = []

    def fake_check(ws, pid, model=None, *, completion=True):
        calls.append((ws, pid, model, completion))
        r = desk.registry.route(ws, pid)
        assert r is not None
        r.checked_at = time.time()
        r.endpoint_reachable = True
        r.model_listed = True
        r.completion_verified = completion
        r.completion_ok = completion
        r.worker = NOT_REPORTED
        r.served_model = NOT_REPORTED if completion else ""
        r.ttfo_ms = 42.0 if completion else None
        r.detail = "Checked cleanly."
        desk.registry._remember(ws, r)
        return r

    monkeypatch.setattr(desk, "check_provider", fake_check)

    changed = []
    dlg = RouteInspectorDialog(desk, PERSONAL, on_changed=lambda: changed.append(True))
    dlg.show()

    # Checkbox toggles and persists local_only.
    assert dlg.local_only_chk.isChecked() is False
    dlg.local_only_chk.setChecked(True)
    app.processEvents()
    assert desk.settings.local_only(PERSONAL) is True
    assert changed

    # Borg card renders mismatch, Not reported, locality, and redacts secret.
    borg_w = dlg._cards["borg"]
    assert "UNVERIFIED" in borg_w["locality_badge"].text()
    assert "MISMATCH" in borg_w["served"].text()
    assert borg_w["mismatch_badge"].isHidden() is False
    assert NOT_REPORTED in borg_w["worker"].text()
    assert NOT_REPORTED in borg_w["ttfo"].text()
    assert secret not in borg_w["detail"].text()
    assert "<redacted>" in borg_w["detail"].text()

    openai_w = dlg._cards["openai"]
    assert "REMOTE CLOUD" in openai_w["locality_badge"].text()
    assert secret not in openai_w["cred"].text()

    lm_w = dlg._cards["lmstudio"]
    assert "LOCAL VERIFIED" in lm_w["locality_badge"].text()
    assert "Check endpoint & models" in lm_w["check_btn"].text()
    assert "Verify completion (sends prompt)" in lm_w["verify_btn"].text()
    assert lm_w["check_btn"].accessibleName()
    assert lm_w["verify_btn"].accessibleName()

    # Clicking separate buttons dispatches completion=False vs completion=True.
    lm_w["check_btn"].click()
    deadline = time.monotonic() + 3.0
    while (len(calls) < 1 or not lm_w["verify_btn"].isEnabled()) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert calls[0] == (PERSONAL, "lmstudio", None, False)

    lm_w["verify_btn"].click()
    deadline = time.monotonic() + 3.0
    while (len(calls) < 2 or getattr(dlg, "_workers", set())) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert calls[1] == (PERSONAL, "lmstudio", None, True)

    # Wait briefly for worker cleanup on dialog.
    deadline = time.monotonic() + 3.0
    while getattr(dlg, "_workers", set()) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert "42 ms" in lm_w["ttfo"].text()
    assert "COMPLETION: VERIFIED" in lm_w["completion_badge"].text()
    assert NOT_REPORTED in lm_w["served"].text()
    dlg.close()
