"""Core proxy server that forwards requests to AI providers with format translation.

Supports:
- /v1/chat/completions (OpenAI format)
- /v1/messages (Anthropic format)
- /v1/models (list available models)
- /health, /status, /providers (management endpoints)
- Full CORS for browser-based access (app.roocode.com)
- Streaming SSE with cross-format translation
"""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from typing import Any

import aiohttp
from aiohttp import web

from .config import (
    ProxyConfig,
    ProviderConfig,
    FORMAT_OPENAI,
    FORMAT_ANTHROPIC,
    ANTHROPIC_DEFAULT_HEADERS,
)
from .translator import (
    detect_source_format,
    translate_request,
    translate_response,
    translate_stream_chunk,
)

logger = logging.getLogger("roo-proxy")


class RateLimiter:
    """Simple sliding-window rate limiter per provider."""

    def __init__(self) -> None:
        self._windows: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, provider_name: str, limit: int) -> bool:
        if limit <= 0:
            return True
        now = time.time()
        window = self._windows[provider_name]
        self._windows[provider_name] = [t for t in window if now - t < 60]
        if len(self._windows[provider_name]) >= limit:
            return False
        self._windows[provider_name].append(now)
        return True


class ProxyServer:
    """Multi-format AI proxy server with format translation and CORS."""

    def __init__(self, config: ProxyConfig) -> None:
        self.config = config
        self.rate_limiter = RateLimiter()
        self._request_count = 0
        self._start_time = time.time()

    def _build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._cors_middleware])

        # OpenAI-compatible endpoints
        app.router.add_route("OPTIONS", "/v1/chat/completions", self._handle_options)
        app.router.add_post("/v1/chat/completions", self.handle_chat_completions)

        # Anthropic-compatible endpoints
        app.router.add_route("OPTIONS", "/v1/messages", self._handle_options)
        app.router.add_post("/v1/messages", self.handle_messages)
        app.router.add_route("OPTIONS", "/v1/messages/count_tokens", self._handle_options)
        app.router.add_post("/v1/messages/count_tokens", self.handle_count_tokens)

        # Models endpoint (both formats)
        app.router.add_route("OPTIONS", "/v1/models", self._handle_options)
        app.router.add_get("/v1/models", self.handle_models)

        # Responses endpoint (OpenAI responses API)
        app.router.add_route("OPTIONS", "/v1/responses", self._handle_options)
        app.router.add_post("/v1/responses", self.handle_responses)

        # Embeddings
        app.router.add_route("OPTIONS", "/v1/embeddings", self._handle_options)
        app.router.add_post("/v1/embeddings", self.handle_passthrough_v1)

        # Audio
        app.router.add_route("OPTIONS", "/v1/audio/speech", self._handle_options)
        app.router.add_post("/v1/audio/speech", self.handle_passthrough_v1)

        # Catch-all for other /v1/* paths
        app.router.add_route("OPTIONS", "/v1/{path:.*}", self._handle_options)
        app.router.add_route("*", "/v1/{path:.*}", self.handle_v1_fallback)

        # Management endpoints
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/status", self.handle_status)
        app.router.add_get("/providers", self.handle_list_providers)

        return app

    @web.middleware
    async def _cors_middleware(
        self, request: web.Request, handler: Any
    ) -> web.StreamResponse:
        """Add CORS headers to all responses."""
        if not self.config.cors.enabled:
            return await handler(request)

        response = await handler(request)
        self._add_cors_headers(request, response)
        return response

    def _add_cors_headers(
        self, request: web.Request, response: web.StreamResponse
    ) -> None:
        """Add CORS headers based on configuration."""
        cors = self.config.cors
        origin = request.headers.get("Origin", "")

        # Check if origin is allowed
        allowed = False
        for pattern in cors.allow_origins:
            if pattern == "*":
                allowed = True
                break
            if pattern == origin:
                allowed = True
                break
            # Simple wildcard matching for localhost:*
            if "*" in pattern:
                prefix = pattern.split("*")[0]
                if origin.startswith(prefix):
                    allowed = True
                    break

        if allowed:
            response.headers["Access-Control-Allow-Origin"] = origin or "*"
        else:
            response.headers["Access-Control-Allow-Origin"] = "*"

        response.headers["Access-Control-Allow-Methods"] = ", ".join(cors.allow_methods)
        response.headers["Access-Control-Allow-Headers"] = ", ".join(cors.allow_headers)
        response.headers["Access-Control-Max-Age"] = str(cors.max_age)

        if cors.expose_headers:
            response.headers["Access-Control-Expose-Headers"] = ", ".join(cors.expose_headers)

        # Allow credentials for specific origins
        if origin and origin != "*":
            response.headers["Access-Control-Allow-Credentials"] = "true"

    async def _handle_options(self, request: web.Request) -> web.Response:
        """Handle CORS preflight requests."""
        response = web.Response(status=204)
        self._add_cors_headers(request, response)
        return response

    # --- Management endpoints ---

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "version": "0.2.0"})

    async def handle_status(self, request: web.Request) -> web.Response:
        uptime = time.time() - self._start_time
        active = self.config.get_active_provider()
        return web.json_response({
            "status": "running",
            "version": "0.2.0",
            "uptime_seconds": round(uptime, 1),
            "total_requests": self._request_count,
            "host": self.config.host,
            "port": self.config.port,
            "active_provider": active.name if active else None,
            "translate_formats": self.config.translate_formats,
            "cors_enabled": self.config.cors.enabled,
            "providers_count": len(self.config.providers),
        })

    async def handle_list_providers(self, request: web.Request) -> web.Response:
        providers = []
        for p in self.config.providers:
            providers.append({
                "name": p.name,
                "base_url": p.base_url,
                "api_format": p.get_format(),
                "enabled": p.enabled,
                "priority": p.priority,
                "has_api_key": bool(p.resolve_api_key()),
                "models": p.models,
            })
        return web.json_response({"providers": providers})

    # --- Auth & provider resolution ---

    def _check_auth(self, request: web.Request) -> bool:
        """Validate the proxy auth token if configured."""
        if not self.config.auth_token:
            return True
        # Check multiple header formats
        auth = (
            request.headers.get("X-Proxy-Auth", "")
            or request.headers.get("Authorization", "").replace("Bearer ", "")
        )
        return auth == self.config.auth_token

    def _resolve_provider(self, request: web.Request) -> ProviderConfig | None:
        """Determine which provider to route to."""
        # Explicit provider via header
        requested = request.headers.get("X-Provider", "")
        if requested:
            provider = self.config.get_provider(requested)
            if provider and provider.enabled:
                return provider
        return self.config.get_active_provider()

    def _build_upstream_headers(
        self, request: web.Request, provider: ProviderConfig, target_format: str
    ) -> dict[str, str]:
        """Build headers for the upstream provider request."""
        headers: dict[str, str] = {}

        # Content type
        content_type = request.headers.get("Content-Type", "application/json")
        headers["Content-Type"] = content_type

        # Set API key based on format
        api_key = provider.resolve_api_key()
        if api_key:
            if target_format == FORMAT_ANTHROPIC:
                headers["x-api-key"] = api_key
                headers.update(ANTHROPIC_DEFAULT_HEADERS)
            else:
                headers["Authorization"] = f"Bearer {api_key}"

        # Add any custom provider headers
        headers.update(provider.headers)

        return headers

    def _get_upstream_url(self, provider: ProviderConfig, path: str) -> str:
        """Build the upstream URL for a provider."""
        base = provider.base_url.rstrip("/")
        return f"{base}/{path.lstrip('/')}"

    # --- /v1/chat/completions ---

    async def handle_chat_completions(self, request: web.Request) -> web.Response:
        """Handle OpenAI-format chat completions requests.

        Translates to Anthropic format if the active provider is Anthropic.
        """
        if not self._check_auth(request):
            return web.json_response(
                {"error": {"message": "Invalid or missing auth", "type": "auth_error"}},
                status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"error": {"message": "No active provider configured", "type": "server_error"}},
                status=503,
            )

        if not self.rate_limiter.is_allowed(provider.name, provider.rate_limit):
            return web.json_response(
                {"error": {"message": f"Rate limit exceeded for {provider.name}", "type": "rate_limit_error"}},
                status=429,
            )

        self._request_count += 1
        body = await request.json()

        source_format = FORMAT_OPENAI
        target_format = provider.get_format()

        if self.config.log_requests:
            logger.info(
                "POST /v1/chat/completions -> %s [%s -> %s]",
                provider.name, source_format, target_format,
            )

        # Translate request if needed
        if self.config.translate_formats and source_format != target_format:
            translated_body = translate_request(source_format, target_format, body)
        else:
            translated_body = body

        # Determine upstream URL
        if target_format == FORMAT_ANTHROPIC:
            target_url = self._get_upstream_url(provider, "v1/messages")
        else:
            target_url = self._get_upstream_url(provider, "v1/chat/completions")

        is_streaming = body.get("stream", False)
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url=target_url,
                    headers=forward_headers,
                    json=translated_body,
                ) as upstream_resp:
                    if is_streaming:
                        return await self._stream_translated_response(
                            upstream_resp, request,
                            provider_format=target_format,
                            client_format=source_format,
                            model=body.get("model", ""),
                        )
                    else:
                        return await self._forward_translated_response(
                            upstream_resp,
                            provider_format=target_format,
                            client_format=source_format,
                            model=body.get("model", ""),
                        )
        except aiohttp.ClientError as exc:
            logger.error("Upstream request failed: %s", exc)
            return web.json_response(
                {"error": {"message": str(exc), "type": "upstream_error"}},
                status=502,
            )
        except TimeoutError:
            return web.json_response(
                {"error": {"message": f"Request to {provider.name} timed out", "type": "timeout_error"}},
                status=504,
            )

    # --- /v1/messages ---

    async def handle_messages(self, request: web.Request) -> web.Response:
        """Handle Anthropic-format messages requests.

        Translates to OpenAI format if the active provider is OpenAI-compatible.
        """
        if not self._check_auth(request):
            return web.json_response(
                {"type": "error", "error": {"type": "authentication_error", "message": "Invalid or missing auth"}},
                status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"type": "error", "error": {"type": "api_error", "message": "No active provider configured"}},
                status=503,
            )

        if not self.rate_limiter.is_allowed(provider.name, provider.rate_limit):
            return web.json_response(
                {"type": "error", "error": {"type": "rate_limit_error", "message": f"Rate limit exceeded for {provider.name}"}},
                status=429,
            )

        self._request_count += 1
        body = await request.json()

        source_format = FORMAT_ANTHROPIC
        target_format = provider.get_format()

        if self.config.log_requests:
            logger.info(
                "POST /v1/messages -> %s [%s -> %s]",
                provider.name, source_format, target_format,
            )

        # Translate request if needed
        if self.config.translate_formats and source_format != target_format:
            translated_body = translate_request(source_format, target_format, body)
        else:
            translated_body = body

        # Determine upstream URL
        if target_format == FORMAT_OPENAI:
            target_url = self._get_upstream_url(provider, "v1/chat/completions")
        else:
            target_url = self._get_upstream_url(provider, "v1/messages")

        is_streaming = body.get("stream", False)
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url=target_url,
                    headers=forward_headers,
                    json=translated_body,
                ) as upstream_resp:
                    if is_streaming:
                        return await self._stream_translated_response(
                            upstream_resp, request,
                            provider_format=target_format,
                            client_format=source_format,
                            model=body.get("model", ""),
                        )
                    else:
                        return await self._forward_translated_response(
                            upstream_resp,
                            provider_format=target_format,
                            client_format=source_format,
                            model=body.get("model", ""),
                        )
        except aiohttp.ClientError as exc:
            logger.error("Upstream request failed: %s", exc)
            return web.json_response(
                {"type": "error", "error": {"type": "api_error", "message": str(exc)}},
                status=502,
            )
        except TimeoutError:
            return web.json_response(
                {"type": "error", "error": {"type": "api_error", "message": f"Request to {provider.name} timed out"}},
                status=504,
            )

    # --- /v1/messages/count_tokens ---

    async def handle_count_tokens(self, request: web.Request) -> web.Response:
        """Forward count_tokens request to Anthropic provider."""
        if not self._check_auth(request):
            return web.json_response(
                {"type": "error", "error": {"type": "authentication_error", "message": "Invalid auth"}},
                status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"type": "error", "error": {"type": "api_error", "message": "No provider"}},
                status=503,
            )

        body = await request.read()
        target_format = provider.get_format()
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        target_url = self._get_upstream_url(provider, "v1/messages/count_tokens")
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url=target_url, headers=forward_headers, data=body,
                ) as upstream_resp:
                    return await self._forward_response(upstream_resp)
        except (aiohttp.ClientError, TimeoutError) as exc:
            return web.json_response(
                {"type": "error", "error": {"type": "api_error", "message": str(exc)}},
                status=502,
            )

    # --- /v1/models ---

    async def handle_models(self, request: web.Request) -> web.Response:
        """Return aggregated model list from all providers."""
        models = []
        seen = set()

        for provider in self.config.providers:
            if not provider.enabled:
                continue
            for model_id in provider.models:
                if model_id not in seen:
                    seen.add(model_id)
                    models.append({
                        "id": model_id,
                        "object": "model",
                        "created": 0,
                        "owned_by": provider.name,
                    })

        # Also try to fetch from the active provider if no models configured
        if not models:
            provider = self._resolve_provider(request)
            if provider:
                try:
                    target_format = provider.get_format()
                    headers = self._build_upstream_headers(request, provider, target_format)
                    url = self._get_upstream_url(provider, "v1/models")
                    timeout = aiohttp.ClientTimeout(total=30)
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async with session.get(url=url, headers=headers) as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                return web.json_response(data)
                except Exception:
                    pass

        return web.json_response({
            "object": "list",
            "data": models,
        })

    # --- /v1/responses ---

    async def handle_responses(self, request: web.Request) -> web.Response:
        """Handle OpenAI Responses API - forward directly."""
        if not self._check_auth(request):
            return web.json_response(
                {"error": {"message": "Invalid auth", "type": "auth_error"}}, status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"error": {"message": "No provider", "type": "server_error"}}, status=503,
            )

        self._request_count += 1
        body = await request.read()
        target_format = provider.get_format()
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        target_url = self._get_upstream_url(provider, "v1/responses")
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        is_streaming = False
        try:
            payload = json.loads(body)
            is_streaming = payload.get("stream", False)
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url=target_url, headers=forward_headers, data=body,
                ) as upstream_resp:
                    if is_streaming:
                        return await self._stream_response(upstream_resp, request)
                    else:
                        return await self._forward_response(upstream_resp)
        except (aiohttp.ClientError, TimeoutError) as exc:
            return web.json_response(
                {"error": {"message": str(exc), "type": "upstream_error"}}, status=502,
            )

    # --- Passthrough / fallback ---

    async def handle_passthrough_v1(self, request: web.Request) -> web.Response:
        """Pass through any /v1/* request without translation."""
        if not self._check_auth(request):
            return web.json_response(
                {"error": {"message": "Invalid auth", "type": "auth_error"}}, status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"error": {"message": "No provider", "type": "server_error"}}, status=503,
            )

        self._request_count += 1
        body = await request.read()
        path = request.path.lstrip("/")
        target_format = provider.get_format()
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        target_url = self._get_upstream_url(provider, path)
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    method=request.method, url=target_url,
                    headers=forward_headers, data=body,
                ) as upstream_resp:
                    return await self._forward_response(upstream_resp)
        except (aiohttp.ClientError, TimeoutError) as exc:
            return web.json_response(
                {"error": {"message": str(exc), "type": "upstream_error"}}, status=502,
            )

    async def handle_v1_fallback(self, request: web.Request) -> web.Response:
        """Catch-all for unmatched /v1/* routes."""
        if not self._check_auth(request):
            return web.json_response(
                {"error": {"message": "Invalid auth", "type": "auth_error"}}, status=401,
            )

        provider = self._resolve_provider(request)
        if not provider:
            return web.json_response(
                {"error": {"message": "No active provider configured", "type": "server_error"}},
                status=503,
            )

        self._request_count += 1
        path = request.match_info.get("path", "")
        full_path = f"v1/{path}" if path else "v1"
        body = await request.read()
        target_format = provider.get_format()
        forward_headers = self._build_upstream_headers(request, provider, target_format)
        target_url = self._get_upstream_url(provider, full_path)
        timeout = aiohttp.ClientTimeout(total=provider.timeout)

        if self.config.log_requests:
            logger.info("Fallback proxy %s /%s -> %s", request.method, full_path, target_url)

        is_streaming = False
        if body:
            try:
                payload = json.loads(body)
                is_streaming = payload.get("stream", False)
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    method=request.method, url=target_url,
                    headers=forward_headers, data=body,
                ) as upstream_resp:
                    if is_streaming:
                        return await self._stream_response(upstream_resp, request)
                    else:
                        return await self._forward_response(upstream_resp)
        except aiohttp.ClientError as exc:
            logger.error("Upstream request failed: %s", exc)
            return web.json_response(
                {"error": {"message": str(exc), "type": "upstream_error"}}, status=502,
            )
        except TimeoutError:
            return web.json_response(
                {"error": {"message": f"Request to {provider.name} timed out", "type": "timeout_error"}},
                status=504,
            )

    # --- Response forwarding ---

    async def _forward_response(self, upstream_resp: aiohttp.ClientResponse) -> web.Response:
        """Forward a non-streaming response as-is."""
        body = await upstream_resp.read()
        response = web.Response(
            body=body,
            status=upstream_resp.status,
            content_type=upstream_resp.content_type or "application/json",
        )
        for header in ("x-request-id", "x-ratelimit-remaining", "x-ratelimit-reset"):
            if header in upstream_resp.headers:
                response.headers[header] = upstream_resp.headers[header]
        return response

    async def _forward_translated_response(
        self,
        upstream_resp: aiohttp.ClientResponse,
        provider_format: str,
        client_format: str,
        model: str = "",
    ) -> web.Response:
        """Forward and translate a non-streaming response."""
        body_bytes = await upstream_resp.read()

        # If upstream errored, forward as-is
        if upstream_resp.status >= 400:
            return web.Response(
                body=body_bytes,
                status=upstream_resp.status,
                content_type=upstream_resp.content_type or "application/json",
            )

        # Translate if formats differ
        if self.config.translate_formats and provider_format != client_format:
            try:
                resp_data = json.loads(body_bytes)
                translated = translate_response(provider_format, client_format, resp_data, model)
                return web.json_response(translated, status=upstream_resp.status)
            except (json.JSONDecodeError, Exception) as exc:
                logger.error("Response translation failed: %s", exc)
                return web.Response(
                    body=body_bytes,
                    status=upstream_resp.status,
                    content_type=upstream_resp.content_type or "application/json",
                )

        return web.Response(
            body=body_bytes,
            status=upstream_resp.status,
            content_type=upstream_resp.content_type or "application/json",
        )

    async def _stream_response(
        self, upstream_resp: aiohttp.ClientResponse, request: web.Request
    ) -> web.StreamResponse:
        """Forward a streaming SSE response without translation."""
        response = web.StreamResponse(
            status=upstream_resp.status,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await response.prepare(request)
        async for chunk in upstream_resp.content.iter_any():
            await response.write(chunk)
        await response.write_eof()
        return response

    async def _stream_translated_response(
        self,
        upstream_resp: aiohttp.ClientResponse,
        request: web.Request,
        provider_format: str,
        client_format: str,
        model: str = "",
    ) -> web.StreamResponse:
        """Stream and translate SSE events between formats."""
        # If same format or error, pass through directly
        if provider_format == client_format or upstream_resp.status >= 400:
            return await self._stream_response(upstream_resp, request)

        if not self.config.translate_formats:
            return await self._stream_response(upstream_resp, request)

        response = web.StreamResponse(
            status=upstream_resp.status,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await response.prepare(request)

        # For Anthropic -> OpenAI streaming translation
        if provider_format == FORMAT_ANTHROPIC and client_format == FORMAT_OPENAI:
            await self._translate_anthropic_stream_to_openai(
                upstream_resp, response, model
            )
        # For OpenAI -> Anthropic streaming translation
        elif provider_format == FORMAT_OPENAI and client_format == FORMAT_ANTHROPIC:
            await self._translate_openai_stream_to_anthropic(
                upstream_resp, response, model
            )
        else:
            # Fallback: pass through
            async for chunk in upstream_resp.content.iter_any():
                await response.write(chunk)

        await response.write_eof()
        return response

    async def _translate_anthropic_stream_to_openai(
        self,
        upstream_resp: aiohttp.ClientResponse,
        response: web.StreamResponse,
        model: str,
    ) -> None:
        """Translate Anthropic SSE stream to OpenAI streaming format."""
        buffer = ""
        async for raw_chunk in upstream_resp.content.iter_any():
            buffer += raw_chunk.decode("utf-8", errors="replace")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                if line.startswith("event:"):
                    continue  # We process data lines
                if line.startswith("data:"):
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        await response.write(b"data: [DONE]\n\n")
                        continue
                    try:
                        chunk_data = json.loads(data_str)
                        translated = translate_stream_chunk(
                            FORMAT_ANTHROPIC, FORMAT_OPENAI, chunk_data, model
                        )
                        if translated:
                            await response.write(
                                f"data: {json.dumps(translated)}\n\n".encode()
                            )
                    except json.JSONDecodeError:
                        logger.debug("Failed to parse SSE chunk: %s", data_str[:100])

        # Send final [DONE]
        await response.write(b"data: [DONE]\n\n")

    async def _translate_openai_stream_to_anthropic(
        self,
        upstream_resp: aiohttp.ClientResponse,
        response: web.StreamResponse,
        model: str,
    ) -> None:
        """Translate OpenAI SSE stream to Anthropic streaming format."""
        buffer = ""
        sent_message_start = False
        content_block_started = False

        async for raw_chunk in upstream_resp.content.iter_any():
            buffer += raw_chunk.decode("utf-8", errors="replace")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line or line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        # Send message_stop
                        if content_block_started:
                            await response.write(
                                b"event: content_block_stop\ndata: {\"type\": \"content_block_stop\", \"index\": 0}\n\n"
                            )
                        await response.write(
                            b"event: message_stop\ndata: {\"type\": \"message_stop\"}\n\n"
                        )
                        continue
                    try:
                        chunk_data = json.loads(data_str)
                        translated = translate_stream_chunk(
                            FORMAT_OPENAI, FORMAT_ANTHROPIC, chunk_data, model
                        )
                        if translated:
                            event_type = translated.get("type", "")
                            if event_type == "message_start" and not sent_message_start:
                                sent_message_start = True
                                await response.write(
                                    f"event: message_start\ndata: {json.dumps(translated)}\n\n".encode()
                                )
                                # Start first content block
                                await response.write(
                                    b"event: content_block_start\ndata: {\"type\": \"content_block_start\", \"index\": 0, \"content_block\": {\"type\": \"text\", \"text\": \"\"}}\n\n"
                                )
                                content_block_started = True
                            elif event_type == "content_block_delta":
                                if not content_block_started:
                                    await response.write(
                                        b"event: content_block_start\ndata: {\"type\": \"content_block_start\", \"index\": 0, \"content_block\": {\"type\": \"text\", \"text\": \"\"}}\n\n"
                                    )
                                    content_block_started = True
                                await response.write(
                                    f"event: content_block_delta\ndata: {json.dumps(translated)}\n\n".encode()
                                )
                            elif event_type == "message_delta":
                                if content_block_started:
                                    await response.write(
                                        b"event: content_block_stop\ndata: {\"type\": \"content_block_stop\", \"index\": 0}\n\n"
                                    )
                                    content_block_started = False
                                await response.write(
                                    f"event: message_delta\ndata: {json.dumps(translated)}\n\n".encode()
                                )
                    except json.JSONDecodeError:
                        logger.debug("Failed to parse SSE chunk: %s", data_str[:100])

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
