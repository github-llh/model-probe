"""核心探测引擎：单点深检、SSE 实时推送、直连 vs 代理对比、并发压测与批量矩阵。"""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.enums import (
    FAKE_STREAM_MAX_CHUNKS,
    FAKE_STREAM_MIN_CONTENT_LEN,
    CapabilityName,
    CapabilityStatus,
    ProbeStatus,
    ProtocolType,
)
from app.probe.capabilities import CAPABILITY_LABELS, run_capability_probe
from app.probe.fingerprint import analyze_upstream_fingerprint, classify_probe_status
from app.probe.network import trace_network
from app.probe.penetrate import (
    audit_prompt_overhead_and_translation,
    run_deep_upstream_penetration,
)
from app.probe.protocols import (
    build_models_list_request,
    build_probe_request,
    parse_models_list_response,
    parse_non_stream_response,
    parse_sse_data,
)
from app.schemas import (
    BatchMatrixResponse,
    BatchTargetItem,
    CapabilityResult,
    ChannelModelsResponse,
    ConcurrencyProbeResponse,
    LatencyMetrics,
    NetworkTrace,
    ProbeResult,
    ProxyCompareResponse,
    RawEvidence,
    RedirectHop,
    SseChunkEvent,
    UpstreamRule,
)
from app.security import normalize_base_url, sanitize_headers, sanitize_url

ProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    idx = (len(ordered) - 1) * p
    low = math.floor(idx)
    high = math.ceil(idx)
    if low == high:
        return round(ordered[low], 2)
    frac = idx - low
    return round(ordered[low] * (1 - frac) + ordered[high] * frac, 2)


def _create_http_client(
    proxy_url: str | None,
    timeout_sec: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    timeout = httpx.Timeout(
        connect=min(timeout_sec, 10.0),
        read=timeout_sec,
        write=min(timeout_sec, 10.0),
        pool=min(timeout_sec, 10.0),
    )
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "http2": transport is None,
    }
    if proxy_url and proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.AsyncClient(**kwargs)


