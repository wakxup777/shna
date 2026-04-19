"""Configuration management for Roo Proxy."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_DIR = Path.home() / ".config" / "roo-proxy"
DEFAULT_CONFIG_FILE = DEFAULT_CONFIG_DIR / "config.yaml"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8080

# Supported API formats
FORMAT_OPENAI = "openai"
FORMAT_ANTHROPIC = "anthropic"
FORMAT_OPENAI_RESPONSES = "openai-responses"

# Provider-to-format mapping
PROVIDER_FORMATS = {
    "openai": FORMAT_OPENAI,
    "anthropic": FORMAT_ANTHROPIC,
    "openrouter": FORMAT_OPENAI,
    "together": FORMAT_OPENAI,
    "groq": FORMAT_OPENAI,
    "deepseek": FORMAT_OPENAI,
    "mistral": FORMAT_OPENAI,
    "ollama": FORMAT_OPENAI,
    "custom": FORMAT_OPENAI,
}

# Default Anthropic headers
ANTHROPIC_DEFAULT_HEADERS = {
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "interleaved-thinking-2025-05-14",
    "anthropic-dangerous-direct-browser-access": "true",
}


@dataclass
class ProviderConfig:
    """Configuration for a single AI provider."""

    name: str
    base_url: str
    api_key: str = ""
    api_format: str = ""  # openai, anthropic, openai-responses - auto-detected if empty
    enabled: bool = True
    priority: int = 0
    rate_limit: int = 0  # requests per minute, 0 = unlimited
    timeout: int = 300  # seconds
    headers: dict[str, str] = field(default_factory=dict)
    models: list[str] = field(default_factory=list)  # available models for this provider

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderConfig:
        return cls(
            name=data["name"],
            base_url=data["base_url"],
            api_key=data.get("api_key", ""),
            api_format=data.get("api_format", ""),
            enabled=data.get("enabled", True),
            priority=data.get("priority", 0),
            rate_limit=data.get("rate_limit", 0),
            timeout=data.get("timeout", 300),
            headers=data.get("headers", {}),
            models=data.get("models", []),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "api_format": self.api_format,
            "enabled": self.enabled,
            "priority": self.priority,
            "rate_limit": self.rate_limit,
            "timeout": self.timeout,
            "headers": self.headers,
            "models": self.models,
        }

    def resolve_api_key(self) -> str:
        """Resolve the API key, checking env vars if prefixed with $."""
        if self.api_key.startswith("$"):
            env_var = self.api_key[1:]
            return os.environ.get(env_var, "")
        return self.api_key

    def get_format(self) -> str:
        """Get the API format for this provider."""
        if self.api_format:
            return self.api_format
        return PROVIDER_FORMATS.get(self.name, FORMAT_OPENAI)


@dataclass
class CorsConfig:
    """CORS configuration."""

    enabled: bool = True
    allow_origins: list[str] = field(default_factory=lambda: [
        "*",
        "https://app.roocode.com",
        "http://localhost:*",
        "http://127.0.0.1:*",
    ])
    allow_methods: list[str] = field(default_factory=lambda: [
        "GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH",
    ])
    allow_headers: list[str] = field(default_factory=lambda: ["*"])
    expose_headers: list[str] = field(default_factory=lambda: [
        "x-request-id", "x-ratelimit-remaining", "x-ratelimit-reset",
    ])
    max_age: int = 86400

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CorsConfig:
        return cls(
            enabled=data.get("enabled", True),
            allow_origins=data.get("allow_origins", ["*", "https://app.roocode.com", "http://localhost:*", "http://127.0.0.1:*"]),
            allow_methods=data.get("allow_methods", ["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"]),
            allow_headers=data.get("allow_headers", ["*"]),
            expose_headers=data.get("expose_headers", []),
            max_age=data.get("max_age", 86400),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "allow_origins": self.allow_origins,
            "allow_methods": self.allow_methods,
            "allow_headers": self.allow_headers,
            "expose_headers": self.expose_headers,
            "max_age": self.max_age,
        }


@dataclass
class ProxyConfig:
    """Top-level proxy configuration."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    log_requests: bool = True
    log_file: str = ""
    auth_token: str = ""
    providers: list[ProviderConfig] = field(default_factory=list)
    default_provider: str = ""
    cors: CorsConfig = field(default_factory=CorsConfig)
    translate_formats: bool = True  # auto-translate between OpenAI and Anthropic formats

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProxyConfig:
        providers = [
            ProviderConfig.from_dict(p) for p in data.get("providers", [])
        ]
        cors_data = data.get("cors", {})
        cors = CorsConfig.from_dict(cors_data) if cors_data else CorsConfig()
        return cls(
            host=data.get("host", DEFAULT_HOST),
            port=data.get("port", DEFAULT_PORT),
            log_requests=data.get("log_requests", True),
            log_file=data.get("log_file", ""),
            auth_token=data.get("auth_token", ""),
            providers=providers,
            default_provider=data.get("default_provider", ""),
            cors=cors,
            translate_formats=data.get("translate_formats", True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "log_requests": self.log_requests,
            "log_file": self.log_file,
            "auth_token": self.auth_token,
            "default_provider": self.default_provider,
            "translate_formats": self.translate_formats,
            "cors": self.cors.to_dict(),
            "providers": [p.to_dict() for p in self.providers],
        }

    def get_provider(self, name: str) -> ProviderConfig | None:
        """Get a provider by name."""
        for p in self.providers:
            if p.name == name:
                return p
        return None

    def get_active_provider(self) -> ProviderConfig | None:
        """Get the default or highest-priority enabled provider."""
        if self.default_provider:
            provider = self.get_provider(self.default_provider)
            if provider and provider.enabled:
                return provider
        enabled = [p for p in self.providers if p.enabled]
        if not enabled:
            return None
        return sorted(enabled, key=lambda p: p.priority, reverse=True)[0]


def load_config(path: Path | None = None) -> ProxyConfig:
    """Load configuration from a YAML file."""
    config_path = path or DEFAULT_CONFIG_FILE
    if not config_path.exists():
        return ProxyConfig()
    with open(config_path) as f:
        data = yaml.safe_load(f) or {}
    return ProxyConfig.from_dict(data)


def save_config(config: ProxyConfig, path: Path | None = None) -> None:
    """Save configuration to a YAML file."""
    config_path = path or DEFAULT_CONFIG_FILE
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w") as f:
        yaml.dump(config.to_dict(), f, default_flow_style=False, sort_keys=False)


def generate_default_config() -> ProxyConfig:
    """Generate a default configuration with common providers."""
    return ProxyConfig(
        host=DEFAULT_HOST,
        port=DEFAULT_PORT,
        log_requests=True,
        translate_formats=True,
        cors=CorsConfig(),
        providers=[
            ProviderConfig(
                name="anthropic",
                base_url="https://api.anthropic.com",
                api_key="$ANTHROPIC_API_KEY",
                api_format=FORMAT_ANTHROPIC,
                priority=20,
                models=[
                    "claude-sonnet-4-20250514",
                    "claude-opus-4-20250514",
                    "claude-3-5-haiku-20241022",
                ],
            ),
            ProviderConfig(
                name="openai",
                base_url="https://api.openai.com",
                api_key="$OPENAI_API_KEY",
                api_format=FORMAT_OPENAI,
                priority=10,
                models=[
                    "gpt-4o",
                    "gpt-4o-mini",
                    "o3-mini",
                ],
            ),
            ProviderConfig(
                name="openrouter",
                base_url="https://openrouter.ai/api",
                api_key="$OPENROUTER_API_KEY",
                api_format=FORMAT_OPENAI,
                priority=5,
                models=[],
            ),
        ],
        default_provider="anthropic",
    )
