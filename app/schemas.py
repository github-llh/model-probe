"""API 请求与响应数据契约（Pydantic v2）。"""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field

from app.enums import (
    AlertSeverity,
    CapabilityName,
    CapabilityStatus,
    GatewayKind,
    ProbeStatus,
    ProtocolType,
)


class RedirectHop(BaseModel):
    """HTTP 重定向链路中的单跳记录。"""

    status_code: int
    from_url: str
    to_url: str
    server: str | None = None


class NetworkTrace(BaseModel):
    """上游网络链路追踪信息：DNS、IP、TLS 证书、代理与重定向。"""

    target_url: str
    target_host: str
    target_port: int
    scheme: str
    http_version: str | None = None
    dns_ms: float | None = None
    dns_records: list[str] = Field(default_factory=list)
    cname_chain: list[str] = Field(default_factory=list)
    resolved_ip: str | None = None
    ip_scope: str = "unknown"  # public / private / loopback / unknown
    tcp_ms: float | None = None
    tls_ms: float | None = None
    tls_version: str | None = None
    tls_cipher: str | None = None
    cert_subject_cn: str | None = None
    cert_issuer: str | None = None
    cert_san: list[str] = Field(default_factory=list)
    cert_not_after: str | None = None
    proxy_used: bool = False
    proxy_display: str | None = None
    redirect_hops: list[RedirectHop] = Field(default_factory=list)
    final_url: str | None = None
    final_host: str | None = None
    network_error: str | None = None


class UpstreamFingerprint(BaseModel):
    """上游网关、云托管与模型一致性指纹研判。"""

    gateway_kind: GatewayKind = GatewayKind.DIRECT_UNKNOWN
    gateway_label: str = "直连 / 未知上游"
    confidence: float = 0.0
    vendor_signals: list[str] = Field(default_factory=list)
    proxy_signals: list[str] = Field(default_factory=list)
    edge_signals: list[str] = Field(default_factory=list)
    key_headers: dict[str, str] = Field(default_factory=dict)
    requested_model: str
    response_model: str | None = None
    model_match: bool | None = None
    model_drift_reason: str | None = None
    response_id: str | None = None
    response_id_shape: str | None = None
    system_fingerprint: str | None = None
    service_tier: str | None = None
    request_id: str | None = None
    error_style: str | None = None
    inferred_provider_id: str = "unclassified"
    inferred_provider_name: str = "未判定"
    inferred_provider_color: str = "#94a3b8"
    attribution_evidences: list[str] = Field(default_factory=list)
    extra_signals: dict[str, Any] = Field(default_factory=dict)
    verdict_summary: str = ""


class SseChunkEvent(BaseModel):
    """流式 SSE 分片到达时间点，用于分析流式真实性与抖动。"""

    index: int
    elapsed_ms: float
    delta_chars: int
    kind: str = "content"  # content / reasoning / tool_call / meta / empty


class LatencyMetrics(BaseModel):
    """阶段耗时与流式吞吐指标。"""

    dns_ms: float | None = None
    tcp_ms: float | None = None
    tls_ms: float | None = None
    ttfb_ms: float | None = None
    ttft_ms: float | None = None
    reasoning_ttft_ms: float | None = None
    total_ms: float = 0.0
    tps: float | None = None
    chunk_count: int = 0
    empty_chunk_count: int = 0
    max_chunk_gap_ms: float | None = None
    suspected_fake_stream: bool = False
    fake_stream_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None


class CapabilityResult(BaseModel):
    """单维度能力探针的执行结果。"""

    name: CapabilityName
    label: str
    status: CapabilityStatus
    latency_ms: float | None = None
    http_status: int | None = None
    detail: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)


