"""上游网关指纹识别、模型漂移判定与细粒度状态归因引擎。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from app.enums import (
    GATEWAY_LABELS,
    SLOW_TTFT_THRESHOLD_MS,
    GatewayKind,
    ProbeStatus,
    ProtocolType,
)
from app.probe.attribution import (
    classify_response_id_shape,
    default_builtin_rules,
    detect_id_rewrite_gateway,
    evaluate_upstream_attribution,
)
from app.schemas import LatencyMetrics, NetworkTrace, UpstreamFingerprint, UpstreamRule

# 值得提取展示给用户的关键响应头（小写匹配）
INTERESTING_HEADERS = (
    "server",
    "via",
    "cf-ray",
    "cf-cache-status",
    "cf-aig-cache-status",
    "x-request-id",
    "request-id",
    "openai-organization",
    "openai-project",
    "openai-processing-ms",
    "openai-version",
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "anthropic-organization-id",
    "anthropic-ratelimit-requests-remaining",
    "anthropic-ratelimit-tokens-remaining",
    "x-ms-region",
    "apim-request-id",
    "x-amzn-requestid",
    "x-amzn-errortype",
    "x-envoy-upstream-service-time",
    "x-oneapi-request-id",
    "x-newapi-request-id",
    "x-litellm-call-id",
    "x-litellm-model-id",
    "x-openrouter-provider",
    "x-ds-trace-id",
    "x-tt-logid",
    "x-dashscope-call-id",
    "x-siliconcloud-trace-id",
    "x-powered-by",
    "x-upstream",
    "x-served-by",
    "x-proxy-by",
    "alt-svc",
)

# 常见的合理日期快照后缀，如 -2024-08-06、-20250929、-001、-latest
_SNAPSHOT_SUFFIX_RE = re.compile(
    r"(?:-\d{4}-\d{2}-\d{2}|-\d{8}|-\d{4}|-\d{3}|-latest|-preview|-exp(?:-\d{4})?)$"
)


def _normalize_model_name(name: str) -> str:
    """规范化模型名以便比较：去首尾空白、转小写，兼容 provider/model 前缀。"""
    cleaned = name.strip().lower()
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned


def evaluate_model_consistency(
    requested_model: str,
    response_model: str | None,
) -> tuple[bool | None, str | None]:
    """比较请求模型与响应体返回模型，判断是否存在静默替换或模型漂移。"""
    if not response_model:
        return None, "上游响应未返回 model 字段，无法做字段级一致性校对"

    req = _normalize_model_name(requested_model)
    resp = _normalize_model_name(response_model)

    if req == resp:
        return True, None

    # 兼容 OpenRouter 等 provider/model 写法，如 openai/gpt-4o vs gpt-4o-2024-08-06
    req_short = req.split("/")[-1]
    resp_short = resp.split("/")[-1]
    if req_short == resp_short:
        return True, None

    # 允许返回带日期快照后缀的同一模型，例如 gpt-4o -> gpt-4o-2024-08-06
    # 但严格拦截 gpt-4o -> gpt-4o-mini / claude-sonnet -> claude-haiku 这类降级
    if resp_short.startswith(f"{req_short}-"):
        remainder = resp_short[len(req_short) :]
        if _SNAPSHOT_SUFFIX_RE.fullmatch(remainder):
            return True, f"返回了对应的版本快照（{response_model}）"

    if req_short.startswith(f"{resp_short}-"):
        remainder = req_short[len(resp_short) :]
        if _SNAPSHOT_SUFFIX_RE.fullmatch(remainder):
            return True, f"返回了不含快照后缀的基础名（{response_model}）"

    return False, f"请求模型为 {requested_model}，但上游实际返回 {response_model}（疑似改路由或降级）"


def detect_error_style(body_text: str) -> str | None:
    """分析非 2xx 响应体结构，辅助识别是原生厂商错误还是中转网关包装错误。"""
    stripped = body_text.strip()
    if not stripped:
        return None
    lower_head = stripped[:200].lower()
    if lower_head.startswith("<!doctype html") or lower_head.startswith("<html"):
        if "cloudflare" in stripped.lower():
            return "Cloudflare HTML 错误页"
        if "nginx" in stripped.lower():
            return "Nginx HTML 错误页"
        return "HTML 网关错误页"
    try:
        payload = json.loads(stripped)
    except Exception:
        return "纯文本非 JSON 响应"

    if not isinstance(payload, dict):
        return "非标准 JSON 响应"

    if payload.get("type") == "error" and isinstance(payload.get("error"), dict):
        return "Anthropic 原生错误结构"
    err = payload.get("error")
    if isinstance(err, dict):
        if "status" in err and "code" in err:
            return "Google Gemini 原生错误结构"
        if "type" in err and "param" in err and "code" in err:
            err_type = str(err.get("type", ""))
            if "one_api" in err_type or "new_api" in err_type or "rix_api" in err_type:
                return f"One-API / New-API 中转错误（{err_type}）"
            return "OpenAI 风格错误结构"
        if "message" in err:
            return "通用 JSON error 包装"
    if "detail" in payload:
        return "FastAPI / 自定义网关 detail 错误结构"
    return "自定义 JSON 错误结构"


def analyze_upstream_fingerprint(
    network: NetworkTrace,
    response_headers: Mapping[str, str],
    requested_model: str,
    response_model: str | None = None,
    response_id: str | None = None,
    system_fingerprint: str | None = None,
    service_tier: str | None = None,
    error_body: str = "",
    protocol: ProtocolType = ProtocolType.OPENAI_CHAT,
    extra_fields: Mapping[str, Any] | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
    item_ids: list[str] | None = None,
    thinking_signatures: list[str] | None = None,
    usage_fields: list[str] | None = None,
    prompt_cache_key: str | None = None,
    reasoning_style: str | None = None,
) -> UpstreamFingerprint:
    """结合域名/CNAME/证书/响应头/错误格式，综合研判上游真实去向与网关类型。"""
    lower_headers = {k.lower(): v for k, v in response_headers.items()}
    key_headers = {
        k: lower_headers[k] for k in INTERESTING_HEADERS if k in lower_headers
    }

    host = (network.final_host or network.target_host or "").lower()
    cert_text = " ".join(
        [
            network.cert_subject_cn or "",
            *network.cert_san,
            *network.cname_chain,
        ]
    ).lower()

    vendor_signals: list[str] = []
    proxy_signals: list[str] = []
    edge_signals: list[str] = []

    # 1. 边缘 CDN / 边缘代理信号
    if "cf-ray" in lower_headers or "cloudflare" in lower_headers.get("server", "").lower():
        edge_signals.append(f"Cloudflare 边缘节点（cf-ray={lower_headers.get('cf-ray', 'yes')}）")
    if "cf-aig-cache-status" in lower_headers or "gateway.ai.cloudflare.com" in host:
        proxy_signals.append("命中 Cloudflare AI Gateway")
    if "x-envoy-upstream-service-time" in lower_headers or "envoy" in lower_headers.get("server", "").lower():
        edge_signals.append("经过 Envoy 代理层")
    if "nginx" in lower_headers.get("server", "").lower():
        edge_signals.append(f"前置 Server: {lower_headers['server']}")
    if "caddy" in lower_headers.get("server", "").lower():
        edge_signals.append("前置 Caddy 反向代理")
    if "via" in lower_headers:
        edge_signals.append(f"Via 链路头: {lower_headers['via']}")
    if network.redirect_hops:
        edge_signals.append(f"发生 {len(network.redirect_hops)} 次 HTTP 重定向")

    # 2. 中转网关 / 聚合平台信号
    if "openrouter.ai" in host or "openrouter.ai" in cert_text or "x-openrouter-provider" in lower_headers:
        proxy_signals.append("OpenRouter 聚合路由特征")
    if any(k.startswith(("x-oneapi", "x-newapi", "x-rixapi")) for k in lower_headers) or (
        "one_api" in error_body.lower() or "new_api" in error_body.lower()
    ):
        proxy_signals.append("One-API / New-API 系中转特征")
    if any(k.startswith("x-litellm") for k in lower_headers):
        proxy_signals.append("LiteLLM Proxy 特征")

    # 3. 厂商直连 / 云厂商托管信号
    if "api.openai.com" in host or "openai-organization" in lower_headers or "openai-processing-ms" in lower_headers:
        vendor_signals.append("OpenAI 响应头/域名特征")
    if "api.anthropic.com" in host or "anthropic-organization-id" in lower_headers or any(
        k.startswith("anthropic-ratelimit-") for k in lower_headers
    ):
        vendor_signals.append("Anthropic 响应头/域名特征")
    if "generativelanguage.googleapis.com" in host or "scaffolding on httpserver2" in lower_headers.get("server", "").lower():
        vendor_signals.append("Google Gemini 原生服务特征")
    if "openai.azure.com" in host or "x-ms-region" in lower_headers or "apim-request-id" in lower_headers:
        vendor_signals.append("Azure OpenAI / APIM 托管特征")
    if "bedrock" in host or "x-amzn-requestid" in lower_headers:
        vendor_signals.append("AWS Bedrock / API Gateway 特征")
    if "aiplatform.googleapis.com" in host:
        vendor_signals.append("Google Vertex AI 特征")

    # 证书 SAN 与目标域名的线索
    if network.cert_san and host and not any(
        host == san.lower() or (san.startswith("*.") and host.endswith(san[1:].lower()))
        for san in network.cert_san
    ):
        proxy_signals.append(f"证书 SAN 与访问域名存在差异（CN={network.cert_subject_cn}）")

    # 4. 综合判定 GatewayKind 与置信度
    gateway_kind = GatewayKind.DIRECT_UNKNOWN
    confidence = 0.45

    if "gateway.ai.cloudflare.com" in host or "cf-aig-cache-status" in lower_headers:
        gateway_kind = GatewayKind.CLOUDFLARE_GATEWAY
        confidence = 0.95
    elif "openrouter.ai" in host or "x-openrouter-provider" in lower_headers:
        gateway_kind = GatewayKind.OPENROUTER
        confidence = 0.95
    elif any(k.startswith("x-litellm") for k in lower_headers):
        gateway_kind = GatewayKind.LITELLM
        confidence = 0.95
    elif any("One-API" in s for s in proxy_signals):
        gateway_kind = GatewayKind.ONE_API_FAMILY
        confidence = 0.9
    elif "openai.azure.com" in host or "x-ms-region" in lower_headers:
        gateway_kind = GatewayKind.AZURE_OPENAI
        confidence = 0.92
    elif "bedrock" in host or "x-amzn-requestid" in lower_headers:
        gateway_kind = GatewayKind.AWS_BEDROCK
        confidence = 0.88
    elif "aiplatform.googleapis.com" in host:
        gateway_kind = GatewayKind.GOOGLE_VERTEX
        confidence = 0.92
    elif host == "api.openai.com":
        gateway_kind = GatewayKind.OFFICIAL_OPENAI
        confidence = 0.98
    elif host == "api.anthropic.com":
        gateway_kind = GatewayKind.OFFICIAL_ANTHROPIC
        confidence = 0.98
    elif host == "generativelanguage.googleapis.com":
        gateway_kind = GatewayKind.OFFICIAL_GOOGLE
        confidence = 0.98
    elif vendor_signals and host not in {
        "api.openai.com",
        "api.anthropic.com",
        "generativelanguage.googleapis.com",
    }:
        gateway_kind = GatewayKind.CUSTOM_PROXY
        proxy_signals.append("非官方域名但透传了官方响应头（典型透明反代/中转）")
        confidence = 0.85
    elif edge_signals or proxy_signals:
        gateway_kind = GatewayKind.CUSTOM_PROXY
        confidence = 0.72
    elif network.ip_scope in {"loopback", "private"}:
        gateway_kind = GatewayKind.CUSTOM_PROXY
        proxy_signals.append(f"目标解析至本地/内网地址（{network.resolved_ip}）")
        confidence = 0.85

    request_id = (
        lower_headers.get("x-request-id")
        or lower_headers.get("request-id")
        or lower_headers.get("x-oneapi-request-id")
        or lower_headers.get("x-newapi-request-id")
        or lower_headers.get("x-litellm-call-id")
        or lower_headers.get("apim-request-id")
        or lower_headers.get("x-amzn-requestid")
    )

    model_match, drift_reason = evaluate_model_consistency(requested_model, response_model)
    error_style = detect_error_style(error_body) if error_body else None

    # 5. 使用可配置规则引擎穿透中转重写层，推断背后算力上游归属
    active_rules = upstream_rules if upstream_rules is not None else default_builtin_rules()
    resp_id_shape = classify_response_id_shape(response_id)
    id_rewritten_by = detect_id_rewrite_gateway(response_id, prompt_cache_key)
    dedup_items = list(dict.fromkeys(item_ids or []))
    dedup_sigs = list(dict.fromkeys(thinking_signatures or []))
    dedup_usage = list(dict.fromkeys(usage_fields or []))
    (
        inferred_provider_id,
        inferred_provider_name,
        inferred_provider_color,
        attribution_evidences,
        attr_confidence,
    ) = evaluate_upstream_attribution(
        rules=active_rules,
        protocol=protocol,
        network=network,
        response_headers=response_headers,
        response_id=response_id,
        request_id=request_id,
        system_fingerprint=system_fingerprint,
        service_tier=service_tier,
        extra_fields=extra_fields,
        item_ids=dedup_items,
        thinking_signatures=dedup_sigs,
        usage_fields=dedup_usage,
        prompt_cache_key=prompt_cache_key,
        reasoning_style=reasoning_style,
    )
    final_confidence = max(confidence, attr_confidence if inferred_provider_id != "unclassified" else confidence)

    summary_parts = [GATEWAY_LABELS[gateway_kind]]
    if inferred_provider_id != "unclassified":
        summary_parts.append(f"推断算力上游：{inferred_provider_name}")
    if resp_id_shape:
        summary_parts.append(f"ID {resp_id_shape}")
    if network.resolved_ip:
        summary_parts.append(f"IP {network.resolved_ip}")
    if network.proxy_used:
        summary_parts.append("经自定义代理出口")
    if model_match is False:
        summary_parts.append("检测到模型名漂移")
    elif model_match is True and response_model:
        summary_parts.append(f"模型确认 {response_model}")

    return UpstreamFingerprint(
        gateway_kind=gateway_kind,
        gateway_label=GATEWAY_LABELS[gateway_kind],
        confidence=round(final_confidence, 2),
        vendor_signals=vendor_signals,
        proxy_signals=proxy_signals,
        edge_signals=edge_signals,
        key_headers=key_headers,
        requested_model=requested_model,
        response_model=response_model,
        model_match=model_match,
        model_drift_reason=drift_reason,
        response_id=response_id,
        response_id_shape=resp_id_shape,
        item_ids=dedup_items[:10],
        thinking_signatures=dedup_sigs[:6],
        usage_fields=dedup_usage[:20],
        prompt_cache_key=prompt_cache_key,
        reasoning_style=reasoning_style,
        id_rewritten_by=id_rewritten_by,
        system_fingerprint=system_fingerprint,
        service_tier=service_tier,
        request_id=request_id,
        error_style=error_style,
        inferred_provider_id=inferred_provider_id,
        inferred_provider_name=inferred_provider_name,
        inferred_provider_color=inferred_provider_color,
        attribution_evidences=attribution_evidences,
        extra_signals=dict(extra_fields or {}),
        verdict_summary=" · ".join(summary_parts),
    )


def classify_probe_status(
    *,
    http_status: int | None,
    network_error: str | None,
    timeout_stage: str | None,
    protocol_error: str | None,
    error_text: str,
    finish_reason: str | None,
    output_text: str,
    fingerprint: UpstreamFingerprint,
    metrics: LatencyMetrics,
) -> tuple[ProbeStatus, str]:
    """根据 HTTP 状态、错误语义、模型一致性与流式质量给出细粒度状态归因。"""
    if timeout_stage:
        return ProbeStatus.TIMEOUT, f"请求在 {timeout_stage} 阶段超时"
    if network_error:
        return ProbeStatus.NETWORK_ERROR, network_error
    if protocol_error:
        return ProbeStatus.PROTOCOL_ERROR, protocol_error

    lower_err = error_text.lower()
    if http_status is None:
        return ProbeStatus.NETWORK_ERROR, "未收到上游 HTTP 响应"

    # 1. 非 2xx 错误归因
    if http_status == 401:
        return ProbeStatus.AUTH_FAILED, "鉴权失败（401），请检查 API Key 或认证头格式"
    if http_status == 402:
        return ProbeStatus.QUOTA_EXCEEDED, "上游返回 402，账户余额不足或额度耗尽"
    if http_status == 403:
        if any(k in lower_err for k in ("quota", "balance", "credit", "余额", "额度")):
            return ProbeStatus.QUOTA_EXCEEDED, "上游拒绝访问（403），疑似额度或余额不足"
        return ProbeStatus.FORBIDDEN, "无访问权限或触发地区/风控封锁（403）"
    if http_status == 404:
        return ProbeStatus.MODEL_NOT_FOUND, "模型不存在、未上线或接口路径不匹配（404）"
    if http_status == 429:
        if any(
            k in lower_err
            for k in (
                "insufficient_quota",
                "credit balance",
                "billing",
                "exceeded your current quota",
                "余额不足",
                "额度用尽",
            )
        ):
            return ProbeStatus.QUOTA_EXCEEDED, "上游额度耗尽或欠费（429 Quota Exceeded）"
        return ProbeStatus.RATE_LIMITED, "触发上游频率或并发限流（429 Rate Limited）"
    if http_status == 400:
        if any(
            k in lower_err
            for k in ("content_policy", "safety", "moderation", "content_filter", "敏感", "违规")
        ):
            return ProbeStatus.CONTENT_FILTER, "请求触发上游内容安全审查拦截（400）"
        if any(k in lower_err for k in ("model_not_found", "does not exist", "invalid model", "未找到模型")):
            return ProbeStatus.MODEL_NOT_FOUND, "上游提示模型不可用或模型名非法（400）"
        if any(k in lower_err for k in ("quota", "balance", "credit", "余额")):
            return ProbeStatus.QUOTA_EXCEEDED, "上游提示余额或额度不足（400）"
        return ProbeStatus.PROTOCOL_ERROR, f"上游返回 400 请求参数/协议不兼容"
    if http_status >= 500:
        return ProbeStatus.UPSTREAM_5XX, f"上游网关或模型服务异常（HTTP {http_status}）"
    if http_status >= 300:
        return ProbeStatus.PROTOCOL_ERROR, f"未预期 HTTP 状态码（{http_status}）"

    # 2. 2xx 响应后的深度质量校验
    if finish_reason and finish_reason.lower() in {"content_filter", "safety", "recitation", "blocked"}:
        return ProbeStatus.CONTENT_FILTER, f"响应触发内容过滤（finish_reason={finish_reason}）"

    if fingerprint.model_match is False:
        return ProbeStatus.MODEL_DRIFT, fingerprint.model_drift_reason or "返回模型名与请求模型不一致"

    if not output_text.strip() and (metrics.reasoning_tokens or 0) == 0:
        return ProbeStatus.DEGRADED, "上游返回 HTTP 200，但未输出有效文本内容"

    if metrics.suspected_fake_stream:
        return ProbeStatus.DEGRADED, metrics.fake_stream_reason or "检测到疑似假流式（攒包一次性返回）"

    if metrics.ttft_ms is not None and metrics.ttft_ms >= SLOW_TTFT_THRESHOLD_MS:
        return ProbeStatus.DEGRADED, f"首字延迟偏高（TTFT {metrics.ttft_ms:.0f}ms ≥ {SLOW_TTFT_THRESHOLD_MS:.0f}ms）"

    return ProbeStatus.HEALTHY, "上游链路、鉴权、模型响应与流式输出均正常"
