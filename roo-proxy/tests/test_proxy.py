"""Tests for the proxy server."""

import json

import pytest
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer

from roo_proxy.config import ProxyConfig, ProviderConfig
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
        port=0,  # random port for testing
        providers=[
            ProviderConfig(
                name="test-provider",
                base_url="http://localhost:19999",
                api_key="test-key",
                priority=10,
            ),
        ],
        default_provider="test-provider",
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


async def test_status_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/status")
    assert resp.status == 200
    data = await resp.json()
    assert data["status"] == "running"
    assert data["active_provider"] == "test-provider"


async def test_providers_endpoint(aiohttp_client, proxy_config):
    app = create_app(proxy_config)
    client = await aiohttp_client(app)
    resp = await client.get("/providers")
    assert resp.status == 200
    data = await resp.json()
    assert len(data["providers"]) == 1
    assert data["providers"][0]["name"] == "test-provider"
    assert data["providers"][0]["has_api_key"] is True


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


async def test_no_provider_configured(aiohttp_client):
    cfg = ProxyConfig(host="127.0.0.1", port=0)
    app = create_app(cfg)
    client = await aiohttp_client(app)
    resp = await client.post("/v1/chat/completions", json={"model": "test"})
    assert resp.status == 503
    data = await resp.json()
    assert data["error"] == "no_provider"
