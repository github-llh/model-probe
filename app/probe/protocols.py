"""多协议大模型请求构造与响应/SSE 解析适配器。

覆盖四种主流协议：
1. OpenAI Chat Completions (/v1/chat/completions)
2. OpenAI Responses API (/v1/responses)
3. Anthropic Messages (/v1/messages)
4. Google Gemini Native (/v1beta/models/{model}:generateContent & :streamGenerateContent)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.enums import ProtocolType
from app.security import normalize_base_url

# 1x1 像素合法 PNG 的 Base64，用于极低成本测试多模态图片输入能力
TINY_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRX0AAAAASUVORK5CYII="
)


@dataclass
class BuiltRequest:
    """构造完成的标准 HTTP 探测请求。"""

    method: str
    url: str
    headers: dict[str, str]
    json_body: dict[str, Any] | None = None


@dataclass
class ParsedChunk:
    """单个 SSE 数据块解析结果。"""

    content_delta: str = ""
    reasoning_delta: str = ""
    tool_call_detected: bool = False
    response_id: str | None = None
    response_object: str | None = None
    response_model: str | None = None
    system_fingerprint: str | None = None
    service_tier: str | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    item_ids: list[str] = field(default_factory=list)
    thinking_signatures: list[str] = field(default_factory=list)
    usage_fields: list[str] = field(default_factory=list)
    prompt_cache_key: str | None = None
    reasoning_style: str | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)
    is_done: bool = False


@dataclass
class ParsedResponse:
    """非流式响应统一解析结果。"""

    output_text: str = ""
    reasoning_text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    response_id: str | None = None
    response_object: str | None = None
    response_model: str | None = None
    system_fingerprint: str | None = None
    service_tier: str | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    item_ids: list[str] = field(default_factory=list)
    thinking_signatures: list[str] = field(default_factory=list)
    usage_fields: list[str] = field(default_factory=list)
    prompt_cache_key: str | None = None
    reasoning_style: str | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)


def _join_endpoint(base_url: str, version_prefix: str, suffix: str) -> str:
    """智能拼接协议路径，避免出现 /v1/v1/... 或 /v1beta/v1beta/... 重复前缀。"""
    base = normalize_base_url(base_url)
    clean_prefix = version_prefix.strip("/")
    clean_suffix = suffix.lstrip("/")
    if base.endswith(f"/{clean_prefix}") or f"/{clean_prefix}/" in f"{base}/":
        return f"{base}/{clean_suffix}"
    return f"{base}/{clean_prefix}/{clean_suffix}"


def _base_headers(
    protocol: ProtocolType,
    api_key: str,
    custom_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "ModelProbe/0.1",
    }
    key = api_key.strip()
    if protocol in {ProtocolType.OPENAI_CHAT, ProtocolType.OPENAI_RESPONSES}:
        if key:
            headers["Authorization"] = f"Bearer {key}"
    elif protocol == ProtocolType.ANTHROPIC_MESSAGES:
        if key:
            headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    elif protocol == ProtocolType.GEMINI_NATIVE:
        if key:
            headers["x-goog-api-key"] = key

    if custom_headers:
        for k, v in custom_headers.items():
            if k.strip():
                headers[k.strip()] = str(v)
    return headers


def build_models_list_request(
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    custom_headers: dict[str, str] | None = None,
) -> BuiltRequest:
    """构造拉取上游模型列表的 GET 请求。"""
    headers = _base_headers(protocol, api_key, custom_headers)
    headers.pop("Content-Type", None)

    if protocol == ProtocolType.GEMINI_NATIVE:
        url = _join_endpoint(base_url, "v1beta", "models")
    else:
        url = _join_endpoint(base_url, "v1", "models")
    return BuiltRequest(method="GET", url=url, headers=headers)


def parse_models_list_response(protocol: ProtocolType, payload: Any) -> list[str]:
    """解析上游模型列表响应，统一输出去重排序后的模型 ID 列表。"""
    models: list[str] = []
    if not isinstance(payload, dict):
        return models

    if protocol == ProtocolType.GEMINI_NATIVE:
        for item in payload.get("models", []):
            if isinstance(item, dict) and item.get("name"):
                raw_name = str(item["name"])
                models.append(raw_name.removeprefix("models/"))
    else:
        for item in payload.get("data", []):
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
        if not models and isinstance(payload.get("models"), list):
            for item in payload["models"]:
                if isinstance(item, str):
                    models.append(item)
                elif isinstance(item, dict) and (item.get("id") or item.get("name")):
                    models.append(str(item.get("id") or item.get("name")))

    return sorted(dict.fromkeys(models))


def build_probe_request(
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    *,
    stream: bool = True,
    prompt: str = "Reply with exactly: PONG",
    max_tokens: int = 96,
    custom_headers: dict[str, str] | None = None,
    mode: str = "basic",
) -> BuiltRequest:
    """按协议与探针模式构造极低成本的探测请求。

    mode 支持：
    - basic: 基础连通与流式测速
    - tools: Function Calling / Tool Use 能力探针
    - structured_output: JSON Schema 结构化输出探针
    - vision: 1x1 PNG 多模态输入探针
    - reasoning: 深度思考/推理字段探针
    - prompt_cache: 长前缀缓存命中探针
    """
    headers = _base_headers(protocol, api_key, custom_headers)

    if protocol == ProtocolType.OPENAI_CHAT:
        url = _join_endpoint(base_url, "v1", "chat/completions")
        body: dict[str, Any] = {
            "model": model,
            "stream": stream,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }
        if stream:
            body["stream_options"] = {"include_usage": True}

        if mode == "tools":
            body["stream"] = False
            body["messages"] = [{"role": "user", "content": "Call get_ping_status with target='ok'."}]
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": "get_ping_status",
                        "description": "Return ping status",
                        "parameters": {
                            "type": "object",
                            "properties": {"target": {"type": "string"}},
                            "required": ["target"],
                        },
                    },
                }
            ]
            body["tool_choice"] = "auto"
            body["max_tokens"] = 64
        elif mode == "structured_output":
            body["stream"] = False
            body["messages"] = [{"role": "user", "content": 'Return JSON {"ok": true, "tag": "probe"}.'}]
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "probe_schema",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "ok": {"type": "boolean"},
                            "tag": {"type": "string"},
                        },
                        "required": ["ok", "tag"],
                        "additionalProperties": False,
                    },
                },
            }
            body["max_tokens"] = 64
        elif mode == "vision":
            body["stream"] = False
            body["messages"] = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Reply OK if you can receive this image."},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{TINY_PNG_BASE64}"},
                        },
                    ],
                }
            ]
            body["max_tokens"] = 24
        elif mode == "reasoning":
            body["stream"] = False
            body["messages"] = [{"role": "user", "content": "Compute 17 * 19 and return only the number."}]
            body["max_tokens"] = 128
        elif mode == "prompt_cache":
            body["stream"] = False
            repeated_context = "ModelProbe cache prefix verification token block. " * 260
            body["messages"] = [
                {"role": "system", "content": repeated_context},
                {"role": "user", "content": "Reply with PONG only."},
            ]
            body["max_tokens"] = 16
        elif mode == "error_probe":
            body["stream"] = False
            body["temperature"] = 999.0
            body["max_tokens"] = 8
        return BuiltRequest(method="POST", url=url, headers=headers, json_body=body)

    if protocol == ProtocolType.OPENAI_RESPONSES:
        url = _join_endpoint(base_url, "v1", "responses")
        body = {
            "model": model,
            "input": prompt,
            "stream": stream,
            "max_output_tokens": max(max_tokens, 24),
        }
        if mode == "tools":
            body["stream"] = False
            body["input"] = "Call get_ping_status with target='ok'."
            body["tools"] = [
                {
                    "type": "function",
                    "name": "get_ping_status",
                    "description": "Return ping status",
                    "parameters": {
                        "type": "object",
                        "properties": {"target": {"type": "string"}},
                        "required": ["target"],
                    },
                }
            ]
            body["max_output_tokens"] = 64
        elif mode == "structured_output":
            body["stream"] = False
            body["input"] = 'Return JSON {"ok": true, "tag": "probe"}.'
            body["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "probe_schema",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"ok": {"type": "boolean"}, "tag": {"type": "string"}},
                        "required": ["ok", "tag"],
                        "additionalProperties": False,
                    },
                }
            }
            body["max_output_tokens"] = 64
        elif mode == "vision":
            body["stream"] = False
            body["input"] = [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "Reply OK if you can receive this image."},
                        {"type": "input_image", "image_url": f"data:image/png;base64,{TINY_PNG_BASE64}"},
                    ],
                }
            ]
        elif mode == "reasoning":
            body["stream"] = False
            body["input"] = "Compute 17 * 19 and return only the number."
            body["max_output_tokens"] = 128
        elif mode == "error_probe":
            body["stream"] = False
            body["temperature"] = 999.0
            body["max_output_tokens"] = 16
        return BuiltRequest(method="POST", url=url, headers=headers, json_body=body)

    if protocol == ProtocolType.ANTHROPIC_MESSAGES:
        url = _join_endpoint(base_url, "v1", "messages")
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "stream": stream,
            "messages": [{"role": "user", "content": prompt}],
        }
        if mode == "tools":
            body["stream"] = False
            body["max_tokens"] = 64
            body["messages"] = [{"role": "user", "content": "Call get_ping_status with target='ok'."}]
            body["tools"] = [
                {
                    "name": "get_ping_status",
                    "description": "Return ping status",
                    "input_schema": {
                        "type": "object",
                        "properties": {"target": {"type": "string"}},
                        "required": ["target"],
                    },
                }
            ]
        elif mode == "structured_output":
            body["stream"] = False
            body["max_tokens"] = 64
            body["messages"] = [
                {"role": "user", "content": 'Return ONLY valid JSON: {"ok": true, "tag": "probe"}'}
            ]
        elif mode == "vision":
            body["stream"] = False
            body["messages"] = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": TINY_PNG_BASE64,
                            },
                        },
                        {"type": "text", "text": "Reply OK if you can receive this image."},
                    ],
                }
            ]
        elif mode == "reasoning":
            body["stream"] = False
            body["max_tokens"] = 128
            body["messages"] = [{"role": "user", "content": "Compute 17 * 19 and return only the number."}]
        elif mode == "prompt_cache":
            body["stream"] = False
            repeated_context = "ModelProbe cache prefix verification token block. " * 260
            body["system"] = [
                {"type": "text", "text": repeated_context, "cache_control": {"type": "ephemeral"}}
            ]
            body["messages"] = [{"role": "user", "content": "Reply PONG only."}]
        elif mode == "error_probe":
            body["stream"] = False
            body["temperature"] = 999.0
            body["max_tokens"] = 8
        return BuiltRequest(method="POST", url=url, headers=headers, json_body=body)

    # GEMINI_NATIVE
    clean_model = model.removeprefix("models/")
    action = "streamGenerateContent?alt=sse" if (stream and mode == "basic") else "generateContent"
    url = _join_endpoint(base_url, "v1beta", f"models/{clean_model}:{action}")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0},
    }
    if mode == "tools":
        body["contents"] = [{"role": "user", "parts": [{"text": "Call get_ping_status with target='ok'."}]}]
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": "get_ping_status",
                        "description": "Return ping status",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {"target": {"type": "STRING"}},
                            "required": ["target"],
                        },
                    }
                ]
            }
        ]
        body["generationConfig"]["maxOutputTokens"] = 64
    elif mode == "structured_output":
        body["contents"] = [{"role": "user", "parts": [{"text": 'Return JSON {"ok": true, "tag": "probe"}.'}]}]
        body["generationConfig"]["responseMimeType"] = "application/json"
        body["generationConfig"]["maxOutputTokens"] = 64
    elif mode == "vision":
        body["contents"] = [
            {
                "role": "user",
                "parts": [
                    {"text": "Reply OK if you can receive this image."},
                    {"inlineData": {"mimeType": "image/png", "data": TINY_PNG_BASE64}},
                ],
            }
        ]
    elif mode == "reasoning":
        body["contents"] = [{"role": "user", "parts": [{"text": "Compute 17 * 19 and return only the number."}]}]
        body["generationConfig"]["maxOutputTokens"] = 128
    elif mode == "error_probe":
        body["generationConfig"]["temperature"] = 999.0
        body["generationConfig"]["maxOutputTokens"] = 8

    return BuiltRequest(method="POST", url=url, headers=headers, json_body=body)


def _collect_usage_keys(usage: Any) -> list[str]:
    if not isinstance(usage, dict):
        return []
    keys: list[str] = []
    for k, v in usage.items():
        keys.append(str(k))
        if isinstance(v, dict):
            for sk in v.keys():
                keys.append(f"{k}.{sk}")
    return keys


def _extract_openai_usage(usage: dict[str, Any] | None) -> tuple[int | None, int | None, int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None, None, None
    prompt_tokens = usage.get("prompt_tokens") or usage.get("input_tokens")
    completion_tokens = usage.get("completion_tokens") or usage.get("output_tokens")
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None

    comp_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details")
    if isinstance(comp_details, dict) and comp_details.get("reasoning_tokens") is not None:
        reasoning_tokens = int(comp_details["reasoning_tokens"])

    prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
    if isinstance(prompt_details, dict) and prompt_details.get("cached_tokens") is not None:
        cached_tokens = int(prompt_details["cached_tokens"])
    elif usage.get("prompt_cache_hit_tokens") is not None:
        cached_tokens = int(usage["prompt_cache_hit_tokens"])

    return (
        int(prompt_tokens) if prompt_tokens is not None else None,
        int(completion_tokens) if completion_tokens is not None else None,
        reasoning_tokens,
        cached_tokens,
    )


_EXTRA_SIGNAL_KEYS = ("service_status", "provider", "x_groq", "timings", "prompt_logprobs")


def _pick_extra_fields(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in _EXTRA_SIGNAL_KEYS:
        if k in payload and payload[k] is not None:
            out[k] = payload[k]
    return out


def parse_non_stream_response(protocol: ProtocolType, payload: dict[str, Any]) -> ParsedResponse:
    """将各协议的非流式 JSON 响应解析为统一结构。"""
    result = ParsedResponse()
    result.extra_fields = _pick_extra_fields(payload)

    if protocol == ProtocolType.OPENAI_CHAT:
        result.response_id = str(payload["id"]) if payload.get("id") else None
        result.response_object = payload.get("object")
        result.response_model = payload.get("model")
        result.system_fingerprint = payload.get("system_fingerprint")
        result.service_tier = payload.get("service_tier")
        result.usage_fields = _collect_usage_keys(payload.get("usage"))
        p_tok, c_tok, r_tok, cache_tok = _extract_openai_usage(payload.get("usage"))
        result.prompt_tokens = p_tok
        result.completion_tokens = c_tok
        result.reasoning_tokens = r_tok
        result.cached_tokens = cache_tok

        choices = payload.get("choices") or []
        if choices and isinstance(choices[0], dict):
            first = choices[0]
            result.finish_reason = first.get("finish_reason")
            msg = first.get("message") or {}
            content = msg.get("content")
            if isinstance(content, str):
                result.output_text = content
            elif isinstance(content, list):
                result.output_text = "".join(
                    str(part.get("text", "")) for part in content if isinstance(part, dict)
                )
            has_rc = isinstance(msg.get("reasoning_content"), str)
            has_r = isinstance(msg.get("reasoning"), str)
            if has_rc and has_r:
                result.reasoning_style = "reasoning+reasoning_content"
            elif has_rc:
                result.reasoning_style = "reasoning_content"
            elif has_r:
                result.reasoning_style = "reasoning"
            reasoning = msg.get("reasoning_content") or msg.get("reasoning")
            if isinstance(reasoning, str):
                result.reasoning_text = reasoning
            if isinstance(msg.get("tool_calls"), list):
                result.tool_calls = msg["tool_calls"]
        return result

    if protocol == ProtocolType.OPENAI_RESPONSES:
        result.response_id = str(payload["id"]) if payload.get("id") else None
        result.response_object = payload.get("object")
        result.response_model = payload.get("model")
        result.service_tier = payload.get("service_tier")
        result.prompt_cache_key = str(payload["prompt_cache_key"]) if payload.get("prompt_cache_key") else None
        result.finish_reason = payload.get("status")
        result.usage_fields = _collect_usage_keys(payload.get("usage"))
        p_tok, c_tok, r_tok, cache_tok = _extract_openai_usage(payload.get("usage"))
        result.prompt_tokens = p_tok
        result.completion_tokens = c_tok
        result.reasoning_tokens = r_tok
        result.cached_tokens = cache_tok

        if isinstance(payload.get("output_text"), str):
            result.output_text = payload["output_text"]
        for item in payload.get("output") or []:
            if not isinstance(item, dict):
                continue
            if item.get("id"):
                result.item_ids.append(str(item["id"]))
            if item.get("encrypted_content"):
                result.thinking_signatures.append(str(item["encrypted_content"]))
            item_type = item.get("type")
            if item_type == "function_call":
                result.tool_calls.append(item)
            elif item_type == "reasoning":
                result.reasoning_style = "responses_reasoning"
                for s in item.get("summary") or []:
                    if isinstance(s, dict) and s.get("text"):
                        result.reasoning_text += str(s["text"])
                for s in item.get("content") or []:
                    if isinstance(s, dict) and s.get("text"):
                        result.reasoning_text += str(s["text"])
            elif item_type == "message":
                for part in item.get("content") or []:
                    if isinstance(part, dict) and part.get("text") and not payload.get("output_text"):
                        result.output_text += str(part["text"])
        return result

    if protocol == ProtocolType.ANTHROPIC_MESSAGES:
        result.response_id = str(payload["id"]) if payload.get("id") else None
        result.response_object = payload.get("type")
        result.response_model = payload.get("model")
        result.service_tier = payload.get("service_tier")
        result.finish_reason = payload.get("stop_reason")
        usage = payload.get("usage")
        result.usage_fields = _collect_usage_keys(usage)
        if isinstance(usage, dict):
            if usage.get("input_tokens") is not None:
                result.prompt_tokens = int(usage["input_tokens"])
            if usage.get("output_tokens") is not None:
                result.completion_tokens = int(usage["output_tokens"])
            if usage.get("cache_read_input_tokens") is not None:
                result.cached_tokens = int(usage["cache_read_input_tokens"])
            if usage.get("service_tier"):
                result.service_tier = str(usage["service_tier"])
        for block in payload.get("content") or []:
            if not isinstance(block, dict):
                continue
            b_type = block.get("type")
            if b_type == "text":
                result.output_text += str(block.get("text", ""))
            elif b_type == "thinking":
                result.reasoning_style = "anthropic_thinking"
                result.reasoning_text += str(block.get("thinking", ""))
                if block.get("signature"):
                    result.thinking_signatures.append(str(block["signature"]))
            elif b_type == "tool_use":
                result.tool_calls.append(block)
        return result

    # GEMINI_NATIVE
    result.response_id = str(payload["responseId"]) if payload.get("responseId") else None
    result.response_model = payload.get("modelVersion")
    result.usage_fields = _collect_usage_keys(payload.get("usageMetadata"))
    usage = payload.get("usageMetadata")
    if isinstance(usage, dict):
        if usage.get("promptTokenCount") is not None:
            result.prompt_tokens = int(usage["promptTokenCount"])
        if usage.get("candidatesTokenCount") is not None:
            result.completion_tokens = int(usage["candidatesTokenCount"])
        if usage.get("thoughtsTokenCount") is not None:
            result.reasoning_tokens = int(usage["thoughtsTokenCount"])
        if usage.get("cachedContentTokenCount") is not None:
            result.cached_tokens = int(usage["cachedContentTokenCount"])
    candidates = payload.get("candidates") or []
    if candidates and isinstance(candidates[0], dict):
        first = candidates[0]
        result.finish_reason = first.get("finishReason")
        content = first.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is True and part.get("text"):
                result.reasoning_text += str(part["text"])
            elif part.get("text"):
                result.output_text += str(part["text"])
            if "functionCall" in part:
                result.tool_calls.append(part["functionCall"])
    return result


def parse_sse_data(protocol: ProtocolType, raw_data: str) -> ParsedChunk | None:
    """解析单条 SSE `data:` 行内容。"""
    stripped = raw_data.strip()
    if not stripped:
        return None
    if stripped == "[DONE]":
        return ParsedChunk(is_done=True)

    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    chunk = ParsedChunk()
    chunk.extra_fields = _pick_extra_fields(payload)

    if protocol == ProtocolType.OPENAI_CHAT:
        chunk.response_id = str(payload["id"]) if payload.get("id") else None
        chunk.response_object = payload.get("object")
        chunk.response_model = payload.get("model")
        chunk.system_fingerprint = payload.get("system_fingerprint")
        chunk.service_tier = payload.get("service_tier")
        chunk.usage_fields = _collect_usage_keys(payload.get("usage"))
        if payload.get("created") == 0:
            chunk.extra_fields["created_zero_chunk"] = True
        p_tok, c_tok, r_tok, cache_tok = _extract_openai_usage(payload.get("usage"))
        chunk.prompt_tokens = p_tok
        chunk.completion_tokens = c_tok
        chunk.reasoning_tokens = r_tok
        chunk.cached_tokens = cache_tok

        choices = payload.get("choices") or []
        if choices and isinstance(choices[0], dict):
            first = choices[0]
            chunk.finish_reason = first.get("finish_reason")
            delta = first.get("delta") or {}
            if isinstance(delta.get("content"), str):
                chunk.content_delta = delta["content"]
            has_rc = isinstance(delta.get("reasoning_content"), str)
            has_r = isinstance(delta.get("reasoning"), str)
            if has_rc and has_r:
                chunk.reasoning_style = "reasoning+reasoning_content"
            elif has_rc:
                chunk.reasoning_style = "reasoning_content"
            elif has_r:
                chunk.reasoning_style = "reasoning"
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str):
                chunk.reasoning_delta = reasoning
            if delta.get("tool_calls"):
                chunk.tool_call_detected = True
        return chunk

    if protocol == ProtocolType.OPENAI_RESPONSES:
        event_type = str(payload.get("type", ""))
        if payload.get("response_id"):
            chunk.response_id = str(payload["response_id"])
        if payload.get("item_id"):
            chunk.item_ids.append(str(payload["item_id"]))
        item_obj = payload.get("item")
        if isinstance(item_obj, dict):
            if item_obj.get("id"):
                chunk.item_ids.append(str(item_obj["id"]))
            if item_obj.get("encrypted_content"):
                chunk.thinking_signatures.append(str(item_obj["encrypted_content"]))
            if item_obj.get("type") == "reasoning":
                chunk.reasoning_style = "responses_reasoning"

        if event_type == "response.output_text.delta":
            chunk.content_delta = str(payload.get("delta", ""))
        elif event_type in {
            "response.reasoning_text.delta",
            "response.reasoning_summary_text.delta",
            "response.reasoning.delta",
        }:
            chunk.reasoning_delta = str(payload.get("delta", ""))
            chunk.reasoning_style = "responses_reasoning"
        elif event_type in {"response.created", "response.in_progress", "response.completed"}:
            resp_obj = payload.get("response") or {}
            if isinstance(resp_obj, dict):
                if resp_obj.get("id"):
                    chunk.response_id = str(resp_obj["id"])
                if resp_obj.get("prompt_cache_key"):
                    chunk.prompt_cache_key = str(resp_obj["prompt_cache_key"])
                chunk.response_model = resp_obj.get("model")
                chunk.service_tier = resp_obj.get("service_tier")
                chunk.finish_reason = resp_obj.get("status")
                chunk.extra_fields.update(_pick_extra_fields(resp_obj))
                chunk.usage_fields = _collect_usage_keys(resp_obj.get("usage"))
                p_tok, c_tok, r_tok, cache_tok = _extract_openai_usage(resp_obj.get("usage"))
                chunk.prompt_tokens = p_tok
                chunk.completion_tokens = c_tok
                chunk.reasoning_tokens = r_tok
                chunk.cached_tokens = cache_tok
                for out_item in resp_obj.get("output") or []:
                    if isinstance(out_item, dict):
                        if out_item.get("id"):
                            chunk.item_ids.append(str(out_item["id"]))
                        if out_item.get("encrypted_content"):
                            chunk.thinking_signatures.append(str(out_item["encrypted_content"]))
                if event_type == "response.completed":
                    chunk.is_done = True
        return chunk

    if protocol == ProtocolType.ANTHROPIC_MESSAGES:
        event_type = str(payload.get("type", ""))
        if event_type == "message_start":
            msg = payload.get("message") or {}
            if isinstance(msg, dict):
                if msg.get("id"):
                    chunk.response_id = str(msg["id"])
                chunk.response_model = msg.get("model")
                chunk.service_tier = msg.get("service_tier")
                chunk.extra_fields.update(_pick_extra_fields(msg))
                usage = msg.get("usage") or {}
                chunk.usage_fields = _collect_usage_keys(usage)
                if isinstance(usage, dict):
                    if usage.get("input_tokens") is not None:
                        chunk.prompt_tokens = int(usage["input_tokens"])
                    if usage.get("cache_read_input_tokens") is not None:
                        chunk.cached_tokens = int(usage["cache_read_input_tokens"])
                    if usage.get("service_tier"):
                        chunk.service_tier = str(usage["service_tier"])
        elif event_type == "content_block_start":
            cb = payload.get("content_block") or {}
            if isinstance(cb, dict) and cb.get("type") == "thinking":
                chunk.reasoning_style = "anthropic_thinking"
                if cb.get("signature"):
                    chunk.thinking_signatures.append(str(cb["signature"]))
        elif event_type == "content_block_delta":
            delta = payload.get("delta") or {}
            if isinstance(delta, dict):
                if delta.get("type") == "text_delta":
                    chunk.content_delta = str(delta.get("text", ""))
                elif delta.get("type") == "thinking_delta":
                    chunk.reasoning_delta = str(delta.get("thinking", ""))
                    chunk.reasoning_style = "anthropic_thinking"
                elif delta.get("type") == "signature_delta" and delta.get("signature"):
                    chunk.thinking_signatures.append(str(delta["signature"]))
                elif delta.get("type") == "input_json_delta":
                    chunk.tool_call_detected = True
        elif event_type == "message_delta":
            delta = payload.get("delta") or {}
            if isinstance(delta, dict):
                chunk.finish_reason = delta.get("stop_reason")
            usage = payload.get("usage") or {}
            chunk.usage_fields = _collect_usage_keys(usage)
            if isinstance(usage, dict):
                if usage.get("input_tokens") is not None:
                    chunk.prompt_tokens = int(usage["input_tokens"])
                if usage.get("output_tokens") is not None:
                    chunk.completion_tokens = int(usage["output_tokens"])
                if usage.get("cache_read_input_tokens") is not None:
                    chunk.cached_tokens = int(usage["cache_read_input_tokens"])
        elif event_type == "message_stop":
            chunk.is_done = True
        return chunk

    # GEMINI_NATIVE
    chunk.response_id = str(payload["responseId"]) if payload.get("responseId") else None
    chunk.response_model = payload.get("modelVersion")
    chunk.usage_fields = _collect_usage_keys(payload.get("usageMetadata"))
    usage = payload.get("usageMetadata")
    if isinstance(usage, dict):
        if usage.get("promptTokenCount") is not None:
            chunk.prompt_tokens = int(usage["promptTokenCount"])
        if usage.get("candidatesTokenCount") is not None:
            chunk.completion_tokens = int(usage["candidatesTokenCount"])
        if usage.get("thoughtsTokenCount") is not None:
            chunk.reasoning_tokens = int(usage["thoughtsTokenCount"])
        if usage.get("cachedContentTokenCount") is not None:
            chunk.cached_tokens = int(usage["cachedContentTokenCount"])
    candidates = payload.get("candidates") or []
    if candidates and isinstance(candidates[0], dict):
        first = candidates[0]
        if first.get("finishReason"):
            chunk.finish_reason = str(first["finishReason"])
        content = first.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is True and part.get("text"):
                chunk.reasoning_delta += str(part["text"])
            elif part.get("text"):
                chunk.content_delta += str(part["text"])
            if "functionCall" in part:
                chunk.tool_call_detected = True
    return chunk