async def fetch_upstream_models(
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    proxy_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    timeout_sec: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ChannelModelsResponse:
    """拉取上游暴露的可用模型列表（/v1/models 或 /v1beta/models）。"""
    built = build_models_list_request(protocol, base_url, api_key, custom_headers)
    t0 = time.perf_counter()
    try:
        async with _create_http_client(proxy_url, timeout_sec, transport=transport) as client:
            resp = await client.request(built.method, built.url, headers=built.headers)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if resp.status_code >= 400:
                return ChannelModelsResponse(
                    ok=False,
                    http_status=resp.status_code,
                    latency_ms=latency_ms,
                    error=f"HTTP {resp.status_code}: {resp.text[:220]}",
                    endpoint_url=sanitize_url(built.url),
                )
            try:
                payload = resp.json()
            except Exception:
                return ChannelModelsResponse(
                    ok=False,
                    http_status=resp.status_code,
                    latency_ms=latency_ms,
                    error="响应不是合法 JSON",
                    endpoint_url=sanitize_url(built.url),
                )
            models = parse_models_list_response(protocol, payload)
            return ChannelModelsResponse(
                ok=True,
                models=models,
                http_status=resp.status_code,
                latency_ms=latency_ms,
                endpoint_url=sanitize_url(built.url),
            )
    except Exception as exc:
        return ChannelModelsResponse(
            ok=False,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            error=str(exc),
            endpoint_url=sanitize_url(built.url),
        )


async def run_single_probe(
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    proxy_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    timeout_sec: float = 25.0,
    stream: bool = True,
    deep_penetrate: bool = False,
    capabilities: list[CapabilityName] | None = None,
    channel_id: str | None = None,
    channel_name: str | None = None,
    route_label: str = "direct",
    on_event: ProgressCallback | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
) -> ProbeResult:
    """执行一次完整的模型上游探测，涵盖网络链路、网关指纹、性能指标、状态归因与能力矩阵。"""
    probe_id = uuid.uuid4().hex[:16]
    created_at = _utc_now_iso()
    normalized_base = normalize_base_url(base_url)

    async def emit(stage: str, detail: dict[str, Any]) -> None:
        if on_event is not None:
            await on_event(stage, detail)

    built = build_probe_request(
        protocol,
        normalized_base,
        api_key,
        model,
        stream=stream,
        custom_headers=custom_headers,
        mode="basic",
    )

    # 阶段 1：网络链路追踪（DNS / IP / TCP / TLS 证书）
    await emit("network_trace", {"message": f"正在追踪网络链路：{sanitize_url(built.url)}"})
    if transport is not None:
        parsed = urlsplit(built.url)
        network = NetworkTrace(
            target_url=sanitize_url(built.url),
            target_host=parsed.hostname or "mock.local",
            target_port=parsed.port or (443 if parsed.scheme == "https" else 80),
            scheme=parsed.scheme or "http",
            resolved_ip="127.0.0.1",
            ip_scope="loopback",
            dns_ms=0.5,
            tcp_ms=1.0,
            proxy_used=bool(proxy_url and proxy_url.strip()),
            proxy_display=proxy_url.strip() if proxy_url else None,
        )
    else:
        network = await trace_network(built.url, proxy_url=proxy_url, timeout_sec=min(timeout_sec, 8.0))

    metrics = LatencyMetrics(
        dns_ms=network.dns_ms,
        tcp_ms=network.tcp_ms,
        tls_ms=network.tls_ms,
    )
    raw = RawEvidence(
        request_method=built.method,
        request_url=sanitize_url(built.url),
        request_headers=sanitize_headers(built.headers),
        request_body_preview=json.dumps(built.json_body, ensure_ascii=False, indent=2)[:8000]
        if built.json_body is not None
        else "",
    )

    response_headers: dict[str, str] = {}
    http_status: int | None = None
    output_text = ""
    reasoning_text = ""
    response_id: str | None = None
    response_model: str | None = None
    system_fingerprint: str | None = None
    service_tier: str | None = None
    item_ids: list[str] = []
    thinking_signatures: list[str] = []
    usage_fields: list[str] = []
    prompt_cache_key: str | None = None
    reasoning_style: str | None = None
    extra_fields: dict[str, Any] = {}
    finish_reason: str | None = None
    error_body = ""
    timeout_stage: str | None = None
    network_error = network.network_error
    protocol_error: str | None = None

    # 阶段 2：发起真实推理请求并测量 TTFB / TTFT / TPS / 流式分片
    await emit("request_start", {"message": f"正在以 {protocol.value} 协议发送探测请求（stream={stream}）"})
    req_start = time.perf_counter()

    async with _create_http_client(proxy_url, timeout_sec, transport=transport) as client:
        try:
            if stream:
                async with client.stream(
                    built.method,
                    built.url,
                    headers=built.headers,
                    json=built.json_body,
                ) as resp:
                    metrics.ttfb_ms = round((time.perf_counter() - req_start) * 1000.0, 2)
                    http_status = resp.status_code
                    raw.response_status = http_status
                    response_headers = dict(resp.headers)
                    # 上游响应头完整原样保留，不做脱敏隐藏，便于核查所有指纹头
                    raw.response_headers = dict(response_headers)
                    network.http_version = resp.http_version
                    network.final_url = sanitize_url(str(resp.url))
                    network.final_host = urlsplit(str(resp.url)).hostname
                    network.redirect_hops = [
                        RedirectHop(
                            status_code=h.status_code,
                            from_url=sanitize_url(str(h.url)),
                            to_url=sanitize_url(h.headers.get("location", "")),
                            server=h.headers.get("server"),
                        )
                        for h in resp.history
                    ]

                    content_type = resp.headers.get("content-type", "").lower()
                    if http_status >= 400:
                        body_bytes = await resp.aread()
                        error_body = body_bytes.decode("utf-8", errors="replace")
                        raw.response_body_preview = error_body[:65536]
                    elif "application/json" in content_type and "text/event-stream" not in content_type:
                        # 上游无视 stream=True 直接返回了完整 JSON（典型假流式/不兼容流式）
                        body_bytes = await resp.aread()
                        body_text = body_bytes.decode("utf-8", errors="replace")
                        raw.response_body_preview = body_text[:65536]
                        metrics.suspected_fake_stream = True
                        metrics.fake_stream_reason = "请求了 SSE 流式，但上游返回了非流式 application/json"
                        try:
                            payload = json.loads(body_text)
                            if isinstance(payload, dict):
                                parsed = parse_non_stream_response(protocol, payload)
                                output_text = parsed.output_text
                                reasoning_text = parsed.reasoning_text
                                response_id = parsed.response_id
                                response_model = parsed.response_model
                                system_fingerprint = parsed.system_fingerprint
                                service_tier = parsed.service_tier
                                item_ids.extend(parsed.item_ids)
                                thinking_signatures.extend(parsed.thinking_signatures)
                                usage_fields.extend(parsed.usage_fields)
                                if parsed.prompt_cache_key:
                                    prompt_cache_key = parsed.prompt_cache_key
                                if parsed.reasoning_style:
                                    reasoning_style = parsed.reasoning_style
                                extra_fields.update(parsed.extra_fields)
                                finish_reason = parsed.finish_reason
                                metrics.prompt_tokens = parsed.prompt_tokens
                                metrics.completion_tokens = parsed.completion_tokens
                                metrics.reasoning_tokens = parsed.reasoning_tokens
                                metrics.cached_tokens = parsed.cached_tokens
                                metrics.ttft_ms = metrics.ttfb_ms
                            else:
                                protocol_error = "上游返回的 JSON 根节点不是对象"
                        except Exception as exc:
                            protocol_error = f"JSON 解析失败: {exc}"
                    else:
                        # 标准 SSE 逐行流式读取
                        raw_lines: list[str] = []
                        chunk_times: list[float] = []
                        non_empty_chunks = 0
                        idx = 0
                        async for line in resp.aiter_lines():
                            now_ms = round((time.perf_counter() - req_start) * 1000.0, 2)
                            if len(raw_lines) < 500:
                                raw_lines.append(line)
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            parsed_chunk = parse_sse_data(protocol, data_str)
                            if parsed_chunk is None:
                                continue
                            if parsed_chunk.is_done:
                                break

                            if parsed_chunk.response_id and not response_id:
                                response_id = parsed_chunk.response_id
                            if parsed_chunk.response_model and not response_model:
                                response_model = parsed_chunk.response_model
                            if parsed_chunk.system_fingerprint and not system_fingerprint:
                                system_fingerprint = parsed_chunk.system_fingerprint
                            if parsed_chunk.service_tier and not service_tier:
                                service_tier = parsed_chunk.service_tier
                            if parsed_chunk.item_ids:
                                item_ids.extend(parsed_chunk.item_ids)
                            if parsed_chunk.thinking_signatures:
                                thinking_signatures.extend(parsed_chunk.thinking_signatures)
                            if parsed_chunk.usage_fields:
                                usage_fields.extend(parsed_chunk.usage_fields)
                            if parsed_chunk.prompt_cache_key and not prompt_cache_key:
                                prompt_cache_key = parsed_chunk.prompt_cache_key
                            if parsed_chunk.reasoning_style and not reasoning_style:
                                reasoning_style = parsed_chunk.reasoning_style
                            if parsed_chunk.extra_fields:
                                extra_fields.update(parsed_chunk.extra_fields)
                            if parsed_chunk.finish_reason:
                                finish_reason = parsed_chunk.finish_reason
                            if parsed_chunk.prompt_tokens is not None:
                                metrics.prompt_tokens = parsed_chunk.prompt_tokens
                            if parsed_chunk.completion_tokens is not None:
                                metrics.completion_tokens = parsed_chunk.completion_tokens
                            if parsed_chunk.reasoning_tokens is not None:
                                metrics.reasoning_tokens = parsed_chunk.reasoning_tokens
                            if parsed_chunk.cached_tokens is not None:
                                metrics.cached_tokens = parsed_chunk.cached_tokens

                            delta_len = len(parsed_chunk.content_delta) + len(parsed_chunk.reasoning_delta)
                            kind = "empty"
                            if parsed_chunk.reasoning_delta:
                                kind = "reasoning"
                                reasoning_text += parsed_chunk.reasoning_delta
                                if metrics.reasoning_ttft_ms is None:
                                    metrics.reasoning_ttft_ms = now_ms
                                    await emit("first_token", {"ttft_ms": now_ms, "kind": "reasoning"})
                            if parsed_chunk.content_delta:
                                kind = "content"
                                output_text += parsed_chunk.content_delta
                                if metrics.ttft_ms is None:
                                    metrics.ttft_ms = now_ms
                                    await emit("first_token", {"ttft_ms": now_ms, "kind": "content"})
                            if parsed_chunk.tool_call_detected and kind == "empty":
                                kind = "tool_call"

                            idx += 1
                            if delta_len > 0:
                                non_empty_chunks += 1
                                chunk_times.append(now_ms)
                            else:
                                metrics.empty_chunk_count += 1

                            if len(raw.sse_timeline) < 60:
                                raw.sse_timeline.append(
                                    SseChunkEvent(
                                        index=idx,
                                        elapsed_ms=now_ms,
                                        delta_chars=delta_len,
                                        kind=kind,
                                    )
                                )

                        metrics.chunk_count = non_empty_chunks
                        raw.response_body_preview = "\n".join(raw_lines)[:65536]
                        if len(chunk_times) >= 2:
                            gaps = [
                                round(chunk_times[i] - chunk_times[i - 1], 2)
                                for i in range(1, len(chunk_times))
                            ]
                            metrics.max_chunk_gap_ms = max(gaps)
                        # 检测典型假流式：输出文字较长，但全挤在 1~2 个分片里一次性吐出
                        total_chars = len(output_text) + len(reasoning_text)
                        if (
                            total_chars >= FAKE_STREAM_MIN_CONTENT_LEN
                            and non_empty_chunks <= FAKE_STREAM_MAX_CHUNKS
                        ):
                            metrics.suspected_fake_stream = True
                            metrics.fake_stream_reason = (
                                f"输出 {total_chars} 字符仅分 {non_empty_chunks} 个分片吐出，疑似上游攒包假流式"
                            )
                        if metrics.ttft_ms is None and metrics.reasoning_ttft_ms is not None:
                            metrics.ttft_ms = metrics.reasoning_ttft_ms
            else:
                resp = await client.request(
                    built.method,
                    built.url,
                    headers=built.headers,
                    json=built.json_body,
                )
                metrics.ttfb_ms = round((time.perf_counter() - req_start) * 1000.0, 2)
                http_status = resp.status_code
                raw.response_status = http_status
                response_headers = dict(resp.headers)
                raw.response_headers = dict(response_headers)
                network.http_version = resp.http_version
                network.final_url = sanitize_url(str(resp.url))
                network.final_host = urlsplit(str(resp.url)).hostname
                network.redirect_hops = [
                    RedirectHop(
                        status_code=h.status_code,
                        from_url=sanitize_url(str(h.url)),
                        to_url=sanitize_url(h.headers.get("location", "")),
                        server=h.headers.get("server"),
                    )
                    for h in resp.history
                ]
                body_text = resp.text
                raw.response_body_preview = body_text[:65536]
                if http_status >= 400:
                    error_body = body_text
                else:
                    try:
                        payload = resp.json()
                        if isinstance(payload, dict):
                            parsed = parse_non_stream_response(protocol, payload)
                            output_text = parsed.output_text
                            reasoning_text = parsed.reasoning_text
                            response_id = parsed.response_id
                            response_model = parsed.response_model
                            system_fingerprint = parsed.system_fingerprint
                            service_tier = parsed.service_tier
                            item_ids.extend(parsed.item_ids)
                            thinking_signatures.extend(parsed.thinking_signatures)
                            usage_fields.extend(parsed.usage_fields)
                            if parsed.prompt_cache_key:
                                prompt_cache_key = parsed.prompt_cache_key
                            if parsed.reasoning_style:
                                reasoning_style = parsed.reasoning_style
                            extra_fields.update(parsed.extra_fields)
                            finish_reason = parsed.finish_reason
                            metrics.prompt_tokens = parsed.prompt_tokens
                            metrics.completion_tokens = parsed.completion_tokens
                            metrics.reasoning_tokens = parsed.reasoning_tokens
                            metrics.cached_tokens = parsed.cached_tokens
                            metrics.ttft_ms = metrics.ttfb_ms
                        else:
                            protocol_error = "非流式响应根节点不是 JSON 对象"
                    except Exception as exc:
                        protocol_error = f"JSON 解析失败: {exc}"
        except httpx.ConnectTimeout:
            timeout_stage = "连接"
        except httpx.ReadTimeout:
            timeout_stage = "读取响应/流式"
        except httpx.WriteTimeout:
            timeout_stage = "写入请求"
        except httpx.TimeoutException:
            timeout_stage = "请求总时长"
        except httpx.ProxyError as exc:
            network_error = f"代理连接失败: {exc}"
        except httpx.ConnectError as exc:
            network_error = f"无法连接目标主机: {exc}"
        except httpx.HTTPError as exc:
            network_error = f"HTTP 传输异常: {exc}"

        metrics.total_ms = round((time.perf_counter() - req_start) * 1000.0, 2)
        raw.output_preview = output_text[:600]
        raw.reasoning_preview = reasoning_text[:600]

        # 计算生成速率 TPS（tokens/s）
        est_tokens = metrics.completion_tokens
        if est_tokens is None and (output_text or reasoning_text):
            est_tokens = max(1, round((len(output_text) + len(reasoning_text)) / 3.5))
        if est_tokens and est_tokens > 0 and metrics.total_ms > 0:
            gen_ms = metrics.total_ms
            if stream and metrics.ttft_ms is not None and metrics.total_ms > metrics.ttft_ms + 15:
                gen_ms = metrics.total_ms - metrics.ttft_ms
            metrics.tps = round(est_tokens / max(gen_ms / 1000.0, 0.01), 2)

        # 如果主请求已连通但前期直连 trace 失败（例如代理或重试恢复），以主请求结果为准
        if http_status is not None:
            network_error = None

        # 阶段 3：上游网关指纹与细粒度状态归因
        await emit("fingerprint", {"message": "正在分析响应头、证书线索与模型一致性"})
        fingerprint = analyze_upstream_fingerprint(
            network=network,
            response_headers=response_headers,
            requested_model=model,
            response_model=response_model,
            response_id=response_id,
            system_fingerprint=system_fingerprint,
            service_tier=service_tier,
            error_body=error_body,
            protocol=protocol,
            extra_fields=extra_fields,
            upstream_rules=upstream_rules,
            item_ids=item_ids,
            thinking_signatures=thinking_signatures,
            usage_fields=usage_fields,
            prompt_cache_key=prompt_cache_key,
            reasoning_style=reasoning_style,
        )

        status, status_reason = classify_probe_status(
            http_status=http_status,
            network_error=network_error,
            timeout_stage=timeout_stage,
            protocol_error=protocol_error,
            error_text=error_body,
            finish_reason=finish_reason,
            output_text=output_text,
            fingerprint=fingerprint,
            metrics=metrics,
        )

        # 阶段 3.5：隐藏 Prompt 注入审计（0 开销）+ 被网关改写遮蔽时的四路深度上游穿透
        if status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}:
            if deep_penetrate and fingerprint.inferred_provider_id == "unclassified":
                await emit(
                    "penetrate",
                    {"message": "顶层特征被网关改写，正在自动执行四路深度上游穿透（非流式/错误体/跨协议签名）"},
                )
                await run_deep_upstream_penetration(
                    client,
                    protocol=protocol,
                    base_url=normalized_base,
                    api_key=api_key,
                    model=model,
                    custom_headers=custom_headers,
                    stream=stream,
                    network=network,
                    fingerprint=fingerprint,
                    metrics=metrics,
                    upstream_rules=upstream_rules,
                )
            else:
                overhead, overhead_note, trans_clues, audit_ev = audit_prompt_overhead_and_translation(
                    fingerprint=fingerprint,
                    metrics=metrics,
                )
                fingerprint.prompt_overhead_tokens = overhead
                fingerprint.prompt_overhead_note = overhead_note
                fingerprint.translation_clues = trans_clues
                if audit_ev is not None:
                    fingerprint.penetration_evidences.append(audit_ev)

        # 阶段 4：构建基础能力结论 + 执行勾选的高阶能力探针
        cap_results: list[CapabilityResult] = [
            CapabilityResult(
                name=CapabilityName.CHAT,
                label=CAPABILITY_LABELS[CapabilityName.CHAT],
                status=(
                    CapabilityStatus.SUPPORTED
                    if status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
                    else CapabilityStatus.ERROR
                ),
                latency_ms=metrics.total_ms,
                http_status=http_status,
                detail=status_reason,
            )
        ]
        if stream:
            if status in {ProbeStatus.HEALTHY, ProbeStatus.MODEL_DRIFT} and not metrics.suspected_fake_stream:
                stream_status = CapabilityStatus.SUPPORTED
                stream_detail = f"正常 SSE 流式（TTFT {metrics.ttft_ms or 0:.0f}ms，{metrics.chunk_count} 个有效分片）"
            elif metrics.suspected_fake_stream:
                stream_status = CapabilityStatus.DEGRADED
                stream_detail = metrics.fake_stream_reason or "疑似假流式"
            elif status == ProbeStatus.DEGRADED:
                stream_status = CapabilityStatus.DEGRADED
                stream_detail = status_reason
            else:
                stream_status = CapabilityStatus.ERROR
                stream_detail = status_reason
            cap_results.append(
                CapabilityResult(
                    name=CapabilityName.STREAM,
                    label=CAPABILITY_LABELS[CapabilityName.STREAM],
                    status=stream_status,
                    latency_ms=metrics.ttft_ms,
                    http_status=http_status,
                    detail=stream_detail,
                )
            )

        extra_caps = [
            c
            for c in (capabilities or [])
            if c not in {CapabilityName.CHAT, CapabilityName.STREAM}
        ]
        if extra_caps and status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}:
            await emit(
                "capabilities",
                {"message": f"正在执行 {len(extra_caps)} 项能力探针：{', '.join(c.value for c in extra_caps)}"},
            )
            extra_results = await asyncio.gather(
                *[
                    run_capability_probe(
                        client,
                        cap,
                        protocol,
                        normalized_base,
                        api_key,
                        model,
                        custom_headers,
                    )
                    for cap in extra_caps
                ]
            )
            cap_results.extend(extra_results)
        elif extra_caps:
            for cap in extra_caps:
                cap_results.append(
                    CapabilityResult(
                        name=cap,
                        label=CAPABILITY_LABELS[cap],
                        status=CapabilityStatus.SKIPPED,
                        detail="基础连通未通过，已跳过扩展能力探测",
                    )
                )

    result = ProbeResult(
        id=probe_id,
        created_at=created_at,
        channel_id=channel_id,
        channel_name=channel_name,
        protocol=protocol,
        base_url=normalized_base,
        model=model,
        route_label=route_label,
        status=status,
        status_reason=status_reason,
        http_status=http_status,
        finish_reason=finish_reason,
        network=network,
        fingerprint=fingerprint,
        metrics=metrics,
        capabilities=cap_results,
        raw=raw,
    )
    await emit("done", {"probe_id": probe_id, "status": status.value})
    return result


