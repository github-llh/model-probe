"""FastAPI 全链路 API、SQLite 持久化与上游突变告警集成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.main import create_app


def _make_stateful_transport() -> tuple[httpx.MockTransport, dict[str, str]]:
    state = {"returned_model": "gpt-4o", "gateway_header": "x-newapi-request-id"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4o"}, {"id": "gpt-4o-mini"}]})

        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        if body.get("stream"):
            sse = (
                f"data: {json.dumps({'model': state['returned_model'], 'choices': [{'delta': {'content': 'PONG'}, 'finish_reason': 'stop'}]})}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", state["gateway_header"]: "trace-1"},
                content=sse.encode("utf-8"),
            )
        return httpx.Response(
            200,
            headers={state["gateway_header"]: "trace-1"},
            json={
                "model": state["returned_model"],
                "choices": [{"finish_reason": "stop", "message": {"content": "PONG"}}],
            },
        )

    return httpx.MockTransport(handler), state


@pytest.mark.asyncio
async def test_full_api_lifecycle_and_drift_alerts(tmp_path: Path) -> None:
    transport, upstream_state = _make_stateful_transport()
    app = create_app(
        db_path=tmp_path / "test.db",
        enable_scheduler=False,
        http_transport=transport,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. 健康检查
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True

        # 2. 创建渠道并验证 API Key 脱敏
        ch_resp = await client.post(
            "/api/channels",
            json={
                "name": "测试中转渠道",
                "protocol": "openai_chat",
                "base_url": "https://relay.example.com/v1",
                "api_key": "sk-super-secret-value-9999",
                "default_model": "gpt-4o",
                "models": ["gpt-4o"],
            },
        )
        assert ch_resp.status_code == 201
        channel = ch_resp.json()
        assert channel["api_key_masked"] == "sk-s***9999"
        assert "super-secret" not in json.dumps(channel)
        channel_id = channel["id"]

        # 3. 同步模型列表
        models_resp = await client.post(f"/api/channels/{channel_id}/models")
        assert models_resp.status_code == 200
        assert models_resp.json()["models"] == ["gpt-4o", "gpt-4o-mini"]

        # 4. 第一次健康探测（通过 SSE 流式接口）
        sse_resp = await client.post(
            "/api/probes/quick/stream",
            json={"channel_id": channel_id, "model": "gpt-4o", "stream": True},
        )
        assert sse_resp.status_code == 200
        assert "event: result" in sse_resp.text

        # 5. 上游悄悄降级成 gpt-4o-mini 且更换网关头 -> 第二次探测应自动触发漂移与变更告警
        upstream_state["returned_model"] = "gpt-4o-mini"
        upstream_state["gateway_header"] = "x-litellm-call-id"

        p2 = await client.post(
            "/api/probes/quick",
            json={"channel_id": channel_id, "model": "gpt-4o", "stream": True},
        )
        assert p2.status_code == 200
        p2_data = p2.json()
        assert p2_data["status"] == "model_drift"
        assert len(p2_data["alerts_triggered"]) >= 2

        # 6. 检查状态大盘、告警列表与确认接口
        overview = await client.get("/api/status/overview")
        assert overview.status_code == 200
        ov_list = overview.json()
        assert len(ov_list) == 1
        assert len(ov_list[0]["recent_points"]) == 2
        assert ov_list[0]["unacked_alerts"] >= 2

        alerts = (await client.get("/api/alerts?only_unacked=true")).json()
        assert len(alerts) >= 2
        ack = await client.post(f"/api/alerts/{alerts[0]['id']}/ack")
        assert ack.status_code == 200

        # 7. 批量矩阵 + CSV 导出
        batch = await client.post(
            "/api/probes/batch",
            json={"targets": [{"channel_id": channel_id, "model": "gpt-4o"}], "concurrency": 2},
        )
        assert batch.status_code == 200
        assert batch.json()["total"] == 1

        csv_resp = await client.get("/api/history/export/csv")
        assert csv_resp.status_code == 200
        assert "gateway_label" in csv_resp.text
        assert "gpt-4o" in csv_resp.text
