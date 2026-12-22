"""Model provider discovery and live compatibility checks.

Credentials are never mixed: Borg uses the local gateway key, LM Studio /
Ollama use their own local endpoints, and OpenAI API uses an API key with its
own billing. There is no silent fallback from one provider to another.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .contracts import NOT_REPORTED, PERSONAL, ProviderRoute, ServiceCheck
from .hermes import redact_text
from .paths import AppPaths, Settings, read_env_file, update_env_file

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
NO_LMSTUDIO_MODEL_LABEL = "No model loaded in LM Studio"
PROVIDER_ORDER = ("borg", "lmstudio", "ollama", "openai")
PROVIDER_LABELS = {
    "borg": "Temu Borg gateway",
    "lmstudio": "LM Studio (direct)",
    "ollama": "Ollama (direct)",
    "openai": "OpenAI API",
}


class LocalOnlyPolicyError(RuntimeError):
    """Raised when strict Local-only policy blocks an unverified or remote provider route."""


def _embedding_model(model_id: str) -> bool:
    low = model_id.lower()
    return any(word in low for word in ("embed", "bge-", "rerank"))


def find_lms_bin() -> str | None:
    """Locate the LM Studio CLI binary (`lms`), honoring AGENT_DESK_LMS_BIN override."""
    if "AGENT_DESK_LMS_BIN" in os.environ:
        raw = os.environ["AGENT_DESK_LMS_BIN"].strip()
        if raw and Path(raw).is_file() and os.access(raw, os.X_OK):
            return raw
        return None
    found = shutil.which("lms")
    if found:
        return found
    fallback = Path.home() / ".lmstudio" / "bin" / "lms"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def _parse_lms_ps_payload(raw: Any) -> list[str]:
    """Extract non-embedding loaded model identifiers from `lms ps --json`, newest first."""
    if isinstance(raw, dict):
        items = raw.get("data") if isinstance(raw.get("data"), list) else raw.get("models")
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    if not isinstance(items, list):
        return []
    scored: list[tuple[float, int, str]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        mtype = str(item.get("type") or "").strip().lower()
        if mtype in ("embeddings", "embedding"):
            continue
        mid = str(item.get("identifier") or item.get("modelKey") or item.get("id") or "").strip()
        if not mid or _embedding_model(mid):
            continue
        try:
            last_used = float(item.get("lastUsedTime") or 0)
        except (TypeError, ValueError):
            last_used = 0.0
        scored.append((last_used, -idx, mid))
    scored.sort(reverse=True)
    out: list[str] = []
    for _ts, _neg_idx, mid in scored:
        if mid not in out:
            out.append(mid)
    return out


def _parse_lmstudio_v0_models(raw: Any) -> tuple[list[str], list[str]] | None:
    """Parse LM Studio `/api/v0/models` payload into `(loaded, all_chat)` lists."""
    if not isinstance(raw, dict) or not isinstance(raw.get("data"), list):
        return None
    items = raw["data"]
    if items and not any(isinstance(it, dict) and "state" in it for it in items):
        return None
    loaded: list[str] = []
    all_chat: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or _embedding_model(mid):
            continue
        if mid not in all_chat:
            all_chat.append(mid)
        if str(item.get("state") or "").strip().lower() == "loaded" and mid not in loaded:
            loaded.append(mid)
    return loaded, all_chat


def _parse_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").strip().lower()
    except ValueError:
        return ""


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
    return NOT_REPORTED


def _model_from_payload(payload: dict[str, Any]) -> str:
    raw = payload.get("model")
    if raw is None:
        return NOT_REPORTED
    text = str(raw).strip()
    return text or NOT_REPORTED


def _error_message(resp: httpx.Response) -> str:
    try:
        msg = str((resp.json().get("error") or {}).get("message") or "")[:200]
    except ValueError:
        msg = resp.text[:200]
    return redact_text(msg)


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

    # -- locality & policy ---------------------------------------------------------
    def _config_disables_nonlocal_routes(self) -> tuple[bool, str]:
        cfg_raw = str(self.settings.get("lm_swarm_config") or "").strip()
        if not cfg_raw:
            return False, ""
        cfg = Path(cfg_raw).expanduser()
        if not cfg.is_file():
            return False, ""
        try:
            with cfg.open("rb") as fh:
                data = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError):
            return False, ""
        discovery = data.get("discovery")
        if not isinstance(discovery, dict):
            return False, ""
        manual_peers = discovery.get("manual_peers")
        if (
            discovery.get("enabled") is False
            and not (manual_peers or [])
            and discovery.get("tailscale_enabled") is False
            and discovery.get("allow_non_private") is False
        ):
            return (
                True,
                f"Trusted local config ({cfg.name}) disables peer discovery, manual peers, tailscale, and non-private routes.",
            )
        return False, ""

    def evaluate_locality(
        self,
        workspace: str,
        provider_id: str,
        route: ProviderRoute,
        *,
        headers: httpx.Headers | None = None,
    ) -> tuple[str, bool, str]:
        del workspace  # Reserved for future per-workspace trust policy.
        if provider_id == "openai" or route.cloud:
            return ("remote_cloud", False, "Cloud API endpoint sends prompts outside this machine.")
        host = _parse_host(route.base_url)
        if provider_id in ("lmstudio", "ollama"):
            if host in LOOPBACK_HOSTS:
                return ("local_verified", True, f"Direct loopback endpoint ({host}).")
            return ("unverified", False, f"Non-loopback destination ({host or 'unknown'}); downstream locality is unverified.")
        # Borg gateway or any custom gateway:
        if headers is not None:
            attested = (headers.get("x-borg-locality") or "").strip().lower()
            if attested in ("remote", "cloud"):
                return ("remote_cloud", False, "Borg gateway reported non-local downstream execution.")
            if attested == "local":
                return ("local_verified", True, "Borg gateway attested local-only downstream execution (x-borg-locality: local).")
        if host in LOOPBACK_HOSTS:
            trusted, detail = self._config_disables_nonlocal_routes()
            if trusted:
                return ("local_verified", True, detail)
            return (
                "unverified",
                False,
                "Local gateway URL does not prove downstream inference stays local; blocked in strict Local-only mode.",
            )
        return ("unverified", False, f"Non-loopback destination ({host or 'unknown'}); downstream locality is unverified.")

    def _effective_route_for_policy(self, workspace: str, provider_id: str) -> ProviderRoute | None:
        route = self._base_specs(workspace).get(provider_id)
        if route is None:
            return None
        cached = self._cache.get(workspace, {}).get(provider_id)
        if cached is not None:
            if cached.locality_status == "remote_cloud":
                route.locality_status = "remote_cloud"
                route.locality_verified = False
                route.locality_detail = cached.locality_detail
            elif cached.locality_status == "local_verified" and "x-borg-locality: local" in cached.locality_detail:
                route.locality_status = "local_verified"
                route.locality_verified = True
                route.locality_detail = cached.locality_detail
        return route

    def enforce_local_only(self, workspace: str, provider_id: str) -> None:
        if not self.settings.local_only(workspace):
            return
        route = self._effective_route_for_policy(workspace, provider_id)
        if route is None:
            raise LocalOnlyPolicyError(f"Unknown provider '{provider_id}' blocked by strict Local-only policy.")
        if not route.locality_verified:
            raise LocalOnlyPolicyError(
                f"Strict Local-only policy blocked {route.label}: {route.locality_detail} No fallback provider was called."
            )

    # -- specs / checks ------------------------------------------------------------
    def _base_specs(self, workspace: str) -> dict[str, ProviderRoute]:
        borg = "http://127.0.0.1:8080/v1"
        lm = "http://127.0.0.1:1234/v1"
        ollama = "http://127.0.0.1:11434/v1"
        openai = "https://api.openai.com/v1"
        borg_key, borg_source = self.borg_key()
        openai_key, openai_source = self.openai_key(workspace)
        specs = {
            "borg": ProviderRoute(
                id="borg",
                label=PROVIDER_LABELS["borg"],
                kind="local_gateway",
                base_url=borg,
                destination=borg,
                configured=bool(borg_key),
                key_source=borg_source,
                worker=NOT_REPORTED,
            ),
            "lmstudio": ProviderRoute(
                id="lmstudio",
                label=PROVIDER_LABELS["lmstudio"],
                kind="local",
                base_url=lm,
                destination=lm,
                configured=True,
                key_source="no key required (loopback)",
                worker=NOT_REPORTED,
            ),
            "ollama": ProviderRoute(
                id="ollama",
                label=PROVIDER_LABELS["ollama"],
                kind="local",
                base_url=ollama,
                destination=ollama,
                configured=True,
                key_source="no key required (loopback)",
                worker=NOT_REPORTED,
            ),
            "openai": ProviderRoute(
                id="openai",
                label=PROVIDER_LABELS["openai"],
                kind="cloud",
                base_url=openai,
                destination=openai,
                configured=bool(openai_key),
                key_source=openai_source,
                cloud=True,
                worker=NOT_REPORTED,
            ),
        }
        for pid, route in specs.items():
            route.locality_status, route.locality_verified, route.locality_detail = self.evaluate_locality(workspace, pid, route)
        return specs

    def routes(self, workspace: str) -> list[ProviderRoute]:
        base = self._base_specs(workspace)
        cached = self._cache.get(workspace, {})
        result = []
        for pid in PROVIDER_ORDER:
            route = base[pid]
            if pid in cached:
                # Refresh credential, destination, and config-derived locality so changes are reflected immediately.
                old = cached[pid]
                old.key_source = route.key_source
                old.configured = route.configured
                old.destination = route.destination or route.base_url
                header_attested = old.locality_status == "remote_cloud" or (
                    old.locality_status == "local_verified" and "x-borg-locality: local" in old.locality_detail
                )
                if not header_attested:
                    old.locality_status = route.locality_status
                    old.locality_verified = route.locality_verified
                    old.locality_detail = route.locality_detail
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

    def _query_lms_ps(self) -> list[str] | None:
        lms_bin = find_lms_bin()
        if not lms_bin:
            return None
        try:
            proc = subprocess.run(
                [lms_bin, "ps", "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        try:
            payload = json.loads(proc.stdout.strip() or "[]")
        except ValueError:
            return None
        return _parse_lms_ps_payload(payload)

    def lmstudio_loaded_models(self, workspace: str = PERSONAL) -> dict[str, Any]:
        """Detect which model(s) are currently loaded in LM Studio (never claims server live when off)."""
        base = self._base_specs(workspace)["lmstudio"]
        base_url = base.base_url.rstrip("/")
        origin = base_url[:-3] if base_url.endswith("/v1") else base_url
        headers, _ = self._headers("lmstudio", workspace)
        server_reachable = False
        v1_models: list[str] = []
        latency_ms: float | None = None
        t0 = time.perf_counter()
        try:
            with httpx.Client(headers=headers, timeout=httpx.Timeout(2.5, connect=1.5), follow_redirects=False) as client:
                resp = client.get(origin + "/api/v0/models")
                latency_ms = round((time.perf_counter() - t0) * 1000, 1)
                server_reachable = True
                if resp.status_code == 200:
                    try:
                        parsed = _parse_lmstudio_v0_models(resp.json())
                    except ValueError:
                        parsed = None
                    if parsed is not None:
                        v0_loaded, _ = parsed
                        if len(v0_loaded) > 1:
                            lms_order = self._query_lms_ps()
                            if lms_order:
                                ordered = [m for m in lms_order if m in v0_loaded]
                                ordered.extend(m for m in v0_loaded if m not in ordered)
                                v0_loaded = ordered
                        route = ProviderRoute(**base.to_dict())
                        route.checked_at = time.time()
                        route.latency_ms = latency_ms
                        route.endpoint_reachable = True
                        route.models = list(v0_loaded)
                        route.model_listed = bool(v0_loaded)
                        route.live = bool(v0_loaded)
                        if not v0_loaded:
                            route.completion_ok = False
                            route.completion_verified = False
                        detail = (
                            f"Live: {len(v0_loaded)} loaded model(s) in LM Studio ({', '.join(v0_loaded)})."
                            if v0_loaded
                            else "LM Studio server is reachable, but no model is currently loaded."
                        )
                        route.detail = redact_text(detail)
                        route.error = "" if v0_loaded else route.detail
                        self._remember(workspace, route)
                        return {
                            "models": v0_loaded,
                            "active_model": v0_loaded[0] if v0_loaded else "",
                            "source": "http_v0",
                            "server_reachable": True,
                            "detail": route.detail,
                        }
                elif resp.status_code in (404, 405):
                    # /api/v0/models returned 404/405: do not invent a fake loaded model list from /v1/models here.
                    # /v1/models is only a last-resort fallback when neither /v0 nor lms ps data is available, and
                    # even then it only lists chat-capable models — it must not overwrite the loaded-only LM Studio list.
                    v1_resp = client.get(base_url + "/models")
                    if v1_resp.status_code == 200:
                        try:
                            v1_data = v1_resp.json()
                        except ValueError:
                            v1_data = None
                        if isinstance(v1_data, dict) and isinstance(v1_data.get("data"), list):
                            v1_models = sorted(
                                dict.fromkeys(
                                    str(m.get("id"))
                                    for m in v1_data["data"]
                                    if isinstance(m, dict)
                                    and m.get("id")
                                    and str(m.get("type") or "").strip().lower() not in ("embeddings", "embedding")
                                    and not _embedding_model(str(m.get("id")))
                                )
                            )
        except httpx.HTTPError:
            server_reachable = False

        lms_loaded = self._query_lms_ps()
        if lms_loaded is not None:
            route = ProviderRoute(**base.to_dict())
            route.checked_at = time.time()
            route.latency_ms = latency_ms
            route.endpoint_reachable = server_reachable
            route.models = list(lms_loaded)
            route.model_listed = bool(lms_loaded)
            route.live = bool(server_reachable and lms_loaded)
            if not route.live:
                route.completion_ok = False
                route.completion_verified = False
            if lms_loaded and not server_reachable:
                detail = (
                    f"Loaded in LM Studio: {', '.join(lms_loaded)}. Local server at {base_url} is off — "
                    "enable Local Server in LM Studio or run 'lms server start' to send prompts."
                )
            elif lms_loaded and server_reachable:
                detail = f"Live: {len(lms_loaded)} loaded model(s) in LM Studio ({', '.join(lms_loaded)})."
            else:
                detail = "No model is currently loaded in LM Studio."
            route.detail = redact_text(detail)
            route.error = "" if route.live else route.detail
            self._remember(workspace, route)
            return {
                "models": lms_loaded,
                "active_model": lms_loaded[0] if lms_loaded else "",
                "source": "lms_cli",
                "server_reachable": server_reachable,
                "detail": route.detail,
            }

        if server_reachable and v1_models:
            route = ProviderRoute(**base.to_dict())
            route.checked_at = time.time()
            route.latency_ms = latency_ms
            route.endpoint_reachable = True
            route.models = list(v1_models)
            route.model_listed = True
            route.live = True
            route.detail = redact_text(f"Live: {len(v1_models)} model(s) reported by {base_url}.")
            route.error = ""
            self._remember(workspace, route)
            return {
                "models": v1_models,
                "active_model": v1_models[0],
                "source": "http_v1",
                "server_reachable": True,
                "detail": route.detail,
            }

        return {
            "models": [],
            "active_model": "",
            "source": "unavailable",
            "server_reachable": server_reachable,
            "detail": redact_text(f"LM Studio is not running at {base_url} and no loaded model was found."),
        }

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
        route.endpoint_reachable = False
        route.model_listed = False
        route.completion_verified = False
        route.completion_ok = False
        route.live = False
        route.latency_ms = None
        route.models = []
        route.requested_model = model or ""
        route.model_mismatch = False
        route.ttfo_ms = None
        route.served_model = ""
        route.worker = NOT_REPORTED
        route.destination = route.base_url
        route.error = ""
        route.detail = ""
        effective = self._effective_route_for_policy(workspace, provider_id)
        if effective is not None:
            route.locality_status = effective.locality_status
            route.locality_verified = effective.locality_verified
            route.locality_detail = effective.locality_detail
        else:
            route.locality_status, route.locality_verified, route.locality_detail = self.evaluate_locality(workspace, provider_id, route)
        if completion:
            try:
                self.enforce_local_only(workspace, provider_id)
            except LocalOnlyPolicyError as exc:
                route.error = redact_text(str(exc))
                route.detail = route.error
                route.completion_ok = False
                route.completion_verified = False
                self._remember(workspace, route)
                return route
        if provider_id == "openai" and not route.configured:
            route.detail = "OpenAI API key is not set. Billing and credentials are separate from ChatGPT."
            route.error = route.detail
            self._remember(workspace, route)
            return route
        headers, auth_err = self._headers(provider_id, workspace)
        if auth_err:
            route.detail = redact_text(auth_err)
            route.error = route.detail
            route.configured = False
            self._remember(workspace, route)
            return route
        t0 = time.perf_counter()
        try:
            with httpx.Client(headers=headers, timeout=httpx.Timeout(8.0, connect=3.0), follow_redirects=False) as client:
                resp = client.get(route.base_url.rstrip("/") + "/models")
            route.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            route.endpoint_reachable = True
            route.locality_status, route.locality_verified, route.locality_detail = self.evaluate_locality(
                workspace, provider_id, route, headers=getattr(resp, "headers", None)
            )
            if resp.status_code in (401, 403):
                route.live = False
                route.model_listed = False
                route.detail = redact_text(f"{route.label} is reachable but rejected the credential (HTTP {resp.status_code}).")
                route.error = route.detail
                self._remember(workspace, route)
                return route
            if resp.status_code >= 400:
                route.live = False
                route.model_listed = False
                route.detail = redact_text(f"{route.label} returned HTTP {resp.status_code} from /models.")
                route.error = route.detail
                self._remember(workspace, route)
                return route
            try:
                data = resp.json()
            except ValueError:
                route.live = False
                route.model_listed = False
                route.detail = f"{route.label} returned invalid JSON from /models."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            if not isinstance(data, dict):
                route.live = False
                route.model_listed = False
                route.detail = f"{route.label} returned an unexpected /models payload."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            raw_data = data.get("data")
            models = [
                str(m.get("id"))
                for m in (raw_data if isinstance(raw_data, list) else [])
                if isinstance(m, dict) and m.get("id") and not _embedding_model(str(m.get("id")))
            ]
            route.models = sorted(dict.fromkeys(models))
            if not route.models:
                route.live = False
                route.model_listed = False
                route.detail = f"{route.label} is reachable, but it reports no chat models."
                route.error = route.detail
                self._remember(workspace, route)
                return route
            if model and model not in route.models:
                route.live = False
                route.model_listed = False
                route.completion_ok = False
                route.completion_verified = False
                route.detail = redact_text(f"Requested model '{model}' is not listed by {route.label}.")
                route.error = route.detail
                self._remember(workspace, route)
                return route
            route.model_listed = True
            route.live = True
            route.configured = True
            route.detail = f"Live: {len(route.models)} model(s) reported by {route.base_url}."
            if not completion:
                if self.settings.local_only(workspace) and not route.locality_verified:
                    route.detail = redact_text(f"{route.detail} Strict Local-only policy blocks prompts: {route.locality_detail}")
                self._remember(workspace, route)
                return route
            if self.settings.local_only(workspace) and not route.locality_verified:
                route.error = redact_text(
                    f"Strict Local-only policy blocked {route.label}: {route.locality_detail} No fallback provider was called."
                )
                route.detail = route.error
                route.completion_ok = False
                route.completion_verified = False
                self._remember(workspace, route)
                return route
            probe_model = model if model else route.models[0]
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
                route.locality_status, route.locality_verified, route.locality_detail = self.evaluate_locality(
                    workspace, provider_id, route, headers=getattr(c, "headers", None)
                )
                if c.status_code >= 400:
                    msg = _error_message(c)
                    route.completion_ok = False
                    route.completion_verified = False
                    route.ttfo_ms = None
                    route.detail = redact_text(f"Models are live, but a completion failed (HTTP {c.status_code}): {msg}")
                    route.error = route.detail
                    self._remember(workspace, route)
                    return route
                payload = c.json()
                if not isinstance(payload, dict):
                    raise ValueError("non-dict completion payload")
                route.completion_ok = True
                route.completion_verified = True
                route.ttfo_ms = route.latency_ms
                route.served_model = _model_from_payload(payload)
                route.model_mismatch = bool(route.served_model != NOT_REPORTED and route.served_model != probe_model)
                route.worker = _worker_from_headers(c.headers)
                if route.model_mismatch:
                    detail = (
                        f"Live completion passed in {route.latency_ms:.0f} ms (non-streaming TTFO: {route.ttfo_ms:.0f} ms). "
                        f"Unexpected served model: requested {probe_model}, got {route.served_model}. "
                        f"Worker: {route.worker}."
                    )
                else:
                    detail = (
                        f"Live completion passed in {route.latency_ms:.0f} ms using {probe_model} "
                        f"(non-streaming TTFO: {route.ttfo_ms:.0f} ms). "
                        f"Served model: {route.served_model}. {route.worker}."
                    )
                if self.settings.local_only(workspace) and not route.locality_verified:
                    detail += f" Locality warning: {route.locality_detail}"
                route.detail = redact_text(detail)
            except httpx.TimeoutException:
                route.completion_ok = False
                route.completion_verified = False
                route.ttfo_ms = None
                route.detail = "Models are live, but the completion timed out. The model may still be loading."
                route.error = route.detail
            except httpx.HTTPError as exc:
                route.completion_ok = False
                route.completion_verified = False
                route.ttfo_ms = None
                route.detail = redact_text(f"Models are live, but the completion failed: {type(exc).__name__}: {exc}")
                route.error = route.detail
            except ValueError:
                route.completion_ok = False
                route.completion_verified = False
                route.ttfo_ms = None
                route.detail = "Models are live, but the completion response was not valid JSON."
                route.error = route.detail
        except httpx.ConnectError:
            route.live = False
            route.detail = redact_text(f"No service is listening at {route.base_url}. Start it or choose another provider.")
            route.error = route.detail
        except httpx.TimeoutException:
            route.live = False
            route.detail = redact_text(f"{route.label} did not answer within 8 seconds at {route.base_url}.")
            route.error = route.detail
        except httpx.HTTPError as exc:
            route.live = False
            route.detail = redact_text(f"{route.label} check failed: {type(exc).__name__}: {exc}")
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
            route.destination = base.destination or base.base_url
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
        self.enforce_local_only(workspace, provider_id)
        route = self._base_specs(workspace).get(provider_id)
        if route is None:
            raise ValueError(f"Unknown provider: {provider_id}")
        if provider_id == "openai" and not route.configured:
            raise RuntimeError("OpenAI API key is not set for this workspace.")
        headers, auth_err = self._headers(provider_id, workspace)
        if auth_err:
            raise RuntimeError(redact_text(auth_err))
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
            raise RuntimeError(redact_text(f"{route.label} is not reachable: {type(exc).__name__}: {exc}")) from exc
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        if provider_id == "borg":
            loc_status, loc_verified, loc_detail = self.evaluate_locality(
                workspace, provider_id, route, headers=getattr(resp, "headers", None)
            )
            if loc_status == "remote_cloud":
                cached = self._cache.setdefault(workspace, {}).get(provider_id)
                if cached is not None:
                    cached.locality_status = loc_status
                    cached.locality_verified = loc_verified
                    cached.locality_detail = loc_detail
                else:
                    route.locality_status = loc_status
                    route.locality_verified = loc_verified
                    route.locality_detail = loc_detail
                    self._remember(workspace, route)
        if resp.status_code >= 400:
            msg = _error_message(resp)
            raise RuntimeError(redact_text(f"{route.label} returned HTTP {resp.status_code}: {msg}"))
        payload = resp.json()
        choices = payload.get("choices") or []
        if not choices:
            raise RuntimeError(f"{route.label} returned no choices.")
        content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
        served_model = _model_from_payload(payload)
        return {
            "content": content,
            "served_model": served_model,
            "worker": _worker_from_headers(resp.headers),
            "latency_ms": latency_ms,
            "ttfo_ms": latency_ms,
            "model_mismatch": bool(served_model != NOT_REPORTED and served_model != model),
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
