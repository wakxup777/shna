"""Tests for format translation between OpenAI and Anthropic."""

import json

import pytest

from roo_proxy.config import FORMAT_OPENAI, FORMAT_ANTHROPIC
from roo_proxy.translator import (
    detect_source_format,
    translate_request,
    translate_response,
    translate_stream_chunk,
)


class TestDetectSourceFormat:
    def test_detect_from_endpoint_messages(self):
        assert detect_source_format({}, "/v1/messages") == FORMAT_ANTHROPIC

    def test_detect_from_endpoint_chat(self):
        assert detect_source_format({}, "/v1/chat/completions") == FORMAT_OPENAI

    def test_detect_anthropic_body(self):
        body = {
            "model": "claude-sonnet-4-20250514",
            "max_tokens": 1024,
            "system": "You are helpful.",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        assert detect_source_format(body) == FORMAT_ANTHROPIC

    def test_detect_openai_body(self):
        body = {
            "model": "gpt-4o",
            "messages": [
                {"role": "system", "content": "You are helpful."},
                {"role": "user", "content": "Hello"},
            ],
        }
        assert detect_source_format(body) == FORMAT_OPENAI

    def test_default_to_openai(self):
        assert detect_source_format({}) == FORMAT_OPENAI


class TestOpenAIToAnthropicRequest:
    def test_basic_translation(self):
        openai_body = {
            "model": "gpt-4o",
            "messages": [
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": "Hello"},
            ],
            "max_tokens": 100,
            "stream": False,
        }
        result = translate_request(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_body)

        assert result["model"] == "gpt-4o"
        assert result["max_tokens"] == 100
        assert result["stream"] is False
        # System should be extracted
        assert "system" in result
        assert result["system"][0]["type"] == "text"
        assert "helpful assistant" in result["system"][0]["text"]
        # Messages should only have user messages
        assert len(result["messages"]) == 1
        assert result["messages"][0]["role"] == "user"

    def test_no_system_message(self):
        openai_body = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "Hello"}],
        }
        result = translate_request(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_body)
        assert "system" not in result
        assert result["max_tokens"] == 8192  # default

    def test_temperature_and_top_p(self):
        openai_body = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "Hi"}],
            "temperature": 0.7,
            "top_p": 0.9,
        }
        result = translate_request(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_body)
        assert result["temperature"] == 0.7
        assert result["top_p"] == 0.9

    def test_stop_sequences(self):
        openai_body = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "Hi"}],
            "stop": ["END", "STOP"],
        }
        result = translate_request(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_body)
        assert result["stop_sequences"] == ["END", "STOP"]

    def test_tools_translation(self):
        openai_body = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "Weather?"}],
            "tools": [{
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get weather",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                    },
                },
            }],
        }
        result = translate_request(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_body)
        assert len(result["tools"]) == 1
        assert result["tools"][0]["name"] == "get_weather"
        assert "input_schema" in result["tools"][0]

    def test_same_format_passthrough(self):
        body = {"model": "test", "messages": []}
        result = translate_request(FORMAT_OPENAI, FORMAT_OPENAI, body)
        assert result is body  # same object


class TestAnthropicToOpenAIRequest:
    def test_basic_translation(self):
        anthropic_body = {
            "model": "claude-sonnet-4-20250514",
            "system": "You are helpful.",
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": 1024,
            "stream": True,
        }
        result = translate_request(FORMAT_ANTHROPIC, FORMAT_OPENAI, anthropic_body)

        assert result["model"] == "claude-sonnet-4-20250514"
        assert result["max_tokens"] == 1024
        assert result["stream"] is True
        # System should become a system message
        assert result["messages"][0]["role"] == "system"
        assert result["messages"][0]["content"] == "You are helpful."
        assert result["messages"][1]["role"] == "user"

    def test_system_as_list(self):
        anthropic_body = {
            "model": "claude-sonnet-4-20250514",
            "system": [
                {"type": "text", "text": "Part 1."},
                {"type": "text", "text": "Part 2."},
            ],
            "messages": [{"role": "user", "content": "Hi"}],
            "max_tokens": 100,
        }
        result = translate_request(FORMAT_ANTHROPIC, FORMAT_OPENAI, anthropic_body)
        assert result["messages"][0]["role"] == "system"
        assert "Part 1." in result["messages"][0]["content"]
        assert "Part 2." in result["messages"][0]["content"]

    def test_tool_use_in_assistant_message(self):
        anthropic_body = {
            "model": "claude-sonnet-4-20250514",
            "messages": [
                {"role": "user", "content": "Weather?"},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Let me check."},
                        {
                            "type": "tool_use",
                            "id": "tool_123",
                            "name": "get_weather",
                            "input": {"city": "NYC"},
                        },
                    ],
                },
            ],
            "max_tokens": 100,
        }
        result = translate_request(FORMAT_ANTHROPIC, FORMAT_OPENAI, anthropic_body)
        assistant_msg = result["messages"][1]
        assert assistant_msg["role"] == "assistant"
        assert "Let me check." in assistant_msg["content"]
        assert len(assistant_msg["tool_calls"]) == 1
        assert assistant_msg["tool_calls"][0]["function"]["name"] == "get_weather"


