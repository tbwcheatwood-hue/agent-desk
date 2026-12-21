from __future__ import annotations

import json
import stat

import httpx
import pytest

from agent_desk import providers
from agent_desk.contracts import CODING, PERSONAL, ProviderRoute, ServiceCheck
from agent_desk.paths import read_env_file
from agent_desk.providers import PROVIDER_LABELS, PROVIDER_ORDER, ProviderRegistry, _embedding_model, _worker_from_headers, hermes_check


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
    init_kwargs: list = []

    def __init__(self, **kwargs):
        self.headers = kwargs.get("headers")
        self.kwargs = kwargs
        FakeClient.init_kwargs.append(kwargs)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @classmethod
    def reset(cls):
        cls.responses = []
        cls.calls = []
        cls.init_kwargs = []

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


def model_list(*ids: str) -> FakeResp:
    return FakeResp(200, {"data": [{"id": model_id} for model_id in ids]})


def completion(content: str = "OK", model: str = "served-model", headers: dict | None = None) -> FakeResp:
    return FakeResp(
        200,
        {"model": model, "choices": [{"message": {"content": content}}], "usage": {"total_tokens": 3}},
        headers=headers,
    )


def test_provider_order_labels_and_default_routes(reg):
    assert PROVIDER_ORDER == ("borg", "lmstudio", "ollama", "openai")
    assert set(PROVIDER_LABELS) == set(PROVIDER_ORDER)
    routes = reg.routes(PERSONAL)
    assert [r.id for r in routes] == list(PROVIDER_ORDER)
    by_id = {r.id: r for r in routes}
    assert by_id["borg"].configured is False and by_id["borg"].key_source == "not found"
    assert by_id["borg"].destination == "http://127.0.0.1:8080/v1"
    assert by_id["borg"].locality_status == "unverified" and by_id["borg"].locality_verified is False
    assert by_id["lmstudio"].configured is True and by_id["lmstudio"].kind == "local"
    assert by_id["lmstudio"].locality_status == "local_verified" and by_id["lmstudio"].locality_verified is True
    assert by_id["ollama"].base_url == "http://127.0.0.1:11434/v1"
    assert by_id["ollama"].locality_status == "local_verified" and by_id["ollama"].locality_verified is True
    assert by_id["openai"].configured is False and by_id["openai"].cloud is True
    assert by_id["openai"].locality_status == "remote_cloud" and by_id["openai"].locality_verified is False
    assert reg.route(PERSONAL, "missing") is None
    assert reg.route(PERSONAL, "ollama").id == "ollama"


def test_borg_key_env_config_and_failures(reg, desk, tmp_path, monkeypatch):
    assert reg.borg_key() == ("", "not found")
    cfg = tmp_path / "lm-swarm.toml"
    cfg.write_text('[auth]\ngateway_api_key = "cfg-key-123"\n', encoding="utf-8")
    desk.settings.set("lm_swarm_config", str(cfg))
    assert reg.borg_key() == ("cfg-key-123", "local lm-swarm.toml gateway_api_key")
    monkeypatch.setenv("BORG_GATEWAY_KEY", "  env-key-456  ")
    assert reg.borg_key() == ("env-key-456", "environment BORG_GATEWAY_KEY")
    monkeypatch.delenv("BORG_GATEWAY_KEY")
    bad = tmp_path / "bad.toml"
    bad.write_text("this is not = [valid toml", encoding="utf-8")
    desk.settings.set("lm_swarm_config", str(bad))
    assert reg.borg_key() == ("", "not found")
    empty = tmp_path / "empty.toml"
    empty.write_text("[auth]\n", encoding="utf-8")
    desk.settings.set("lm_swarm_config", str(empty))
    assert reg.borg_key() == ("", "not found")
    routes = {r.id: r for r in reg.routes(PERSONAL)}
    assert routes["borg"].configured is False


