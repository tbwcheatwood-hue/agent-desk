"""Model provider discovery and live compatibility checks.

Credentials are never mixed: Borg uses the local gateway key, LM Studio /
Ollama use their own local endpoints, and OpenAI API uses an API key with its
own billing. There is no silent fallback from one provider to another.
"""

from __future__ import annotations

import os
import time
import tomllib
from pathlib import Path
from typing import Any

import httpx

from .contracts import ProviderRoute, ServiceCheck
from .paths import AppPaths, Settings, read_env_file, update_env_file

PROVIDER_ORDER = ("borg", "lmstudio", "ollama", "openai")
PROVIDER_LABELS = {
    "borg": "Temu Borg gateway",
    "lmstudio": "LM Studio (direct)",
    "ollama": "Ollama (direct)",
    "openai": "OpenAI API",
}


def _embedding_model(model_id: str) -> bool:
    low = model_id.lower()
    return any(word in low for word in ("embed", "bge-", "rerank"))


def _worker_from_headers(headers: httpx.Headers) -> str:
    for name in (
        "x-borg-worker",
        "x-borg-node",
        "x-borg-route",
        "x-worker-id",
        "x-served-by",
        "x-backend-node",
        "x-lm-swarm-worker",
        "x-route-worker",
    ):
        value = headers.get(name)
        if value:
            return f"{name}: {value}"
    return "worker not reported"


