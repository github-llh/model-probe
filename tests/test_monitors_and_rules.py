"""可配置上游归属规则、多协议切换监控与 Sticky 失败保留集成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.main import create_app
from app.probe.attribution import classify_response_id_shape


def test_response_id_shape_classifier() -> None:
    assert classify_response_id_shape("01f8a02e-e3b1-4921-9765-7716cc63679a") == "UUID"
    assert classify_response_id_shape("chatcmpl-01f8a02e-e3b1-4921-9765-7716cc63679a") == "chatcmpl-UUID"
    assert classify_response_id_shape("resp_03_abcdef123456") == "resp_03_…"
    assert classify_response_id_shape("msg_01ABC1234567890") == "msg_01*"
    assert classify_response_id_shape("msg_021799999999") == "msg_0217…"


@pytest.mark.asyncio
async def test_multi_protocol_switch_monitor_sticky_and_custom_rules(tmp_path: Path) -> None:
    phase = {"step": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        step = phase["step"]

        # Step 3: 模拟 chat 探测失败 503，测试 Sticky 保留上次归属
        if step == 3 and path.endswith("/chat/completions"):
            return httpx.Response(503, json={"error": {"message": "upstream_rate_limited"}})

        if path.endswith("/chat/completions"):
            resp_id = "01f8a02e-e3b1-4921-9765-7716cc63679a" if step != 4 else "custom-cluster-9988"
            sse = (
                f"data: {json.dumps({'id': resp_id, 'model': 'deepseek-v4.1-flash-1214', 'system_fingerprint': '73542ed2abcd', 'choices': [{'delta': {'content': 'PONG'}, 'finish_reason': 'stop'}]})}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        if path.endswith("/responses"):
            # Step 2 将 responses 切到火山方舟 resp_03_
            resp_id = "01f8a02e-e3b1-4921-9765-7716cc63679a" if step == 1 else "resp_03_987654321"
            sse = (
                f"data: {json.dumps({'type': 'response.created', 'response': {'id': resp_id, 'model': 'deepseek-v4.1-flash-1214', 'service_tier': 'auto'}})}\n\n"
                f"data: {json.dumps({'type': 'response.output_text.delta', 'delta': 'PONG'})}\n\n"
                f"data: {json.dumps({'type': 'response.completed', 'response': {'id': resp_id, 'model': 'deepseek-v4.1-flash-1214', 'status': 'completed'}})}\n\n"
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        if path.endswith("/messages"):
            resp_id = "01f8a02e-e3b1-4921-9765-7716cc63679a"
            sse = (
                f"data: {json.dumps({'type': 'message_start', 'message': {'id': resp_id, 'model': 'deepseek-v4.1-flash-1214', 'usage': {'input_tokens': 5}}})}\n\n"
                f"data: {json.dumps({'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'PONG'}})}\n\n"
                f"data: {json.dumps({'type': 'message_stop'})}\n\n"
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        return httpx.Response(404)

    app = create_app(
        db_path=tmp_path / "monitor.db",
        enable_scheduler=False,
        http_transport=httpx.MockTransport(handler),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. 创建渠道与三协议监控组
        ch = (
            await client.post(
                "/api/channels",
                json={
                    "name": "open-design",
                    "protocol": "openai_chat",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-demo-key",
                    "default_model": "deepseek-v4.1-flash-1214",
                },
            )
        ).json()

        mg = (
            await client.post(
                "/api/monitors",
                json={
                    "name": "通用多协议上游切换监控",
                    "channel_id": ch["id"],
                    "model": "deepseek-v4.1-flash-1214",
                    "protocols": ["openai_chat", "openai_responses", "anthropic_messages"],
                    "interval_sec": 600,
                },
            )
        ).json()
        gid = mg["id"]

        # Step 1: 三条协议均为 UUID -> DeepSeek 官方
        d1 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        assert d1["total_probes_24h"] == 3
        assert d1["switch_count_24h"] == 0
        cards1 = {c["protocol"]: c for c in d1["protocol_cards"]}
        assert cards1["openai_chat"]["current_provider_name"] == "DeepSeek 官方"
        assert cards1["openai_responses"]["current_provider_name"] == "DeepSeek 官方"
        assert cards1["anthropic_messages"]["current_provider_name"] == "DeepSeek 官方"

        # Step 2: responses 切到 resp_03_ (火山方舟) -> 记录 1 条切换 Changelog
        phase["step"] = 2
        d2 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        cards2 = {c["protocol"]: c for c in d2["protocol_cards"]}
        assert cards2["openai_responses"]["current_provider_name"] == "火山方舟"
        assert len(d2["changelog"]) == 1
        assert d2["changelog"][0]["from_provider_name"] == "DeepSeek 官方"
        assert d2["changelog"][0]["to_provider_name"] == "火山方舟"

        # Step 3: chat 返回 503 失败 -> 必须保留上次判定 "DeepSeek 官方" 且不新增切换事件
        phase["step"] = 3
        d3 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        cards3 = {c["protocol"]: c for c in d3["protocol_cards"]}
        assert cards3["openai_chat"]["latest_failed"] is True
        assert cards3["openai_chat"]["current_provider_name"] == "DeepSeek 官方"
        assert len(d3["changelog"]) == 1
        assert d3["failed_probes_24h"] == 1
        assert len(d3["timeline_rows"]) == 3
        assert len(d3["timeline_rows"][0]["slots"]) == 144

        # Step 4: 新增自定义厂商归属规则（不写死厂商）并验证立即生效触发切换
        custom_rule = (
            await client.post(
                "/api/rules",
                json={
                    "name": "自建算力集群 X",
                    "color": "#16a34a",
                    "priority": 120,
                    "enabled": True,
                    "response_id_patterns": [r"^custom-cluster-"],
                    "description": "内部集群专用响应 ID 前缀",
                },
            )
        ).json()
        assert custom_rule["name"] == "自建算力集群 X"

        phase["step"] = 4
        d4 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        cards4 = {c["protocol"]: c for c in d4["protocol_cards"]}
        assert cards4["openai_chat"]["current_provider_name"] == "自建算力集群 X"
        assert len(d4["changelog"]) == 2

        # 导出 state.json 与 history.json
        st = await client.get(f"/api/monitors/{gid}/export/state")
        hs = await client.get(f"/api/monitors/{gid}/export/history")
        assert st.status_code == 200 and hs.status_code == 200
        assert len(hs.json()["observations"]) == 12
