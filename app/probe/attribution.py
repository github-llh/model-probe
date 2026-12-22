"""可配置的通用上游归属推断引擎与深层隐藏指纹穿透器。

严格区分两层事实：
1. 接入网关是否改写了顶层 response.id（通用前缀检测，不写死特定中转商）；
2. 穿透顶层改写后，从响应体 ID、reasoning signature、Responses encrypted_content / item_id、
   usage 专有字段、响应头、域名/证书中实际识别出的底层算力上游归属。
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
_UUID_SUFFIX_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-\d+$", re.IGNORECASE
)
_CHATCMPL_UUID_RE = re.compile(
    r"^chatcmpl-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
# 通用网关改写 ID 形态：如 chatcmpl-<tag>-<16+hex> / resp_<tag>_<16+hex> / msg_<tag>_<16+hex>
# 排除官方标准：resp_02_ / resp_03_ / msg_01 / msg_bdrk_ / msg_0217
_GENERIC_REWRITE_RE = re.compile(
    r"^(?:chatcmpl|resp|msg)[-_]([a-z][a-z0-9]{1,10})[-_]([0-9a-f]{16,})$",
    re.IGNORECASE,
)
_KNOWN_OFFICIAL_SUBTAGS = frozenset({"bdrk"})


def detect_id_rewrite_gateway(
    response_id: str | None,
    prompt_cache_key: str | None = None,
) -> str | None:
    """通用检测顶层 response.id 是否被中间网关插入了自定义厂商/节点前缀改写。"""
    val = (response_id or "").strip()
    m = _GENERIC_REWRITE_RE.match(val)
    if m:
        tag = m.group(1).lower()
        if tag not in _KNOWN_OFFICIAL_SUBTAGS:
            return f"网关改写 ID（插入前缀 -{tag}-）"
    if prompt_cache_key and re.match(r"^[a-z0-9-]+pcache-", prompt_cache_key, re.IGNORECASE):
        return f"代理缓存层（{prompt_cache_key.split('-')[0]}）"
    return None


def classify_response_id_shape(response_id: str | None) -> str | None:
    """将上游响应体中的 id 归纳为精确且易读的形态标签。"""
    if not response_id:
        return None
    val = response_id.strip()
    if not val:
        return None
    if _UUID_RE.match(val):
        return "UUID"
    if _CHATCMPL_UUID_RE.match(val):
        return "chatcmpl-UUID"
    m_rw = _GENERIC_REWRITE_RE.match(val)
    if m_rw and m_rw.group(1).lower() not in _KNOWN_OFFICIAL_SUBTAGS:
        prefix = val.split(m_rw.group(2))[0]
        return f"{prefix}{len(m_rw.group(2))}hex"
    if re.match(r"^resp_0[23]", val):
        return f"{val[:8]}…"
    if val.startswith("resp_"):
        return "resp_*"
    if val.startswith("chatcmpl-"):
        rest = val[len("chatcmpl-") :]
        if re.match(r"^[0-9a-f]{32}$", rest, re.IGNORECASE):
            return "chatcmpl-32hex"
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
    """返回内置的通用底层算力上游归属推断规则库（不包含特定中转商写死规则）。"""
    return [
        UpstreamRule(
            id="builtin-deepseek-official",
            name="DeepSeek 官方特征",
            color="#2563eb",
            priority=96,
            enabled=True,
            is_builtin=True,
            protocols=[],
            response_id_patterns=[
                r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
                r"^chatcmpl-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            ],
            request_id_patterns=[],
            item_id_patterns=[],
            signature_patterns=[
                r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-\d+$",
            ],
            header_patterns={"x-ds-trace-id": r".+"},
            host_patterns=[r"api\.deepseek\.com"],
            body_field_names=[],
            usage_field_names=["prompt_cache_hit_tokens", "prompt_cache_miss_tokens"],
            fingerprint_patterns=[r"^fp_[0-9a-f]{8,}_prod"],
            service_tier_values=[],
            description="匹配 DeepSeek 官方/原生特征：UUID 或 chatcmpl-<uuid> 响应 ID、穿透提取的 <UUID>-0 推理签名/encrypted_content、prompt_cache_hit_tokens 字段、fp_*_prod 指纹或 x-ds-trace-id 头。",
        ),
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
            item_id_patterns=[r"^rs_0[23]"],
            signature_patterns=[],
            header_patterns={"x-tt-logid": r".+"},
            host_patterns=[r"volces\.com", r"ark\.cn-"],
            body_field_names=["service_status"],
            usage_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配火山方舟特征：resp_02_/resp_03_/0217* ID 形态、Responses 子项 rs_02/rs_03*、msg_0217*、x-tt-logid 响应头或 service_status 字段。",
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"openai-organization": r".+", "openai-processing-ms": r".+"},
            host_patterns=[r"api\.openai\.com"],
            body_field_names=[],
            usage_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 OpenAI 官方特征：openai-organization / openai-processing-ms 响应头、api.openai.com 或标准无连字符 chatcmpl-* ID。",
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
            item_id_patterns=[],
            signature_patterns=[r"^[A-Za-z0-9+/=]{80,}$"],
            header_patterns={"anthropic-organization-id": r".+"},
            host_patterns=[r"api\.anthropic\.com"],
            body_field_names=[],
            usage_field_names=[],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 Anthropic 官方特征：msg_01* 响应 ID、req_01* 请求 ID、超长 Base64 原生思考签名、anthropic-organization-id 头或 api.anthropic.com。",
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"x-amzn-requestid": r".+"},
            host_patterns=[r"bedrock.*amazonaws\.com"],
            body_field_names=[],
            usage_field_names=[],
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"server": r"scaffolding on httpserver2"},
            host_patterns=[r"generativelanguage\.googleapis\.com", r"aiplatform\.googleapis\.com"],
            body_field_names=[],
            usage_field_names=["thoughtsTokenCount"],
            fingerprint_patterns=[],
            service_tier_values=[],
            description="匹配 Google 原生服务或 Vertex AI：googleapis.com 域名、thoughtsTokenCount 或 scaffolding on HTTPServer2 响应头。",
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"x-ms-region": r".+", "apim-request-id": r".+"},
            host_patterns=[r"openai\.azure\.com", r"cognitiveservices\.azure\.com"],
            body_field_names=[],
            usage_field_names=[],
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"x-openrouter-provider": r".+"},
            host_patterns=[r"openrouter\.ai"],
            body_field_names=["provider"],
            usage_field_names=[],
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"x-dashscope-call-id": r".+"},
            host_patterns=[r"dashscope\.aliyuncs\.com"],
            body_field_names=[],
            usage_field_names=[],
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={"x-siliconcloud-trace-id": r".+"},
            host_patterns=[r"siliconflow\.(cn|com)"],
            body_field_names=[],
            usage_field_names=[],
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
            item_id_patterns=[],
            signature_patterns=[],
            header_patterns={},
            host_patterns=[],
            body_field_names=["timings", "prompt_logprobs"],
            usage_field_names=[],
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
    item_ids: list[str] | None = None,
    thinking_signatures: list[str] | None = None,
    usage_fields: list[str] | None = None,
    prompt_cache_key: str | None = None,
    reasoning_style: str | None = None,
) -> tuple[str, str, str, list[str], float]:
    """按优先级评估底层算力上游归属规则，不将中转改写伪装成算力厂商。"""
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
    usage_key_set = {k.lower() for k in (usage_fields or [])}
    sig_list = list(dict.fromkeys(s for s in (thinking_signatures or []) if s))
    item_list = list(dict.fromkeys(i for i in (item_ids or []) if i))
    id_shape = classify_response_id_shape(response_id)
    rewritten_by = detect_id_rewrite_gateway(response_id, prompt_cache_key)

    best_match: tuple[int, int, UpstreamRule, list[str]] | None = None

    for rule in sorted(rules, key=lambda r: r.priority, reverse=True):
        if not rule.enabled:
            continue
        if rule.protocols and protocol not in rule.protocols:
            continue

        evidences: list[str] = []

        if response_id and rule.response_id_patterns:
            for pat in rule.response_id_patterns:
                if _safe_search(pat, response_id):
                    evidences.append(f"响应 ID 命中 {id_shape or response_id}")
                    break

        if sig_list and rule.signature_patterns:
            for sig in sig_list:
                if any(_safe_search(pat, sig) for pat in rule.signature_patterns):
                    label = f"UUID-0 ({sig})" if _UUID_SUFFIX_RE.match(sig) else sig
                    evidences.append(f"穿透提取推理签名命中 {label}")
                    break

        if item_list and rule.item_id_patterns:
            for iid in item_list:
                if any(_safe_search(pat, iid) for pat in rule.item_id_patterns):
                    evidences.append(f"穿透提取子项 ID 命中 {iid}")
                    break

        if request_id and rule.request_id_patterns:
            for pat in rule.request_id_patterns:
                if _safe_search(pat, request_id):
                    evidences.append(f"Request-ID 命中 {request_id}")
                    break

        if rule.header_patterns:
            for h_key, h_pat in rule.header_patterns.items():
                h_val = lower_headers.get(h_key.lower())
                if h_val is not None and _safe_search(h_pat, h_val):
                    evidences.append(f"响应头命中 {h_key}={h_val}")

        if host_blob.strip() and rule.host_patterns:
            for pat in rule.host_patterns:
                if _safe_search(pat, host_blob):
                    evidences.append(f"域名/证书命中 /{pat}/")
                    break

        if rule.body_field_names:
            for f_name in rule.body_field_names:
                if f_name.lower() in extra_keys:
                    evidences.append(f"响应体含字段 {f_name}")

        if rule.usage_field_names:
            for u_name in rule.usage_field_names:
                if u_name.lower() in usage_key_set:
                    evidences.append(f"usage 含字段 {u_name}")

        if system_fingerprint and rule.fingerprint_patterns:
            for pat in rule.fingerprint_patterns:
                if _safe_search(pat, system_fingerprint):
                    evidences.append(f"系统指纹命中 {system_fingerprint}")
                    break

        if service_tier and rule.service_tier_values:
            if service_tier.lower() in {v.lower() for v in rule.service_tier_values}:
                evidences.append(f"service_tier={service_tier}")

        if evidences:
            score_tuple = (rule.priority, len(evidences))
            if best_match is None or score_tuple > (best_match[0], best_match[1]):
                best_match = (rule.priority, len(evidences), rule, evidences)

    # 补充客观原始观测特征（不做截断隐藏）
    context_clues: list[str] = []
    if rewritten_by:
        context_clues.append(f"顶层 ID 已被{rewritten_by}")
    if item_list:
        context_clues.append(f"子项 ID：{item_list[0]}")
    if sig_list:
        context_clues.append(f"推理签名：{sig_list[0]}")
    if prompt_cache_key:
        context_clues.append(f"prompt_cache_key：{prompt_cache_key}")
    if reasoning_style:
        context_clues.append(f"思考字段：{reasoning_style}")
    if request_id and _UUID_RE.match(request_id):
        context_clues.append(f"x-request-id：{request_id} (UUID)")

    if best_match is None:
        fallback_ev: list[str] = []
        if response_id:
            fallback_ev.append(f"原始响应 ID：{response_id}")
        fallback_ev.extend(context_clues[:5])
        if system_fingerprint:
            fallback_ev.append(f"system_fingerprint：{system_fingerprint}")
        if service_tier:
            fallback_ev.append(f"service_tier：{service_tier}")
        if rewritten_by:
            return (
                "unclassified",
                "未暴露底层上游（ID 已改写）",
                "#64748b",
                fallback_ev,
                0.4,
            )
        return ("unclassified", "未判定", "#94a3b8", fallback_ev, 0.35)

    _, ev_count, matched_rule, matched_ev = best_match
    merged_ev = list(dict.fromkeys([*matched_ev, *context_clues]))[:6]
    confidence = min(0.98, 0.74 + ev_count * 0.08)
    return (
        matched_rule.id,
        matched_rule.name,
        matched_rule.color,
        merged_ev,
        round(confidence, 2),
    )
