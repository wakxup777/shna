"""Tests for the proxy server."""

import json

import pytest
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer

from roo_proxy.config import (
    ProxyConfig,
    ProviderConfig,
    CorsConfig,
    FORMAT_OPENAI,
    FORMAT_ANTHROPIC,
)
from roo_proxy.proxy import ProxyServer, RateLimiter, create_app


class TestRateLimiter:
    def test_unlimited(self):
        rl = RateLimiter()
        for _ in range(100):
            assert rl.is_allowed("test", 0) is True

    def test_limit_enforced(self):
        rl = RateLimiter()
        for _ in range(5):
            assert rl.is_allowed("test", 5) is True
        assert rl.is_allowed("test", 5) is False

    def test_separate_providers(self):
        rl = RateLimiter()
        for _ in range(3):
            rl.is_allowed("a", 3)
        assert rl.is_allowed("a", 3) is False
        assert rl.is_allowed("b", 3) is True


@pytest.fixture
def proxy_config():
    return ProxyConfig(
        host="127.0.0.1",
        port=0,
        providers=[
            ProviderConfig(
                name="test-provider",
                base_url="http://localhost:19999",
                api_key="test-key",
                api_format=FORMAT_OPENAI,
                priority=10,
                models=["gpt-4o", "gpt-4o-mini"],
            ),
        ],
        default_provider="test-provider",
    )


@pytest.fixture
def proxy_config_anthropic():
    return ProxyConfig(
        host="127.0.0.1",
        port=0,
        providers=[
            ProviderConfig(
                name="anthropic-provider",
                base_url="http://localhost:19999",
                api_key="test-key",
                api_format=FORMAT_ANTHROPIC,
                priority=10,
                models=["claude-sonnet-4-20250514"],
            ),
        ],
        default_provider="anthropic-provider",
    )


@pytest.fixture
def proxy_config_with_auth():
    return ProxyConfig(
        host="127.0.0.1",
        port=0,
        auth_token="secret-token",
        providers=[
            ProviderConfig(
                name="test-provider",
                base_url="http://localhost:19999",
                api_key="test-key",
                api_format=FORMAT_OPENAI,
            ),
        ],
        default_provider="test-provider",
    )


async def test_health_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/health")
    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "ok"
    assert data["version"] == "0.2.0"


async def test_status_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/status")
    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "running"
    assert data["active_provider"] == "test-provider"
    assert data["translate_formats"] is True
    assert data["cors_enabled"] is True


async def test_providers_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/providers")
    assert resp.status == 200
    data = await resp.json()
    assert len(data["providers"]) == 1
    assert data["providers"][0]["name"] == "test-provider"
    assert data["providers"][0]["has_api_key"] is True
    assert data["providers"][0]["api_format"] == FORMAT_OPENAI
    assert data["providers"][0]["models"] == ["gpt-4o", "gpt-4o-mini"]


async def test_models_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/v1/models")
    assert resp.status == 200
    data = await resp.json()
    assert data["object"] == "list"
    assert len(data["data"]) == 2
    model_ids = [m["id"] for m in data["data"]]
    assert "gpt-4o" in model_ids
    assert "gpt-4o-mini" in model_ids


async def test_cors_preflight(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.options(
        "/v1/chat/completions",
        headers={"Origin": "https://app.roocode.com"},
    )
    assert resp.status == 204
    assert "Access-Control-Allow-Origin" in resp.headers
    assert "Access-Control-Allow-Methods" in resp.headers


async def test_cors_headers_on_response(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get(
        "/health",
        headers={"Origin": "https://app.roocode.com"},
    )
    assert resp.status == 200
    assert "Access-Control-Allow-Origin" in resp.headers


async def test_auth_required(aiohttp_client, proxy_config_with_auth):
    app = create_app(proxy_config_with_auth)
    client = await aiohttp_client(app)

    # No auth header
    resp = await client.post("/v1/chat/completions", json={"model": "test"})
    assert resp.status == 401

    # Wrong auth header
    resp = await client.post(
        "/v1/chat/completions",
        json={"model": "test"},
        headers={"X-Proxy-Auth": "wrong"},
    )
    assert resp.status == 401


async def test_auth_via_bearer(aiohttp_client, proxy_config_with_auth):
    """Auth should also work via Authorization: Bearer header."""
    app = create_app(proxy_config_with_auth)
    client = await aiohttp_client(app)

    # With correct Bearer token - will fail on upstream but not on auth
    resp = await client.post(
        "/v1/chat/completions",
        json={"model": "test", "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": "Bearer secret-token"},
    )
    # Should not be 401 (will be 502 since no upstream)
    assert resp.status != 401


async def test_no_provider_configured(aiohttp_client):
    cfg = ProxyConfig(host="127.0.0.1", port=0)
    app = create_app(cfg)
    client = await aiohttp_client(app)

    # OpenAI endpoint
    resp = await client.post("/v1/chat/completions", json={"model": "test"})
    assert resp.status == 503

    # Anthropic endpoint
    resp = await client.post("/v1/messages", json={"model": "test"})
    assert resp.status == 503


async def test_messages_endpoint_no_provider(aiohttp_client):
    cfg = ProxyConfig(host="127.0.0.1", port=0)
    app = create_app(cfg)
    client = await aiohttp_client(app)
    resp = await client.post("/v1/messages", json={"model": "test"})
    assert resp.status == 503
    data = await resp.json()
    assert data["type"] == "error"


async def test_options_messages_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.options(
        "/v1/messages",
        headers={"Origin": "http://localhost:3000"},
    )
    assert resp.status == 204
    assert "Access-Control-Allow-Origin" in resp.headers
