"""四协议请求构造与非流式/SSE 响应解析单元测试。"""

from __future__ import annotations

import json

from app.enums import ProtocolType
from app.probe.protocols import (
    build_models_list_request,
    build_probe_request,
    parse_models_list_response,
    parse_non_stream_response,
    parse_sse_data,
)


def test_endpoint_deduplicates_version_prefix() -> None:
    r1 = build_probe_request(ProtocolType.OPENAI_CHAT, "https://api.openai.com/v1", "sk-1", "gpt-4o-mini")
    r2 = build_probe_request(ProtocolType.OPENAI_CHAT, "https://api.openai.com", "sk-1", "gpt-4o-mini")
    assert r1.url == "https://api.openai.com/v1/chat/completions"
    assert r2.url == "https://api.openai.com/v1/chat/completions"

    r_resp = build_probe_request(ProtocolType.OPENAI_RESPONSES, "https://api.openai.com/v1", "sk-1", "gpt-4.1")
    assert r_resp.url == "https://api.openai.com/v1/responses"

    r_ant = build_probe_request(ProtocolType.ANTHROPIC_MESSAGES, "https://api.anthropic.com", "ant-1", "claude-sonnet-4-5")
    assert r_ant.url == "https://api.anthropic.com/v1/messages"
    assert r_ant.headers["x-api-key"] == "ant-1"

    r_gem = build_probe_request(
        ProtocolType.GEMINI_NATIVE,
        "https://generativelanguage.googleapis.com",
        "gem-1",
        "gemini-2.5-flash",
        stream=True,
    )
    assert r_gem.url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
    assert r_gem.headers["x-goog-api-key"] == "gem-1"


def test_parse_all_four_protocols_non_stream_and_sse() -> None:
    # 1. OpenAI Chat SSE
    c1 = parse_sse_data(
        ProtocolType.OPENAI_CHAT,
        json.dumps(
            {
                "model": "gpt-4o-mini-2024-07-18",
                "system_fingerprint": "fp_999",
                "choices": [{"delta": {"content": "PONG", "reasoning_content": "step1"}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "completion_tokens_details": {"reasoning_tokens": 2},
                    "prompt_tokens_details": {"cached_tokens": 4},
                },
            }
        ),
    )
    assert c1 is not None
    assert c1.content_delta == "PONG"
    assert c1.reasoning_delta == "step1"
    assert c1.reasoning_tokens == 2
    assert c1.cached_tokens == 4

    # 2. OpenAI Responses SSE
    c2 = parse_sse_data(
        ProtocolType.OPENAI_RESPONSES,
        json.dumps({"type": "response.output_text.delta", "delta": "PONG"}),
    )
    assert c2 is not None and c2.content_delta == "PONG"

    # 3. Anthropic Messages SSE
    c3_start = parse_sse_data(
        ProtocolType.ANTHROPIC_MESSAGES,
        json.dumps({"type": "message_start", "message": {"model": "claude-sonnet-4-5-20250929", "usage": {"input_tokens": 12}}}),
    )
    c3_delta = parse_sse_data(
        ProtocolType.ANTHROPIC_MESSAGES,
        json.dumps({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "PONG"}}),
    )
    assert c3_start is not None and c3_start.response_model == "claude-sonnet-4-5-20250929"
    assert c3_delta is not None and c3_delta.content_delta == "PONG"

    # 4. Gemini Native non-stream + models list
    gem_resp = parse_non_stream_response(
        ProtocolType.GEMINI_NATIVE,
        {
            "modelVersion": "gemini-2.5-flash",
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": "thinking...", "thought": True}, {"text": "PONG"}]},
                }
            ],
            "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 3, "thoughtsTokenCount": 5},
        },
    )
    assert gem_resp.output_text == "PONG"
    assert gem_resp.reasoning_text == "thinking..."
    assert gem_resp.reasoning_tokens == 5

    m_req = build_models_list_request(ProtocolType.GEMINI_NATIVE, "https://generativelanguage.googleapis.com", "k")
    assert m_req.url.endswith("/v1beta/models")
    models = parse_models_list_response(
        ProtocolType.GEMINI_NATIVE,
        {"models": [{"name": "models/gemini-2.5-flash"}, {"name": "models/gemini-2.5-pro"}]},
    )
    assert models == ["gemini-2.5-flash", "gemini-2.5-pro"]
