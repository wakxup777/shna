"""Format translation between OpenAI and Anthropic API formats.

Handles converting requests and responses between:
- OpenAI chat completions format (/v1/chat/completions)
- Anthropic messages format (/v1/messages)

Inspired by 9router's open-sse translator architecture.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from .config import FORMAT_OPENAI, FORMAT_ANTHROPIC

logger = logging.getLogger("roo-proxy.translator")


def detect_source_format(body: dict[str, Any], endpoint: str = "") -> str:
    """Detect the source format from request body and endpoint.

    Returns FORMAT_OPENAI or FORMAT_ANTHROPIC.
    """
    # Endpoint-based detection
    if "/v1/messages" in endpoint:
        return FORMAT_ANTHROPIC
    if "/v1/chat/completions" in endpoint:
        return FORMAT_OPENAI

    # Body-based detection
    if "messages" in body:
        # Both formats have "messages", but Anthropic also requires "max_tokens"
        # and typically doesn't have "frequency_penalty" etc.
        if "max_tokens" in body and "model" in body:
            # Check for Anthropic-specific fields
            if "system" in body or "metadata" in body:
                return FORMAT_ANTHROPIC
            # Check message structure
            msgs = body.get("messages", [])
            if msgs and isinstance(msgs, list):
                first = msgs[0] if msgs else {}
                # Anthropic messages have "content" that can be list of blocks
                if isinstance(first.get("content"), list):
                    blocks = first["content"]
                    if blocks and isinstance(blocks[0], dict) and "type" in blocks[0]:
                        return FORMAT_ANTHROPIC
        return FORMAT_OPENAI

    return FORMAT_OPENAI


def translate_request(
    source_format: str,
    target_format: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    """Translate a request body from source format to target format.

    If formats are the same, returns the body unchanged.
    """
    if source_format == target_format:
        return body

    if source_format == FORMAT_OPENAI and target_format == FORMAT_ANTHROPIC:
        return _openai_to_anthropic_request(body)
    elif source_format == FORMAT_ANTHROPIC and target_format == FORMAT_OPENAI:
        return _anthropic_to_openai_request(body)

    logger.warning("Unsupported translation: %s -> %s", source_format, target_format)
    return body


def translate_response(
    source_format: str,
    target_format: str,
    body: dict[str, Any],
    model: str = "",
) -> dict[str, Any]:
    """Translate a response body from provider format back to client format.

    source_format: the provider's native format (what we received)
    target_format: the client's expected format (what we need to return)
    """
    if source_format == target_format:
        return body

    if source_format == FORMAT_ANTHROPIC and target_format == FORMAT_OPENAI:
        return _anthropic_to_openai_response(body, model)
    elif source_format == FORMAT_OPENAI and target_format == FORMAT_ANTHROPIC:
        return _openai_to_anthropic_response(body, model)

    logger.warning("Unsupported response translation: %s -> %s", source_format, target_format)
    return body


def translate_stream_chunk(
    source_format: str,
    target_format: str,
    chunk_data: dict[str, Any],
    model: str = "",
) -> dict[str, Any] | None:
    """Translate a single streaming chunk between formats.

    Returns None if the chunk should be skipped.
    """
    if source_format == target_format:
        return chunk_data

    if source_format == FORMAT_ANTHROPIC and target_format == FORMAT_OPENAI:
        return _anthropic_stream_to_openai(chunk_data, model)
    elif source_format == FORMAT_OPENAI and target_format == FORMAT_ANTHROPIC:
        return _openai_stream_to_anthropic(chunk_data, model)

    return chunk_data


# --- OpenAI -> Anthropic request translation ---

def _openai_to_anthropic_request(body: dict[str, Any]) -> dict[str, Any]:
    """Convert OpenAI chat completions request to Anthropic messages format."""
    result: dict[str, Any] = {}

    # Model
    result["model"] = body.get("model", "")

    # Extract system message
    messages = body.get("messages", [])
    system_parts = []
    user_messages = []

    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")

        if role == "system":
            if isinstance(content, str):
                system_parts.append({"type": "text", "text": content})
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        system_parts.append({"type": "text", "text": part["text"]})
        elif role == "user":
            user_messages.append({
                "role": "user",
                "content": _convert_openai_content_to_anthropic(content),
            })
        elif role == "assistant":
            user_messages.append({
                "role": "assistant",
                "content": _convert_openai_content_to_anthropic(content),
            })
        elif role == "tool":
            # Tool results in OpenAI format -> tool_result in Anthropic
            user_messages.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id", ""),
                    "content": content if isinstance(content, str) else json.dumps(content),
                }],
            })

    if system_parts:
        result["system"] = system_parts

    result["messages"] = user_messages

    # max_tokens (required for Anthropic)
    result["max_tokens"] = body.get("max_tokens") or body.get("max_completion_tokens") or 8192

    # Stream
    if "stream" in body:
        result["stream"] = body["stream"]

    # Temperature
    if "temperature" in body:
        result["temperature"] = body["temperature"]

    # Top-p
    if "top_p" in body:
        result["top_p"] = body["top_p"]

    # Stop sequences
    if "stop" in body:
        stop = body["stop"]
        if isinstance(stop, str):
            result["stop_sequences"] = [stop]
        elif isinstance(stop, list):
            result["stop_sequences"] = stop

    # Tools
    if "tools" in body:
        result["tools"] = _convert_openai_tools_to_anthropic(body["tools"])

    # Thinking/reasoning
    if "reasoning_effort" in body:
        effort = body["reasoning_effort"]
        budget_map = {"low": 4096, "medium": 10000, "high": 32000}
        result["thinking"] = {
            "type": "enabled",
            "budget_tokens": budget_map.get(effort, 10000),
        }

    return result


def _convert_openai_content_to_anthropic(content: Any) -> Any:
    """Convert OpenAI message content to Anthropic format."""
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        result = []
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type", "")
            if ptype == "text":
                result.append({"type": "text", "text": part.get("text", "")})
            elif ptype == "image_url":
                url = part.get("image_url", {}).get("url", "")
                if url.startswith("data:"):
                    # Base64 image
                    media_type, _, b64_data = url.partition(";base64,")
                    media_type = media_type.replace("data:", "")
                    result.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": b64_data,
                        },
                    })
                else:
                    result.append({
                        "type": "image",
                        "source": {"type": "url", "url": url},
                    })
        return result if result else content

    return content


def _convert_openai_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    """Convert OpenAI tool definitions to Anthropic format."""
    result = []
    for tool in tools:
        if tool.get("type") == "function":
            fn = tool.get("function", {})
            result.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })
    return result


# --- Anthropic -> OpenAI request translation ---

def _anthropic_to_openai_request(body: dict[str, Any]) -> dict[str, Any]:
    """Convert Anthropic messages request to OpenAI chat completions format."""
    result: dict[str, Any] = {}

    result["model"] = body.get("model", "")

    messages = []

    # System message
    system = body.get("system")
    if system:
        if isinstance(system, str):
            messages.append({"role": "system", "content": system})
        elif isinstance(system, list):
            text_parts = []
            for part in system:
                if isinstance(part, dict) and part.get("type") == "text":
                    text_parts.append(part["text"])
            if text_parts:
                messages.append({"role": "system", "content": "\n".join(text_parts)})

    # Convert messages
    for msg in body.get("messages", []):
        role = msg.get("role", "")
        content = msg.get("content", "")

        if role == "user":
            converted = _convert_anthropic_content_to_openai(content)
            messages.append({"role": "user", "content": converted})
        elif role == "assistant":
            converted_msg: dict[str, Any] = {"role": "assistant"}
            # Check for tool_use blocks
            if isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if isinstance(block, dict):
                        if block.get("type") == "text":
                            text_parts.append(block["text"])
                        elif block.get("type") == "tool_use":
                            tool_calls.append({
                                "id": block.get("id", str(uuid.uuid4())),
                                "type": "function",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": json.dumps(block.get("input", {})),
                                },
                            })
                        elif block.get("type") == "thinking":
                            # Skip thinking blocks for OpenAI
                            pass
                converted_msg["content"] = "\n".join(text_parts) if text_parts else None
                if tool_calls:
                    converted_msg["tool_calls"] = tool_calls
            else:
                converted_msg["content"] = content
            messages.append(converted_msg)

    result["messages"] = messages

    # max_tokens
    if "max_tokens" in body:
        result["max_tokens"] = body["max_tokens"]

    # Stream
    if "stream" in body:
        result["stream"] = body["stream"]

    # Temperature
    if "temperature" in body:
        result["temperature"] = body["temperature"]

    # Top-p
    if "top_p" in body:
        result["top_p"] = body["top_p"]

    # Stop sequences
    if "stop_sequences" in body:
        result["stop"] = body["stop_sequences"]

    # Tools
    if "tools" in body:
        result["tools"] = _convert_anthropic_tools_to_openai(body["tools"])

    return result


def _convert_anthropic_content_to_openai(content: Any) -> Any:
    """Convert Anthropic message content to OpenAI format."""
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        # Check if it's just text blocks - simplify to string
        text_only = all(
            isinstance(b, dict) and b.get("type") == "text"
            for b in content
        )
        if text_only:
            return "\n".join(b["text"] for b in content if isinstance(b, dict))

        # Convert complex content
        result = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type", "")
            if btype == "text":
                result.append({"type": "text", "text": block["text"]})
            elif btype == "image":
                source = block.get("source", {})
                if source.get("type") == "base64":
                    url = f"data:{source.get('media_type', 'image/png')};base64,{source.get('data', '')}"
                    result.append({"type": "image_url", "image_url": {"url": url}})
                elif source.get("type") == "url":
                    result.append({"type": "image_url", "image_url": {"url": source.get("url", "")}})
            elif btype == "tool_result":
                # Tool results become tool role messages (handled at message level)
                pass
        return result if result else content

    return content


def _convert_anthropic_tools_to_openai(tools: list[dict]) -> list[dict]:
    """Convert Anthropic tool definitions to OpenAI format."""
    result = []
    for tool in tools:
        result.append({
            "type": "function",
            "function": {
                "name": tool.get("name", ""),
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
            },
        })
    return result


# --- Response translations ---

def _anthropic_to_openai_response(body: dict[str, Any], model: str = "") -> dict[str, Any]:
    """Convert Anthropic messages response to OpenAI chat completions format."""
    content_blocks = body.get("content", [])
    text_parts = []
    tool_calls = []

    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type", "")
        if btype == "text":
            text_parts.append(block.get("text", ""))
        elif btype == "tool_use":
            tool_calls.append({
                "id": block.get("id", str(uuid.uuid4())),
                "type": "function",
                "function": {
                    "name": block.get("name", ""),
                    "arguments": json.dumps(block.get("input", {})),
                },
            })

    message: dict[str, Any] = {
        "role": "assistant",
        "content": "\n".join(text_parts) if text_parts else None,
    }
    if tool_calls:
        message["tool_calls"] = tool_calls

    # Build usage
    usage_in = body.get("usage", {})
    usage = {
        "prompt_tokens": usage_in.get("input_tokens", 0),
        "completion_tokens": usage_in.get("output_tokens", 0),
        "total_tokens": usage_in.get("input_tokens", 0) + usage_in.get("output_tokens", 0),
    }

    finish_reason_map = {
        "end_turn": "stop",
        "max_tokens": "length",
        "stop_sequence": "stop",
        "tool_use": "tool_calls",
    }

    return {
        "id": body.get("id", f"chatcmpl-{uuid.uuid4().hex[:12]}"),
        "object": "chat.completion",
        "created": 0,
        "model": model or body.get("model", ""),
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish_reason_map.get(body.get("stop_reason", ""), "stop"),
        }],
        "usage": usage,
    }


def _openai_to_anthropic_response(body: dict[str, Any], model: str = "") -> dict[str, Any]:
    """Convert OpenAI chat completions response to Anthropic messages format."""
    choices = body.get("choices", [])
    choice = choices[0] if choices else {}
    message = choice.get("message", {})

    content_blocks = []
    text = message.get("content")
    if text:
        content_blocks.append({"type": "text", "text": text})

    # Convert tool calls
    for tc in message.get("tool_calls", []):
        fn = tc.get("function", {})
        try:
            input_data = json.loads(fn.get("arguments", "{}"))
        except json.JSONDecodeError:
            input_data = {}
        content_blocks.append({
            "type": "tool_use",
            "id": tc.get("id", str(uuid.uuid4())),
            "name": fn.get("name", ""),
            "input": input_data,
        })

    usage_in = body.get("usage", {})
    finish_reason_map = {
        "stop": "end_turn",
        "length": "max_tokens",
        "tool_calls": "tool_use",
        "content_filter": "end_turn",
    }

    return {
        "id": body.get("id", f"msg_{uuid.uuid4().hex[:12]}"),
        "type": "message",
        "role": "assistant",
        "model": model or body.get("model", ""),
        "content": content_blocks,
        "stop_reason": finish_reason_map.get(choice.get("finish_reason", ""), "end_turn"),
        "usage": {
            "input_tokens": usage_in.get("prompt_tokens", 0),
            "output_tokens": usage_in.get("completion_tokens", 0),
        },
    }


# --- Streaming chunk translations ---

def _anthropic_stream_to_openai(chunk: dict[str, Any], model: str = "") -> dict[str, Any] | None:
    """Convert Anthropic SSE event to OpenAI streaming chunk."""
    event_type = chunk.get("type", "")

    if event_type == "message_start":
        msg = chunk.get("message", {})
        return {
            "id": msg.get("id", f"chatcmpl-{uuid.uuid4().hex[:12]}"),
            "object": "chat.completion.chunk",
            "created": 0,
            "model": model or msg.get("model", ""),
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant", "content": ""},
                "finish_reason": None,
            }],
        }
    elif event_type == "content_block_delta":
        delta = chunk.get("delta", {})
        delta_type = delta.get("type", "")
        if delta_type == "text_delta":
            return {
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": model,
                "choices": [{
                    "index": 0,
                    "delta": {"content": delta.get("text", "")},
                    "finish_reason": None,
                }],
            }
        elif delta_type == "input_json_delta":
            # Tool call argument streaming
            return {
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": model,
                "choices": [{
                    "index": 0,
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "function": {"arguments": delta.get("partial_json", "")},
                        }],
                    },
                    "finish_reason": None,
                }],
            }
    elif event_type == "content_block_start":
        block = chunk.get("content_block", {})
        if block.get("type") == "tool_use":
            return {
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": model,
                "choices": [{
                    "index": 0,
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": block.get("id", ""),
                            "type": "function",
                            "function": {"name": block.get("name", ""), "arguments": ""},
                        }],
                    },
                    "finish_reason": None,
                }],
            }
    elif event_type == "message_delta":
        delta = chunk.get("delta", {})
        finish_map = {
            "end_turn": "stop",
            "max_tokens": "length",
            "tool_use": "tool_calls",
        }
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": model,
            "choices": [{
                "index": 0,
                "delta": {},
                "finish_reason": finish_map.get(delta.get("stop_reason", ""), "stop"),
            }],
        }
    elif event_type == "message_stop":
        return None  # OpenAI uses [DONE]

    return None


def _openai_stream_to_anthropic(chunk: dict[str, Any], model: str = "") -> dict[str, Any] | None:
    """Convert OpenAI streaming chunk to Anthropic SSE event."""
    choices = chunk.get("choices", [])
    if not choices:
        return None

    choice = choices[0]
    delta = choice.get("delta", {})
    finish_reason = choice.get("finish_reason")

    if "role" in delta:
        # First chunk - message_start
        return {
            "type": "message_start",
            "message": {
                "id": chunk.get("id", f"msg_{uuid.uuid4().hex[:12]}"),
                "type": "message",
                "role": "assistant",
                "model": model or chunk.get("model", ""),
                "content": [],
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        }

    if "content" in delta and delta["content"]:
        return {
            "type": "content_block_delta",
            "index": 0,
            "delta": {
                "type": "text_delta",
                "text": delta["content"],
            },
        }

    if finish_reason:
        finish_map = {
            "stop": "end_turn",
            "length": "max_tokens",
            "tool_calls": "tool_use",
        }
        return {
            "type": "message_delta",
            "delta": {
                "stop_reason": finish_map.get(finish_reason, "end_turn"),
            },
            "usage": {"output_tokens": 0},
        }

    return None
