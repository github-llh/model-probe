"""上游网关指纹识别、模型漂移判定与状态归因单元测试。"""

from __future__ import annotations

from app.enums import GatewayKind, ProbeStatus
from app.probe.fingerprint import (
    analyze_upstream_fingerprint,
    classify_probe_status,
    evaluate_model_consistency,
)
from app.schemas import LatencyMetrics, NetworkTrace


def _trace(host: str, ip: str = "104.18.1.1", ip_scope: str = "public") -> NetworkTrace:
    return NetworkTrace(
        target_url=f"https://{host}/v1/chat/completions",
        target_host=host,
        target_port=443,
        scheme="https",
        resolved_ip=ip,
        ip_scope=ip_scope,
    )


def test_model_consistency_allows_snapshot_and_catches_downgrade() -> None:
    ok, _ = evaluate_model_consistency("gpt-4o", "gpt-4o-2024-08-06")
    assert ok is True

    ok_claude, _ = evaluate_model_consistency("claude-sonnet-4-5", "claude-sonnet-4-5-20250929")
    assert ok_claude is True

    ok_prefix, _ = evaluate_model_consistency("openai/gpt-4o", "gpt-4o")
    assert ok_prefix is True

    drift, reason = evaluate_model_consistency("gpt-4o", "gpt-4o-mini")
    assert drift is False
    assert reason is not None and "降级" in reason

    drift2, _ = evaluate_model_consistency("claude-opus-4-1", "deepseek-chat")
    assert drift2 is False


def test_gateway_fingerprint_detection() -> None:
    fp_official = analyze_upstream_fingerprint(
        network=_trace("api.openai.com"),
        response_headers={
            "openai-organization": "org-123",
            "openai-processing-ms": "120",
            "x-request-id": "req_abc",
        },
        requested_model="gpt-4o-mini",
        response_model="gpt-4o-mini-2024-07-18",
    )
    assert fp_official.gateway_kind == GatewayKind.OFFICIAL_OPENAI
    assert fp_official.model_match is True

    fp_relay = analyze_upstream_fingerprint(
        network=_trace("relay.example.com"),
        response_headers={
            "cf-ray": "9123456-SIN",
            "x-newapi-request-id": "newapi-001",
        },
        requested_model="gpt-4o",
        response_model="gpt-4o-mini",
    )
    assert fp_relay.gateway_kind == GatewayKind.ONE_API_FAMILY
    assert fp_relay.model_match is False

    fp_transparent = analyze_upstream_fingerprint(
        network=_trace("my-proxy.example.com"),
        response_headers={"openai-organization": "org-xxx", "server": "nginx/1.25"},
        requested_model="gpt-4o-mini",
        response_model="gpt-4o-mini",
    )
    assert fp_transparent.gateway_kind == GatewayKind.CUSTOM_PROXY
    assert any("透明反代" in s for s in fp_transparent.proxy_signals)


def test_classify_probe_status_matrix() -> None:
    fp = analyze_upstream_fingerprint(
        network=_trace("api.openai.com"),
        response_headers={},
        requested_model="gpt-4o",
        response_model="gpt-4o",
    )
    metrics = LatencyMetrics(ttft_ms=180.0, total_ms=420.0)

    s_401, _ = classify_probe_status(
        http_status=401,
        network_error=None,
        timeout_stage=None,
        protocol_error=None,
        error_text='{"error":{"message":"Invalid API key"}}',
        finish_reason=None,
        output_text="",
        fingerprint=fp,
        metrics=metrics,
    )
    assert s_401 == ProbeStatus.AUTH_FAILED

    s_429_quota, _ = classify_probe_status(
        http_status=429,
        network_error=None,
        timeout_stage=None,
        protocol_error=None,
        error_text='{"error":{"code":"insufficient_quota","message":"You exceeded your current quota"}}',
        finish_reason=None,
        output_text="",
        fingerprint=fp,
        metrics=metrics,
    )
    assert s_429_quota == ProbeStatus.QUOTA_EXCEEDED

    s_429_rate, _ = classify_probe_status(
        http_status=429,
        network_error=None,
        timeout_stage=None,
        protocol_error=None,
        error_text='{"error":{"message":"Rate limit reached for RPM"}}',
        finish_reason=None,
        output_text="",
        fingerprint=fp,
        metrics=metrics,
    )
    assert s_429_rate == ProbeStatus.RATE_LIMITED

    s_filter, _ = classify_probe_status(
        http_status=200,
        network_error=None,
        timeout_stage=None,
        protocol_error=None,
        error_text="",
        finish_reason="content_filter",
        output_text="",
        fingerprint=fp,
        metrics=metrics,
    )
    assert s_filter == ProbeStatus.CONTENT_FILTER
