"""Configuration management for Roo Proxy."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_DIR = Path.home() / ".config" / "roo-proxy"
DEFAULT_CONFIG_FILE = DEFAULT_CONFIG_DIR / "config.yaml"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


@dataclass
class ProviderConfig:
    """Configuration for a single AI provider."""

    name: str
    base_url: str
    api_key: str = ""
    enabled: bool = True
    priority: int = 0
    rate_limit: int = 0  # requests per minute, 0 = unlimited
    timeout: int = 120  # seconds
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderConfig:
        return cls(
            name=data["name"],
            base_url=data["base_url"],
            api_key=data.get("api_key", ""),
            enabled=data.get("enabled", True),
            priority=data.get("priority", 0),
            rate_limit=data.get("rate_limit", 0),
            timeout=data.get("timeout", 120),
            headers=data.get("headers", {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "enabled": self.enabled,
            "priority": self.priority,
            "rate_limit": self.rate_limit,
            "timeout": self.timeout,
            "headers": self.headers,
        }

    def resolve_api_key(self) -> str:
        """Resolve the API key, checking env vars if prefixed with $."""
        if self.api_key.startswith("$"):
            env_var = self.api_key[1:]
            return os.environ.get(env_var, "")
        return self.api_key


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

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProxyConfig:
        providers = [
            ProviderConfig.from_dict(p) for p in data.get("providers", [])
        ]
        return cls(
            host=data.get("host", DEFAULT_HOST),
            port=data.get("port", DEFAULT_PORT),
            log_requests=data.get("log_requests", True),
            log_file=data.get("log_file", ""),
            auth_token=data.get("auth_token", ""),
            providers=providers,
            default_provider=data.get("default_provider", ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "log_requests": self.log_requests,
            "log_file": self.log_file,
            "auth_token": self.auth_token,
            "default_provider": self.default_provider,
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
        providers=[
            ProviderConfig(
                name="openai",
                base_url="https://api.openai.com/v1",
                api_key="$OPENAI_API_KEY",
                priority=10,
            ),
            ProviderConfig(
                name="anthropic",
                base_url="https://api.anthropic.com/v1",
                api_key="$ANTHROPIC_API_KEY",
                priority=20,
            ),
            ProviderConfig(
                name="openrouter",
                base_url="https://openrouter.ai/api/v1",
                api_key="$OPENROUTER_API_KEY",
                priority=5,
            ),
        ],
        default_provider="anthropic",
    )