async def run_proxy_compare(
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    proxy_url: str,
    custom_headers: dict[str, str] | None = None,
    timeout_sec: float = 25.0,
    stream: bool = True,
    deep_penetrate: bool = False,
    capabilities: list[CapabilityName] | None = None,
    channel_id: str | None = None,
    channel_name: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
) -> ProxyCompareResponse:
    """并发执行直连与代理两路探测，并生成链路与性能差异摘要。"""
    direct, proxied = await asyncio.gather(
        run_single_probe(
            protocol=protocol,
            base_url=base_url,
            api_key=api_key,
            model=model,
            proxy_url=None,
            custom_headers=custom_headers,
            timeout_sec=timeout_sec,
            stream=stream,
            capabilities=capabilities,
            channel_id=channel_id,
            channel_name=channel_name,
            route_label="direct",
            transport=transport,
            upstream_rules=upstream_rules,
        ),
        run_single_probe(
            protocol=protocol,
            base_url=base_url,
            api_key=api_key,
            model=model,
            proxy_url=proxy_url,
            custom_headers=custom_headers,
            timeout_sec=timeout_sec,
            stream=stream,
            capabilities=capabilities,
            channel_id=channel_id,
            channel_name=channel_name,
            route_label="proxy",
            transport=transport,
            upstream_rules=upstream_rules,
        ),
    )

    diffs: list[str] = []
    if direct.status != proxied.status:
        diffs.append(f"状态差异：直连为 {direct.status.value}，代理为 {proxied.status.value}")
    if direct.fingerprint.gateway_kind != proxied.fingerprint.gateway_kind:
        diffs.append(
            f"识别网关不同：直连命中 {direct.fingerprint.gateway_label}，代理命中 {proxied.fingerprint.gateway_label}"
        )
    if direct.fingerprint.response_model != proxied.fingerprint.response_model:
        diffs.append(
            f"返回模型不同：直连为 {direct.fingerprint.response_model or '未知'}，代理为 {proxied.fingerprint.response_model or '未知'}"
        )
    if direct.metrics.total_ms and proxied.metrics.total_ms:
        delta = round(proxied.metrics.total_ms - direct.metrics.total_ms, 1)
        direction = "慢" if delta > 0 else "快"
        diffs.append(f"总耗时对比：代理比直连{direction} {abs(delta):.1f}ms（直连 {direct.metrics.total_ms:.0f}ms vs 代理 {proxied.metrics.total_ms:.0f}ms）")
    if direct.metrics.ttft_ms is not None and proxied.metrics.ttft_ms is not None:
        ttft_delta = round(proxied.metrics.ttft_ms - direct.metrics.ttft_ms, 1)
        direction = "慢" if ttft_delta > 0 else "快"
        diffs.append(f"首字 TTFT：代理比直连{direction} {abs(ttft_delta):.1f}ms")
    if not diffs:
        diffs.append("直连与代理两路的状态、网关指纹与模型返回保持一致")

    return ProxyCompareResponse(direct=direct, proxied=proxied, diff_summary=diffs)