def test_openai_key_lifecycle_per_workspace(reg, desk, monkeypatch):
    assert reg.openai_key(PERSONAL) == ("", "not set")
    reg.set_openai_key(PERSONAL, "  sk-session  ", remember=False)
    assert reg.openai_key(PERSONAL) == ("sk-session", "in memory (this session only)")
    assert reg.openai_key(CODING) == ("", "not set")
    assert not (desk.paths.profile_home(PERSONAL) / ".env").exists()

    reg.set_openai_key(CODING, "sk-remember", remember=True)
    env_path = desk.paths.profile_home(CODING) / ".env"
    assert read_env_file(env_path)["OPENAI_API_KEY"] == "sk-remember"
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert reg.openai_key(CODING) == ("sk-remember", "coding profile .env")
    assert reg.openai_key(PERSONAL) == ("sk-session", "in memory (this session only)")

    # Remembering a new key clears the session copy; session-only clears the .env copy.
    reg.set_openai_key(CODING, "sk-remember-2", remember=True)
    assert reg.openai_key(CODING) == ("sk-remember-2", "coding profile .env")
    reg.set_openai_key(CODING, "sk-session-only", remember=False)
    assert "OPENAI_API_KEY" not in read_env_file(env_path)
    assert reg.openai_key(CODING) == ("sk-session-only", "in memory (this session only)")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    assert reg.openai_key(PERSONAL) == ("sk-env", "environment OPENAI_API_KEY")
    assert reg.openai_key(CODING) == ("sk-env", "environment OPENAI_API_KEY")
    monkeypatch.delenv("OPENAI_API_KEY")

    reg.clear_openai_key(CODING)
    assert reg.openai_key(CODING) == ("", "not set")
    reg.clear_openai_key(CODING)  # idempotent

    reg.set_openai_key(PERSONAL, "sk-configured", remember=False)
    assert {r.id: r.configured for r in reg.routes(PERSONAL)}["openai"] is True
    reg.clear_openai_key(PERSONAL)
    assert {r.id: r.configured for r in reg.routes(PERSONAL)}["openai"] is False


def test_headers_for_each_provider(reg, monkeypatch):
    headers, err = reg._headers("borg", PERSONAL)
    assert "Authorization" not in headers and err == ""
    monkeypatch.setenv("BORG_GATEWAY_KEY", "borg-secret")
    headers, err = reg._headers("borg", PERSONAL)
    assert headers["Authorization"] == "Bearer borg-secret" and err == ""
    headers, err = reg._headers("lmstudio", PERSONAL)
    assert "Authorization" not in headers and err == ""
    monkeypatch.setenv("LM_API_KEY", "lm-secret")
    assert reg._headers("lmstudio", PERSONAL)[0]["Authorization"] == "Bearer lm-secret"
    assert "Authorization" not in reg._headers("ollama", PERSONAL)[0]
    had_auth, auth_err = reg._headers("openai", PERSONAL)
    assert "Authorization" not in had_auth and "OpenAI API key is not set" in auth_err
    reg.set_openai_key(PERSONAL, "sk-openai", remember=False)
    openai_headers, err = reg._headers("openai", PERSONAL)
    assert openai_headers["Authorization"] == "Bearer sk-openai" and err == ""


def test_test_provider_openai_unconfigured_short_circuits(reg):
    route = reg.test_provider("openai", PERSONAL, completion=True)
    assert route.live is False and route.configured is False and route.completion_ok is False
    assert "OpenAI API key is not set" in route.detail and route.error == route.detail
    assert FakeClient.calls == []
    cached = reg.route(PERSONAL, "openai")
    assert cached.detail == route.detail and cached.configured is False


def test_test_provider_models_only_success_filters_and_caches(reg, monkeypatch):
    monkeypatch.setenv("BORG_GATEWAY_KEY", "borg-secret")
    FakeClient.responses = [model_list("zeta", "alpha", "alpha", "text-embedding-3-small", "bge-large", "rerank-v1")]
    route = reg.test_provider("borg", PERSONAL, completion=False)
    assert route.live is True and route.configured is True and route.completion_ok is False
    assert route.models == ["alpha", "zeta"]
    assert "Live: 2 model(s) reported" in route.detail
    assert route.latency_ms is not None and route.checked_at is not None
    assert len(FakeClient.calls) == 1
    call = FakeClient.calls[0]
    assert call["kind"] == "GET" and call["url"] == "http://127.0.0.1:8080/v1/models"
    assert call["headers"]["Authorization"] == "Bearer borg-secret"
    assert FakeClient.init_kwargs[0]["follow_redirects"] is False
    cached = reg.route(PERSONAL, "borg")
    assert cached.models == ["alpha", "zeta"] and cached.live is True
    # Credentials refresh on cached routes.
    monkeypatch.delenv("BORG_GATEWAY_KEY")
    assert reg.route(PERSONAL, "borg").configured is False


