"""可配置的通用上游归属推断引擎与响应 ID 形态识别器。

不将监控对象写死为特定厂商，所有归属判定均由可编辑、可扩展的规则驱动，
并输出透明的客户端特征证据链。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.enums import ProtocolType
from app.schemas import NetworkTrace, UpstreamRule

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_CHATCMPL_UUID_RE = re.compile(
    r"^chatcmpl-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def classify_response_id_shape(response_id: str | None) -> str | None:
    """将上游响应体中的 id 归纳为易读的形态标签（如 UUID / resp_02 / msg_01）。"""
    if not response_id:
        return None
    val = response_id.strip()
    if not val:
        return None
    if _UUID_RE.match(val):
        return "UUID"
    if _CHATCMPL_UUID_RE.match(val):
        return "chatcmpl-UUID"
    if re.match(r"^resp_0[23]", val):
        return f"{val[:8]}…"
    if val.startswith("resp_"):
        return "resp_*"
    if val.startswith("chatcmpl-"):
        return "chatcmpl-*"
    if val.startswith("msg_bdrk"):
        return "msg_bdrk_*"
    if re.match(r"^msg_0217", val):
        return "msg_0217…"
    if val.startswith("msg_01"):
        return "msg_01*"
    if val.startswith("msg_"):
        return "msg_*"
    if val.startswith("gen-"):
        return "gen-*"
    if val.startswith("cgt-") or val.startswith("ep-"):
        return f"{val[:4]}*"
    if re.match(r"^[0-9a-f]{24,32}$", val, re.IGNORECASE):
        return f"hex-{len(val)}"
    if "-" in val:
        prefix = val.split("-", 1)[0]
        if 2 <= len(prefix) <= 12:
            return f"{prefix}-*"
    if "_" in val:
        prefix = val.split("_", 1)[0]
        if 2 <= len(prefix) <= 12:
            return f"{prefix}_*"
    return f"str({len(val)})"


def default_builtin_rules() -> list[UpstreamRule]:
    """返回内置的通用上游算力归属推断规则库（可在前端编辑、禁用或追加自定义规则）。"""
    return [
        UpstreamRule(
            id="builtin-volcengine-ark",
            name="火山方舟",
            color="#ea580c",
            priority=95,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[
                r"^resp_0[23]",
                r"^cgt-\d+",
                r"^msg_0217",
                r"^0217\d{10,}",
            ],
            request_id_patterns=[r"^0217\d{10,}"],
            header_patterns={"x-tt-logid": r".+"},
            host_patterns=[r"volces\.com", r"ark\.cn-"],
            body_field_names=["service_status"],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配火山方舟特征：resp_02_/resp_03_/0217* ID 形态、msg_0217*、x-tt-logid 响应头或 service_status 字段。",
        ),
        UpstreamRule(
            id="builtin-deepseek-official",
            name="DeepSeek 官方",
            color="#2563eb",
            priority=90,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[
                r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
                r"^chatcmpl-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            ],
            request_id_patterns=[],
            header_patterns={"x-ds-trace-id": r".+"},
            host_patterns=[r"api\.deepseek\.com"],
            body_field_names=[],
            fingerprint_patterns=[r"^fp_[0-9a-f]{8,}_prod"],
            service_tier_values=[],
            description="匹配 DeepSeek 官方特征：标准 UUID / chatcmpl-<uuid> 响应 ID、fp_*_prod 指纹、x-ds-trace-id 头或 api.deepseek.com 域名。",
        ),
        UpstreamRule(
            id="builtin-openai-official",
            name="OpenAI 官方",
            color="#10b981",
            priority=88,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[r"^chatcmpl-[A-Za-z0-9]{20,}$", r"^resp_[0-9a-f]{32,}$"],
            request_id_patterns=[],
            header_patterns={"openai-organization": r".+", "openai-processing-ms": r".+"},
            host_patterns=[r"api\.openai\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 OpenAI 官方特征：openai-organization / openai-processing-ms 响应头、api.openai.com 或标准 chatcmpl-* ID。",
        ),
        UpstreamRule(
            id="builtin-anthropic-official",
            name="Anthropic 官方",
            color="#d97706",
            priority=88,
            enabled=True,
            is_builtin=True,
            protocols=[ProtocolType.ANTHROPIC_MESSAGES],
            response_id_patterns=[r"^msg_01[A-Za-z0-9]{16,}$"],
            request_id_patterns=[r"^req_01[A-Za-z0-9]+"],
            header_patterns={"anthropic-organization-id": r".+"},
            host_patterns=[r"api\.anthropic\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 Anthropic 官方特征：msg_01* 响应 ID、req_01* 请求 ID、anthropic-organization-id 头或 api.anthropic.com。",
        ),
        UpstreamRule(
            id="builtin-aws-bedrock",
            name="AWS Bedrock",
            color="#f59e0b",
            priority=86,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[r"^msg_bdrk_"],
            request_id_patterns=[],
            header_patterns={"x-amzn-requestid": r".+"},
            host_patterns=[r"bedrock.*amazonaws\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 AWS Bedrock 特征：msg_bdrk_* 响应 ID、x-amzn-requestid 响应头或 bedrock 域名。",
        ),
        UpstreamRule(
            id="builtin-google-gemini",
            name="Google Gemini / Vertex",
            color="#0284c7",
            priority=85,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[],
            request_id_patterns=[],
            header_patterns={"server": r"scaffolding on httpserver2"},
            host_patterns=[r"generativelanguage\.googleapis\.com", r"aiplatform\.googleapis\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 Google 原生服务或 Vertex AI：googleapis.com 域名或 scaffolding on HTTPServer2 响应头。",
        ),
        UpstreamRule(
            id="builtin-azure-openai",
            name="Azure OpenAI",
            color="#0ea5e9",
            priority=84,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[],
            request_id_patterns=[],
            header_patterns={"x-ms-region": r".+", "apim-request-id": r".+"},
            host_patterns=[r"openai\.azure\.com", r"cognitiveservices\.azure\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 Azure OpenAI 托管：x-ms-region / apim-request-id 头或 *.openai.azure.com 域名。",
        ),
        UpstreamRule(
            id="builtin-openrouter",
            name="OpenRouter",
            color="#7c3aed",
            priority=82,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[r"^gen-\d+-"],
            request_id_patterns=[],
            header_patterns={"x-openrouter-provider": r".+"},
            host_patterns=[r"openrouter\.ai"],
            body_field_names=["provider"],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 OpenRouter 聚合路由：gen-* 响应 ID、x-openrouter-provider 头或 openrouter.ai 域名。",
        ),
        UpstreamRule(
            id="builtin-aliyun-dashscope",
            name="阿里云百炼",
            color="#ff6a00",
            priority=80,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[],
            request_id_patterns=[],
            header_patterns={"x-dashscope-call-id": r".+"},
            host_patterns=[r"dashscope\.aliyuncs\.com"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配阿里云百炼 / DashScope：dashscope.aliyuncs.com 域名或 x-dashscope-call-id 响应头。",
        ),
        UpstreamRule(
            id="builtin-siliconflow",
            name="硅基流动",
            color="#6366f1",
            priority=78,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[r"^01[0-9a-z]{24,}$"],
            request_id_patterns=[],
            header_patterns={"x-siliconcloud-trace-id": r".+"},
            host_patterns=[r"siliconflow\.(cn|com)"],
            body_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配硅基流动：x-siliconcloud-trace-id 响应头或 siliconflow 域名。",
        ),
        UpstreamRule(
            id="builtin-selfhosted-vllm",
            name="自部署推理引擎 (vLLM/SGLang)",
            color="#0891b2",
            priority=70,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[r"^chatcmpl-[0-9a-f]{32}$", r"^cmpl-[0-9a-f]{24,}$"],
            request_id_patterns=[],
            header_patterns={},
            host_patterns=[],
            body_field_names=["timings", "prompt_logprobs"],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配典型开源推理引擎：32 位十六进制 chatcmpl-* / cmpl-* ID 或 timings 字段。",
        ),
    ]


def _safe_search(pattern: str, text: str) -> bool:
    try:
        return re.search(pattern, text, re.IGNORECASE) is not None
    except re.error:
        return pattern.lower() in text.lower()


def evaluate_upstream_attribution(
    *,
    rules: list[UpstreamRule],
    protocol: ProtocolType,
    network: NetworkTrace,
    response_headers: Mapping[str, str],
    response_id: str | None,
    request_id: str | None,
    system_fingerprint: str | None,
    service_tier: str | None,
    extra_fields: Mapping[str, Any] | None = None,
) -> tuple[str, str, str, list[str], float]:
    """按优先级依次评估规则，返回 (provider_id, provider_name, color, evidences, confidence)。

    单条规则内部只要任意配置的维度命中即累积证据并计分；多条规则命中时优先取高优先级与高证据数规则。
    """
    lower_headers = {k.lower(): v for k, v in response_headers.items()}
    host_blob = " ".join(
        [
            network.target_host or "",
            network.final_host or "",
            network.cert_subject_cn or "",
            *network.cert_san,
            *network.cname_chain,
        ]
    )
    extra_keys = {k.lower() for k in (extra_fields or {}).keys()}
    id_shape = classify_response_id_shape(response_id)

    best_match: tuple[int, int, UpstreamRule, list[str]] | None = None

    for rule in sorted(rules, key=lambda r: r.priority, reverse=True):
        if not rule.enabled:
            continue
        if rule.protocols and protocol not in rule.protocols:
            continue

        evidences: list[str] = []

        # 1. 响应体 ID 形态匹配（权重高，最能穿透 Cloudflare 等反代）
        if response_id and rule.response_id_patterns:
            for pat in rule.response_id_patterns:
                if _safe_search(pat, response_id):
                    evidences.append(f"响应 ID 形态命中 {id_shape or response_id[:16]}")
                    break

        # 2. Request-ID 头形态匹配
        if request_id and rule.request_id_patterns:
            for pat in rule.request_id_patterns:
                if _safe_search(pat, request_id):
                    evidences.append(f"Request-ID 命中 ({request_id[:18]}…)")
                    break

        # 3. 响应头匹配
        if rule.header_patterns:
            for h_key, h_pat in rule.header_patterns.items():
                h_val = lower_headers.get(h_key.lower())
                if h_val is not None and _safe_search(h_pat, h_val):
                    evidences.append(f"响应头命中 {h_key}={h_val[:32]}")

        # 4. 域名 / CNAME / 证书 SAN 匹配
        if host_blob.strip() and rule.host_patterns:
            for pat in rule.host_patterns:
                if _safe_search(pat, host_blob):
                    evidences.append(f"域名/证书命中 /{pat}/")
                    break

        # 5. 响应体特殊字段匹配
        if rule.body_field_names:
            for f_name in rule.body_field_names:
                if f_name.lower() in extra_keys:
                    evidences.append(f"响应体含特殊字段 {f_name}")

        # 6. system_fingerprint 匹配
        if system_fingerprint and rule.fingerprint_patterns:
            for pat in rule.fingerprint_patterns:
                if _safe_search(pat, system_fingerprint):
                    evidences.append(f"系统指纹命中 {system_fingerprint[:18]}")
                    break

        # 7. service_tier 匹配
        if service_tier and rule.service_tier_values:
            if service_tier.lower() in {v.lower() for v in rule.service_tier_values}:
                evidences.append(f"service_tier={service_tier}")

        if evidences:
            score_tuple = (rule.priority, len(evidences))
            if best_match is None or score_tuple > (best_match[0], best_match[1]):
                best_match = (rule.priority, len(evidences), rule, evidences)

    if best_match is None:
        fallback_ev: list[str] = []
        if id_shape:
            fallback_ev.append(f"响应 ID 形态：{id_shape}")
        if system_fingerprint:
            fallback_ev.append(f"指纹：{system_fingerprint[:16]}")
        if service_tier:
            fallback_ev.append(f"tier：{service_tier}")
        return ("unclassified", "未判定", "#94a3b8", fallback_ev, 0.35)

    _, ev_count, matched_rule, matched_ev = best_match
    confidence = min(0.98, 0.72 + ev_count * 0.09)
    return (
        matched_rule.id,
        matched_rule.name,
        matched_rule.color,
        matched_ev,
        round(confidence, 2),
    )
