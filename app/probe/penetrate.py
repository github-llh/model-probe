"""深度上游穿透取证引擎（应对中转网关改写顶层 ID 与剥离指纹头）。

当单条请求（如 Chat Completions SSE）被网关改写 ID 且剥离 system_fingerprint 时，
综合业界主流 4 路穿透手段把底层算力上游与转译层真相逼出来：
1. 隐藏 Prompt 注入与转译痕迹审计（Prompt Overhead & Translation Audit，0 额外请求）
2. 错误体指纹穿透探针（Error Envelope Probe，发 temperature=999 触发 400，0 Token 计费）
3. 非流式响应差异探针（Non-Stream Diff Probe，检查 stream=false 是否泄露原始 ID / system_fingerprint）
4. 同源跨协议签名穿透（Cross-Protocol Penetration，探测同源 Responses / Anthropic 提取未改写的 signature / encrypted_content / item_id）
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from app.enums import ProtocolType
from app.probe.attribution import default_builtin_rules, evaluate_upstream_attribution
from app.probe.protocols import build_probe_request, parse_non_stream_response, parse_sse_data
from app.schemas import (
    LatencyMetrics,
    NetworkTrace,
    PenetrationProbeEvidence,
    UpstreamFingerprint,
    UpstreamRule,
)

# 已知主流厂商 400 错误报文特征（按错误结构、错误码、Request ID 与报错文案精准识别）
_ERROR_VENDOR_SIGNATURES: list[tuple[str, str, str, list[str], str]] = [
    (
        "builtin-volcengine-ark",
        "火山方舟",
        "#ea580c",
        [
            r"volcengine",
            r"Request id:\s*0217\d+",
            r"ark\.cn-",
            r"InvalidParameter.*temperature.*0217",
            r"ModelArk",
        ],
        "错误体命中火山方舟特有报错格式或 0217* Request ID",
    ),
    (
        "builtin-deepseek-official",
        "DeepSeek 官方特征",
        "#2563eb",
        [
            r"deepseek",
            r"temperature.*range\s*\[0,\s*2\]",
            r"invalid_request_error.*temperature.*must be in",
        ],
        "错误体命中 DeepSeek 原生参数校验文案",
    ),
    (
        "builtin-openai-official",
        "OpenAI 官方",
        "#10b981",
        [
            r"999(\.0)? is greater than the maximum of 2",
            r"'temperature' must be less than or equal to 2",
            r"platform\.openai\.com/docs",
        ],
        "错误体命中 OpenAI 原生报错文案与错误 Schema",
    ),
    (
        "builtin-anthropic-official",
        "Anthropic 官方",
        "#d97706",
        [
            r'"type"\s*:\s*"error".*"temperature.*less than or equal to 1"',
            r"anthropic\.com",
        ],
        "错误体命中 Anthropic 原生报错结构",
    ),
    (
        "builtin-google-gemini",
        "Google Gemini / Vertex",
        "#0284c7",
        [
            r'"status"\s*:\s*"INVALID_ARGUMENT"',
            r"generativelanguage\.googleapis\.com",
            r"generation_config\.temperature",
        ],
        "错误体命中 Google Gemini 原生 INVALID_ARGUMENT 结构",
    ),
    (
        "builtin-aliyun-dashscope",
        "阿里云百炼",
        "#ff6a00",
        [r"dashscope", r"Range of temperature should be \[0\.0,\s*2\.0\)"],
        "错误体命中阿里云百炼 DashScope 原生报错格式",
    ),
    (
        "builtin-aws-bedrock",
        "AWS Bedrock",
        "#f59e0b",
        [r"bedrock", r"ValidationException.*temperature"],
        "错误体命中 AWS Bedrock ValidationException 结构",
    ),
]


def audit_prompt_overhead_and_translation(
    *,
    fingerprint: UpstreamFingerprint,
    metrics: LatencyMetrics,
    prompt_text: str = "Reply with exactly: PONG",
) -> tuple[int | None, str | None, list[str], PenetrationProbeEvidence | None]:
    """零额外请求审计：检测中转隐藏 Prompt 注入（Token 膨胀）与多协议转译痕迹。"""
    translation_clues: list[str] = []
    usage_set = {k.lower() for k in fingerprint.usage_fields}

    if "prompt_tokens_details.cached_read_tokens" in usage_set:
        translation_clues.append(
            "usage 含非标准字段 prompt_tokens_details.cached_read_tokens（典型多协议统一转译层产物）"
        )
    if fingerprint.extra_signals.get("created_zero_chunk"):
        translation_clues.append(
            "SSE 中间帧出现 created=0 且首尾帧恢复时间戳（典型网关实时流式翻译特征）"
        )
    if fingerprint.reasoning_style == "reasoning+reasoning_content":
        translation_clues.append(
            "delta 同时双写 reasoning 与 reasoning_content（中转兼容层为同时适配 OpenAI/DeepSeek 客户端所写）"
        )
    if fingerprint.prompt_cache_key:
        translation_clues.append(f"网关注入缓存键 prompt_cache_key={fingerprint.prompt_cache_key}")

    # 标准短英文 "Reply with exactly: PONG" 在主流 Tokenizer（o200k/cl100k/DeepSeek/Claude）仅约 6~12 tokens
    baseline_max = max(12, int(len(prompt_text) / 2.2) + 4)
    overhead: int | None = None
    overhead_note: str | None = None
    evidence: PenetrationProbeEvidence | None = None

    if metrics.prompt_tokens is not None and metrics.prompt_tokens > baseline_max + 8:
        overhead = metrics.prompt_tokens - 10
        overhead_note = (
            f"本次极短测试句理论约 6~12 tokens，但上游实计 prompt_tokens={metrics.prompt_tokens}"
            f"（多出约 +{overhead} tokens，疑似中转/上游注入了隐藏 System Prompt 或包装模板）"
        )

    if overhead_note or translation_clues:
        summary_parts = []
        if overhead_note:
            summary_parts.append(f"隐藏 Prompt 膨胀约 +{overhead} tokens（实计 {metrics.prompt_tokens}）")
        if translation_clues:
            summary_parts.append(f"捕获 {len(translation_clues)} 项协议转译层特征")
        evidence = PenetrationProbeEvidence(
            method="prompt_overhead",
            label="隐藏注入与转译层审计",
            status="clue",
            summary="；".join(summary_parts),
            extracted={
                "prompt_tokens": metrics.prompt_tokens,
                "estimated_overhead": overhead,
                "translation_clues": translation_clues,
                "usage_fields": fingerprint.usage_fields,
            },
        )

    return overhead, overhead_note, translation_clues, evidence


async def _probe_error_envelope(
    client: httpx.AsyncClient,
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    custom_headers: dict[str, str] | None,
) -> PenetrationProbeEvidence:
    """0 Token 计费错误体穿透：发送非法 temperature=999，捕获上游原样透传的报错格式与厂商线索。"""
    built = build_probe_request(
        protocol,
        base_url,
        api_key,
        model,
        stream=False,
        custom_headers=custom_headers,
        mode="error_probe",
    )
    try:
        resp = await client.request(built.method, built.url, headers=built.headers, json=built.json_body)
        body = resp.text or ""
        if resp.status_code < 400:
            return PenetrationProbeEvidence(
                method="error_envelope",
                label="0 Token 错误体穿透",
                status="clue",
                http_status=resp.status_code,
                summary=f"网关吞掉了非法参数 temperature=999 并返回 HTTP {resp.status_code}（说明网关对入参做了清洗或改写）",
                raw_snippet=body[:600],
            )

        for prov_id, prov_name, prov_color, patterns, reason in _ERROR_VENDOR_SIGNATURES:
            for pat in patterns:
                if re.search(pat, body, re.IGNORECASE | re.DOTALL):
                    return PenetrationProbeEvidence(
                        method="error_envelope",
                        label="0 Token 错误体穿透",
                        status="hit",
                        http_status=resp.status_code,
                        inferred_provider_id=prov_id,
                        inferred_provider_name=prov_name,
                        inferred_provider_color=prov_color,
                        summary=f"HTTP {resp.status_code} · {reason}",
                        raw_snippet=body[:800],
                        extracted={"matched_pattern": pat, "response_headers": dict(resp.headers)},
                    )

        return PenetrationProbeEvidence(
            method="error_envelope",
            label="0 Token 错误体穿透",
            status="clue",
            http_status=resp.status_code,
            summary=f"HTTP {resp.status_code} · 未命中已知原生报错特征（可能由中转网关前置拦截返回）",
            raw_snippet=body[:800],
        )
    except Exception as exc:
        return PenetrationProbeEvidence(
            method="error_envelope",
            label="0 Token 错误体穿透",
            status="error",
            summary=f"错误体探测异常：{exc}",
        )


async def _probe_non_stream_diff(
    client: httpx.AsyncClient,
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    custom_headers: dict[str, str] | None,
    network: NetworkTrace,
    rules: list[UpstreamRule],
) -> PenetrationProbeEvidence:
    """非流式差异探针：检查 stream=false 是否比 SSE 透传更多原始字段（如 system_fingerprint / 原生 ID）。"""
    built = build_probe_request(
        protocol,
        base_url,
        api_key,
        model,
        stream=False,
        max_tokens=64,
        custom_headers=custom_headers,
        mode="basic",
    )
    try:
        resp = await client.request(built.method, built.url, headers=built.headers, json=built.json_body)
        raw_text = resp.text or ""
        if resp.status_code >= 400:
            return PenetrationProbeEvidence(
                method="non_stream",
                label="非流式字段穿透 (stream=false)",
                status="miss",
                http_status=resp.status_code,
                summary=f"非流式返回 HTTP {resp.status_code}",
                raw_snippet=raw_text[:500],
            )
        payload = resp.json()
        parsed = parse_non_stream_response(protocol, payload if isinstance(payload, dict) else {})
        req_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
        prov_id, prov_name, prov_color, evs, _ = evaluate_upstream_attribution(
            rules=rules,
            protocol=protocol,
            network=network,
            response_headers=resp.headers,
            response_id=parsed.response_id,
            request_id=req_id,
            system_fingerprint=parsed.system_fingerprint,
            service_tier=parsed.service_tier,
            extra_fields=parsed.extra_fields,
            item_ids=parsed.item_ids,
            thinking_signatures=parsed.thinking_signatures,
            usage_fields=parsed.usage_fields,
            prompt_cache_key=parsed.prompt_cache_key,
            reasoning_style=parsed.reasoning_style,
        )
        if prov_id != "unclassified":
            return PenetrationProbeEvidence(
                method="non_stream",
                label="非流式字段穿透 (stream=false)",
                status="hit",
                http_status=resp.status_code,
                inferred_provider_id=prov_id,
                inferred_provider_name=prov_name,
                inferred_provider_color=prov_color,
                summary=f"非流式响应穿透命中 {prov_name}（{'；'.join(evs[:2])}）",
                raw_snippet=raw_text[:800],
                extracted={
                    "response_id": parsed.response_id,
                    "system_fingerprint": parsed.system_fingerprint,
                    "service_tier": parsed.service_tier,
                },
            )
        extra_note = []
        if parsed.system_fingerprint:
            extra_note.append(f"system_fingerprint={parsed.system_fingerprint}")
        if parsed.service_tier:
            extra_note.append(f"service_tier={parsed.service_tier}")
        return PenetrationProbeEvidence(
            method="non_stream",
            label="非流式字段穿透 (stream=false)",
            status="clue" if extra_note else "miss",
            http_status=resp.status_code,
            summary=(
                f"非流式同样被改写（id={parsed.response_id or '无'}）"
                + (f"；但暴露了 {', '.join(extra_note)}" if extra_note else "，未暴露额外厂商字段")
            ),
            raw_snippet=raw_text[:800],
            extracted={
                "response_id": parsed.response_id,
                "system_fingerprint": parsed.system_fingerprint,
                "service_tier": parsed.service_tier,
            },
        )
    except Exception as exc:
        return PenetrationProbeEvidence(
            method="non_stream",
            label="非流式字段穿透 (stream=false)",
            status="error",
            summary=f"非流式探测异常：{exc}",
        )


async def _probe_cross_protocol_one(
    client: httpx.AsyncClient,
    *,
    alt_protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    custom_headers: dict[str, str] | None,
    network: NetworkTrace,
    rules: list[UpstreamRule],
) -> PenetrationProbeEvidence:
    """跨协议签名穿透：对同一网关探测 Responses / Anthropic 协议，捕获未被网关剥离的底层签名与子项 ID。"""
    label_map = {
        ProtocolType.OPENAI_RESPONSES: "跨协议穿透 (Responses /v1/responses)",
        ProtocolType.ANTHROPIC_MESSAGES: "跨协议穿透 (Anthropic /v1/messages)",
        ProtocolType.OPENAI_CHAT: "跨协议穿透 (Chat /v1/chat/completions)",
    }
    label = label_map.get(alt_protocol, f"跨协议穿透 ({alt_protocol.value})")
    built = build_probe_request(
        alt_protocol,
        base_url,
        api_key,
        model,
        stream=True,
        max_tokens=64,
        custom_headers=custom_headers,
        mode="basic",
    )
    try:
        async with client.stream(
            built.method,
            built.url,
            headers=built.headers,
            json=built.json_body,
        ) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                return PenetrationProbeEvidence(
                    method="cross_protocol",
                    label=label,
                    status="miss",
                    http_status=resp.status_code,
                    summary=f"同源网关不支持或拒绝 {alt_protocol.value}（HTTP {resp.status_code}）",
                    raw_snippet=body[:400],
                )

            response_id: str | None = None
            system_fingerprint: str | None = None
            service_tier: str | None = None
            prompt_cache_key: str | None = None
            reasoning_style: str | None = None
            item_ids: list[str] = []
            thinking_signatures: list[str] = []
            usage_fields: list[str] = []
            extra_fields: dict[str, Any] = {}
            raw_lines: list[str] = []

            content_type = resp.headers.get("content-type", "").lower()
            if "application/json" in content_type and "text/event-stream" not in content_type:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raw_lines.append(body[:1200])
                payload = json.loads(body)
                if isinstance(payload, dict):
                    parsed = parse_non_stream_response(alt_protocol, payload)
                    response_id = parsed.response_id
                    system_fingerprint = parsed.system_fingerprint
                    service_tier = parsed.service_tier
                    prompt_cache_key = parsed.prompt_cache_key
                    reasoning_style = parsed.reasoning_style
                    item_ids.extend(parsed.item_ids)
                    thinking_signatures.extend(parsed.thinking_signatures)
                    usage_fields.extend(parsed.usage_fields)
                    extra_fields.update(parsed.extra_fields)
            else:
                async for line in resp.aiter_lines():
                    if len(raw_lines) < 30:
                        raw_lines.append(line)
                    if not line.startswith("data:"):
                        continue
                    chunk = parse_sse_data(alt_protocol, line[5:].strip())
                    if chunk is None:
                        continue
                    if chunk.is_done:
                        break
                    if chunk.response_id and not response_id:
                        response_id = chunk.response_id
                    if chunk.system_fingerprint and not system_fingerprint:
                        system_fingerprint = chunk.system_fingerprint
                    if chunk.service_tier and not service_tier:
                        service_tier = chunk.service_tier
                    if chunk.prompt_cache_key and not prompt_cache_key:
                        prompt_cache_key = chunk.prompt_cache_key
                    if chunk.reasoning_style and not reasoning_style:
                        reasoning_style = chunk.reasoning_style
                    if chunk.item_ids:
                        item_ids.extend(chunk.item_ids)
                    if chunk.thinking_signatures:
                        thinking_signatures.extend(chunk.thinking_signatures)
                    if chunk.usage_fields:
                        usage_fields.extend(chunk.usage_fields)
                    if chunk.extra_fields:
                        extra_fields.update(chunk.extra_fields)

            req_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
            dedup_items = list(dict.fromkeys(item_ids))
            dedup_sigs = list(dict.fromkeys(thinking_signatures))
            prov_id, prov_name, prov_color, evs, _ = evaluate_upstream_attribution(
                rules=rules,
                protocol=alt_protocol,
                network=network,
                response_headers=resp.headers,
                response_id=response_id,
                request_id=req_id,
                system_fingerprint=system_fingerprint,
                service_tier=service_tier,
                extra_fields=extra_fields,
                item_ids=dedup_items,
                thinking_signatures=dedup_sigs,
                usage_fields=list(dict.fromkeys(usage_fields)),
                prompt_cache_key=prompt_cache_key,
                reasoning_style=reasoning_style,
            )

            if prov_id != "unclassified":
                return PenetrationProbeEvidence(
                    method="cross_protocol",
                    label=label,
                    status="hit",
                    http_status=resp.status_code,
                    inferred_provider_id=prov_id,
                    inferred_provider_name=prov_name,
                    inferred_provider_color=prov_color,
                    summary=f"穿透命中 {prov_name}：{'；'.join(evs[:2])}",
                    raw_snippet="\n".join(raw_lines)[:1200],
                    extracted={
                        "protocol": alt_protocol.value,
                        "response_id": response_id,
                        "item_ids": dedup_items[:5],
                        "thinking_signatures": dedup_sigs[:3],
                        "prompt_cache_key": prompt_cache_key,
                    },
                )

            return PenetrationProbeEvidence(
                method="cross_protocol",
                label=label,
                status="miss",
                http_status=resp.status_code,
                summary=f"同源 {alt_protocol.value} 连通（id={response_id or '无'}），未暴露额外底层厂商指纹",
                raw_snippet="\n".join(raw_lines)[:800],
                extracted={
                    "protocol": alt_protocol.value,
                    "response_id": response_id,
                    "item_ids": dedup_items[:5],
                    "thinking_signatures": dedup_sigs[:3],
                },
            )
    except Exception as exc:
        return PenetrationProbeEvidence(
            method="cross_protocol",
            label=label,
            status="error",
            summary=f"跨协议探测异常：{exc}",
        )


async def run_deep_upstream_penetration(
    client: httpx.AsyncClient,
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    custom_headers: dict[str, str] | None,
    stream: bool,
    network: NetworkTrace,
    fingerprint: UpstreamFingerprint,
    metrics: LatencyMetrics,
    upstream_rules: list[UpstreamRule] | None = None,
) -> None:
    """对被网关遮蔽顶层特征的通道执行四路深度穿透取证，并直接写回 fingerprint。"""
    rules = upstream_rules if upstream_rules is not None else default_builtin_rules()

    # 1. 始终执行 0 开销的隐藏 Prompt 注入与转译层审计
    overhead, overhead_note, trans_clues, audit_ev = audit_prompt_overhead_and_translation(
        fingerprint=fingerprint,
        metrics=metrics,
    )
    fingerprint.prompt_overhead_tokens = overhead
    fingerprint.prompt_overhead_note = overhead_note
    fingerprint.translation_clues = trans_clues
    if audit_ev is not None:
        fingerprint.penetration_evidences.append(audit_ev)

    # 若主请求本身已经精准命中底层算力上游，则不浪费额外穿透请求
    if fingerprint.inferred_provider_id != "unclassified":
        return

    # 2. 并发执行：错误体穿透 + 非流式差异（仅主请求为流式时） + 同源跨协议签名穿透
    tasks: list[asyncio.Future[PenetrationProbeEvidence] | Any] = [
        _probe_error_envelope(
            client,
            protocol=protocol,
            base_url=base_url,
            api_key=api_key,
            model=model,
            custom_headers=custom_headers,
        )
    ]
    if stream:
        tasks.append(
            _probe_non_stream_diff(
                client,
                protocol=protocol,
                base_url=base_url,
                api_key=api_key,
                model=model,
                custom_headers=custom_headers,
                network=network,
                rules=rules,
            )
        )

    cross_candidates: list[ProtocolType] = []
    if protocol == ProtocolType.OPENAI_CHAT:
        cross_candidates = [ProtocolType.OPENAI_RESPONSES, ProtocolType.ANTHROPIC_MESSAGES]
    elif protocol == ProtocolType.OPENAI_RESPONSES:
        cross_candidates = [ProtocolType.ANTHROPIC_MESSAGES]
    elif protocol == ProtocolType.ANTHROPIC_MESSAGES:
        cross_candidates = [ProtocolType.OPENAI_RESPONSES]

    for alt in cross_candidates:
        tasks.append(
            _probe_cross_protocol_one(
                client,
                alt_protocol=alt,
                base_url=base_url,
                api_key=api_key,
                model=model,
                custom_headers=custom_headers,
                network=network,
                rules=rules,
            )
        )

    evidences = list(await asyncio.gather(*tasks))
    fingerprint.penetration_evidences.extend(evidences)

    # 3. 汇总穿透命中结果（优先级：非流式直接命中 > 错误体原生报错命中 > 同源跨协议签名穿透命中）
    priority_order = {"non_stream": 3, "error_envelope": 2, "cross_protocol": 1}
    hits = [e for e in evidences if e.status == "hit" and e.inferred_provider_id]
    hits.sort(key=lambda e: priority_order.get(e.method, 0), reverse=True)

    # 同步补充穿透提取到的隐藏签名与子项 ID，便于前端完整展示
    for ev in evidences:
        ext = ev.extracted
        for sig in ext.get("thinking_signatures") or []:
            if sig and sig not in fingerprint.thinking_signatures:
                fingerprint.thinking_signatures.append(sig)
        for iid in ext.get("item_ids") or []:
            if iid and iid not in fingerprint.item_ids:
                fingerprint.item_ids.append(iid)
        if ext.get("prompt_cache_key") and not fingerprint.prompt_cache_key:
            fingerprint.prompt_cache_key = str(ext["prompt_cache_key"])
        if ext.get("system_fingerprint") and not fingerprint.system_fingerprint:
            fingerprint.system_fingerprint = str(ext["system_fingerprint"])

    if hits:
        winner = hits[0]
        assert winner.inferred_provider_id is not None
        assert winner.inferred_provider_name is not None
        fingerprint.inferred_provider_id = winner.inferred_provider_id
        fingerprint.inferred_provider_name = winner.inferred_provider_name
        fingerprint.inferred_provider_color = winner.inferred_provider_color or "#2563eb"
        fingerprint.attribution_source = winner.method
        fingerprint.confidence = max(fingerprint.confidence, 0.88 if winner.method == "cross_protocol" else 0.92)
        fingerprint.attribution_evidences = list(
            dict.fromkeys([f"[{winner.label}] {winner.summary}", *fingerprint.attribution_evidences])
        )[:8]
        fingerprint.verdict_summary = (
            f"{fingerprint.gateway_label} · 深度穿透确认上游：{winner.inferred_provider_name}"
            f"（{winner.label}）"
        )