def test_test_provider_full_completion_success_and_worker_header(reg, monkeypatch):
    monkeypatch.setenv("BORG_GATEWAY_KEY", "borg-secret")
    FakeClient.responses = [
        model_list("alpha", "beta"),
        completion("OK", model="beta-served", headers={"x-borg-worker": "node-7"}),
    ]
    route = reg.test_provider("borg", PERSONAL, model="beta", completion=True)
    assert route.live is True and route.completion_ok is True and route.served_model == "beta-served"
    assert route.worker == "x-borg-worker: node-7"
    assert "Live completion passed" in route.detail
    assert len(FakeClient.calls) == 2
    body = FakeClient.calls[1]["body"]
    assert FakeClient.calls[1]["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert body["model"] == "beta" and body["max_tokens"] == 16 and body["temperature"] == 0 and body["stream"] is False
    assert body["messages"] == [{"role": "user", "content": "Reply with OK."}]
    # Requested model not in list -> endpoint reachable, model not listed, completion NOT sent.
    FakeClient.responses = [model_list("zeta", "alpha")]
    calls_before = len(FakeClient.calls)
    route2 = reg.test_provider("borg", PERSONAL, model="not-there", completion=True)
    assert route2.endpoint_reachable is True and route2.model_listed is False
    assert route2.live is False and route2.completion_ok is False and route2.completion_verified is False
    assert "not listed" in route2.detail and route2.error == route2.detail
    assert len(FakeClient.calls) == calls_before + 1
    assert FakeClient.calls[-1]["kind"] == "GET"


@pytest.mark.parametrize(
    ("response", "fragment"),
    [
        (FakeResp(401, {"error": {"message": "bad key"}}), "rejected the credential (HTTP 401)"),
        (FakeResp(403, {"error": {"message": "forbidden"}}), "rejected the credential (HTTP 403)"),
        (FakeResp(404, text="missing"), "returned HTTP 404 from /models"),
        (FakeResp(500, text="boom"), "returned HTTP 500 from /models"),
        (httpx.ConnectError("refused"), "No service is listening at http://127.0.0.1:1234/v1"),
        (httpx.ReadTimeout("slow"), "did not answer within 8 seconds at http://127.0.0.1:1234/v1"),
        (httpx.RemoteProtocolError("bad"), "check failed: RemoteProtocolError"),
    ],
)
def test_test_provider_transport_and_http_failures(reg, response, fragment):
    FakeClient.responses = [response]
    route = reg.test_provider("lmstudio", PERSONAL, completion=False)
    assert route.live is False and route.completion_ok is False
    assert fragment in route.detail and route.error == route.detail
    assert reg.route(PERSONAL, "lmstudio").detail == route.detail


def test_test_provider_no_chat_models(reg):
    FakeClient.responses = [
        FakeResp(200, {"data": []}),
        FakeResp(200, {"data": [{"id": "embed-only"}, {"name": "no-id"}]}),
        FakeResp(200, {"data": "oops"}),
    ]
    for _ in range(3):
        route = reg.test_provider("ollama", PERSONAL, completion=True)
        assert route.live is False and route.models == []
        assert "reports no chat models" in route.detail
    assert len(FakeClient.calls) == 3  # completion is never attempted without models


@pytest.mark.parametrize(
    ("completion_response", "fragment"),
    [
        (FakeResp(500, {"error": {"message": "boom"}}), "completion failed (HTTP 500): boom"),
        (FakeResp(503, text="plain failure"), "completion failed (HTTP 503): plain failure"),
        (httpx.ReadTimeout("slow"), "completion timed out"),
        (httpx.RemoteProtocolError("reset"), "completion failed: RemoteProtocolError"),
        (FakeResp(200, bad_json=True), "completion response was not valid JSON"),
    ],
)
def test_test_provider_completion_failures_keep_models_live(reg, completion_response, fragment):
    FakeClient.responses = [model_list("alpha"), completion_response]
    route = reg.test_provider("ollama", PERSONAL, completion=True)
    assert route.live is True and route.completion_ok is False
    assert fragment in route.detail and route.error == route.detail
    assert reg.route(PERSONAL, "ollama").completion_ok is False


def test_chat_success_request_shape_and_normalization(reg, monkeypatch):
    monkeypatch.setenv("BORG_GATEWAY_KEY", "borg-secret")
    FakeClient.responses = [completion("  hello there  \n", model="served-x", headers={"x-worker-id": "w-9"})]
    result = reg.chat(PERSONAL, "borg", "qwen", [{"role": "user", "content": "hi"}], max_tokens=77, temperature=0.1, timeout=12.0)
    assert result["content"] == "hello there" and result["served_model"] == "served-x"
    assert result["worker"] == "x-worker-id: w-9" and result["latency_ms"] >= 0
    assert result["usage"] == {"total_tokens": 3}
    call = FakeClient.calls[0]
    assert call["kind"] == "POST" and call["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert call["body"] == {
        "model": "qwen",
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 77,
        "temperature": 0.1,
        "stream": False,
    }
    assert call["headers"]["Authorization"] == "Bearer borg-secret"

    FakeClient.responses = [FakeResp(200, {"choices": [{"message": {}}]})]
    empty = reg.chat(PERSONAL, "lmstudio", "local-model", [{"role": "user", "content": "x"}])
    assert empty["content"] == "" and empty["served_model"] == "Not reported" and empty["worker"] == "Not reported"


def test_chat_errors(reg, monkeypatch):
    with pytest.raises(ValueError, match="Unknown provider"):
        reg.chat(PERSONAL, "nope", "m", [])
    with pytest.raises(RuntimeError, match="OpenAI API key is not set"):
        reg.chat(PERSONAL, "openai", "gpt", [])
    reg.set_openai_key(PERSONAL, "sk-openai", remember=False)
    FakeClient.responses = [FakeResp(400, {"error": {"message": "bad request"}})]
    with pytest.raises(RuntimeError, match="OpenAI API returned HTTP 400: bad request"):
        reg.chat(PERSONAL, "openai", "gpt", [])
    FakeClient.responses = [FakeResp(502, text="upstream down")]
    with pytest.raises(RuntimeError, match="HTTP 502: upstream down"):
        reg.chat(PERSONAL, "openai", "gpt", [])
    FakeClient.responses = [httpx.ReadTimeout("slow")]
    with pytest.raises(RuntimeError, match="did not answer within 5s"):
        reg.chat(PERSONAL, "lmstudio", "m", [], timeout=5.0)
    FakeClient.responses = [httpx.ConnectError("refused")]
    with pytest.raises(RuntimeError, match="is not reachable: ConnectError"):
        reg.chat(PERSONAL, "lmstudio", "m", [])
    FakeClient.responses = [FakeResp(200, {"choices": []}), FakeResp(200, {"choices": None}), FakeResp(200, {"choices": [{}]})]
    with pytest.raises(RuntimeError, match="returned no choices"):
        reg.chat(PERSONAL, "lmstudio", "m", [])
    with pytest.raises(RuntimeError, match="returned no choices"):
        reg.chat(PERSONAL, "lmstudio", "m", [])
    assert reg.chat(PERSONAL, "lmstudio", "m", [])["content"] == ""


def test_helper_functions():
    assert _embedding_model("text-embedding-3-large") is True
    assert _embedding_model("bge-m3") is True
    assert _embedding_model("rerank-v2") is True
    assert _embedding_model("qwen/qwen4-35b-a3b") is False
    headers = httpx.Headers({"x-served-by": "one", "x-borg-worker": "two"})
    assert _worker_from_headers(headers) == "x-borg-worker: two"
    assert _worker_from_headers(httpx.Headers({"x-backend-node": "n1"})) == "x-backend-node: n1"
    assert _worker_from_headers(httpx.Headers({})) == "Not reported"


class DummyHermesClient:
    def __init__(self, capabilities, base_url="http://127.0.0.1:8650"):
        self._capabilities = capabilities
        self.base_url = base_url

    def capabilities(self):
        if isinstance(self._capabilities, Exception):
            raise self._capabilities
        return self._capabilities


def test_hermes_check_contract_paths():
    good = {
        "features": {"run_submission": True, "run_events_sse": True, "run_status": True, "run_stop": True},
        "endpoints": {"/v1/runs": {}, "/v1/runs/approval": {}, "/api/jobs": {}},
    }
    check = hermes_check(DummyHermesClient(good), PERSONAL)
    assert check.ok is True and check.state == "live" and check.latency_ms is not None
    assert "Approval endpoint advertised: yes" in check.detail and "jobs endpoint advertised: yes" in check.detail
    assert check.data["approval_advertised"] is True and check.data["jobs_advertised"] is True
    assert check.data["base_url"] == "http://127.0.0.1:8650"

    list_endpoints = {
        "features": {"run_submission": True, "run_events_sse": True, "run_status": True, "run_stop": True},
        "endpoints": ["/v1/runs/approval"],
    }
    check2 = hermes_check(DummyHermesClient(list_endpoints, "http://127.0.0.1:8651"), CODING)
    assert check2.ok is True and check2.data["approval_advertised"] is True and check2.data["jobs_advertised"] is False

    missing = {"features": {"run_submission": True, "run_events_sse": False, "run_status": True, "run_stop": False}}
    check3 = hermes_check(DummyHermesClient(missing), PERSONAL)
    assert check3.ok is False and check3.state == "unavailable"
    assert "run_events_sse" in check3.detail and "run_stop" in check3.detail

    wrong = hermes_check(DummyHermesClient({"features_typo": True}), PERSONAL)
    assert wrong.ok is False and wrong.state == "failed" and "documented contract" in wrong.detail
    non_dict = hermes_check(DummyHermesClient(["not", "a", "dict"]), PERSONAL)
    assert non_dict.ok is False and non_dict.state == "failed"
    crashed = hermes_check(DummyHermesClient(RuntimeError("offline")), PERSONAL)
    assert crashed.ok is False and crashed.state == "failed" and "RuntimeError: offline" in crashed.detail
    assert isinstance(crashed, ServiceCheck) and isinstance(ProviderRoute("borg", "Borg", "local_gateway", "http://x"), ProviderRoute)
    assert ProviderRegistry(DummyPaths(), DummySettings()).memory_note().startswith("No telemetry")


class DummyPaths:
    def profile_home(self, workspace):
        raise AssertionError("not used")


class DummySettings:
    def get(self, key, default=None):
        return default