class TestResponseTranslation:
    def test_anthropic_to_openai_response(self):
        anthropic_resp = {
            "id": "msg_123",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-20250514",
            "content": [{"type": "text", "text": "Hello there!"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        result = translate_response(FORMAT_ANTHROPIC, FORMAT_OPENAI, anthropic_resp, "claude-sonnet-4-20250514")

        assert result["object"] == "chat.completion"
        assert result["choices"][0]["message"]["content"] == "Hello there!"
        assert result["choices"][0]["finish_reason"] == "stop"
        assert result["usage"]["prompt_tokens"] == 10
        assert result["usage"]["completion_tokens"] == 5

    def test_openai_to_anthropic_response(self):
        openai_resp = {
            "id": "chatcmpl-123",
            "object": "chat.completion",
            "model": "gpt-4o",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "Hi!"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }
        result = translate_response(FORMAT_OPENAI, FORMAT_ANTHROPIC, openai_resp, "gpt-4o")

        assert result["type"] == "message"
        assert result["role"] == "assistant"
        assert result["content"][0]["type"] == "text"
        assert result["content"][0]["text"] == "Hi!"
        assert result["stop_reason"] == "end_turn"
        assert result["usage"]["input_tokens"] == 5

    def test_tool_use_response_translation(self):
        anthropic_resp = {
            "id": "msg_456",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-20250514",
            "content": [
                {"type": "text", "text": "Checking weather..."},
                {
                    "type": "tool_use",
                    "id": "tool_789",
                    "name": "get_weather",
                    "input": {"city": "London"},
                },
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 20, "output_tokens": 15},
        }
        result = translate_response(FORMAT_ANTHROPIC, FORMAT_OPENAI, anthropic_resp)

        assert result["choices"][0]["finish_reason"] == "tool_calls"
        msg = result["choices"][0]["message"]
        assert "Checking weather" in msg["content"]
        assert len(msg["tool_calls"]) == 1
        assert msg["tool_calls"][0]["function"]["name"] == "get_weather"


class TestStreamChunkTranslation:
    def test_anthropic_message_start_to_openai(self):
        chunk = {
            "type": "message_start",
            "message": {
                "id": "msg_123",
                "model": "claude-sonnet-4-20250514",
            },
        }
        result = translate_stream_chunk(FORMAT_ANTHROPIC, FORMAT_OPENAI, chunk, "claude-sonnet-4-20250514")
        assert result is not None
        assert result["object"] == "chat.completion.chunk"
        assert result["choices"][0]["delta"]["role"] == "assistant"

    def test_anthropic_text_delta_to_openai(self):
        chunk = {
            "type": "content_block_delta",
            "delta": {"type": "text_delta", "text": "Hello"},
        }
        result = translate_stream_chunk(FORMAT_ANTHROPIC, FORMAT_OPENAI, chunk, "test-model")
        assert result is not None
        assert result["choices"][0]["delta"]["content"] == "Hello"

    def test_anthropic_message_delta_to_openai(self):
        chunk = {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
        }
        result = translate_stream_chunk(FORMAT_ANTHROPIC, FORMAT_OPENAI, chunk, "test-model")
        assert result is not None
        assert result["choices"][0]["finish_reason"] == "stop"

    def test_openai_first_chunk_to_anthropic(self):
        chunk = {
            "id": "chatcmpl-123",
            "model": "gpt-4o",
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant", "content": ""},
                "finish_reason": None,
            }],
        }
        result = translate_stream_chunk(FORMAT_OPENAI, FORMAT_ANTHROPIC, chunk, "gpt-4o")
        assert result is not None
        assert result["type"] == "message_start"

    def test_openai_content_chunk_to_anthropic(self):
        chunk = {
            "id": "chatcmpl-123",
            "model": "gpt-4o",
            "choices": [{
                "index": 0,
                "delta": {"content": "world"},
                "finish_reason": None,
            }],
        }
        result = translate_stream_chunk(FORMAT_OPENAI, FORMAT_ANTHROPIC, chunk, "gpt-4o")
        assert result is not None
        assert result["type"] == "content_block_delta"
        assert result["delta"]["text"] == "world"

    def test_same_format_passthrough(self):
        chunk = {"type": "content_block_delta", "delta": {"text": "hi"}}
        result = translate_stream_chunk(FORMAT_ANTHROPIC, FORMAT_ANTHROPIC, chunk)
        assert result is chunk
