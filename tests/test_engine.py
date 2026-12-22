"""探测引擎全状态与能力矩阵 Mock 上游端到端测试。"""

from __future__ import annotations

import json

import httpx
import pytest

from app.enums import CapabilityName, CapabilityStatus, GatewayKind, ProbeStatus, ProtocolType
from app.probe.engine import run_concurrency_probe, run_proxy_compare, run_single_probe


def _build_mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/redirect/v1/chat/completions":
            return httpx.Response(
                307,
                headers={"location": "https://relay.mock.local/v1/chat/completions", "server": "nginx"},
            )

        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        model = body.get("model", "")
        is_stream = bool(body.get("stream"))

        if model == "err-401":
            return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})
        if model == "err-429-quota":
            return httpx.Response(
                429,
                json={"error": {"code": "insufficient_quota", "message": "Exceeded quota"}},
            )
        if model == "err-502":
            return httpx.Response(502, text="<html><body>502 Bad Gateway - Cloudflare</body></html>")

        # 能力探针：Tools / JSON Schema / Vision
        if "tools" in body:
            return httpx.Response(
                200,
                headers={"x-request-id": "req-tools"},
                json={
                    "model": model,
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "get_ping_status", "arguments": '{"target":"ok"}'},
                                    }
                                ],
                            },
                        }
                    ],
                },
            )

        if "response_format" in body:
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true, "tag": "probe"}'}}],
                },
            )

        # 假流式：请求 stream=True 却返回普通 JSON
        if model == "fake-stream-json":
            return httpx.Response(
                200,
                headers={"content-type": "application/json", "x-oneapi-request-id": "one-1"},
                json={
                    "model": model,
                    "choices": [{"finish_reason": "stop", "message": {"content": "PONG"}}],
                },
            )

        # 模型漂移：请求 gpt-4o 返回 gpt-4o-mini
        returned_model = "gpt-4o-mini" if model == "gpt-4o-drift" else model

        if is_stream:
            sse_chunks = [
                f"data: {json.dumps({'model': returned_model, 'system_fingerprint': 'fp_mock', 'choices': [{'delta': {'content': 'PO'}, 'finish_reason': None}]})}\n\n",
                f"data: {json.dumps({'model': returned_model, 'choices': [{'delta': {'content': 'NG'}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 12, 'completion_tokens': 4}})}\n\n",
                "data: [DONE]\n\n",
            ]
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/event-stream",
                    "cf-ray": "9876543-HKG",
                    "x-newapi-request-id": "newapi-xyz",
                },
                content="".join(sse_chunks).encode("utf-8"),
            )

        return httpx.Response(
            200,
            headers={"x-request-id": "req-basic"},
            json={
                "model": returned_model,
                "choices": [{"finish_reason": "stop", "message": {"content": "PONG"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_single_probe_healthy_with_redirect_and_capabilities() -> None:
    transport = _build_mock_transport()
    res = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://entry.mock.local/redirect",
        api_key="sk-secret-1234567890",
        model="gpt-4o",
        stream=True,
        capabilities=[CapabilityName.TOOLS, CapabilityName.STRUCTURED_OUTPUT],
        transport=transport,
    )
    assert res.status == ProbeStatus.HEALTHY
    assert len(res.network.redirect_hops) == 1
    assert res.fingerprint.gateway_kind == GatewayKind.ONE_API_FAMILY
    assert res.fingerprint.response_model == "gpt-4o"
    assert res.metrics.chunk_count == 2
    assert "sk-secret" not in res.raw.request_headers.get("Authorization", "")

    cap_map = {c.name: c.status for c in res.capabilities}
    assert cap_map[CapabilityName.CHAT] == CapabilityStatus.SUPPORTED
    assert cap_map[CapabilityName.STREAM] == CapabilityStatus.SUPPORTED
    assert cap_map[CapabilityName.TOOLS] == CapabilityStatus.SUPPORTED
    assert cap_map[CapabilityName.STRUCTURED_OUTPUT] == CapabilityStatus.SUPPORTED


@pytest.mark.asyncio
async def test_single_probe_drift_fake_stream_and_error_statuses() -> None:
    transport = _build_mock_transport()

    drift_res = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-test",
        model="gpt-4o-drift",
        stream=True,
        transport=transport,
    )
    assert drift_res.status == ProbeStatus.MODEL_DRIFT
    assert drift_res.fingerprint.model_match is False

    fake_res = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-test",
        model="fake-stream-json",
        stream=True,
        transport=transport,
    )
    assert fake_res.status == ProbeStatus.DEGRADED
    assert fake_res.metrics.suspected_fake_stream is True

    auth_res = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-bad",
        model="err-401",
        stream=True,
        transport=transport,
    )
    assert auth_res.status == ProbeStatus.AUTH_FAILED

    quota_res = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-empty",
        model="err-429-quota",
        stream=True,
        transport=transport,
    )
    assert quota_res.status == ProbeStatus.QUOTA_EXCEEDED

    gw_err = await run_single_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-test",
        model="err-502",
        stream=True,
        transport=transport,
    )
    assert gw_err.status == ProbeStatus.UPSTREAM_5XX
    assert gw_err.fingerprint.error_style == "Cloudflare HTML 错误页"


@pytest.mark.asyncio
async def test_proxy_compare_and_concurrency_probe() -> None:
    transport = _build_mock_transport()
    cmp_res = await run_proxy_compare(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-test",
        model="gpt-4o",
        proxy_url="http://127.0.0.1:7890",
        transport=transport,
    )
    assert cmp_res.direct.status == ProbeStatus.HEALTHY
    assert cmp_res.proxied.network.proxy_used is True
    assert len(cmp_res.diff_summary) >= 1

    burst = await run_concurrency_probe(
        protocol=ProtocolType.OPENAI_CHAT,
        base_url="https://relay.mock.local",
        api_key="sk-test",
        model="gpt-4o",
        concurrency=3,
        transport=transport,
    )
    assert burst.total_requests == 3
    assert burst.succeeded == 3
    assert burst.unique_response_models == ["gpt-4o"]