class RawEvidence(BaseModel):
    """脱敏后的原始请求、响应与流式时间线，便于深度排障。"""

    request_method: str = "POST"
    request_url: str = ""
    request_headers: dict[str, str] = Field(default_factory=dict)
    request_body_preview: str = ""
    response_status: int | None = None
    response_headers: dict[str, str] = Field(default_factory=dict)
    response_body_preview: str = ""
    output_preview: str = ""
    reasoning_preview: str = ""
    sse_timeline: list[SseChunkEvent] = Field(default_factory=list)


class ProbeResult(BaseModel):
    """一次完整模型探测的结构化输出。"""

    id: str
    created_at: str
    channel_id: str | None = None
    channel_name: str | None = None
    protocol: ProtocolType
    base_url: str
    model: str
    route_label: str = "direct"
    status: ProbeStatus
    status_reason: str
    http_status: int | None = None
    finish_reason: str | None = None
    network: NetworkTrace
    fingerprint: UpstreamFingerprint
    metrics: LatencyMetrics
    capabilities: list[CapabilityResult] = Field(default_factory=list)
    raw: RawEvidence
    alerts_triggered: list[str] = Field(default_factory=list)


# ======================== 渠道管理模型 ========================


class ChannelCreate(BaseModel):
    """新建渠道配置。"""

    name: str = Field(..., min_length=1, max_length=80)
    protocol: ProtocolType = ProtocolType.OPENAI_CHAT
    base_url: str = Field(..., min_length=1)
    api_key: str = ""
    default_model: str = ""
    models: list[str] = Field(default_factory=list)
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)
    notes: str = ""
    monitor_enabled: bool = False
    monitor_interval_sec: int = Field(default=300, ge=30, le=86400)


class ChannelUpdate(BaseModel):
    """更新渠道配置（局部字段更新）。"""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    default_model: str | None = None
    models: list[str] | None = None
    proxy_url: str | None = None
    custom_headers: dict[str, str] | None = None
    notes: str | None = None
    monitor_enabled: bool | None = None
    monitor_interval_sec: int | None = Field(default=None, ge=30, le=86400)


class ChannelPublic(BaseModel):
    """返回给前端的渠道视图（API Key 与代理凭证已脱敏）。"""

    id: str
    name: str
    protocol: ProtocolType
    base_url: str
    api_key_masked: str
    has_api_key: bool
    default_model: str
    models: list[str]
    proxy_url_masked: str | None
    has_proxy: bool
    custom_headers: dict[str, str]
    notes: str
    monitor_enabled: bool
    monitor_interval_sec: int
    created_at: str
    updated_at: str


class ChannelModelsResponse(BaseModel):
    """拉取上游可用模型列表的结果。"""

    ok: bool
    models: list[str] = Field(default_factory=list)
    http_status: int | None = None
    latency_ms: float = 0.0
    error: str | None = None
    endpoint_url: str = ""


# ======================== 探测请求模型 ========================


class QuickProbeRequest(BaseModel):
    """单点深检请求：可直接传 base_url/api_key，也可通过 channel_id 复用已保存渠道。"""

    channel_id: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str = Field(..., min_length=1)
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)
    timeout_sec: float = Field(default=25.0, ge=2.0, le=120.0)
    stream: bool = True
    capabilities: list[CapabilityName] = Field(default_factory=list)
    save_history: bool = True
    route_label: str = "direct"


class ProxyCompareRequest(BaseModel):
    """直连 vs 代理双路对比请求。"""

    channel_id: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str = Field(..., min_length=1)
    proxy_url: str = Field(..., min_length=1)
    custom_headers: dict[str, str] = Field(default_factory=dict)
    timeout_sec: float = Field(default=25.0, ge=2.0, le=120.0)
    stream: bool = True
    capabilities: list[CapabilityName] = Field(default_factory=list)


class ProxyCompareResponse(BaseModel):
    """直连 vs 代理双路对比结果。"""

    direct: ProbeResult
    proxied: ProbeResult
    diff_summary: list[str] = Field(default_factory=list)


