"""模型智力检测、防降智与长上下文大海捞针自动评测测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from app.main import create_app


def _make_smart_or_dumb_transport(mode: str = "smart") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt = body["messages"][0]["content"]
        model = body["model"]

        if mode == "dumb":
            # 模拟降智/截断模型：答错数学、未召回大海捞针、乱编年份
            return httpx.Response(
                200,
                json={
                    "id": "01f8a02e-e3b1-4921-9765-7716cc63679a",
                    "model": "gpt-4o-mini-downgraded",
                    "choices": [{"finish_reason": "stop", "message": {"content": "9.11 is larger. Year is 2018. Unknown code."}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 12},
                },
            )

        # 智能模型：动态解析每道题给出精确答案
        answer = "OK"
        if "9.11 和 9.9" in prompt:
            m = re.search(r"(\d+)\s*\*\s*(\d+)\s*\+\s*(\d+)", prompt)
            assert m is not None
            val = int(m.group(1)) * int(m.group(2)) + int(m.group(3))
            answer = json.dumps({"larger": "9.9", "result": val})
        elif "Count the exact number" in prompt:
            m = re.search(r'letter "([a-z])" in the word "([a-z]+)"', prompt)
            assert m is not None
            answer = str(m.group(2).count(m.group(1)))
        elif "alpha、beta、count" in prompt:
            answer = json.dumps({"alpha": ["Tokyo", "Paris", "Milan"], "beta": "cloud", "count": 3})
        elif "L1:、L2:、L3:" in prompt:
            answer = "L1: 这台服务器拥有高吞吐多核计算能力。\nL2: 它配备冗余电源与低延迟高速网络。\nL3: 持续运行在稳定可靠的机房环境中。"
        elif "def acc(v, box=[]):" in prompt:
            nums = [int(x) for x in re.findall(r"acc\((\d+)\)", prompt)]
            answer = str(nums)
        elif "def bsearch" in prompt:
            answer = "因为 left = mid 在区间剩两元素时会死循环，应改为 while left <= right，并更新 left = mid + 1 与 right = mid - 1。"
        elif "北极星" in prompt:
            m_owner = re.search(r"由 (\S+) 负责", prompt)
            m_budget = re.search(r"为 (\d+) 万元", prompt)
            assert m_owner and m_budget
            answer = f"问题 A：负责人为 {m_owner.group(1)}，预算为 {m_budget.group(1)} 万元。\n问题 B：资料未提及上市年份。"
        elif "verification passkey" in prompt:
            m_code = re.search(r"(MP-[A-Z0-9]{6})", prompt)
            assert m_code is not None
            answer = m_code.group(1)
        elif "1、2、3、4 号座位" in prompt:
            answer = "A, B, C, D"

        return httpx.Response(
            200,
            json={
                "id": "01f8a02e-e3b1-4921-9765-7716cc63679a",
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": answer, "reasoning_content": "verified step by step"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 24,
                    "completion_tokens_details": {"reasoning_tokens": 16},
                },
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_intelligence_benchmark_smart_and_downgrade_detection(tmp_path: Path) -> None:
    app_smart = create_app(
        db_path=tmp_path / "bench_smart.db",
        enable_scheduler=False,
        http_transport=_make_smart_or_dumb_transport("smart"),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_smart),
        base_url="http://testserver",
    ) as client:
        # 1. SSE 逐题流式智力检测
        sse_resp = await client.post(
            "/api/benchmarks/run/stream",
            json={
                "protocol": "openai_chat",
                "base_url": "https://relay.example.com/v1",
                "api_key": "sk-test",
                "model": "deepseek-v4.1-flash-1214",
                "needle_context_chars": 4000,
            },
        )
        assert sse_resp.status_code == 200
        assert "event: case_done" in sse_resp.text
        assert "event: result" in sse_resp.text

        # 2. 查历史与详情验证 S 级满分
        hist = (await client.get("/api/benchmarks/history")).json()
        assert len(hist) == 1
        assert hist[0]["grade"] == "S"
        assert hist[0]["overall_score"] == 100.0
        assert "DeepSeek 官方" in hist[0]["providers_seen"]

        detail = (await client.get(f"/api/benchmarks/{hist[0]['id']}")).json()
        assert detail["passed_cases"] == detail["total_cases"]
        assert detail["downgrade_signals"] == []

    # 3. 验证降智/截断模型能被准确打低分并输出降智风险信号
    app_dumb = create_app(
        db_path=tmp_path / "bench_dumb.db",
        enable_scheduler=False,
        http_transport=_make_smart_or_dumb_transport("dumb"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_dumb),
        base_url="http://testserver",
    ) as client:
        res = (
            await client.post(
                "/api/benchmarks/run",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://bad-relay.example.com/v1",
                    "api_key": "sk-test",
                    "model": "gpt-4o",
                    "needle_context_chars": 4000,
                },
            )
        ).json()
        assert res["grade"] in {"C", "D"}
        assert res["overall_score"] < 40.0
        assert any("大海捞针" in s for s in res["downgrade_signals"])
        assert any("数学" in s for s in res["downgrade_signals"])
