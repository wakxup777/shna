# Roo Proxy

A localhost AI proxy manager for [Roo Code](https://roocode.com), designed for Kali Linux and other Linux distributions.

Roo Proxy sits between Roo Code and your AI providers (OpenAI, Anthropic, OpenRouter, etc.), giving you a single local endpoint to manage API keys, switch providers, enforce rate limits, and log requests.

## Features

- **Single endpoint** -- Point Roo Code at `http://127.0.0.1:8080/v1` and manage everything from the proxy
- **Multi-provider support** -- Route requests to OpenAI, Anthropic, OpenRouter, or any OpenAI-compatible API
- **Provider switching** -- Change providers without reconfiguring Roo Code (via config or `X-Provider` header)
- **API key management** -- Store keys in config or reference environment variables (`$OPENAI_API_KEY`)
- **Rate limiting** -- Per-provider rate limits to stay within quotas
- **Request logging** -- Log all proxied requests for debugging and auditing
- **Auth token** -- Optional `X-Proxy-Auth` header to secure the proxy on shared machines
- **Streaming support** -- Full SSE streaming pass-through for chat completions

## Installation

### Quick install (Kali Linux / Debian)

```bash
git clone https://github.com/SHnan811/shna.git
cd shna/roo-proxy
chmod +x install.sh
./install.sh
```

### Manual install

```bash
python3 -m venv ~/.local/share/roo-proxy/venv
~/.local/share/roo-proxy/venv/bin/pip install ./roo-proxy
```

### Development install

```bash
cd roo-proxy
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

## Usage

### Initialize configuration

```bash
roo-proxy init
```

This creates `~/.config/roo-proxy/config.yaml` with default provider templates.

### Edit configuration

```yaml
host: 127.0.0.1
port: 8080
log_requests: true
auth_token: ''
default_provider: anthropic
providers:
  - name: anthropic
    base_url: https://api.anthropic.com/v1
    api_key: $ANTHROPIC_API_KEY
    enabled: true
    priority: 20
  - name: openai
    base_url: https://api.openai.com/v1
    api_key: $OPENAI_API_KEY
    enabled: true
    priority: 10
  - name: openrouter
    base_url: https://openrouter.ai/api/v1
    api_key: $OPENROUTER_API_KEY
    enabled: true
    priority: 5
```

API keys can be set directly or referenced as environment variables with the `$` prefix.

### Start the proxy

```bash
roo-proxy start
```

Options:
- `--host` / `--port` -- Override bind address
- `--config` / `-c` -- Use a custom config file
- `--verbose` / `-v` -- Enable debug logging

### Configure Roo Code

In Roo Code settings, set the API base URL to:

```
http://127.0.0.1:8080/v1
```

Roo Code will send requests to your local proxy, which forwards them to the configured provider.

### Manage providers via CLI

```bash
# List current configuration
roo-proxy status

# Add a provider
roo-proxy add-provider ollama http://localhost:11434/v1 --priority 15

# Remove a provider
roo-proxy remove-provider openrouter

# Switch default provider
roo-proxy set-default openai
```

### Select provider per-request

Send the `X-Provider` header to route a specific request:

```bash
curl http://127.0.0.1:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "X-Provider: openai" \
  -d '{"model":"gpt-4","messages":[{"role":"user","content":"hello"}]}'
```

## API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /health` | Health check |
| `GET /status` | Proxy status and uptime |
| `GET /providers` | List configured providers |
| `/v1/*` | Proxied AI API requests |

## Security

- The proxy binds to `127.0.0.1` by default (localhost only)
- Set `auth_token` in config to require `X-Proxy-Auth` header on all proxied requests
- API keys stored in config should have restricted file permissions (`chmod 600`)

## Running Tests

```bash
cd roo-proxy
pip install -e '.[dev]'
pytest -v
```

## License

MIT