class ProviderRegistry:
    def __init__(self, paths: AppPaths, settings: Settings, memory_keys: dict[str, dict[str, str]] | None = None):
        self.paths = paths
        self.settings = settings
        # Session-only keys (never written to disk) when the user does not ask to remember.
        self.memory_keys = memory_keys if memory_keys is not None else {}
        self._cache: dict[str, dict[str, ProviderRoute]] = {}

    # -- credentials ---------------------------------------------------------------
    def borg_key(self) -> tuple[str, str]:
        env_key = os.environ.get("BORG_GATEWAY_KEY", "").strip()
        if env_key:
            return env_key, "environment BORG_GATEWAY_KEY"
        cfg = Path(str(self.settings.get("lm_swarm_config") or "")).expanduser()
        try:
            with cfg.open("rb") as fh:
                data = tomllib.load(fh)
            key = str((data.get("auth") or {}).get("gateway_api_key") or "").strip()
            if key:
                return key, f"local {cfg.name} gateway_api_key"
        except (OSError, tomllib.TOMLDecodeError):
            pass
        return "", "not found"

    def openai_key(self, workspace: str) -> tuple[str, str]:
        env_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if env_key:
            return env_key, "environment OPENAI_API_KEY"
        remembered = read_env_file(self.paths.profile_home(workspace) / ".env").get("OPENAI_API_KEY", "").strip()
        if remembered:
            return remembered, f"{workspace} profile .env"
        mem = self.memory_keys.get(workspace, {}).get("openai", "").strip()
        if mem:
            return mem, "in memory (this session only)"
        return "", "not set"

    def set_openai_key(self, workspace: str, key: str, remember: bool) -> None:
        key = key.strip()
        if remember:
            update_env_file(self.paths.profile_home(workspace) / ".env", {"OPENAI_API_KEY": key})
            self.memory_keys.get(workspace, {}).pop("openai", None)
        else:
            self.memory_keys.setdefault(workspace, {})["openai"] = key
            # Do not leave an older remembered key in place when the user chose memory-only.
            env_path = self.paths.profile_home(workspace) / ".env"
            if read_env_file(env_path).get("OPENAI_API_KEY"):
                update_env_file(env_path, {"OPENAI_API_KEY": None})
        self._cache.get(workspace, {}).pop("openai", None)

    def clear_openai_key(self, workspace: str) -> None:
        self.memory_keys.get(workspace, {}).pop("openai", None)
        update_env_file(self.paths.profile_home(workspace) / ".env", {"OPENAI_API_KEY": None})
        self._cache.get(workspace, {}).pop("openai", None)

    # -- specs / checks ------------------------------------------------------------
    def _base_specs(self, workspace: str) -> dict[str, ProviderRoute]:
        borg = "http://127.0.0.1:8080/v1"
        lm = "http://127.0.0.1:1234/v1"
        ollama = "http://127.0.0.1:11434/v1"
        openai = "https://api.openai.com/v1"
        return {
            "borg": ProviderRoute(
                id="borg",
                label=PROVIDER_LABELS["borg"],
                kind="local_gateway",
                base_url=borg,
                configured=bool(self.borg_key()[0]),
                key_source=self.borg_key()[1],
            ),
            "lmstudio": ProviderRoute(
                id="lmstudio",
                label=PROVIDER_LABELS["lmstudio"],
                kind="local",
                base_url=lm,
                configured=True,
                key_source="no key required (loopback)",
            ),
            "ollama": ProviderRoute(
                id="ollama",
                label=PROVIDER_LABELS["ollama"],
                kind="local",
                base_url=ollama,
                configured=True,
                key_source="no key required (loopback)",
            ),
            "openai": ProviderRoute(
                id="openai",
                label=PROVIDER_LABELS["openai"],
                kind="cloud",
                base_url=openai,
                configured=bool(self.openai_key(workspace)[0]),
                key_source=self.openai_key(workspace)[1],
                cloud=True,
            ),
        }

    def routes(self, workspace: str) -> list[ProviderRoute]:
        base = self._base_specs(workspace)
        cached = self._cache.get(workspace, {})
        result = []
        for pid in PROVIDER_ORDER:
            route = base[pid]
            if pid in cached:
                # Refresh credential fields each time so a changed key is reflected.
                old = cached[pid]
                old.key_source = route.key_source
                old.configured = route.configured
                result.append(old)
            else:
                result.append(route)
        return result

    def route(self, workspace: str, provider_id: str) -> ProviderRoute | None:
        for route in self.routes(workspace):
            if route.id == provider_id:
                return route
        return None

    def refresh_route(self, workspace: str, provider_id: str) -> ProviderRoute:
        """Drop the cached route and re-probe the provider's model list."""
        if provider_id not in PROVIDER_ORDER:
            raise ValueError(f"Unknown provider: {provider_id}")
        self._cache.get(workspace, {}).pop(provider_id, None)
        return self.test_provider(provider_id, workspace, completion=False)

    def _headers(self, provider_id: str, workspace: str) -> tuple[dict[str, str], str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if provider_id == "borg":
            key, _ = self.borg_key()
            if key:
                headers["Authorization"] = f"Bearer {key}"
            return headers, ""
        if provider_id == "openai":
            key, _ = self.openai_key(workspace)
            if not key:
                return headers, "OpenAI API key is not set. Add an OpenAI API key for this workspace."
            headers["Authorization"] = f"Bearer {key}"
            return headers, ""
        if provider_id == "lmstudio":
            key = os.environ.get("LM_API_KEY", "").strip()
            if key:
                headers["Authorization"] = f"Bearer {key}"
            return headers, ""
        return headers, ""

    def test_provider(
        self,
        provider_id: str,
        workspace: str,
        model: str | None = None,
        *,
        completion: bool = True,
        completion_timeout: float = 45.0,
    ) -> ProviderRoute:
        base = self._specs_override_credentials(workspace, provider_id)
        route = ProviderRoute(**base.to_dict())
        route.checked_at = time.time()
        if provider_id == "openai" and not route.configured:
            route.detail = "OpenAI API key is not set. Billing and credentials are separate from ChatGPT."
            route.error = route.detail
            self._remember(workspace, route)
            return route
        headers, auth_err = self._headers(provider_id, workspace)
        if auth_err:
            route.detail = auth_err
            route.error = auth_err
            route.configured = False
            self._remember(workspace, route)
            return route
        t0 = time.perf_counter()
        try:
            with httpx.Client(headers=headers, timeout=httpx.Timeout(8.0, connect=3.0), follow_redirects=False) as client:
                resp = client.get(route.base_url.rstrip("/") + "/models")
            route.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code in (401, 403):
                route.live = False
                route.detail = f"{route.label} is reachable but rejected the credential (HTTP {resp.status_code})."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            if resp.status_code >= 400:
                route.live = False
                route.detail = f"{route.label} returned HTTP {resp.status_code} from /models."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            data = resp.json()
            models = [
                str(m.get("id"))
                for m in (data.get("data") or [])
                if isinstance(m, dict) and m.get("id") and not _embedding_model(str(m.get("id")))
            ]
            route.models = sorted(dict.fromkeys(models))
            if not route.models:
                route.live = False
                route.detail = f"{route.label} is reachable, but it reports no chat models."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            route.live = True
            route.configured = True
            route.detail = f"Live: {len(route.models)} model(s) reported by {route.base_url}."
            if not completion:
                self._remember(workspace, route)
                return route
            probe_model = model if model in route.models else route.models[0]
            t1 = time.perf_counter()
            try:
                with httpx.Client(headers=headers, timeout=httpx.Timeout(completion_timeout, connect=3.0)) as client:
                    c = client.post(
                        route.base_url.rstrip("/") + "/chat/completions",
                        json={
                            "model": probe_model,
                            "messages": [{"role": "user", "content": "Reply with OK."}],
                            "max_tokens": 16,
                            "temperature": 0,
                            "stream": False,
                        },
                    )
                route.latency_ms = round((time.perf_counter() - t1) * 1000, 1)
                if c.status_code >= 400:
                    msg = ""
                    try:
                        msg = str((c.json().get("error") or {}).get("message") or "")[:200]
                    except ValueError:
                        msg = c.text[:200]
                    route.completion_ok = False
                    route.detail = f"Models are live, but a completion failed (HTTP {c.status_code}): {msg}"
                    route.error = route.detail
                    self._remember(workspace, route)
                    return route
                payload = c.json()
                route.completion_ok = True
                route.served_model = str(payload.get("model") or probe_model)
                route.worker = _worker_from_headers(c.headers)
                route.detail = (
                    f"Live completion passed in {route.latency_ms:.0f} ms using {probe_model}. "
                    f"Served model: {route.served_model}. {route.worker}."
                )
            except httpx.TimeoutException:
                route.completion_ok = False
                route.detail = "Models are live, but the completion timed out. The model may still be loading."
                route.error = route.detail
            except httpx.HTTPError as exc:
                route.completion_ok = False
                route.detail = f"Models are live, but the completion failed: {type(exc).__name__}: {exc}"
                route.error = route.detail
            except ValueError:
                route.completion_ok = False
                route.detail = "Models are live, but the completion response was not valid JSON."
                route.error = route.detail
        except httpx.ConnectError:
            route.live = False
            route.detail = f"No service is listening at {route.base_url}. Start it or choose another provider."
            route.error = route.detail
        except httpx.TimeoutException:
            route.live = False
            route.detail = f"{route.label} did not answer within 8 seconds at {route.base_url}."
            route.error = route.detail
        except httpx.HTTPError as exc:
            route.live = False
            route.detail = f"{route.label} check failed: {type(exc).__name__}: {exc}"
            route.error = route.detail
        self._remember(workspace, route)
        return route

    def _specs_override_credentials(self, workspace: str, provider_id: str) -> ProviderRoute:
        route = self._base_specs(workspace)[provider_id]
        if self._cache.get(workspace, {}).get(provider_id):
            route = ProviderRoute(**self._cache[workspace][provider_id].to_dict())
            base = self._base_specs(workspace)[provider_id]
            route.key_source = base.key_source
            route.configured = base.configured
        return route

    def _remember(self, workspace: str, route: ProviderRoute) -> None:
        self._cache.setdefault(workspace, {})[route.id] = route

    def chat(
        self,
        workspace: str,
        provider_id: str,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 400,
        temperature: float = 0.2,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Real chat completion through the exact selected provider endpoint."""
        route = self._base_specs(workspace).get(provider_id)
        if route is None:
            raise ValueError(f"Unknown provider: {provider_id}")
        if provider_id == "openai" and not route.configured:
            raise RuntimeError("OpenAI API key is not set for this workspace.")
        headers, auth_err = self._headers(provider_id, workspace)
        if auth_err:
            raise RuntimeError(auth_err)
        t0 = time.perf_counter()
        try:
            with httpx.Client(headers=headers, timeout=httpx.Timeout(timeout, connect=3.0)) as client:
                resp = client.post(
                    route.base_url.rstrip("/") + "/chat/completions",
                    json={"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": False},
                )
        except httpx.TimeoutException as exc:
            raise RuntimeError(f"{route.label} did not answer within {timeout:.0f}s.") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"{route.label} is not reachable: {type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        if resp.status_code >= 400:
            msg = ""
            try:
                msg = str((resp.json().get("error") or {}).get("message") or "")[:200]
            except ValueError:
                msg = resp.text[:200]
            raise RuntimeError(f"{route.label} returned HTTP {resp.status_code}: {msg}")
        payload = resp.json()
        choices = payload.get("choices") or []
        if not choices:
            raise RuntimeError(f"{route.label} returned no choices.")
        content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
        return {
            "content": content,
            "served_model": str(payload.get("model") or model),
            "worker": _worker_from_headers(resp.headers),
            "latency_ms": latency_ms,
            "usage": payload.get("usage") or {},
        }

    def memory_note(self) -> str:
        return "No telemetry or cloud fallback is enabled by default."


def hermes_check(client: Any, workspace: str) -> ServiceCheck:
    """Run a real Hermes capability check (used by Setup)."""
    t0 = time.perf_counter()
    try:
        data = client.capabilities()
        latency = round((time.perf_counter() - t0) * 1000, 1)
        if not isinstance(data, dict) or "features" not in data:
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=False,
                state="failed",
                detail="Hermes answered, but /v1/capabilities did not match the documented contract.",
                checked_at=time.time(),
                latency_ms=latency,
            )
        feats = data.get("features") or {}
        needed = ("run_submission", "run_events_sse", "run_status", "run_stop")
        missing = [n for n in needed if not feats.get(n)]
        if missing:
            return ServiceCheck(
                service="hermes",
                label=f"Hermes runtime ({workspace})",
                ok=False,
                state="unavailable",
                detail="Hermes is live, but the installed runtime lacks: " + ", ".join(missing),
                checked_at=time.time(),
                latency_ms=latency,
                data=data,
            )
        endpoints = data.get("endpoints") or {}
        if isinstance(endpoints, dict):
            ep_keys = " ".join(endpoints.keys())
            approval_ok = "approval" in ep_keys
            jobs_ok = "/api/jobs" in ep_keys or "jobs" in ep_keys
        else:
            ep_keys = " ".join(str(e) for e in endpoints)
            approval_ok = "approval" in ep_keys
            jobs_ok = "jobs" in ep_keys
        return ServiceCheck(
            service="hermes",
            label=f"Hermes runtime ({workspace})",
            ok=True,
            state="live",
            detail=(
                f"Hermes Runs API passed: submit, events, status and stop are live. "
                f"Approval endpoint advertised: {'yes' if approval_ok else 'no'}; "
                f"jobs endpoint advertised: {'yes' if jobs_ok else 'no'}."
            ),
            checked_at=time.time(),
            latency_ms=latency,
            data={
                "capabilities": data,
                "workspace": workspace,
                "base_url": client.base_url,
                "approval_advertised": approval_ok,
                "jobs_advertised": jobs_ok,
            },
        )
    except Exception as exc:  # noqa: BLE001 - shown as an honest failed check
        return ServiceCheck(
            service="hermes",
            label=f"Hermes runtime ({workspace})",
            ok=False,
            state="failed",
            detail=f"Hermes check failed: {type(exc).__name__}: {exc}",
            checked_at=time.time(),
        )
