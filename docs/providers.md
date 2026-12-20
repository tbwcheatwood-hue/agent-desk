# Providers and credentials

Agent Desk supports four model providers. You select one provider and one model per workspace in the top bar. Choices are independent for Personal and Coding.

There is no silent fallback between providers. If the chosen provider is down or unconfigured, the run fails honestly and shows the error. Selecting OpenAI is the only way requests go to OpenAI. ChatGPT cookies and subscription sessions are never used.

## Endpoints and credentials

| Provider | Endpoint | Credential |
| --- | --- | --- |
| Temu Borg gateway | `http://127.0.0.1:8080/v1` | `BORG_GATEWAY_KEY` environment variable, or `gateway_api_key` under `[auth]` in the TOML file at `settings.lm_swarm_config` (default lookup: repo sibling `lm-swarm.toml`, then `~/JAWBS/lm-swarm.toml`) |
| LM Studio | `http://127.0.0.1:1234/v1` | None (loopback) |
| Ollama | `http://127.0.0.1:11434/v1` | None (loopback) |
| OpenAI API | `https://api.openai.com/v1` | `OPENAI_API_KEY` environment variable, an OpenAI key entered per workspace in Setup, or `OPENAI_API_KEY` in that workspace's profile `.env` |

## OpenAI key handling

Enter OpenAI keys under **Setup → Keys and providers**, separately for Personal and Coding.

- **Session only (default)**: the key stays in memory for this app process. It is not written to disk. If an older remembered key exists in that profile's `.env`, it is removed.
- **Remember in profile .env**: the key is written only to that workspace's profile `.env` with mode 0600.
- **Clear**: removes the key from memory and from that workspace's `.env`.

Agent Desk never puts API keys in `settings.json`, SQLite, timelines, logs, or exported artifacts. The `OPENAI_API_KEY` environment variable, when set, takes precedence over stored keys.

## Borg key handling

The Borg gateway key is read at runtime from `BORG_GATEWAY_KEY`, or from the TOML config named by `settings.lm_swarm_config`. The default config lookup checks a sibling `lm-swarm.toml` next to the checkout, then `~/JAWBS/lm-swarm.toml`. The key is passed to Hermes in the generated profile environment with mode 0600 and is never displayed in the UI or stored in the Agent Desk database.

## Live checks

Setup runs real checks against the selected provider:

- **Quick check** calls the provider's models endpoint and records latency and available models. Embedding-only models are filtered out of the picker.
- **Run full check (real model reply)** sends an actual completion through the selected provider and model.
- A provider badge is `LIVE` only after a real request succeeds. Failures show as `FAILED`, `DENIED`, or `UNAVAILABLE` with the underlying message.

Provider setup can be checked before any run. For a run, Hermes calls the same local endpoint through its generated `custom:<provider>` configuration.

### Top-bar provider controls

- **Test** runs `check_provider` for the selected workspace/provider/model with a real completion (`completion=True`) and shows the live result in the status line. It never changes the provider selection or falls back.
- **↻** refreshes the provider's model list from its `/models` endpoint (embedding models are filtered out) and updates the model picker. If the provider is unavailable, the existing selection stays and the error is shown.
- Setup's **Keys and providers** tab remains the place to enter or clear OpenAI keys and run full multi-check live checks.

## Recommended local setup

1. Start the provider: the Borg gateway on `127.0.0.1:8080`, LM Studio on `127.0.0.1:1234`, or Ollama on `127.0.0.1:11434`. Load at least one chat model that supports tool calling if you plan to use Coding.
2. Open **Setup & live checks**, pick the provider and model, then run **Run live checks** (and the full check when you want a real reply).
3. For Coding, also pass the Tim's MCP Bridge check: it needs `~/.local/bin/tim-mcp-bridge` and one approved project folder.

Ollama was not listening during the recorded live verification, and OpenAI/LM Studio/Ollama completions were not live tested. Use `scripts/live_verify.py --provider NAME` when you have the service and credential available; follow [verification.md](verification.md). See the honest matrix in [development.md](development.md#verification-matrix).
