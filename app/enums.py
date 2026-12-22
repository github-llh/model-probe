"""业务枚举与常量定义模块。"""

from __future__ import annotations

from enum import Enum


class ProtocolType(str, Enum):
    """支持的大模型接口协议类型。"""

    OPENAI_CHAT = "openai_chat"
    OPENAI_RESPONSES = "openai_responses"
    ANTHROPIC_MESSAGES = "anthropic_messages"
    GEMINI_NATIVE = "gemini_native"


class ProbeStatus(str, Enum):
    """探测结果的细粒度状态枚举。"""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    MODEL_DRIFT = "model_drift"
    AUTH_FAILED = "auth_failed"
    FORBIDDEN = "forbidden"
    QUOTA_EXCEEDED = "quota_exceeded"
    RATE_LIMITED = "rate_limited"
    MODEL_NOT_FOUND = "model_not_found"
    CONTENT_FILTER = "content_filter"
    UPSTREAM_5XX = "upstream_5xx"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    PROTOCOL_ERROR = "protocol_error"


class GatewayKind(str, Enum):
    """识别到的上游网关或托管形态。"""

    OFFICIAL_OPENAI = "official_openai"
    OFFICIAL_ANTHROPIC = "official_anthropic"
    OFFICIAL_GOOGLE = "official_google"
    AZURE_OPENAI = "azure_openai"
    AWS_BEDROCK = "aws_bedrock"
    GOOGLE_VERTEX = "google_vertex"
    OPENROUTER = "openrouter"
    ONE_API_FAMILY = "one_api_family"
    LITELLM = "litellm"
    CLOUDFLARE_GATEWAY = "cloudflare_gateway"
    CUSTOM_PROXY = "custom_proxy"
    DIRECT_UNKNOWN = "direct_unknown"


class CapabilityName(str, Enum):
    """能力探针类型。"""

    CHAT = "chat"
    STREAM = "stream"
    TOOLS = "tools"
    STRUCTURED_OUTPUT = "structured_output"
    VISION = "vision"
    REASONING = "reasoning"
    PROMPT_CACHE = "prompt_cache"
    ERROR_PROBE = "error_probe"


class CapabilityStatus(str, Enum):
    """单项能力检测结果状态。"""

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    DEGRADED = "degraded"
    SKIPPED = "skipped"
    ERROR = "error"


class AlertSeverity(str, Enum):
    """上游变更/突变告警等级。"""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


# 常见网关指纹可读标签
GATEWAY_LABELS: dict[GatewayKind, str] = {
    GatewayKind.OFFICIAL_OPENAI: "OpenAI 官方直连",
    GatewayKind.OFFICIAL_ANTHROPIC: "Anthropic 官方直连",
    GatewayKind.OFFICIAL_GOOGLE: "Google Gemini 官方直连",
    GatewayKind.AZURE_OPENAI: "Azure OpenAI 托管",
    GatewayKind.AWS_BEDROCK: "AWS Bedrock / API Gateway",
    GatewayKind.GOOGLE_VERTEX: "Google Cloud / Vertex",
    GatewayKind.OPENROUTER: "OpenRouter 聚合路由",
    GatewayKind.ONE_API_FAMILY: "One-API / New-API 系中转",
    GatewayKind.LITELLM: "LiteLLM 代理网关",
    GatewayKind.CLOUDFLARE_GATEWAY: "Cloudflare AI Gateway / CDN 反代",
    GatewayKind.CUSTOM_PROXY: "自建反代 / 第三方中转网关",
    GatewayKind.DIRECT_UNKNOWN: "直连 / 未知上游",
}

# 默认性能退化阈值（毫秒）
SLOW_TTFT_THRESHOLD_MS = 5000.0
FAKE_STREAM_MAX_CHUNKS = 2
FAKE_STREAM_MIN_CONTENT_LEN = 24
