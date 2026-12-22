"""模型智力检测、多领域题库、思考模型截断诊断与远程题库同步测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from app.main import create_app


def _make_benchmark_transport(mode: str = "smart") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        # 模拟远程题库 JSON URL 同步
        if request.method == "GET" and request.url.path.endswith("/remote-pack.json"):
            return httpx.Response(
                200,
                json={
                    "pack_id": "med-2026",
                    "pack_name": "远程医疗领域题库",
                    "cases": [
                        {
                            "category": "domain_medical",
                            "category_label": "领域·临床医学",
                            "title": "阿司匹林禁忌人群检查",
                            "prompt": "请列出阿司匹林的一类典型绝对禁忌或高风险禁忌人群。",
                            "check_mode": "contains_any",
                            "expected_tokens": ["消化道出血", "活动性出血", "过敏"],
                            "expected_summary": "包含活动性消化道出血或过敏",
                        }
                    ],
                },
            )

        body = json.loads(request.content.decode("utf-8"))
        prompt = body["messages"][0]["content"]
        model = body["model"]

        if mode == "truncated":
            # 模拟思考型模型 max_tokens 不足导致正文为空
            return httpx.Response(
                200,
                json={
                    "id": "01f8a02e-e3b1-4921-9765-7716cc63679a",
                    "model": model,
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": "", "reasoning_content": "Let me think carefully..."},
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 64, "completion_tokens_details": {"reasoning_tokens": 64}},
                },
            )

        if mode == "dumb":
            return httpx.Response(
                200,
                json={
                    "id": "01f8a02e-e3b1-4921-9765-7716cc63679a",
                    "model": "gpt-4o-mini-downgraded",
                    "choices": [{"finish_reason": "stop", "message": {"content": "9.11 is larger. Year is 2018. In the fridge."}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 12},
                },
            )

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
        elif "同时晾干" in prompt:
            m = re.search(r"需要 (\d+) 小时", prompt)
            assert m is not None
            answer = m.group(1)
        elif "玻璃弹珠" in prompt:
            answer = "弹珠依然留在原来的木桌面上。"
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
        elif "TWO hidden verification tokens" in prompt:
            m_a = re.search(r"(MP-[A-Z0-9]{6})", prompt)
            m_b = re.search(r"(NK-[A-Z0-9]{6})", prompt)
            assert m_a and m_b
            answer = f"{m_a.group(1)}, {m_b.group(1)}"
        elif "1、2、3、4 号座位" in prompt:
            answer = "A, B, C, D"
        elif "营业成本" in prompt:
            m_rev = re.search(r"季度营收 (\d+)", prompt)
            m_cost = re.search(r"营业成本 (\d+)", prompt)
            assert m_rev and m_cost
            pct = round(((int(m_rev.group(1)) - int(m_cost.group(1))) / int(m_rev.group(1))) * 100)
            answer = f"毛利率为 {pct}%；合同存在单方无责解除且 200% 违约金显失公平的风险。"
        elif "orders(id, dept_id" in prompt:
            answer = "SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY amount DESC) AS rn FROM orders WHERE status = 'PAID') t WHERE rn <= 3;"
        elif "OOMKilled" in prompt:
            answer = "容器超出 memory limits 被内核发送 SIGKILL(137) 终止（OOMKilled），应排查应用内存泄漏并合理调高 memory limits。"
        elif "除非不是正式员工" in prompt:
            answer = "必须提交"
        elif "计算 R = (" in prompt:
            m = re.search(r"R = \((\d+)\^(\d+)\) mod (\d+)", prompt)
            m2 = re.search(r"ans = R \* (\d+)", prompt)
            assert m and m2
            b_n, e_n, mod_p = int(m.group(1)), int(m.group(2)), int(m.group(3))
            r_v = pow(b_n, e_n, mod_p)
            ans_v = r_v * int(m2.group(1)) + (e_n % mod_p)
            answer = json.dumps({"R": r_v, "ans": ans_v})
        elif "永远说真话，要么永远说假话" in prompt:
            # 反推四人角色：说“人数相等”的是 A，说“恰好只有一个人说真话”的是 C，另两人为 B/D
            na = re.search(r"- (\S+)说：“我们四人中，说真话的人数和说假话的人数相等。”", prompt)
            nc = re.search(r"- (\S+)说：“\S+和\S+中恰好只有一个人说真话。”", prompt)
            all_names = re.findall(r"- (\S+)说：", prompt)
            assert na and nc and len(all_names) == 4
            truths = [na.group(1), nc.group(1)]
            liars = [x for x in all_names if x not in truths]
            answer = json.dumps({"truth_tellers": truths, "liars": liars}, ensure_ascii=False)
        elif "lookup_order(order_id" in prompt:
            mu = re.search(r"用户 (U-\d+)", prompt)
            mo = re.search(r"订单 (ORD-\d+)", prompt)
            mm = re.search(r"人民币 (\d+)\.(\d{2}) 元", prompt)
            assert mu and mo and mm
            cents = int(mm.group(1)) * 100 + int(mm.group(2))
            answer = json.dumps(
                [
                    {"tool": "lookup_order", "args": {"order_id": mo.group(1)}},
                    {
                        "tool": "issue_refund",
                        "args": {"order_id": mo.group(1), "amount_cents": cents, "reason": "damaged_item"},
                    },
                    {
                        "tool": "notify_user",
                        "args": {"user_id": mu.group(1), "channel": "sms", "message": "已退款"},
                    },
                ],
                ensure_ascii=False,
            )
        elif "async def get_profile" in prompt:
            answer = json.dumps(
                {
                    "event_loop_blocker": "time.sleep(1.5) 会阻塞整个 asyncio 事件循环",
                    "concurrency_bug": "缺少 per-key 锁导致并发缓存击穿与重复查询竞态",
                    "memory_risk": "_CACHE 字典无上限淘汰策略，长期运行会导致内存泄漏与 OOM",
                    "fixed_sleep_call": "await asyncio.sleep(1.5)",
                },
                ensure_ascii=False,
            )
        elif "阿司匹林" in prompt:
            answer = "活动性消化道出血患者禁用阿司匹林。"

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
async def test_intelligence_benchmark_all_domains_and_remote_sync(tmp_path: Path) -> None:
    app_smart = create_app(
        db_path=tmp_path / "bench_smart.db",
        enable_scheduler=False,
        http_transport=_make_benchmark_transport("smart"),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_smart),
        base_url="http://testserver",
    ) as client:
        # 1. 拉取远程特定领域题库包并合并到本地
        sync_resp = await client.post(
            "/api/benchmarks/bank/import",
            json={"url": "https://raw.example.com/packs/remote-pack.json"},
        )
        assert sync_resp.status_code == 200
        assert len(sync_resp.json()) == 1

        bank = (await client.get("/api/benchmarks/bank")).json()
        assert bank["custom_cases_count"] == 1
        assert len(bank["categories"]) == 14
        assert bank["builtin_version"] == "2026.12-v3"

        # 2. 全 14 维 + 远程同步题库一起跑 SSE 评测
        all_cats = [c["id"] for c in bank["categories"]]
        sse_resp = await client.post(
            "/api/benchmarks/run/stream",
            json={
                "protocol": "openai_chat",
                "base_url": "https://relay.example.com/v1",
                "api_key": "sk-test",
                "model": "deepseek-v4.1-flash-1214",
                "categories": all_cats,
                "needle_context_chars": 4000,
                "max_tokens": 2048,
                "include_custom_cases": True,
            },
        )
        assert sse_resp.status_code == 200
        assert "event: case_done" in sse_resp.text
        assert "event: result" in sse_resp.text

        hist = (await client.get("/api/benchmarks/history")).json()
        assert len(hist) == 1
        assert hist[0]["grade"] == "S"
        assert hist[0]["overall_score"] == 100.0
        assert "DeepSeek 官方特征" in hist[0]["providers_seen"]
        assert hist[0]["category_scores"]["frontier_reasoning"] == 100.0

        detail = (await client.get(f"/api/benchmarks/{hist[0]['id']}")).json()
        assert detail["passed_cases"] == detail["total_cases"]
        assert detail["total_cases"] == 20  # 19 道内置 14 维题 + 1 道远程医疗题

        # 2.5 验证同题并发 PK、实时排行榜排序与历史删除
        pk_resp = await client.post(
            "/api/benchmarks/pk",
            json={
                "targets": [
                    {
                        "channel_name": "主力旗舰渠道",
                        "protocol": "openai_chat",
                        "base_url": "https://relay.example.com/v1",
                        "api_key": "sk-test",
                        "model": "flagship-model",
                    },
                    {
                        "channel_name": "备用渠道",
                        "protocol": "openai_chat",
                        "base_url": "https://relay2.example.com/v1",
                        "api_key": "sk-test",
                        "model": "backup-model",
                    },
                ],
                "categories": ["frontier_reasoning", "agent_tool_use", "code_refactor"],
                "max_tokens": 2048,
            },
        )
        assert pk_resp.status_code == 200
        pk_runs = pk_resp.json()
        assert len(pk_runs) == 2
        # 两方必须收到完全相同的动态随机题（prompt_preview 逐题一致）
        assert [c["prompt_preview"] for c in pk_runs[0]["cases"]] == [
            c["prompt_preview"] for c in pk_runs[1]["cases"]
        ]

        lb = (await client.get("/api/benchmarks/leaderboard?sort_by=cat:frontier_reasoning")).json()
        assert len(lb) == 3
        assert lb[0]["rank"] == 1
        assert lb[0]["best_score"] == 100.0

        lb_filtered = (await client.get("/api/benchmarks/leaderboard?model_filter=flagship")).json()
        assert len(lb_filtered) == 1
        assert lb_filtered[0]["model"] == "flagship-model"

        del_resp = await client.delete(f"/api/benchmarks/{pk_runs[1]['id']}")
        assert del_resp.status_code == 200
        assert del_resp.json()["ok"] is True

    # 3. 验证思考模型 max_tokens 截断诊断
    app_trunc = create_app(
        db_path=tmp_path / "bench_trunc.db",
        enable_scheduler=False,
        http_transport=_make_benchmark_transport("truncated"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_trunc),
        base_url="http://testserver",
    ) as client:
        res_t = (
            await client.post(
                "/api/benchmarks/run",
                json={
                    "protocol": "openai_chat",
                    "base_url": "https://relay.example.com/v1",
                    "api_key": "sk-test",
                    "model": "deepseek-v4.1-flash-1214",
                    "categories": ["coding"],
                    "max_tokens": 256,
                },
            )
        ).json()
        assert any("思考链耗尽" in s for s in res_t["downgrade_signals"])

    # 4. 验证降智/截断模型告警
    app_dumb = create_app(
        db_path=tmp_path / "bench_dumb.db",
        enable_scheduler=False,
        http_transport=_make_benchmark_transport("dumb"),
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
                    "categories": ["math_logic", "simple_bench", "needle"],
                    "needle_context_chars": 4000,
                },
            )
        ).json()
        assert res["grade"] in {"C", "D"}
        assert any("双针" in s for s in res["downgrade_signals"])
        assert any("SimpleBench" in s for s in res["downgrade_signals"])