async def run_concurrency_probe(
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    concurrency: int = 4,
    proxy_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    timeout_sec: float = 25.0,
    stream: bool = True,
    channel_id: str | None = None,
    channel_name: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
) -> ConcurrencyProbeResponse:
    """并发发起 N 路探测，检查限流拐点、P50/P95 延迟与多上游负载均衡漂移。"""
    tasks = [
        run_single_probe(
            protocol=protocol,
            base_url=base_url,
            api_key=api_key,
            model=model,
            proxy_url=proxy_url,
            custom_headers=custom_headers,
            timeout_sec=timeout_sec,
            stream=stream,
            channel_id=channel_id,
            channel_name=channel_name,
            route_label=f"burst-{idx + 1}",
            transport=transport,
            upstream_rules=upstream_rules,
        )
        for idx in range(concurrency)
    ]
    results = list(await asyncio.gather(*tasks))

    succeeded = sum(
        1 for r in results if r.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
    )
    rate_limited = sum(1 for r in results if r.status == ProbeStatus.RATE_LIMITED)
    failed = len(results) - succeeded

    totals = [r.metrics.total_ms for r in results if r.metrics.total_ms > 0]
    ttfts = [r.metrics.ttft_ms for r in results if r.metrics.ttft_ms is not None]

    unique_ips = sorted({r.network.resolved_ip for r in results if r.network.resolved_ip})
    unique_models = sorted({r.fingerprint.response_model for r in results if r.fingerprint.response_model})
    unique_gateways = sorted({r.fingerprint.gateway_label for r in results if r.fingerprint.gateway_label})

    return ConcurrencyProbeResponse(
        total_requests=len(results),
        succeeded=succeeded,
        rate_limited=rate_limited,
        failed=failed,
        success_rate=round(succeeded / len(results), 4) if results else 0.0,
        p50_total_ms=_percentile(totals, 0.5),
        p95_total_ms=_percentile(totals, 0.95),
        p50_ttft_ms=_percentile(ttfts, 0.5),
        p95_ttft_ms=_percentile(ttfts, 0.95),
        unique_ips=unique_ips,
        unique_response_models=unique_models,
        unique_gateways=unique_gateways,
        results=results,
    )