class ConcurrencyProbeRequest(BaseModel):
    """轻量并发压力与限流拐点探测请求。"""

    channel_id: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str = Field(..., min_length=1)
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)
    concurrency: int = Field(default=4, ge=2, le=12)
    timeout_sec: float = Field(default=25.0, ge=2.0, le=120.0)
    stream: bool = True


class ConcurrencyProbeResponse(BaseModel):
    """并发探测汇总。"""

    total_requests: int
    succeeded: int
    rate_limited: int
    failed: int
    success_rate: float
    p50_total_ms: float | None = None
    p95_total_ms: float | None = None
    p50_ttft_ms: float | None = None
    p95_ttft_ms: float | None = None
    unique_ips: list[str] = Field(default_factory=list)
    unique_response_models: list[str] = Field(default_factory=list)
    unique_gateways: list[str] = Field(default_factory=list)
    results: list[ProbeResult] = Field(default_factory=list)


class BatchTargetItem(BaseModel):
    """批量矩阵中的单个探测目标。"""

    channel_id: str | None = None
    channel_name: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str = Field(..., min_length=1)
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)


class BatchMatrixRequest(BaseModel):
    """多渠道/多模型横向对比批量探测请求。"""

    targets: list[BatchTargetItem] = Field(..., min_length=1, max_length=60)
    concurrency: int = Field(default=4, ge=1, le=12)
    timeout_sec: float = Field(default=25.0, ge=2.0, le=120.0)
    stream: bool = True
    capabilities: list[CapabilityName] = Field(default_factory=list)
    save_history: bool = True


class BatchMatrixResponse(BaseModel):
    """批量矩阵探测结果。"""

    run_id: str
    total: int
    healthy: int
    degraded_or_drift: int
    failed: int
    results: list[ProbeResult] = Field(default_factory=list)


# ======================== 历史与大盘模型 ========================


class HistorySummaryItem(BaseModel):
    """列表与时间轴用的轻量探测摘要。"""

    id: str
    created_at: str
    channel_id: str | None = None
    channel_name: str | None = None
    protocol: ProtocolType
    base_url: str
    model: str
    route_label: str
    status: ProbeStatus
    status_reason: str
    http_status: int | None = None
    resolved_ip: str | None = None
    gateway_kind: GatewayKind
    gateway_label: str
    response_model: str | None = None
    model_match: bool | None = None
    ttft_ms: float | None = None
    total_ms: float = 0.0
    tps: float | None = None
    suspected_fake_stream: bool = False


class DriftAlertItem(BaseModel):
    """上游指纹或返回模型突变告警。"""

    id: str
    created_at: str
    channel_id: str | None = None
    channel_name: str | None = None
    model: str
    severity: AlertSeverity
    alert_type: str
    message: str
    previous_value: str | None = None
    current_value: str | None = None
    probe_id: str
    acknowledged: bool = False


class ChannelStatusOverview(BaseModel):
    """状态大盘中的单个渠道卡片数据（含近 30 次可用率条）。"""

    channel: ChannelPublic
    latest_probe: HistorySummaryItem | None = None
    uptime_ratio: float | None = None
    avg_ttft_ms: float | None = None
    avg_total_ms: float | None = None
    recent_points: list[HistorySummaryItem] = Field(default_factory=list)
    unacked_alerts: int = 0


# ======================== 通用上游归属规则模型 ========================


class UpstreamRule(BaseModel):
    """可配置的上游归属推断规则（不写死特定厂商，支持用户自定义增删改）。"""

    id: str
    name: str = Field(..., min_length=1, max_length=60)
    color: str = Field(default="#2563eb", max_length=20)
    priority: int = Field(default=50, ge=1, le=200)
    enabled: bool = True
    is_builtin: bool = False
    protocols: list[ProtocolType] = Field(default_factory=list)
    response_id_patterns: list[str] = Field(default_factory=list)
    request_id_patterns: list[str] = Field(default_factory=list)
    header_patterns: dict[str, str] = Field(default_factory=dict)
    host_patterns: list[str] = Field(default_factory=list)
    body_field_names: list[str] = Field(default_factory=list)
    fingerprint_patterns: list[str] = Field(default_factory=list)
    service_tier_values: list[str] = Field(default_factory=list)
    description: str = ""


