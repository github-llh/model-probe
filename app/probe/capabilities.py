"""高阶模型能力探针：Tools / Structured Output / Vision / Reasoning / Prompt Cache。"""

from __future__ import annotations

import json
import time

import httpx

from app.enums import CapabilityName, CapabilityStatus, ProtocolType
from app.probe.protocols import build_probe_request, parse_non_stream_response
from app.schemas import CapabilityResult

CAPABILITY_LABELS: dict[CapabilityName, str] = {
    CapabilityName.CHAT: "基础对话",
    CapabilityName.STREAM: "SSE 流式",
    CapabilityName.TOOLS: "Tool Calling",
    CapabilityName.STRUCTURED_OUTPUT: "JSON Schema 结构化",
    CapabilityName.VISION: "多模态 Vision",
    CapabilityName.REASONING: "深度思考 / Reasoning",
    CapabilityName.PROMPT_CACHE: "Prompt Caching",
    CapabilityName.ERROR_PROBE: "错误体上游穿透探针",
}


async def _send_json_probe(
    client: httpx.AsyncClient,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    mode: str,
    custom_headers: dict[str, str] | None,
) -> tuple[int | None, float, dict | None, str]:
    built = build_probe_request(
        protocol,
        base_url,
        api_key,
        model,
        stream=False,
        custom_headers=custom_headers,
        mode=mode,
    )
    t0 = time.perf_counter()
    resp = await client.request(
        built.method,
        built.url,
        headers=built.headers,
        json=built.json_body,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    text = resp.text
    try:
        payload = resp.json()
    except Exception:
        payload = None
    return resp.status_code, elapsed_ms, payload if isinstance(payload, dict) else None, text


async def run_capability_probe(
    client: httpx.AsyncClient,
    capability: CapabilityName,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    custom_headers: dict[str, str] | None = None,
) -> CapabilityResult:
    """执行单项模型能力探针并返回结构化证据。"""
    label = CAPABILITY_LABELS.get(capability, capability.value)

    if capability in {CapabilityName.CHAT, CapabilityName.STREAM}:
        return CapabilityResult(
            name=capability,
            label=label,
            status=CapabilityStatus.SKIPPED,
            detail="已由主连通探测覆盖",
        )

    try:
        if capability == CapabilityName.PROMPT_CACHE:
            # 连续执行两次共享长前缀请求，观察第二次是否返回 cached_tokens
            s1, ms1, p1, t1 = await _send_json_probe(
                client, protocol, base_url, api_key, model, "prompt_cache", custom_headers
            )
            if not s1 or s1 >= 400 or p1 is None:
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.UNSUPPORTED if s1 == 400 else CapabilityStatus.ERROR,
                    latency_ms=ms1,
                    http_status=s1,
                    detail=f"预热请求失败（HTTP {s1}）：{t1[:160]}",
                )
            s2, ms2, p2, t2 = await _send_json_probe(
                client, protocol, base_url, api_key, model, "prompt_cache", custom_headers
            )
            if not s2 or s2 >= 400 or p2 is None:
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.ERROR,
                    latency_ms=ms2,
                    http_status=s2,
                    detail=f"二次验证失败（HTTP {s2}）：{t2[:160]}",
                )
            parsed2 = parse_non_stream_response(protocol, p2)
            if (parsed2.cached_tokens or 0) > 0:
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.SUPPORTED,
                    latency_ms=ms2,
                    http_status=s2,
                    detail=f"二次请求命中缓存 {parsed2.cached_tokens} tokens",
                    evidence={
                        "first_ms": ms1,
                        "second_ms": ms2,
                        "cached_tokens": parsed2.cached_tokens,
                    },
                )
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.UNSUPPORTED,
                latency_ms=ms2,
                http_status=s2,
                detail="请求成功但未观测到 cached_tokens 命中（可能前缀未达阈值或中转未透传）",
                evidence={"first_ms": ms1, "second_ms": ms2, "cached_tokens": parsed2.cached_tokens},
            )

        status_code, elapsed_ms, payload, raw_text = await _send_json_probe(
            client, protocol, base_url, api_key, model, capability.value, custom_headers
        )
        if capability == CapabilityName.ERROR_PROBE:
            # 故意发送非法 temperature=999 观察错误体格式与可能透传的上游厂商关键字
            from app.probe.fingerprint import detect_error_style

            err_style = detect_error_style(raw_text) or "未知错误结构"
            low = raw_text.lower()
            leaked_hints: list[str] = []
            for kw, vendor in (
                ("deepseek", "DeepSeek"),
                ("volcengine", "火山方舟"),
                ("ark", "火山方舟 Ark"),
                ("openai", "OpenAI"),
                ("anthropic", "Anthropic"),
                ("bedrock", "AWS Bedrock"),
                ("vertex", "Google Vertex"),
                ("dashscope", "阿里云百炼"),
                ("siliconflow", "硅基流动"),
                ("one_api", "One-API"),
                ("new_api", "New-API"),
                ("litellm", "LiteLLM"),
            ):
                if kw in low:
                    leaked_hints.append(vendor)
            hint_str = f"；透传厂商线索：{', '.join(dict.fromkeys(leaked_hints))}" if leaked_hints else ""
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.SUPPORTED if status_code and status_code >= 400 else CapabilityStatus.DEGRADED,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail=f"HTTP {status_code} · {err_style}{hint_str} · 报文：{raw_text[:140]}",
                evidence={"error_style": err_style, "leaked_vendors": leaked_hints, "raw_preview": raw_text[:400]},
            )

        if not status_code or status_code >= 400 or payload is None:
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.UNSUPPORTED if status_code in {400, 422} else CapabilityStatus.ERROR,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail=f"上游拒绝或报错（HTTP {status_code}）：{raw_text[:180]}",
            )

        parsed = parse_non_stream_response(protocol, payload)

        if capability == CapabilityName.TOOLS:
            if parsed.tool_calls:
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.SUPPORTED,
                    latency_ms=elapsed_ms,
                    http_status=status_code,
                    detail=f"成功触发 {len(parsed.tool_calls)} 个工具调用",
                    evidence={"tool_calls": parsed.tool_calls[:2]},
                )
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.DEGRADED,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail="上游接受了 tools 参数，但模型返回纯文本未触发调用",
                evidence={"output_preview": parsed.output_text[:120]},
            )

        if capability == CapabilityName.STRUCTURED_OUTPUT:
            cleaned = parsed.output_text.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.strip("`").removeprefix("json").strip()
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict) and "ok" in obj:
                    return CapabilityResult(
                        name=capability,
                        label=label,
                        status=CapabilityStatus.SUPPORTED,
                        latency_ms=elapsed_ms,
                        http_status=status_code,
                        detail="严格返回合法 JSON 对象且字段匹配",
                        evidence={"parsed_json": obj},
                    )
            except Exception:
                pass
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.DEGRADED,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail="接口接受了结构化参数，但输出未严格满足 JSON Schema",
                evidence={"output_preview": parsed.output_text[:160]},
            )

        if capability == CapabilityName.VISION:
            if parsed.output_text.strip():
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.SUPPORTED,
                    latency_ms=elapsed_ms,
                    http_status=status_code,
                    detail="成功接受并解析 Base64 图片输入",
                    evidence={"output_preview": parsed.output_text[:120]},
                )
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.DEGRADED,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail="接受图片请求但输出为空",
            )

        if capability == CapabilityName.REASONING:
            if parsed.reasoning_text.strip() or (parsed.reasoning_tokens or 0) > 0:
                return CapabilityResult(
                    name=capability,
                    label=label,
                    status=CapabilityStatus.SUPPORTED,
                    latency_ms=elapsed_ms,
                    http_status=status_code,
                    detail=f"检测到思考内容/token（reasoning_tokens={parsed.reasoning_tokens or 0}）",
                    evidence={
                        "reasoning_tokens": parsed.reasoning_tokens,
                        "reasoning_preview": parsed.reasoning_text[:120],
                    },
                )
            return CapabilityResult(
                name=capability,
                label=label,
                status=CapabilityStatus.UNSUPPORTED,
                latency_ms=elapsed_ms,
                http_status=status_code,
                detail="模型正常回答但未返回思考过程或 reasoning_tokens 字段",
                evidence={"output_preview": parsed.output_text[:120]},
            )

        return CapabilityResult(
            name=capability,
            label=label,
            status=CapabilityStatus.SUPPORTED,
            latency_ms=elapsed_ms,
            http_status=status_code,
            detail="探针执行成功",
        )
    except httpx.TimeoutException:
        return CapabilityResult(
            name=capability,
            label=label,
            status=CapabilityStatus.ERROR,
            detail="能力探针执行超时",
        )
    except Exception as exc:
        return CapabilityResult(
            name=capability,
            label=label,
            status=CapabilityStatus.ERROR,
            detail=f"能力探针异常: {exc}",
        )
