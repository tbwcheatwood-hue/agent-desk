from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agent_desk import providers
from agent_desk.contracts import CODING, PERSONAL, ServiceCheck
from agent_desk.hermes import HermesError
from agent_desk.providers import (
    NO_LMSTUDIO_MODEL_LABEL,
    ProviderRegistry,
    _parse_lms_ps_payload,
    _parse_lmstudio_v0_models,
    find_lms_bin,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("AGENT_DESK_AUTOSTART", "0")


class _FakeResp:
    def __init__(self, status: int = 200, payload=None, *, text: str = ""):
        self.status_code = status
        self._payload = payload
        self.text = text if text else ("" if payload is None else json.dumps(payload))
        self.headers = httpx.Headers({})

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeClient:
    handler = None
    calls: list[tuple[str, str]] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url: str):
        _FakeClient.calls.append(("GET", url))
        assert _FakeClient.handler is not None
        return _FakeClient.handler("GET", url)

    def post(self, url: str, json=None):
        _FakeClient.calls.append(("POST", url))
        assert _FakeClient.handler is not None
        return _FakeClient.handler("POST", url)


def _write_fake_lms(tmp_path: Path, payload, *, exit_code: int = 0) -> Path:
    script = tmp_path / "fake-lms"
    body = json.dumps(payload)
    script.write_text(
        f'#!/usr/bin/env bash\nif [ "$1" = "ps" ] && [ "$2" = "--json" ]; then\n  printf \'%s\\n\' \'{body}\'\n  exit {exit_code}\nfi\nexit 2\n',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_parse_helpers_and_find_lms_override(tmp_path, monkeypatch):
    assert _parse_lmstudio_v0_models(
        {"data": [{"id": "m1", "state": "loaded"}, {"id": "m2", "state": "not-loaded"}, {"id": "bge-small", "state": "loaded"}]}
    ) == (
        ["m1"],
        ["m1", "m2"],
    )
    # Plain /v1/models payload (no "state" key) returns None so caller does not treat it as loaded-only.
    assert _parse_lmstudio_v0_models({"data": [{"id": "m1"}, {"id": "m2"}]}) is None
    assert _parse_lms_ps_payload(
        [
            {"identifier": "old-model", "type": "llm", "lastUsedTime": 100},
            {"identifier": "embed-model", "type": "embeddings", "lastUsedTime": 999},
            {"identifier": "new-model", "type": "llm", "lastUsedTime": 500},
            {"identifier": "new-model", "type": "llm", "lastUsedTime": 400},
        ]
    ) == ["new-model", "old-model"]

    monkeypatch.setenv("AGENT_DESK_LMS_BIN", "")
    assert find_lms_bin() is None
    fake = _write_fake_lms(tmp_path, [])
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", str(fake))
    assert find_lms_bin() == str(fake)


def test_lmstudio_loaded_models_v0_and_reordering(desk, tmp_path, monkeypatch):
    fake_lms = _write_fake_lms(
        tmp_path,
        [
            {"identifier": "older-a", "type": "llm", "lastUsedTime": 10},
            {"identifier": "newer-b", "type": "llm", "lastUsedTime": 99},
        ],
    )
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", str(fake_lms))
    _FakeClient.calls = []
    _FakeClient.handler = lambda _m, url: _FakeResp(
        200,
        {
            "data": [
                {"id": "older-a", "state": "loaded"},
                {"id": "unloaded-c", "state": "not-loaded"},
                {"id": "text-embedding-nomic", "state": "loaded"},
                {"id": "newer-b", "state": "loaded"},
            ]
        },
    )
    monkeypatch.setattr(providers.httpx, "Client", _FakeClient)
    reg = ProviderRegistry(desk.paths, desk.settings)
    info = reg.lmstudio_loaded_models(PERSONAL)
    assert info["source"] == "http_v0"
    assert info["server_reachable"] is True
    assert info["models"] == ["newer-b", "older-a"]
    assert info["active_model"] == "newer-b"
    cached = reg.route(PERSONAL, "lmstudio")
    assert cached is not None and cached.live is True and cached.models == ["newer-b", "older-a"]

    # Reachable server with zero loaded models reports honestly and clears stale live state.
    _FakeClient.handler = lambda _m, _url: _FakeResp(200, {"data": [{"id": "unloaded-c", "state": "not-loaded"}]})
    empty = reg.lmstudio_loaded_models(PERSONAL)
    assert empty["source"] == "http_v0" and empty["server_reachable"] is True and empty["models"] == []
    cached_empty = reg.route(PERSONAL, "lmstudio")
    assert cached_empty is not None and cached_empty.live is False and cached_empty.model_listed is False
    assert cached_empty.models == []


def test_lmstudio_loaded_models_lms_fallback_and_v1_fallback(desk, tmp_path, monkeypatch):
    fake_lms = _write_fake_lms(
        tmp_path,
        [
            {"identifier": "liquid/lfm2.5-1.2b", "type": "llm", "lastUsedTime": 200},
            {"identifier": "openai/gpt-oss-20b", "type": "llm", "lastUsedTime": 100},
        ],
    )
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", str(fake_lms))
    _FakeClient.calls = []

    def refuse(_m, _url):
        raise httpx.ConnectError("refused")

    _FakeClient.handler = refuse
    monkeypatch.setattr(providers.httpx, "Client", _FakeClient)
    reg = ProviderRegistry(desk.paths, desk.settings)
    info = reg.lmstudio_loaded_models(PERSONAL)
    assert info["source"] == "lms_cli"
    assert info["server_reachable"] is False
    assert info["models"] == ["liquid/lfm2.5-1.2b", "openai/gpt-oss-20b"]
    assert "server at http://127.0.0.1:1234/v1 is off" in info["detail"]
    cached = reg.route(PERSONAL, "lmstudio")
    assert cached is not None and cached.live is False and cached.endpoint_reachable is False

    # When /api/v0/models returns 404 and lms CLI is absent, fall back to /v1/models.
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", "")

    def v1_only(_m, url):
        if url.endswith("/api/v0/models"):
            return _FakeResp(404, text="not found")
        if url.endswith("/v1/models"):
            return _FakeResp(200, {"data": [{"id": "zeta"}, {"id": "alpha"}, {"id": "bge-base"}]})
        raise AssertionError(url)

    _FakeClient.handler = v1_only
    v1_info = reg.lmstudio_loaded_models(PERSONAL)
    assert v1_info["source"] == "http_v1"
    assert v1_info["server_reachable"] is True
    assert v1_info["models"] == ["alpha", "zeta"]


def test_sync_lmstudio_model_selection_rules(desk, monkeypatch):
    desk.settings.set_selection(PERSONAL, "lmstudio", "qwen/qwen4-35b-a3b")
    payloads = [
        {"models": ["model-a", "model-b"], "active_model": "model-a", "source": "http_v0", "server_reachable": True, "detail": "ok"},
        {"models": ["model-a", "model-b"], "active_model": "model-a", "source": "http_v0", "server_reachable": True, "detail": "ok"},
        {
            "models": ["model-a", "model-b", "model-c"],
            "active_model": "model-c",
            "source": "http_v0",
            "server_reachable": True,
            "detail": "ok",
        },
        {"models": [], "active_model": "", "source": "http_v0", "server_reachable": True, "detail": "none loaded"},
    ]
    monkeypatch.setattr(desk.registry, "lmstudio_loaded_models", lambda ws: payloads.pop(0))

    # 1. Replaces stale qwen/qwen4-35b-a3b.
    r1 = desk.sync_lmstudio_model(PERSONAL)
    assert r1["selected_model"] == "model-a" and r1["changed"] is True
    assert desk.settings.model(PERSONAL) == "model-a"

    # 2. Preserves user choice among already-loaded models.
    desk.settings.set_selection(PERSONAL, "lmstudio", "model-b")
    r2 = desk.sync_lmstudio_model(PERSONAL)
    assert r2["selected_model"] == "model-b" and r2["changed"] is False
    assert desk.settings.model(PERSONAL) == "model-b"

    # 3. Follows newly loaded model.
    r3 = desk.sync_lmstudio_model(PERSONAL)
    assert r3["selected_model"] == "model-c" and r3["changed"] is True
    assert desk.settings.model(PERSONAL) == "model-c"

    # 4. Unload-all returns empty without saving placeholder label.
    r4 = desk.sync_lmstudio_model(PERSONAL)
    assert r4["selected_model"] == "" and r4["models"] == []
    desk.select_provider(PERSONAL, "lmstudio", NO_LMSTUDIO_MODEL_LABEL)
    assert desk.settings.model(PERSONAL) == "model-c"


def test_start_run_and_provider_check_sync_lmstudio(desk, monkeypatch):
    desk.settings.set_selection(PERSONAL, "lmstudio", "qwen/qwen4-35b-a3b")

    # Zero loaded models -> start_run refuses before acquiring run owner or calling Hermes.
    monkeypatch.setattr(
        desk.registry,
        "lmstudio_loaded_models",
        lambda ws: {"models": [], "active_model": "", "source": "http_v0", "server_reachable": True, "detail": "none loaded"},
    )
    conv = desk.new_conversation(PERSONAL, "LM Studio check")
    with pytest.raises(HermesError) as exc_info:
        desk.start_run(PERSONAL, conv.session_id, "hello")
    assert exc_info.value.code == "no_loaded_model"
    assert desk.store.list_active_runs(PERSONAL) == []

    # _provider_check returns honest unavailable state when server is reachable with 0 loaded models.
    _, check_empty = desk._provider_check(PERSONAL, completion=False)
    assert check_empty.ok is False and check_empty.state == "unavailable"
    assert "no model is currently loaded" in check_empty.detail.lower()

    # Non-empty loaded model -> _provider_check passes the synced model to check_provider.
    monkeypatch.setattr(
        desk.registry,
        "lmstudio_loaded_models",
        lambda ws: {
            "models": ["loaded-live-1"],
            "active_model": "loaded-live-1",
            "source": "http_v0",
            "server_reachable": True,
            "detail": "ok",
        },
    )
    seen_models: list[str | None] = []

    def fake_check(ws, pid=None, model=None, *, completion=True):
        seen_models.append(model)
        return SimpleNamespace(
            label="LM Studio (direct)",
            detail="Live: 1 model",
            error="",
            live=True,
            completion_verified=completion,
            configured=True,
            endpoint_reachable=True,
            model_listed=True,
            checked_at=1.0,
            latency_ms=5.0,
            to_dict=lambda: {"id": "lmstudio", "models": ["loaded-live-1"]},
        )

    monkeypatch.setattr(desk, "check_provider", fake_check)
    _, check_ok = desk._provider_check(PERSONAL, completion=False)
    assert seen_models == ["loaded-live-1"]
    assert check_ok.ok is True and check_ok.state == "live"
    assert desk.settings.model(PERSONAL) == "loaded-live-1"


def test_start_run_submits_synced_lmstudio_model(desk, monkeypatch):
    desk.settings.set_selection(PERSONAL, "lmstudio", "qwen/qwen4-35b-a3b")
    monkeypatch.setattr(
        desk.registry,
        "lmstudio_loaded_models",
        lambda ws: {
            "models": ["fresh-lms-model"],
            "active_model": "fresh-lms-model",
            "source": "http_v0",
            "server_reachable": True,
            "detail": "ok",
        },
    )
    monkeypatch.setattr(
        desk, "ensure_ready", lambda ws, force_restart=False: ServiceCheck(service="hermes", label="Hermes", ok=True, state="live")
    )
    submitted: list[dict] = []

    class FakeClient:
        def session_messages(self, session_id):
            return []

        def patch_session(self, session_id, title):
            return {}

        def submit_run(self, **kwargs):
            submitted.append(kwargs)
            return {"run_id": "rmt-1", "status": "completed"}

        def get_run(self, run_id):
            return {"run_id": run_id, "status": "completed", "output": "ok"}

        def stream_run(self, run_id, last_seq=None):
            return iter([])

    monkeypatch.setattr(desk, "client", lambda ws: FakeClient())
    conv = desk.new_conversation(PERSONAL, "Sync before submit")
    run = desk.start_run(PERSONAL, conv.session_id, "ping")
    assert submitted and submitted[0]["model"] == "fresh-lms-model"
    assert run["requested_model"] == "fresh-lms-model"


def test_lmstudio_ui_non_editable_auto_reflect_and_icon(desk, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from agent_desk.ui.dialogs import SetupDialog
    from agent_desk.ui.main_window import MainWindow
    from agent_desk.ui.widgets import LogoMark, find_app_icon_path

    QApplication.instance() or QApplication([])

    icon_path = find_app_icon_path()
    assert icon_path is not None and icon_path.is_file()
    logo = LogoMark(48)
    img = QImage(48, 48, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    logo.render(img)
    # Confirm non-transparent emblem pixels were painted.
    assert any(img.pixelColor(x, y).alpha() > 0 for x in range(8, 40, 4) for y in range(8, 40, 4))

    desk.settings.set_selection(PERSONAL, "lmstudio", "qwen/qwen4-35b-a3b")
    window = MainWindow(desk, auto_start=False)
    window.show()
    # Uncached LM Studio shows non-editable placeholder, never stale qwen/qwen4-35b-a3b.
    assert window.model_combo.isEditable() is False
    assert window.model_combo.currentText() == NO_LMSTUDIO_MODEL_LABEL

    # Syncing updates combo & settings automatically.
    state = {"models": ["loaded-one"], "source": "http_v0", "server_reachable": True, "detail": "Live: 1 loaded"}

    def fake_probe(ws=PERSONAL):
        from agent_desk.contracts import ProviderRoute

        route = ProviderRoute(
            id="lmstudio",
            label="LM Studio (direct)",
            kind="local",
            base_url="http://127.0.0.1:1234/v1",
            configured=True,
            live=bool(state["models"]),
            models=list(state["models"]),
            endpoint_reachable=bool(state["server_reachable"]),
            model_listed=bool(state["models"]),
            detail=state["detail"],
        )
        desk.registry._remember(ws, route)
        return {**state, "active_model": state["models"][0] if state["models"] else ""}

    monkeypatch.setattr(desk.registry, "lmstudio_loaded_models", fake_probe)
    monkeypatch.setattr(
        window,
        "_run_async",
        lambda fn, on_ok, on_err=None: on_ok(fn()),
    )
    window._sync_lmstudio_async()
    assert window.model_combo.currentText() == "loaded-one"
    assert desk.settings.model(PERSONAL) == "loaded-one"

    # Switching model in LM Studio updates Agent Desk on the next poll.
    state["models"] = ["loaded-two"]
    window._poll_lmstudio_model()
    assert window.model_combo.currentText() == "loaded-two"
    assert desk.settings.model(PERSONAL) == "loaded-two"
    assert [window.model_combo.itemText(i) for i in range(window.model_combo.count())] == ["loaded-two"]

    # Switching to Borg restores editability.
    idx = window.provider_combo.findData("borg")
    window.provider_combo.setCurrentIndex(idx)
    assert window.model_combo.isEditable() is True

    # SetupDialog shows non-editable LM Studio model list without stale default.
    desk.settings.set_selection(CODING, "lmstudio", "qwen/qwen4-35b-a3b")
    setup = SetupDialog(desk, auto_run=False)
    assert setup._model_combo[CODING].isEditable() is False
    assert setup._model_combo[CODING].currentText() == NO_LMSTUDIO_MODEL_LABEL
    setup.close()
    window.close()


def test_parse_lmstudio_v0_filters_embeddings_by_type():
    parsed = _parse_lmstudio_v0_models(
        {
            "data": [
                {"id": "nomic-v1.5", "type": "embeddings", "state": "loaded"},
                {"id": "some-vec", "type": "embedding", "state": "loaded"},
                {"id": "loaded-chat", "type": "llm", "state": "loaded"},
                {"id": "unloaded-chat", "type": "llm", "state": "not-loaded"},
            ]
        }
    )
    assert parsed == (["loaded-chat"], ["loaded-chat", "unloaded-chat"])


def test_check_provider_and_ui_preserve_loaded_only_models(desk, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from agent_desk.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", "")
    desk.settings.set_selection(PERSONAL, "lmstudio", "qwen/qwen4-35b-a3b")

    _FakeClient.calls = []

    def handler(method: str, url: str):
        if method == "GET" and url.endswith("/api/v0/models"):
            return _FakeResp(
                200,
                {
                    "data": [
                        {"id": "loaded-a", "type": "llm", "state": "loaded"},
                        {"id": "unloaded-b", "type": "llm", "state": "not-loaded"},
                        {"id": "nomic-v1.5", "type": "embeddings", "state": "loaded"},
                    ]
                },
            )
        if method == "GET" and url.endswith("/v1/models"):
            return _FakeResp(
                200,
                {
                    "data": [
                        {"id": "loaded-a", "type": "llm"},
                        {"id": "unloaded-b", "type": "llm"},
                        {"id": "unloaded-c", "type": "llm"},
                        {"id": "nomic-v1.5", "type": "embeddings"},
                    ]
                },
            )
        if method == "POST" and url.endswith("/chat/completions"):
            return _FakeResp(
                200,
                {"model": "loaded-a", "choices": [{"message": {"content": "OK"}}]},
            )
        raise AssertionError((method, url))

    _FakeClient.handler = handler
    monkeypatch.setattr(providers.httpx, "Client", _FakeClient)

    # completion=False stays loaded-only and avoids redundant /v1/models fetch.
    r_models = desk.check_provider(PERSONAL, "lmstudio", completion=False)
    assert r_models.live is True
    assert r_models.models == ["loaded-a"]
    assert all(not u.endswith("/v1/models") for _m, u in _FakeClient.calls)

    # completion=True verifies loaded-a against /v1/models + /chat/completions without polluting route.models.
    r_comp = desk.check_provider(PERSONAL, "lmstudio", completion=True)
    assert r_comp.live is True and r_comp.completion_verified is True
    assert r_comp.models == ["loaded-a"]
    assert desk.registry.route(PERSONAL, "lmstudio").models == ["loaded-a"]

    # _provider_check and MainWindow Test button both leave model_combo with ONLY ["loaded-a"].
    window = MainWindow(desk, auto_start=False)
    window.show()
    monkeypatch.setattr(window, "_run_async", lambda fn, on_ok, on_err=None: on_ok(fn()))
    _, check = desk._provider_check(PERSONAL, completion=False)
    assert check.ok is True and check.data["models"] == ["loaded-a"]
    window._load_provider_controls()
    assert [window.model_combo.itemText(i) for i in range(window.model_combo.count())] == ["loaded-a"]

    window._provider_controller.test_selected(PERSONAL, window._run_async, lambda busy: setattr(window, "_provider_busy", busy))
    assert [window.model_combo.itemText(i) for i in range(window.model_combo.count())] == ["loaded-a"]
    assert desk.registry.route(PERSONAL, "lmstudio").models == ["loaded-a"]
    assert "passed" in window.run_status_label.text()

    # When lms CLI reports ["loaded-a"] and HTTP :1234 refuses connection, keep ["loaded-a"] honestly offline.
    fake_lms = _write_fake_lms(tmp_path, [{"identifier": "loaded-a", "type": "llm", "lastUsedTime": 100}])
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", str(fake_lms))
    _FakeClient.calls = []

    def refuse(_m: str, _u: str):
        raise httpx.ConnectError("refused")

    _FakeClient.handler = refuse
    r_off = desk.check_provider(PERSONAL, "lmstudio", completion=True)
    assert r_off.models == ["loaded-a"]
    assert r_off.live is False and r_off.endpoint_reachable is False and r_off.model_listed is False
    assert "Loaded in LM Studio: loaded-a." in r_off.detail
    window._load_provider_controls()
    assert [window.model_combo.itemText(i) for i in range(window.model_combo.count())] == ["loaded-a"]

    # When /api/v0/models reports 0 loaded models, do not send /chat/completions and clear route.models.
    monkeypatch.setenv("AGENT_DESK_LMS_BIN", "")
    _FakeClient.calls = []

    def none_loaded(method: str, url: str):
        if method == "GET" and url.endswith("/api/v0/models"):
            return _FakeResp(200, {"data": [{"id": "unloaded-b", "type": "llm", "state": "not-loaded"}]})
        raise AssertionError((method, url))

    _FakeClient.handler = none_loaded
    r_empty = desk.check_provider(PERSONAL, "lmstudio", completion=True)
    assert r_empty.models == [] and r_empty.live is False and r_empty.completion_verified is False
    assert all(m != "POST" for m, _u in _FakeClient.calls)
    window.close()