class UpstreamRuleUpsert(BaseModel):
    """新增或修改上游归属规则的请求体。"""

    name: str = Field(..., min_length=1, max_length=60)
    color: str = Field(default="#2563eb", max_length=20)
    priority: int = Field(default=60, ge=1, le=200)
    enabled: bool = True
    protocols: list[ProtocolType] = Field(default_factory=list)
    response_id_patterns: list[str] = Field(default_factory=list)
    request_id_patterns: list[str] = Field(default_factory=list)
    header_patterns: dict[str, str] = Field(default_factory=dict)
    host_patterns: list[str] = Field(default_factory=list)
    body_field_names: list[str] = Field(default_factory=list)
    fingerprint_patterns: list[str] = Field(default_factory=list)
    service_tier_values: list[str] = Field(default_factory=list)
    description: str = ""


# ======================== 多协议上游切换监控组模型 ========================


class MonitorGroupCreate(BaseModel):
    """创建一个通用的上游切换监控组（任意渠道 + 任意模型 + 多协议并行探测）。"""

    name: str = Field(..., min_length=1, max_length=80)
    channel_id: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1, max_length=120)
    protocols: list[ProtocolType] = Field(
        default_factory=lambda: [
            ProtocolType.OPENAI_CHAT,
            ProtocolType.OPENAI_RESPONSES,
            ProtocolType.ANTHROPIC_MESSAGES,
        ],
        min_length=1,
    )
    interval_sec: int = Field(default=600, ge=30, le=86400)
    enabled: bool = True
    notes: str = ""


class MonitorGroupUpdate(BaseModel):
    """局部更新上游切换监控组。"""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    channel_id: str | None = None
    model: str | None = None
    protocols: list[ProtocolType] | None = None
    interval_sec: int | None = Field(default=None, ge=30, le=86400)
    enabled: bool | None = None
    notes: str | None = None


class MonitorGroupPublic(BaseModel):
    """监控组配置对外视图。"""

    id: str
    name: str
    channel_id: str
    channel_name: str
    base_url: str
    model: str
    protocols: list[ProtocolType]
    interval_sec: int
    enabled: bool
    notes: str
    created_at: str
    updated_at: str


class ProtocolMonitorCard(BaseModel):
    """单个协议的当前上游归属状态卡（支持失败时 Sticky 保留上次判定）。"""

    protocol: ProtocolType
    protocol_label: str
    endpoint_hint: str
    current_provider_id: str = "unclassified"
    current_provider_name: str = "未判定"
    current_provider_color: str = "#94a3b8"
    since_at: str | None = None
    duration_text: str = "尚无观测"
    response_id: str | None = None
    response_id_shape: str | None = None
    system_fingerprint: str | None = None
    service_tier: str | None = None
    evidences: list[str] = Field(default_factory=list)
    latest_status: ProbeStatus | None = None
    latest_http_status: int | None = None
    latest_latency_ms: float | None = None
    latest_probe_id: str | None = None
    latest_probe_at: str | None = None
    latest_failed: bool = False
    latest_error_note: str | None = None


class SwitchChangelogItem(BaseModel):
    """上游归属切换记录（Changelog）。"""

    id: str
    created_at: str
    group_id: str
    protocol: ProtocolType
    from_provider_id: str
    from_provider_name: str
    from_provider_color: str
    to_provider_id: str
    to_provider_name: str
    to_provider_color: str
    reason: str
    probe_id: str


