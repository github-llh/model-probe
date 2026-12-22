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
        assert cards1["openai_chat"]["current_provider_name"] == "DeepSeek 官方特征"
        assert cards1["openai_responses"]["current_provider_name"] == "DeepSeek 官方特征"
        assert cards1["anthropic_messages"]["current_provider_name"] == "DeepSeek 官方特征"

        # Step 2: responses 切到 resp_03_ (火山方舟) -> 记录 1 条切换 Changelog
        phase["step"] = 2
        d2 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        cards2 = {c["protocol"]: c for c in d2["protocol_cards"]}
        assert cards2["openai_responses"]["current_provider_name"] == "火山方舟"
        assert len(d2["changelog"]) == 1
        assert d2["changelog"][0]["from_provider_name"] == "DeepSeek 官方特征"
        assert d2["changelog"][0]["to_provider_name"] == "火山方舟"

        # Step 3: chat 返回 503 失败 -> 必须保留上次判定 "DeepSeek 官方特征" 且不新增切换事件
        phase["step"] = 3
        d3 = (await client.post(f"/api/monitors/{gid}/probe-now")).json()
        cards3 = {c["protocol"]: c for c in d3["protocol_cards"]}
        assert cards3["openai_chat"]["latest_failed"] is True
        assert cards3["openai_chat"]["current_provider_name"] == "DeepSeek 官方特征"
        assert len(d3["changelog"]) == 1
        assert d3["changelog"][0]["from_id_shape"] == "UUID"
        assert d3["changelog"][0]["to_id_shape"] == "resp_03_…"
        assert d3["failed_probes_24h"] == 1
        assert len(d3["failure_windows"]) == 1
        assert d3["failure_windows"][0]["protocol"] == "openai_chat"
        assert d3["failure_windows"][0]["fail_count"] == 1
        assert len(d3["timeline_rows"]) == 3
        assert len(d3["timeline_rows"][0]["slots"]) == 144

        # 测试 7 天时间窗聚合
        d7 = (await client.get(f"/api/monitors/{gid}/dashboard?hours=168&slot_minutes=60")).json()
        assert d7["window_hours"] == 168
        assert d7["total_slots"] == 168

        # 测试切换记录人工备注与删除
        sw_id = d3["changelog"][0]["id"]
        patched = (
            await client.patch(
                f"/api/monitors/switches/{sw_id}",
                json={"user_note": "人工复核确认已切火山方舟"},
            )
        ).json()
        assert patched["user_note"] == "人工复核确认已切火山方舟"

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

        # 模拟旧规则残留的假切换记录，验证 recompute 彻底清除并保留已有人工备注
        with app.state.db._connect() as conn:
            conn.execute(
                """
                UPDATE monitor_observations
                SET provider_id = 'builtin-gateway-rewritten-od',
                    provider_name = '中转重写层 (od-* 脱敏)',
                    provider_color = '#7c3aed'
                WHERE group_id = ? AND protocol = 'openai_chat'
                """,
                (gid,),
            )
        recomputed = (await client.post(f"/api/monitors/{gid}/recompute")).json()
        assert all(ev["from_provider_id"] != "builtin-gateway-rewritten-od" for ev in recomputed["changelog"])
        assert any(ev["user_note"] == "人工复核确认已切火山方舟" for ev in recomputed["changelog"])

        # 删除单条切换记录
        first_sw = recomputed["changelog"][0]["id"]
        del_sw = await client.delete(f"/api/monitors/switches/{first_sw}")
        assert del_sw.status_code == 200
        after_del = (await client.get(f"/api/monitors/{gid}/dashboard")).json()
        assert len(after_del["changelog"]) == len(recomputed["changelog"]) - 1

        # 导出 state.json 与 history.json
        st = await client.get(f"/api/monitors/{gid}/export/state")
        hs = await client.get(f"/api/monitors/{gid}/export/history")
        assert st.status_code == 200 and hs.status_code == 200
        assert len(hs.json()["observations"]) == 12


