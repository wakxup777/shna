"""Tests for configuration management."""

import os
from pathlib import Path

import pytest
import yaml

from roo_proxy.config import (
    FORMAT_ANTHROPIC,
    FORMAT_OPENAI,
    ProxyConfig,
    ProviderConfig,
    CorsConfig,
    generate_default_config,
    load_config,
    save_config,
)


class TestProviderConfig:
    def test_from_dict_minimal(self):
        data = {"name": "test", "base_url": "https://example.com/v1"}
        provider = ProviderConfig.from_dict(data)
        assert provider.name == "test"
        assert provider.base_url == "https://example.com/v1"
        assert provider.enabled is True
        assert provider.api_key == ""
        assert provider.api_format == ""
        assert provider.models == []

    def test_from_dict_full(self):
        data = {
            "name": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "api_format": "openai",
            "enabled": False,
            "priority": 10,
            "rate_limit": 60,
            "timeout": 30,
            "headers": {"X-Custom": "value"},
            "models": ["gpt-4o", "gpt-4o-mini"],
        }
        provider = ProviderConfig.from_dict(data)
        assert provider.name == "openai"
        assert provider.api_key == "sk-test"
        assert provider.api_format == "openai"
        assert provider.enabled is False
        assert provider.priority == 10
        assert provider.rate_limit == 60
        assert provider.timeout == 30
        assert provider.headers == {"X-Custom": "value"}
        assert provider.models == ["gpt-4o", "gpt-4o-mini"]

    def test_to_dict_roundtrip(self):
        data = {
            "name": "test",
            "base_url": "https://example.com",
            "api_key": "key123",
            "api_format": "openai",
            "enabled": True,
            "priority": 5,
            "rate_limit": 0,
            "timeout": 300,
            "headers": {},
            "models": [],
        }
        provider = ProviderConfig.from_dict(data)
        result = provider.to_dict()
        assert result == data

    def test_resolve_api_key_literal(self):
        provider = ProviderConfig(name="t", base_url="", api_key="sk-literal")
        assert provider.resolve_api_key() == "sk-literal"

    def test_resolve_api_key_env_var(self, monkeypatch):
        monkeypatch.setenv("MY_TEST_KEY", "sk-from-env")
        provider = ProviderConfig(name="t", base_url="", api_key="$MY_TEST_KEY")
        assert provider.resolve_api_key() == "sk-from-env"

    def test_resolve_api_key_missing_env(self, monkeypatch):
        monkeypatch.delenv("NONEXISTENT_KEY", raising=False)
        provider = ProviderConfig(name="t", base_url="", api_key="$NONEXISTENT_KEY")
        assert provider.resolve_api_key() == ""

    def test_get_format_explicit(self):
        provider = ProviderConfig(name="test", base_url="", api_format="anthropic")
        assert provider.get_format() == FORMAT_ANTHROPIC

    def test_get_format_auto_detected(self):
        provider = ProviderConfig(name="anthropic", base_url="")
        assert provider.get_format() == FORMAT_ANTHROPIC

        provider = ProviderConfig(name="openai", base_url="")
        assert provider.get_format() == FORMAT_OPENAI

        provider = ProviderConfig(name="openrouter", base_url="")
        assert provider.get_format() == FORMAT_OPENAI

    def test_get_format_unknown_defaults_openai(self):
        provider = ProviderConfig(name="unknown-provider", base_url="")
        assert provider.get_format() == FORMAT_OPENAI


class TestCorsConfig:
    def test_defaults(self):
        cors = CorsConfig()
        assert cors.enabled is True
        assert "*" in cors.allow_origins
        assert "https://app.roocode.com" in cors.allow_origins
        assert "POST" in cors.allow_methods
        assert cors.max_age == 86400


class TestProxyConfig:
    def test_defaults(self):
        cfg = ProxyConfig()
        assert cfg.host == "0.0.0.0"
        assert cfg.port == 8080
        assert cfg.providers == []
        assert cfg.translate_formats is True
        assert cfg.cors.enabled is True

    def test_get_provider(self):
        cfg = ProxyConfig(
            providers=[
                ProviderConfig(name="a", base_url="http://a"),
                ProviderConfig(name="b", base_url="http://b"),
            ]
        )
        assert cfg.get_provider("a") is not None
        assert cfg.get_provider("a").base_url == "http://a"
        assert cfg.get_provider("missing") is None

    def test_get_active_provider_default(self):
        cfg = ProxyConfig(
            default_provider="b",
            providers=[
                ProviderConfig(name="a", base_url="http://a", priority=10),
                ProviderConfig(name="b", base_url="http://b", priority=5),
            ],
        )
        active = cfg.get_active_provider()
        assert active.name == "b"

    def test_get_active_provider_by_priority(self):
        cfg = ProxyConfig(
            providers=[
                ProviderConfig(name="low", base_url="http://low", priority=1),
                ProviderConfig(name="high", base_url="http://high", priority=10),
            ],
        )
        active = cfg.get_active_provider()
        assert active.name == "high"

    def test_get_active_provider_skips_disabled(self):
        cfg = ProxyConfig(
            default_provider="disabled",
            providers=[
                ProviderConfig(name="disabled", base_url="http://d", enabled=False),
                ProviderConfig(name="fallback", base_url="http://f", priority=1),
            ],
        )
        active = cfg.get_active_provider()
        assert active.name == "fallback"

    def test_no_active_provider(self):
        cfg = ProxyConfig()
        assert cfg.get_active_provider() is None


class TestConfigIO:
    def test_save_and_load(self, tmp_path):
        config_file = tmp_path / "config.yaml"
        cfg = generate_default_config()
        save_config(cfg, config_file)

        loaded = load_config(config_file)
        assert loaded.host == cfg.host
        assert loaded.port == cfg.port
        assert len(loaded.providers) == len(cfg.providers)
        assert loaded.default_provider == cfg.default_provider
        assert loaded.translate_formats == cfg.translate_formats
        assert loaded.cors.enabled == cfg.cors.enabled

    def test_load_missing_file(self, tmp_path):
        cfg = load_config(tmp_path / "nonexistent.yaml")
        assert cfg.host == "0.0.0.0"
        assert cfg.providers == []

    def test_generate_default_has_providers(self):
        cfg = generate_default_config()
        names = [p.name for p in cfg.providers]
        assert "openai" in names
        assert "anthropic" in names
        assert "openrouter" in names

    def test_generate_default_has_formats(self):
        cfg = generate_default_config()
        for p in cfg.providers:
            assert p.api_format in (FORMAT_OPENAI, FORMAT_ANTHROPIC)

    def test_generate_default_anthropic_has_models(self):
        cfg = generate_default_config()
        anthropic = cfg.get_provider("anthropic")
        assert anthropic is not None
        assert len(anthropic.models) > 0