class TimelineSlot(BaseModel):
    """24 小时热力时间轴的单个时间槽（例如每 10 分钟 1 格，共 144 格）。"""

    slot_index: int
    start_at: str
    end_at: str
    state: str  # attributed / failed / unclassified / empty
    provider_id: str | None = None
    provider_name: str | None = None
    provider_color: str | None = None
    probe_count: int = 0
    fail_count: int = 0
    latest_probe_id: str | None = None
    avg_latency_ms: float | None = None


class ProtocolTimelineRow(BaseModel):
    """单条协议的近 24 小时归属色块行。"""

    protocol: ProtocolType
    protocol_label: str
    slots: list[TimelineSlot] = Field(default_factory=list)


class LegendEntry(BaseModel):
    """24 小时时间轴图例项。"""

    provider_id: str
    provider_name: str
    color: str


class MonitorGroupDashboard(BaseModel):
    """单个监控组的完整看板数据（完全对标并超越独立上游切换监控页）。"""

    group: MonitorGroupPublic
    total_probes_24h: int = 0
    failed_probes_24h: int = 0
    switch_count_24h: int = 0
    latest_probe_at: str | None = None
    protocol_cards: list[ProtocolMonitorCard] = Field(default_factory=list)
    changelog: list[SwitchChangelogItem] = Field(default_factory=list)
    timeline_rows: list[ProtocolTimelineRow] = Field(default_factory=list)
    legend: list[LegendEntry] = Field(default_factory=list)
    slot_minutes: int = 10
    total_slots: int = 144


# ======================== 模型智力检测 & 防降智评测模型 ========================


class BenchmarkCaseResult(BaseModel):
    """单道智力/防降智/大海捞针检测题的执行与自动判分结果。"""

    case_id: str
    category: str  # math_logic / instruction / coding / hallucination / needle / consistency
    category_label: str
    title: str
    prompt_preview: str
    expected_summary: str
    actual_output: str
    reasoning_preview: str = ""
    passed: bool
    score: float  # 0.0 ~ 100.0
    max_score: float = 100.0
    verdict_note: str
    latency_ms: float = 0.0
    ttft_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    response_model: str | None = None
    response_id: str | None = None
    inferred_provider_name: str | None = None
    http_status: int | None = None
    error: str | None = None


class BenchmarkCategorySummary(BaseModel):
    """按能力维度的汇总得分。"""

    category: str
    category_label: str
    passed: int
    total: int
    score: float


class BenchmarkRunRequest(BaseModel):
    """发起一次模型智力与验真检测请求。"""

    channel_id: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str = Field(..., min_length=1)
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)
    categories: list[str] = Field(
        default_factory=lambda: [
            "math_logic",
            "instruction",
            "coding",
            "hallucination",
            "needle",
            "consistency",
        ]
    )
    needle_context_chars: int = Field(default=8000, ge=2000, le=64000)
    timeout_sec: float = Field(default=45.0, ge=5.0, le=180.0)
    save_history: bool = True


class BenchmarkRunResult(BaseModel):
    """一次完整智力与防降智评测结果。"""

    id: str
    created_at: str
    channel_id: str | None = None
    channel_name: str | None = None
    protocol: ProtocolType
    base_url: str
    model: str
    response_models_seen: list[str] = Field(default_factory=list)
    providers_seen: list[str] = Field(default_factory=list)
    overall_score: float
    grade: str  # S / A / B / C / D
    passed_cases: int
    total_cases: int
    avg_latency_ms: float
    downgrade_signals: list[str] = Field(default_factory=list)
    categories: list[BenchmarkCategorySummary] = Field(default_factory=list)
    cases: list[BenchmarkCaseResult] = Field(default_factory=list)


class BenchmarkHistorySummary(BaseModel):
    """智力评测历史列表摘要。"""

    id: str
    created_at: str
    channel_name: str | None = None
    base_url: str
    model: str
    protocol: ProtocolType
    overall_score: float
    grade: str
    passed_cases: int
    total_cases: int
    avg_latency_ms: float
    providers_seen: list[str] = Field(default_factory=list)
    downgrade_signals: list[str] = Field(default_factory=list)
