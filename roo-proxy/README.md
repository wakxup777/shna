# Roo Proxy

A multi-format AI proxy that translates between OpenAI and Anthropic API formats, with full CORS support for browser-based tools like [app.roocode.com](https://app.roocode.com).

Inspired by [9router](https://github.com/decolua/9router)'s approach to multi-provider AI routing.

## What It Does

Roo Proxy sits between your AI client (Roo Code, Claude CLI, OpenClaw, Antigravity, or any OpenAI/Anthropic-compatible tool) and your AI providers. It gives you:

- **A single local endpoint** that speaks both OpenAI and Anthropic formats
- **Automatic format translation** -- send OpenAI format, proxy routes to Anthropic (and vice versa)
- **Browser CORS support** -- use it with app.roocode.com or any web-based AI interface
- **Multi-provider routing** -- switch between providers without reconfiguring your client

## Features

- **Dual-format endpoints** -- `/v1/chat/completions` (OpenAI) and `/v1/messages` (Anthropic)
- **Format auto-translation** -- OpenAI requests automatically converted for Anthropic providers (and reverse)
- **Full streaming support** -- SSE streaming with cross-format translation
- **CORS enabled by default** -- works with `app.roocode.com`, `localhost`, and custom origins
- **Models endpoint** -- `/v1/models` aggregates models from all providers
- **Tool/function calling** -- translates tool definitions and results between formats
- **Rate limiting** -- per-provider rate limits
- **Auth token** -- optional `X-Proxy-Auth` or `Authorization: Bearer` header
- **Request logging** -- log all proxied requests for debugging

## Quick Start

### Install

```bash
git clone https://github.com/wakxup777/shna.git
cd shna/roo-proxy
chmod +x install.sh
./install.sh
```

### Or install manually

```bash
cd roo-proxy
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

### Initialize config

```bash
roo-proxy init
```

This creates `~/.config/roo-proxy/config.yaml` with default providers.

### Add your API key

Edit the config or set environment variables:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
# or
export OPENAI_API_KEY="sk-..."
```

### Start the proxy

```bash
roo-proxy start
```

You'll see:

```
Roo Proxy v0.2.0
  Listening on: http://0.0.0.0:8080
  Active provider: anthropic
  Format: anthropic
  Format translation: enabled
  CORS: enabled

Endpoints:
  OpenAI:    http://0.0.0.0:8080/v1/chat/completions
  Anthropic: http://0.0.0.0:8080/v1/messages
  Models:    http://0.0.0.0:8080/v1/models
  Health:    http://0.0.0.0:8080/health
```

## Usage with AI Tools

### With app.roocode.com

Set the API base URL to your proxy address:

```
http://YOUR_IP:8080/v1
```

CORS is enabled by default, so browser-based access works out of the box.

### With Roo Code (VS Code extension)

In Roo Code settings, set the API base URL:

```
http://127.0.0.1:8080/v1
```

### With Claude CLI / Antigravity

Point your CLI tool at the proxy's Anthropic endpoint:

```bash
# The proxy accepts Anthropic format on /v1/messages
# and can route it to any provider (OpenAI, Anthropic, OpenRouter, etc.)
export ANTHROPIC_BASE_URL=http://127.0.0.1:8080
```

### With OpenClaw / any OpenAI-compatible client

```bash
export OPENAI_BASE_URL=http://127.0.0.1:8080/v1
```

## How Format Translation Works

When your client sends an **OpenAI-format** request to `/v1/chat/completions` but your active provider is **Anthropic**, the proxy:

1. Receives the OpenAI chat completions request
2. Translates it to Anthropic messages format (extracts system messages, converts tools, etc.)
3. Forwards to `api.anthropic.com/v1/messages`
4. Translates the Anthropic response back to OpenAI format
5. Returns OpenAI-format response to your client

The reverse also works: send Anthropic format to `/v1/messages` and route to an OpenAI provider.

### What Gets Translated

| Feature | OpenAI -> Anthropic | Anthropic -> OpenAI |
|---------|-------------------|-------------------|
| Messages | system role -> system param | system param -> system role |
| Tools | function definitions -> input_schema | input_schema -> function defs |
| Tool calls | tool_calls -> tool_use blocks | tool_use -> tool_calls |
| Images | image_url -> image source | image source -> image_url |
| Streaming | SSE chunks translated | SSE events translated |
| Stop reason | stop/length/tool_calls | end_turn/max_tokens/tool_use |

## Configuration

```yaml
host: 0.0.0.0
port: 8080
log_requests: true
auth_token: ''
default_provider: anthropic
translate_formats: true

cors:
  enabled: true
  allow_origins:
    - '*'
    - https://app.roocode.com
    - http://localhost:*

providers:
  - name: anthropic
    base_url: https://api.anthropic.com
    api_key: $ANTHROPIC_API_KEY
    api_format: anthropic
    enabled: true
    priority: 20
    models:
      - claude-sonnet-4-20250514
      - claude-opus-4-20250514
      - claude-3-5-haiku-20241022

  - name: openai
    base_url: https://api.openai.com
    api_key: $OPENAI_API_KEY
    api_format: openai
    enabled: true
    priority: 10
    models:
      - gpt-4o
      - gpt-4o-mini
      - o3-mini

  - name: openrouter
    base_url: https://openrouter.ai/api
    api_key: $OPENROUTER_API_KEY
    api_format: openai
    enabled: true
    priority: 5
```

## CLI Commands

```bash
roo-proxy init                    # Generate default config
roo-proxy start                   # Start the proxy
roo-proxy start --port 9090       # Custom port
roo-proxy start -v                # Verbose logging
roo-proxy status                  # Show config and providers
roo-proxy add-provider NAME URL   # Add a provider
roo-proxy remove-provider NAME    # Remove a provider
roo-proxy set-default NAME        # Set default provider
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/v1/chat/completions` | POST | OpenAI chat completions (auto-translates if needed) |
| `/v1/messages` | POST | Anthropic messages (auto-translates if needed) |
| `/v1/messages/count_tokens` | POST | Token counting (Anthropic) |
| `/v1/models` | GET | List available models |
| `/v1/responses` | POST | OpenAI Responses API |
| `/v1/embeddings` | POST | Embeddings (passthrough) |
| `/v1/audio/speech` | POST | TTS (passthrough) |
| `/health` | GET | Health check |
| `/status` | GET | Proxy status and stats |
| `/providers` | GET | List configured providers |

## Headers

| Header | Description |
|--------|-------------|
| `X-Proxy-Auth` | Auth token (if configured) |
| `Authorization: Bearer TOKEN` | Alternative auth (if configured) |
| `X-Provider` | Force routing to a specific provider |

## Development

```bash
cd roo-proxy
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
pytest
```

## License

MIT