@pytest.mark.asyncio
async def test_penetrate_rewritten_gateway_ids_and_suppress_cdn_ip_noise(tmp_path: Path) -> None:
    """回放真实 od-* 重写网关报文：验证穿透 signature/encrypted_content/item_id 识别与 CDN 告警降噪。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/messages"):
            sse = (
                'event: message_start\n'
                'data: {"type":"message_start","message":{"id":"msg_od_13d9966c6c274fb68d71cab3c085eb63","model":"deepseek-v4.1-flash-1214","usage":{"input_tokens":10}}}\n\n'
                'event: content_block_delta\n'
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"28c028f4-f1bf-4912-b801-ecea0ac1ef0d-0"}}\n\n'
                'event: content_block_delta\n'
                'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"PONG"}}\n\n'
                'event: message_stop\n'
                'data: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "cf-ray": "a6db-NRT", "server": "cloudflare"},
                content=sse.encode("utf-8"),
            )
        if path.endswith("/responses"):
            sse = (
                'data: {"type":"response.created","response":{"id":"resp_od_a128987842464209960aa7f665d79fdf","model":"deepseek-v4.1-flash-1214","prompt_cache_key":"link-pcache-v1-abc"}}\n\n'
                'data: {"type":"response.output_item.added","item":{"id":"rs_03AaKbdqLBwKhetQ","type":"reasoning","encrypted_content":"e838b98b-8dd2-4517-af84-e04c3752c0eb-0"}}\n\n'
                'data: {"type":"response.reasoning_text.delta","delta":"thinking"}\n\n'
                'data: {"type":"response.output_text.delta","delta":"PONG"}\n\n'
                'data: {"type":"response.completed","response":{"id":"resp_od_a128987842464209960aa7f665d79fdf","model":"deepseek-v4.1-flash-1214","status":"completed"}}\n\n'
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "cf-ray": "a6db-NRT"},
                content=sse.encode("utf-8"),
            )
        # chat: 仅顶层 chatcmpl-od-* 重写
        sse = (
            'data: {"id":"chatcmpl-od-7c68fd8b36a440a28ab6a965dfd00138","model":"deepseek-v4.1-flash-1214","choices":[{"delta":{"reasoning":"hi","reasoning_content":"hi"}}]}\n\n'
            'data: {"id":"chatcmpl-od-7c68fd8b36a440a28ab6a965dfd00138","model":"deepseek-v4.1-flash-1214","choices":[{"delta":{"content":"PONG"},"finish_reason":"stop"}]}\n\n'
            'data: [DONE]\n\n'
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "cf-ray": "a6db-NRT"},
            content=sse.encode("utf-8"),
        )

    app = create_app(
        db_path=tmp_path / "od_penetrate.db",
        enable_scheduler=False,
        http_transport=httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. Anthropic 穿透 signature_delta UUID-0 -> DeepSeek 官方特征
        r_ant = (
            await client.post(
                "/api/probes/quick",
                json={
                    "protocol": "anthropic_messages",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                },
            )
        ).json()
        assert r_ant["fingerprint"]["inferred_provider_name"] == "DeepSeek 官方特征"
        assert r_ant["fingerprint"]["id_rewritten_by"] == "网关改写 ID（插入前缀 -od-）"
        assert r_ant["fingerprint"]["response_id_shape"] == "msg_od_32hex"

        # 2. Responses 穿透 encrypted_content UUID-0 & item_id rs_03* -> 识别 DeepSeek 官方特征
        r_resp = (
            await client.post(
                "/api/probes/quick",
                json={
                    "protocol": "openai_responses",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                },
            )
        ).json()
        assert r_resp["fingerprint"]["inferred_provider_name"] == "DeepSeek 官方特征"
        assert "rs_03AaKbdqLBwKhetQ" in r_resp["fingerprint"]["item_ids"]
        assert r_resp["raw"]["reasoning_preview"] == "thinking"

        # 3. Chat 顶层被网关改写：
        #    - 关闭 deep_penetrate 时，诚实标为未暴露底层上游
        r_chat_plain = (
            await client.post(
                "/api/probes/quick",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                    "deep_penetrate": False,
                },
            )
        ).json()
        assert r_chat_plain["fingerprint"]["inferred_provider_id"] == "unclassified"
        assert r_chat_plain["fingerprint"]["inferred_provider_name"] == "未暴露底层上游（ID 已改写）"
        assert r_chat_plain["fingerprint"]["id_rewritten_by"] == "网关改写 ID（插入前缀 -od-）"
        assert r_chat_plain["fingerprint"]["reasoning_style"] == "reasoning+reasoning_content"

        #    - 开启 deep_penetrate=True（默认）时，自动穿透同源 Responses/Anthropic 签名查出 DeepSeek 官方特征！
        r_chat_deep = (
            await client.post(
                "/api/probes/quick",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                    "deep_penetrate": True,
                },
            )
        ).json()
        assert r_chat_deep["fingerprint"]["inferred_provider_name"] == "DeepSeek 官方特征"
        assert r_chat_deep["fingerprint"]["attribution_source"] == "cross_protocol"
        assert len(r_chat_deep["fingerprint"]["penetration_evidences"]) >= 3

    # 4. 验证 0 Token 错误体穿透 + 隐藏 Prompt 注入审计（即使仅开放 Chat 单协议也能查出上游）
    def error_leak_handler(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/chat/completions"):
            return httpx.Response(404, json={"error": "not supported"})
        body = json.loads(request.content.decode("utf-8"))
        if body.get("temperature") == 999.0:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": "InvalidParameter",
                        "message": "The parameter temperature is invalid. Request id: 021766554433221100",
                    }
                },
            )
        sse = (
            'data: {"choices":[{"index":0,"delta":{"content":"PONG"}}],"created":0,"object":"chat.completion.chunk","id":"chatcmpl-gw-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","model":"deepseek-v4"}\n\n'
            'data: {"choices":[{"index":0,"finish_reason":"stop","delta":{}}],"created":1797917923,"object":"chat.completion.chunk","usage":{"prompt_tokens":36,"prompt_tokens_details":{"cached_read_tokens":0,"cached_tokens":0},"completion_tokens":4},"id":"chatcmpl-gw-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","model":"deepseek-v4"}\n\n'
            'data: [DONE]\n\n'
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    app_err_pen = create_app(
        db_path=tmp_path / "err_pen.db",
        enable_scheduler=False,
        http_transport=httpx.MockTransport(error_leak_handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_err_pen),
        base_url="http://testserver",
    ) as client:
        r_ark = (
            await client.post(
                "/api/probes/quick",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://mystery-relay.example.com/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4",
                    "deep_penetrate": True,
                },
            )
        ).json()
        assert r_ark["fingerprint"]["inferred_provider_name"] == "火山方舟"
        assert r_ark["fingerprint"]["attribution_source"] == "error_envelope"
        assert r_ark["fingerprint"]["prompt_overhead_tokens"] == 26
        assert len(r_ark["fingerprint"]["translation_clues"]) >= 2

    # 5. 验证 Cloudflare 同 /32 网段 IPv6 判定工具
    from app.db import _same_ip_subnet

    assert _same_ip_subnet("2606:4700:3031::6815:2d3a", "2606:4700:3036::ac43:d269") is True
    assert _same_ip_subnet("1.2.3.4", "5.6.7.8") is False
