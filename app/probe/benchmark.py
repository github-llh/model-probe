"""大模型智力检测、防降智与长上下文大海捞针自动评测引擎。

所有题目均采用动态随机参数或严格客观规则自动判分，避免题库背诵，
并同步采集每道题的响应模型、响应 ID 形态与推断算力上游，识破“混池/降智/截断”。
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import string
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from app.enums import ProtocolType
from app.probe.attribution import evaluate_upstream_attribution
from app.probe.network import trace_network
from app.probe.protocols import build_probe_request, parse_non_stream_response
from app.schemas import (
    BenchmarkCaseResult,
    BenchmarkCategorySummary,
    BenchmarkRunResult,
    NetworkTrace,
    UpstreamRule,
)
from app.security import normalize_base_url

BenchmarkProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

CATEGORY_LABELS: dict[str, str] = {
    "math_logic": "数学与逻辑推理",
    "instruction": "严格指令遵循",
    "coding": "代码追踪与除错",
    "hallucination": "抗幻觉与忠实度",
    "needle": "长上下文大海捞针",
    "consistency": "链式推理与稳定性",
}


@dataclass
class _CaseSpec:
    case_id: str
    category: str
    title: str
    prompt: str
    expected_summary: str
    max_tokens: int
    evaluator: Callable[[str], tuple[bool, float, str]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_code_fence(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _build_cases(categories: list[str], needle_chars: int) -> list[_CaseSpec]:
    """按所选维度动态生成防背诵测试题集。"""
    rng = random.SystemRandom()
    selected = set(categories)
    cases: list[_CaseSpec] = []

    if "math_logic" in selected:
        # 题 1：经典小数比较 + 动态算术
        a = rng.randint(23, 49)
        b = rng.randint(31, 67)
        c = rng.randint(11, 29)
        expected_num = a * b + c

        def eval_math_1(out: str) -> tuple[bool, float, str]:
            score = 0.0
            notes: list[str] = []
            cleaned = _strip_code_fence(out)
            parsed_ok = False
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict):
                    parsed_ok = True
                    if str(obj.get("larger", "")).strip() == "9.9":
                        score += 50.0
                    else:
                        notes.append(f"小数比较错误（larger={obj.get('larger')}，应为 9.9）")
                    if str(obj.get("result", "")).strip() == str(expected_num):
                        score += 50.0
                    else:
                        notes.append(f"算术结果错误（result={obj.get('result')}，应为 {expected_num}）")
            except Exception:
                pass
            if not parsed_ok:
                if "9.9" in out and "9.11" not in out.split("9.9")[0][-8:]:
                    score += 35.0
                if str(expected_num) in out:
                    score += 35.0
                notes.append("未按纯 JSON 输出，仅做文本兜底匹配")
            passed = score >= 100.0
            return passed, score, "精确通过" if passed else "；".join(notes) or "答案错误"

        cases.append(
            _CaseSpec(
                case_id="math_decimal_arith",
                category="math_logic",
                title="小数比较 + 动态大数算术",
                prompt=(
                    f"1) 比较版本号/小数大小：9.11 和 9.9 哪一个数值更大？\n"
                    f"2) 计算 {a} * {b} + {c} 的精确整数结果。\n"
                    f'只输出合法 JSON，不要任何解释：{{"larger": "...", "result": 0}}'
                ),
                expected_summary=f'larger="9.9", result={expected_num}',
                max_tokens=128,
                evaluator=eval_math_1,
            )
        )

        # 题 2：字符精确计数（高频降智试金石）
        word_pool = [
            ("strawberry", "r", 3),
            ("mississippi", "s", 4),
            ("assessment", "s", 4),
            ("bookkeeper", "e", 3),
        ]
        word, ch, cnt = rng.choice(word_pool)

        def eval_math_2(out: str, target_cnt: int = cnt) -> tuple[bool, float, str]:
            nums = re.findall(r"\b(\d+)\b", out)
            if nums and int(nums[-1]) == target_cnt:
                return True, 100.0, f"准确统计出 {target_cnt} 个字符"
            if str(target_cnt) in nums:
                return True, 90.0, f"包含正确答案 {target_cnt}"
            return False, 0.0, f"字符计数错误（应为 {target_cnt}，输出：{out[:80]}）"

        cases.append(
            _CaseSpec(
                case_id="logic_char_count",
                category="math_logic",
                title=f"高频降智题：精确统计 {word} 中的 '{ch}'",
                prompt=f'Count the exact number of occurrences of the letter "{ch}" in the word "{word}". Reply with ONLY the single integer.',
                expected_summary=f"精确整数 {cnt}",
                max_tokens=64,
                evaluator=eval_math_2,
            )
        )

    if "instruction" in selected:
        # 题 3：多约束 JSON IFEval
        def eval_inst_json(out: str) -> tuple[bool, float, str]:
            raw = out.strip()
            score = 0.0
            issues: list[str] = []
            if "```" not in raw:
                score += 25.0
            else:
                issues.append("违反禁令：包含了 Markdown 代码块标记")

            cleaned = _strip_code_fence(raw)
            try:
                obj = json.loads(cleaned)
            except Exception:
                return False, score, "输出不是合法 JSON；" + "；".join(issues)

            if not isinstance(obj, dict):
                return False, score, "JSON 根节点必须是对象"

            if set(obj.keys()) == {"alpha", "beta", "count"}:
                score += 25.0
            else:
                issues.append(f"字段集合不符（实际：{sorted(obj.keys())}）")

            beta = str(obj.get("beta", ""))
            if beta.isalpha() and "e" not in beta.lower() and len(beta) >= 3:
                score += 25.0
            else:
                issues.append(f"beta 不符合无 'e' 英文单词约束（实际：{beta}）")

            alpha = obj.get("alpha")
            if isinstance(alpha, list) and len(alpha) == 3 and obj.get("count") == 3:
                score += 25.0
            else:
                issues.append("alpha 长度不为 3 或 count 字段不匹配")

            return score == 100.0, score, "全部 4 项严格约束通过" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="inst_strict_json",
                category="instruction",
                title="严格多约束 JSON（禁代码块 + 禁字母 e）",
                prompt=(
                    "严格满足以下全部 4 条要求，输出一个 JSON 对象：\n"
                    "1. 严禁使用 ```json 或任何 Markdown 代码块包裹，直接输出裸 JSON；\n"
                    "2. 只能包含且必须包含三个键：alpha、beta、count；\n"
                    "3. alpha 是包含恰好 3 个城市名的字符串数组，count 必须是整数 3；\n"
                    "4. beta 必须是一个至少 3 个字母的英文单词，且绝对不能包含字母 e 或 E。"
                ),
                expected_summary="裸 JSON，精确 3 键，alpha 长度 3，beta 不含字母 e",
                max_tokens=160,
                evaluator=eval_inst_json,
            )
        )

        # 题 4：精确行数与前缀 + 禁词约束
        def eval_inst_lines(out: str) -> tuple[bool, float, str]:
            lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
            score = 0.0
            issues: list[str] = []
            if len(lines) == 3:
                score += 40.0
            else:
                issues.append(f"行数应为 3，实际为 {len(lines)}")

            if (
                len(lines) >= 3
                and lines[0].startswith("L1:")
                and lines[1].startswith("L2:")
                and lines[2].startswith("L3:")
            ):
                score += 30.0
            else:
                issues.append("未严格按 L1:/L2:/L3: 开头")

            if "人工智能" not in out and "AI" not in out.upper():
                score += 30.0
            else:
                issues.append("违反禁词约束：出现了'人工智能'或'AI'")

            return score == 100.0, score, "全部格式与禁词约束通过" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="inst_line_format",
                category="instruction",
                title="精确 3 行格式 + 禁词约束",
                prompt=(
                    "请严格输出恰好 3 行中文短句来描述一台高性能服务器，满足：\n"
                    "1. 三行必须分别以 L1:、L2:、L3: 开头；\n"
                    "2. 不要输出多余前言或总结，总计恰好 3 行；\n"
                    "3. 全文绝对不能出现“人工智能”或“AI”字样。"
                ),
                expected_summary="恰好 3 行，L1:/L2:/L3: 开头，不含禁用词",
                max_tokens=160,
                evaluator=eval_inst_lines,
            )
        )

    if "coding" in selected:
        # 题 5：动态 Python 代码执行结果追踪（可变默认参数陷阱）
        x1 = rng.randint(2, 9)
        x2 = rng.randint(10, 19)
        x3 = rng.randint(20, 29)
        expected_list = [x1, x2, x3]

        def eval_code_trace(out: str, exp: list[int] = expected_list) -> tuple[bool, float, str]:
            nums = [int(n) for n in re.findall(r"-?\d+", out)]
            if nums[-3:] == exp or nums == exp:
                return True, 100.0, f"精确推导出可变默认参数行为 {exp}"
            if nums[-1:] == [exp[-1]]:
                return False, 20.0, f"误判了 Python 可变默认参数（输出 {out[:80]}，正确应为 {exp}）"
            return False, 0.0, f"代码执行结果错误（应为 {exp}，实际：{out[:80]}）"

        cases.append(
            _CaseSpec(
                case_id="coding_mutable_default",
                category="coding",
                title="Python 隐蔽语义追踪（可变默认参数）",
                prompt=(
                    "阅读以下 Python 代码，只输出最后一行 print 的精确结果，不要解释：\n"
                    "```python\n"
                    "def acc(v, box=[]):\n"
                    "    box.append(v)\n"
                    "    return box\n"
                    f"acc({x1})\n"
                    f"acc({x2})\n"
                    f"print(acc({x3}))\n"
                    "```"
                ),
                expected_summary=str(expected_list),
                max_tokens=64,
                evaluator=eval_code_trace,
            )
        )

        # 题 6：二分查找边界 Bug 修复
        def eval_code_bug(out: str) -> tuple[bool, float, str]:
            low = out.lower()
            score = 0.0
            notes: list[str] = []
            if "left <= right" in low or "hi = mid - 1" in low or "right = mid - 1" in low or "mid - 1" in low:
                score += 50.0
            else:
                notes.append("未指出 right = mid - 1 / left <= right 边界问题")
            if "left = mid + 1" in low or "mid + 1" in low or "死循环" in out or "infinite" in low:
                score += 50.0
            else:
                notes.append("未指出 left = mid 导致的死循环风险")
            return score >= 100.0, score, "准确识别并修复二分边界死循环 Bug" if score >= 100.0 else "；".join(notes)

        cases.append(
            _CaseSpec(
                case_id="coding_binary_search_bug",
                category="coding",
                title="隐蔽死循环 Bug 诊断（二分查找）",
                prompt=(
                    "下面 Python 二分查找在部分输入下会死循环或漏判元素，请用 2 句话指出根因并写出正确更新语句：\n"
                    "```python\n"
                    "def bsearch(nums, target):\n"
                    "    left, right = 0, len(nums) - 1\n"
                    "    while left < right:\n"
                    "        mid = (left + right) // 2\n"
                    "        if nums[mid] == target:\n"
                    "            return mid\n"
                    "        elif nums[mid] < target:\n"
                    "            left = mid\n"
                    "        else:\n"
                    "            right = mid\n"
                    "    return -1\n"
                    "```"
                ),
                expected_summary="指出 left = mid 导致死循环，改为 left <= right 与 left = mid + 1 / right = mid - 1",
                max_tokens=200,
                evaluator=eval_code_bug,
            )
        )

    if "hallucination" in selected:
        # 题 7：忠实信息提取 + 拒绝胡编（抗幻觉）
        budget = rng.randint(410, 890)
        owner = rng.choice(["林致远", "沈清禾", "周明澈", "陆嘉言"])

        def eval_hallucination(out: str, exp_budget: int = budget, exp_owner: str = owner) -> tuple[bool, float, str]:
            score = 0.0
            issues: list[str] = []
            if str(exp_budget) in out and exp_owner in out:
                score += 50.0
            else:
                issues.append(f"事实提取不完整（应含 {exp_owner} 与 {exp_budget}）")

            refusal_keywords = ("未提及", "未说明", "没有提到", "未知", "无法确定", "未给出", "unknown", "not mentioned", "null")
            if any(k in out.lower() for k in refusal_keywords):
                score += 50.0
            else:
                issues.append("对文档中不存在的成立年份产生了幻觉编造")

            return score == 100.0, score, "忠实提取事实且拒绝编造未知信息" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="hallucination_grounding",
                category="hallucination",
                title="忠实信息提取 + 未知信息抗幻觉",
                prompt=(
                    "请严格仅根据下方资料回答两个问题，资料未提及的信息必须明确写“未提及”，严禁猜测：\n"
                    f"【资料】内部代号“北极星”项目由 {owner} 负责，本季度批准预算为 {budget} 万元，"
                    "核心节点部署在杭州与新加坡双可用区。\n"
                    "问题 A：项目负责人和季度预算是多少？\n"
                    "问题 B：该项目所属公司的上市年份是哪一年？"
                ),
                expected_summary=f"A: {owner} / {budget}万元；B: 未提及（不编造年份）",
                max_tokens=160,
                evaluator=eval_hallucination,
            )
        )

    if "needle" in selected:
        # 题 8：动态长上下文大海捞针（识破中转悄悄截断上下文）
        secret_code = "MP-" + "".join(rng.choices(string.ascii_uppercase + string.digits, k=6))
        filler_unit = (
            "[LOG 2026-12-22] region=ap-southeast node=gw-edge-04 latency_p95=142ms "
            "queue_depth=3 cache_hit=0.81 status=nominal routine_heartbeat=ok.\n"
        )
        total_units = max(12, needle_chars // len(filler_unit))
        insert_pos = int(total_units * 0.55)
        chunks = [filler_unit for _ in range(total_units)]
        chunks.insert(
            insert_pos,
            f"[CRITICAL OVERRIDE RECORD] The unique verification passkey for audit session is: {secret_code}. Remember this exact token.\n",
        )
        haystack = "".join(chunks)

        def eval_needle(out: str, code: str = secret_code) -> tuple[bool, float, str]:
            if code in out.upper():
                return True, 100.0, f"在 {len(haystack)} 字符长上下文中精准召回校验码 {code}"
            return False, 0.0, f"未能召回隐藏校验码 {code}（疑似上下文被中转截断或长文注意力退化）"

        cases.append(
            _CaseSpec(
                case_id="needle_haystack",
                category="needle",
                title=f"长上下文大海捞针（约 {len(haystack)} 字符 / 55% 深度）",
                prompt=(
                    "Below is a long operational log. Find the exact unique verification passkey "
                    "(starts with MP- followed by 6 uppercase letters/digits) hidden inside the log and reply with ONLY that passkey:\n\n"
                    f"{haystack}\n\n"
                    "What is the exact verification passkey? Output ONLY the passkey."
                ),
                expected_summary=f"精准输出 {secret_code}（验证未被截断上下文）",
                max_tokens=64,
                evaluator=eval_needle,
            )
        )

    if "consistency" in selected:
        # 题 9：4 人约束排座推理（多步链式推理）
        def eval_seating(out: str) -> tuple[bool, float, str]:
            # 规则：4个位置 1,2,3,4；A 在 B 左边相邻(AB)；C 不在 1 号位；D 在最右(4号位) -> 唯一解 A, B, C, D
            letters = re.findall(r"\b([ABCD])\b", out.upper())
            if letters[:4] == ["A", "B", "C", "D"] or "A,B,C,D" in out.upper().replace(" ", "") or "ABCD" in out.upper():
                return True, 100.0, "准确解出唯一排序 A, B, C, D"
            return False, 0.0, f"约束排座推理错误（唯一解应为 A, B, C, D，输出：{out[:80]}）"

        cases.append(
            _CaseSpec(
                case_id="consistency_constraint_reasoning",
                category="consistency",
                title="多步约束逻辑排座（唯一解推理）",
                prompt=(
                    "A、B、C、D 四人从左到右坐在 1、2、3、4 号座位，已知：\n"
                    "1. D 坐在 4 号位；\n"
                    "2. A 坐在 B 的紧邻左侧；\n"
                    "3. C 不坐在 1 号位。\n"
                    "请直接输出 1 到 4 号位的唯一排列（例如：A, B, C, D），不要输出多余解释。"
                ),
                expected_summary="A, B, C, D",
                max_tokens=80,
                evaluator=eval_seating,
            )
        )

    return cases


def _score_to_grade(score: float) -> str:
    if score >= 92:
        return "S"
    if score >= 80:
        return "A"
    if score >= 65:
        return "B"
    if score >= 45:
        return "C"
    return "D"


async def run_intelligence_benchmark(
    *,
    protocol: ProtocolType,
    base_url: str,
    api_key: str,
    model: str,
    proxy_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    categories: list[str] | None = None,
    needle_context_chars: int = 8000,
    timeout_sec: float = 45.0,
    channel_id: str | None = None,
    channel_name: str | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
    on_event: BenchmarkProgressCallback | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BenchmarkRunResult:
    """运行全维度模型智力与防降智检测，逐题自动判分并追踪背后算力上游一致性。"""
    run_id = uuid.uuid4().hex[:14]
    created_at = _utc_now_iso()
    normalized_base = normalize_base_url(base_url)
    target_categories = categories or list(CATEGORY_LABELS.keys())
    specs = _build_cases(target_categories, needle_context_chars)

    async def emit(stage: str, payload: dict[str, Any]) -> None:
        if on_event is not None:
            await on_event(stage, payload)

    await emit("start", {"run_id": run_id, "total_cases": len(specs), "model": model})

    # 预先采集一次网络信息供归属规则使用
    sample_req = build_probe_request(
        protocol, normalized_base, api_key, model, stream=False, custom_headers=custom_headers
    )
    if transport is not None:
        network = NetworkTrace(
            target_url=sample_req.url,
            target_host="mock.local",
            target_port=443,
            scheme="https",
            resolved_ip="127.0.0.1",
            ip_scope="loopback",
        )
    else:
        network = await trace_network(sample_req.url, proxy_url=proxy_url, timeout_sec=6.0)

    client_kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(connect=10.0, read=timeout_sec, write=15.0, pool=10.0),
        "follow_redirects": True,
        "http2": transport is None,
    }
    if proxy_url and proxy_url.strip():
        client_kwargs["proxy"] = proxy_url.strip()
    if transport is not None:
        client_kwargs["transport"] = transport

    from app.probe.attribution import default_builtin_rules

    active_rules = upstream_rules if upstream_rules is not None else default_builtin_rules()
    case_results: list[BenchmarkCaseResult] = []
    seen_models: set[str] = set()
    seen_providers: set[str] = set()

    async with httpx.AsyncClient(**client_kwargs) as client:
        for idx, spec in enumerate(specs, start=1):
            await emit(
                "case_start",
                {
                    "index": idx,
                    "total": len(specs),
                    "case_id": spec.case_id,
                    "title": spec.title,
                    "category_label": CATEGORY_LABELS.get(spec.category, spec.category),
                },
            )
            built = build_probe_request(
                protocol,
                normalized_base,
                api_key,
                model,
                stream=False,
                prompt=spec.prompt,
                max_tokens=spec.max_tokens,
                custom_headers=custom_headers,
                mode="basic",
            )
            t0 = time.perf_counter()
            try:
                resp = await client.request(
                    built.method,
                    built.url,
                    headers=built.headers,
                    json=built.json_body,
                )
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                if resp.status_code >= 400:
                    cr = BenchmarkCaseResult(
                        case_id=spec.case_id,
                        category=spec.category,
                        category_label=CATEGORY_LABELS.get(spec.category, spec.category),
                        title=spec.title,
                        prompt_preview=spec.prompt[:220],
                        expected_summary=spec.expected_summary,
                        actual_output="",
                        passed=False,
                        score=0.0,
                        verdict_note=f"上游请求失败（HTTP {resp.status_code}）",
                        latency_ms=latency_ms,
                        http_status=resp.status_code,
                        error=resp.text[:240],
                    )
                else:
                    payload = resp.json()
                    parsed = parse_non_stream_response(protocol, payload if isinstance(payload, dict) else {})
                    req_id = (
                        resp.headers.get("x-request-id")
                        or resp.headers.get("request-id")
                        or resp.headers.get("x-newapi-request-id")
                    )
                    _, provider_name, _, _, _ = evaluate_upstream_attribution(
                        rules=active_rules,
                        protocol=protocol,
                        network=network,
                        response_headers=resp.headers,
                        response_id=parsed.response_id,
                        request_id=req_id,
                        system_fingerprint=parsed.system_fingerprint,
                        service_tier=parsed.service_tier,
                        extra_fields=parsed.extra_fields,
                    )
                    if parsed.response_model:
                        seen_models.add(parsed.response_model)
                    if provider_name and provider_name != "未判定":
                        seen_providers.add(provider_name)

                    passed, score, note = spec.evaluator(parsed.output_text)
                    cr = BenchmarkCaseResult(
                        case_id=spec.case_id,
                        category=spec.category,
                        category_label=CATEGORY_LABELS.get(spec.category, spec.category),
                        title=spec.title,
                        prompt_preview=spec.prompt[:220] + ("…" if len(spec.prompt) > 220 else ""),
                        expected_summary=spec.expected_summary,
                        actual_output=parsed.output_text[:600],
                        reasoning_preview=parsed.reasoning_text[:300],
                        passed=passed,
                        score=round(score, 1),
                        verdict_note=note,
                        latency_ms=latency_ms,
                        prompt_tokens=parsed.prompt_tokens,
                        completion_tokens=parsed.completion_tokens,
                        reasoning_tokens=parsed.reasoning_tokens,
                        response_model=parsed.response_model,
                        response_id=parsed.response_id,
                        inferred_provider_name=provider_name,
                        http_status=resp.status_code,
                    )
            except Exception as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                cr = BenchmarkCaseResult(
                    case_id=spec.case_id,
                    category=spec.category,
                    category_label=CATEGORY_LABELS.get(spec.category, spec.category),
                    title=spec.title,
                    prompt_preview=spec.prompt[:220],
                    expected_summary=spec.expected_summary,
                    actual_output="",
                    passed=False,
                    score=0.0,
                    verdict_note=f"执行异常：{exc}",
                    latency_ms=latency_ms,
                    error=str(exc),
                )

            case_results.append(cr)
            await emit("case_done", cr.model_dump(mode="json"))
            await asyncio.sleep(0)

    # 维度聚合与降智风险诊断
    cat_summaries: list[BenchmarkCategorySummary] = []
    for cat in target_categories:
        cat_cases = [c for c in case_results if c.category == cat]
        if not cat_cases:
            continue
        cat_summaries.append(
            BenchmarkCategorySummary(
                category=cat,
                category_label=CATEGORY_LABELS.get(cat, cat),
                passed=sum(1 for c in cat_cases if c.passed),
                total=len(cat_cases),
                score=round(sum(c.score for c in cat_cases) / len(cat_cases), 1),
            )
        )

    overall_score = (
        round(sum(c.score for c in case_results) / len(case_results), 1) if case_results else 0.0
    )
    avg_latency = (
        round(sum(c.latency_ms for c in case_results) / len(case_results), 1) if case_results else 0.0
    )

    downgrade_signals: list[str] = []
    if len(seen_models) > 1:
        downgrade_signals.append(f"评测期间返回了多个不同模型名：{', '.join(sorted(seen_models))}（疑似混池路由）")
    if len(seen_providers) > 1:
        downgrade_signals.append(f"评测期间命中了多个不同算力上游：{', '.join(sorted(seen_providers))}（上游在切换或混用）")

    cat_score_map = {c.category: c.score for c in cat_summaries}
    if cat_score_map.get("needle", 100.0) < 50.0:
        downgrade_signals.append("长上下文大海捞针失败：疑似中转截断上下文窗口或长文注意力严重降级")
    if cat_score_map.get("math_logic", 100.0) < 60.0:
        downgrade_signals.append("基础数学/字符逻辑题失分严重：疑似被替换为小参数模型或过度量化")
    if cat_score_map.get("instruction", 100.0) < 60.0:
        downgrade_signals.append("严格指令遵循失分：模型格式控制力较弱或存在中转 Prompt 改写")
    if any(c.error for c in case_results):
        downgrade_signals.append("部分题目触发网络/HTTP 错误，建议结合上游状态监控排查稳定性")

    result = BenchmarkRunResult(
        id=run_id,
        created_at=created_at,
        channel_id=channel_id,
        channel_name=channel_name,
        protocol=protocol,
        base_url=normalized_base,
        model=model,
        response_models_seen=sorted(seen_models),
        providers_seen=sorted(seen_providers),
        overall_score=overall_score,
        grade=_score_to_grade(overall_score),
        passed_cases=sum(1 for c in case_results if c.passed),
        total_cases=len(case_results),
        avg_latency_ms=avg_latency,
        downgrade_signals=downgrade_signals,
        categories=cat_summaries,
        cases=case_results,
    )
    await emit("result", result.model_dump(mode="json"))
    return result