async def run_batch_matrix(
    *,
    resolved_targets: list[tuple[BatchTargetItem, ProtocolType, str, str, str | None, dict[str, str]]],
    concurrency: int = 4,
    timeout_sec: float = 25.0,
    stream: bool = True,
    deep_penetrate: bool = False,
    capabilities: list[CapabilityName] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
) -> BatchMatrixResponse:
    """并发探测多渠道/多模型横向对比矩阵。"""
    run_id = uuid.uuid4().hex[:12]
    sem = asyncio.Semaphore(max(1, concurrency))

    async def _worker(
        item: BatchTargetItem,
        protocol: ProtocolType,
        base_url: str,
        api_key: str,
        proxy_url: str | None,
        headers: dict[str, str],
    ) -> ProbeResult:
        async with sem:
            return await run_single_probe(
                protocol=protocol,
                base_url=base_url,
                api_key=api_key,
                model=item.model,
                proxy_url=proxy_url,
                custom_headers=headers,
                timeout_sec=timeout_sec,
                stream=stream,
                capabilities=capabilities,
                channel_id=item.channel_id,
                channel_name=item.channel_name,
                route_label="proxy" if proxy_url else "direct",
                transport=transport,
                upstream_rules=upstream_rules,
            )

    results = list(
        await asyncio.gather(
            *[
                _worker(item, proto, base_url, api_key, proxy_url, headers)
                for item, proto, base_url, api_key, proxy_url, headers in resolved_targets
            ]
        )
    )

    healthy = sum(1 for r in results if r.status == ProbeStatus.HEALTHY)
    degraded_or_drift = sum(
        1 for r in results if r.status in {ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
    )
    failed = len(results) - healthy - degraded_or_drift

    return BatchMatrixResponse(
        run_id=run_id,
        total=len(results),
        healthy=healthy,
        degraded_or_drift=degraded_or_drift,
        failed=failed,
        results=results,
    )
