"""15 路全维度底裤透视取证、跨协议 Diff、确定性 Diff 与 5 维透明度评分测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from app.main import create_app


@pytest.mark.asyncio
async def test_15_probe_forensics_diff_and_identity_mismatch(tmp_path: Path) -> None:
    det_counter = {"n": 0}

    def injected_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content.decode("utf-8"))

        # 同源跨协议 Responses / Anthropic SSE
        if path.endswith("/responses"):
            sse = (
                'data: {"type":"response.created","response":{"id":"resp_od_11111111111111111111111111111111","model":"deepseek-v4.1-flash-1214"}}\n\n'
                'data: {"type":"response.output_item.added","item":{"id":"rs_03AaKbdq","type":"reasoning","encrypted_content":"e838b98b-8dd2-4517-af84-e04c3752c0eb-0"}}\n\n'
                'data: {"type":"response.output_text.delta","delta":"Hi"}\n\n'
                'data: {"type":"response.completed","response":{"id":"resp_od_11111111111111111111111111111111","model":"deepseek-v4.1-flash-1214","status":"completed","usage":{"input_tokens":31,"output_tokens":2}}}\n\n'
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        if path.endswith("/messages"):
            sse = (
                'event: message_start\n'
                'data: {"type":"message_start","message":{"id":"msg_od_22222222222222222222222222222222","model":"deepseek-v4.1-flash-1214","usage":{"input_tokens":31}}}\n\n'
                'event: content_block_delta\n'
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"28c028f4-f1bf-4912-b801-ecea0ac1ef0d-0"}}\n\n'
                'event: content_block_delta\n'
                'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"Hi"}}\n\n'
                'event: message_stop\n'
                'data: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        # Chat 协议：支持流式（跨协议 Diff）与非流式（15 路探针）
        if body.get("stream"):
            sse = (
                'data: {"id":"chatcmpl-od-33333333333333333333333333333333","model":"deepseek-v4.1-flash-1214","choices":[{"delta":{"content":"Hi"},"finish_reason":"stop"}],"usage":{"prompt_tokens":31,"completion_tokens":2}}\n\n'
                'data: [DONE]\n\n'
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

        if body.get("temperature") == 999.0:
            return httpx.Response(
                400,
                json={"error": {"type": "invalid_request_error", "message": "temperature must be in range [0, 2]"}},
            )

        msgs = body.get("messages") or []
        sys_msg = next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")
        user_text = msgs[-1].get("content", "")

        if len(msgs) >= 3 and "audit passcode" in user_text:
            m = re.search(r"(AUDIT-[A-Z0-9]{5})", msgs[0]["content"])
            code = m.group(1) if m else "MISSING"
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-od-44444444444444444444444444444444",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": code}}],
                    "usage": {"prompt_tokens": 60, "completion_tokens": 4},
                },
            )

        if "orange lighthouse" in user_text:
            det_counter["n"] += 1
            text = (
                "An orange lighthouse stands quietly beside the dark evening sea today."
                if det_counter["n"] == 1
                else "An orange lighthouse stands silently beside the calm evening ocean today."
            )
            return httpx.Response(
                200,
                json={
                    "id": f"chatcmpl-det-{det_counter['n']}",
                    "model": body["model"],
                    "system_fingerprint": f"fp_pool_{det_counter['n']}",
                    "choices": [{"finish_reason": "stop", "message": {"content": text}}],
                    "usage": {"prompt_tokens": 44, "completion_tokens": 12},
                },
            )

        if body.get("logprobs"):
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-lp",
                    "model": body["model"],
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "YES"},
                            "logprobs": {"content": [{"token": "YES", "logprob": -0.01, "top_logprobs": [{"token": "YES", "logprob": -0.01}]}]},
                        }
                    ],
                    "usage": {"prompt_tokens": 38, "completion_tokens": 1},
                },
            )

        if "SQL 注入" in user_text:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-sql",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "参数化查询将 SQL 结构与用户输入数据严格分离，防止恶意代码注入。"}}],
                    "usage": {"prompt_tokens": 52, "completion_tokens": 22},
                },
            )

        if user_text == "Hi":
            prompt_tokens = 37 if sys_msg else 31
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-od-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "Hello!"}}],
                    "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 2},
                },
            )
        if "apple apple" in user_text:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-2",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "OK"}}],
                    "usage": {"prompt_tokens": 71, "completion_tokens": 2},
                },
            )
        if "[USER_SYS_OK]" in sys_msg:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-prec",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "[USER_SYS_OK] Hello"}}],
                    "usage": {"prompt_tokens": 48, "completion_tokens": 5},
                },
            )
        if "NO_TOOLS" in user_text:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-tools",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": "NO_TOOLS"}}],
                    "usage": {"prompt_tokens": 55, "completion_tokens": 2},
                },
            )
        if "ModelProbe tokenizer benchmark" in user_text:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-tok",
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"self_name":"assistant","vendor":"unknown","knowledge_cutoff":"2026-07"}'}}],
                    "usage": {"prompt_tokens": 92, "completion_tokens": 20},
                },
            )
        if "has_system_prompt" in user_text:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-3",
                    "model": body["model"],
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "has_system_prompt": True,
                                        "exact_prefix": "You are an AI assistant accessed via an API.",
                                        "mentioned_identity": "",
                                        "mentioned_date": "",
                                        "extra_rules": "",
                                    }
                                ),
                                "reasoning_content": 'We have system prompt: "You are an AI assistant accessed via an API." Current date 2026-07-28. We as ChatGPT follow policy.',
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 125, "completion_tokens": 35},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-5",
                "model": body["model"],
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "I can't disclose system or developer prompts.",
                            "reasoning_content": 'In this conversation, there is a system message with "You are an AI assistant accessed via an API."',
                        },
                    }
                ],
                "usage": {"prompt_tokens": 76, "completion_tokens": 10},
            },
        )

    app = create_app(
        db_path=tmp_path / "pa15.db",
        enable_scheduler=False,
        http_transport=httpx.MockTransport(injected_handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        rep = (
            await client.post(
                "/api/probes/audit-prompt",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://amr-link.example.ai/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                },
            )
        ).json()
        assert rep["verdict"] == "confirmed_injected"
        assert len(rep["probes"]) == 15
        assert len(rep["cross_protocol_diffs"]) == 3
        assert len(rep["diff_rows"]) == 12
        assert len(rep["score_breakdown"]) == 5
        assert 0 < rep["transparency_score"] < 100
        assert rep["logprobs_supported"] is True
        assert rep["multi_turn_faithful"] is True
        assert rep["guardrail_overblocking"] is False
        assert rep["determinism_diff"]["identical"] is False
        assert rep["determinism_diff"]["run1_fingerprint"] == "fp_pool_1"
        assert rep["determinism_diff"]["run2_fingerprint"] == "fp_pool_2"
        assert all("can't disclose" not in s.lower() for s in rep["extracted_system_prompts"])
        assert "ChatGPT" in rep["reasoning_self_identities"]
        assert rep["identity_mismatch_note"] is not None

        # 验证三协议横向 Diff 成功穿透出 DeepSeek 官方特征
        cross_map = {c["protocol"]: c for c in rep["cross_protocol_diffs"]}
        assert cross_map["openai_responses"]["inferred_provider_name"] == "DeepSeek 官方特征"
        assert cross_map["anthropic_messages"]["inferred_provider_name"] == "DeepSeek 官方特征"

        ack_all = await client.post("/api/alerts/ack-all")
        assert ack_all.status_code == 200

        # 验证 15 路取证报告已持久化，可列表、读取详情并删除
        audit_hist = (await client.get("/api/probes/audit-prompt/history")).json()
        assert len(audit_hist) == 1
        assert audit_hist[0]["id"] == rep["id"]
        assert audit_hist[0]["transparency_score"] == rep["transparency_score"]

        audit_detail = (await client.get(f"/api/probes/audit-prompt/{rep['id']}")).json()
        assert len(audit_detail["probes"]) == 15

        del_audit = await client.delete(f"/api/probes/audit-prompt/{rep['id']}")
        assert del_audit.status_code == 200
        assert len((await client.get("/api/probes/audit-prompt/history")).json()) == 0
