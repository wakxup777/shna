"""Core proxy server that forwards requests to AI providers."""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from typing import Any

import aiohttp
from aiohttp import web

from .config import ProxyConfig, ProviderConfig

logger = logging.getLogger("roo-proxy")


class RateLimiter:
    """Simple token-bucket rate limiter per provider."""

    def __init__(self) -> None:
        self._windows: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, provider_name: str, limit: int) -> bool:
        if limit <= 0:
            return True
        now = time.time()
        window = self._windows[provider_name]
        # Remove entries older than 60 seconds
        self._windows[provider_name] = [t for t in window if now - t < 60]
        if len(self._windows[provider_name]) >= limit:
            return False
        self._windows[provider_name].append(now)
        return True


class ProxyServer:
    """Localhost proxy server that routes requests to AI providers."""

    def __init__(self, config: ProxyConfig) -> None:
        self.config = config
        self.rate_limiter = RateLimiter()
        self._request_count = 0
        self._start_time = time.time()

    def _build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/v1/{path:.*}", self.handle_v1_proxy)
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/status", self.handle_status)
        app.router.add_get("/providers", self.handle_list_providers)
        return app

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "version": "0.1.0"})

    async def handle_status(self, request: web.Request) -> web.Response:
        uptime = time.time() - self._start_time
        return web.json_response({
            "status": "running",
            "uptime_seconds": round(uptime, 1),
            "total_requests": self._request_count,
            "host": self.config.host,
            "port": self.config.port,
            "active_provider": (
                self.config.get_active_provider().name
                if self.config.get_active_provider()
                else None
            ),
        })

    async def handle_list_providers(self, request: web.Request) -> web.Response:
        providers = []
        for p in self.config.providers:
            providers.append({
                "name": p.name,
                "base_url": p.base_url,
                "enabled": p.enabled,
                "priority": p.priority,
                "has_api_key": bool(p.resolve_api_key()),
            })
        return web.json_response({"providers": providers})

    def _check_auth(self, request: web.Request) -> bool:
        """Validate the proxy auth token if configured."""
        if not self.config.auth_token:
            return True
        auth_header = request.headers.get("X-Proxy-Auth", "")
        return auth_header == self.config.auth_token

    def _resolve_provider(self, request: web.Request) -> ProviderConfig | None:
        """Determine which provider to route to."""
        # Allow explicit provider selection via header
        requested = request.headers.get("X-Provider", "")
        if requested:
            provider = self.config.get_provider(requested)
            if provider and provider.enabled:
                return provider
        return self.config.get_active_provider()

    async def handle_v1_proxy(self, request: web.Request) -> web.Response:
        """Proxy /v1/* requests to the active AI provider."""
        if not self._check_auth(request):
            return web.json_response(
                {"error": "unauthorized", "message": "Invalid or missing X-Proxy-Auth header"},
                status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"error": "no_provider", "message": "No active provider configured"},
                status=503,
            )

        if not self.rate_limiter.is_allowed(provider.name, provider.rate_limit):
            return web.json_response(
                {"error": "rate_limited", "message": f"Rate limit exceeded for {provider.name}"},
                status=429,
            )

        self._request_count += 1
        path = request.match_info["path"]
        target_url = f"{provider.base_url.rstrip('/')}/{path}"

        # Read request body
        body = await request.read()

        # Build headers for the upstream request
        forward_headers = self._build_upstream_headers(request, provider)

        if self.config.log_requests:
            logger.info(
                "Proxying %s /v1/%s -> %s [provider=%s]",
                request.method,
                path,
                target_url,
                provider.name,
            )

        # Check if this is a streaming request
        is_streaming = False
        if body:
            try:
                payload = json.loads(body)
                is_streaming = payload.get("stream", False)
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass

        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    method=request.method,
                    url=target_url,
                    headers=forward_headers,
                    data=body,
                ) as upstream_resp:
                    if is_streaming:
                        return await self._stream_response(upstream_resp, request)
                    else:
                        return await self._forward_response(upstream_resp)
        except aiohttp.ClientError as exc:
            logger.error("Upstream request failed: %s", exc)
            return web.json_response(
                {"error": "upstream_error", "message": str(exc)},
                status=502,
            )
        except TimeoutError:
            logger.error("Upstream request timed out for %s", provider.name)
            return web.json_response(
                {"error": "timeout", "message": f"Request to {provider.name} timed out"},
                status=504,
            )

    def _build_upstream_headers(
        self, request: web.Request, provider: ProviderConfig
    ) -> dict[str, str]:
        """Build headers to send to the upstream provider."""
        headers: dict[str, str] = {}

        # Forward content-type
        if request.content_type:
            headers["Content-Type"] = request.content_type

        # Set API key based on provider convention
        api_key = provider.resolve_api_key()
        if api_key:
            if provider.name == "anthropic":
                headers["x-api-key"] = api_key
                headers["anthropic-version"] = "2023-06-01"
            else:
                headers["Authorization"] = f"Bearer {api_key}"

        # Add any custom provider headers
        headers.update(provider.headers)

        return headers

    async def _forward_response(self, upstream_resp: aiohttp.ClientResponse) -> web.Response:
        """Forward a non-streaming response."""
        body = await upstream_resp.read()
        response = web.Response(
            body=body,
            status=upstream_resp.status,
            content_type=upstream_resp.content_type,
        )
        # Forward relevant headers
        for header in ("x-request-id", "x-ratelimit-remaining", "x-ratelimit-reset"):
            if header in upstream_resp.headers:
                response.headers[header] = upstream_resp.headers[header]
        return response

    async def _stream_response(
        self, upstream_resp: aiohttp.ClientResponse, request: web.Request | None = None
    ) -> web.StreamResponse:
        """Forward a streaming (SSE) response."""
        response = web.StreamResponse(
            status=upstream_resp.status,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        if request is not None:
            await response.prepare(request)
            async for chunk in upstream_resp.content.iter_any():
                await response.write(chunk)
            await response.write_eof()
        return response

    def run(self) -> None:
        """Start the proxy server."""
        app = self._build_app()
        logger.info(
            "Starting Roo Proxy on %s:%d", self.config.host, self.config.port
        )
        web.run_app(app, host=self.config.host, port=self.config.port, print=None)


def create_app(config: ProxyConfig) -> web.Application:
    """Create an aiohttp application for testing or programmatic use."""
    server = ProxyServer(config)
    return server._build_app()
