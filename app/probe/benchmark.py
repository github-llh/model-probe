"""大模型智力检测、防降智与多领域可扩展题库评测引擎（2026.12 题库版）。

融合 LiveBench（动态防背诵）、SimpleBench（反直觉常识陷阱）、IFEval（严格多约束指令）、
SWE-bench（代码语义与除错）、RULER（双针多跳长上下文大海捞针）及金融法务/SQL/安全运维/中文语义等
特定领域题库；支持思考型模型大 Token 预算，并支持动态挂载用户自定义或远程同步题库。
"""

from __future__ import annotations

import asyncio
import json
import math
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
from app.probe.attribution import default_builtin_rules, evaluate_upstream_attribution
from app.probe.network import trace_network
from app.probe.protocols import build_probe_request, parse_non_stream_response
from app.schemas import (
    BenchmarkCaseResult,
    BenchmarkCategorySummary,
    BenchmarkRunResult,
    CustomBenchmarkCase,
    NetworkTrace,
    UpstreamRule,
)
from app.security import normalize_base_url

BenchmarkProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

BUILTIN_BANK_VERSION = "2026.12-v3"
BUILTIN_BANK_UPDATED_AT = "2026-12-22"

CATEGORY_META: list[dict[str, str]] = [
    {"id": "math_logic", "label": "数学与逻辑 (LiveBench)", "group": "通用基准", "desc": "小数比较、动态随机算术与高频字符计数"},
    {"id": "simple_bench", "label": "常识陷阱 (SimpleBench)", "group": "通用基准", "desc": "反直觉时空与并行逻辑陷阱，防死记硬背"},
    {"id": "instruction", "label": "严格指令 (IFEval)", "group": "通用基准", "desc": "裸 JSON 禁代码块、禁字母与精确行数禁词"},
    {"id": "coding", "label": "代码除错 (SWE)", "group": "通用基准", "desc": "动态参数 Python 陷阱追踪与二分死循环诊断"},
    {"id": "hallucination", "label": "抗幻觉忠实度", "group": "通用基准", "desc": "虚构事实精确提取与未知问题拒绝编造"},
    {"id": "needle", "label": "双针捞针 (RULER)", "group": "通用基准", "desc": "25%+75% 双深度动态验证码，击穿上下文截断"},
    {"id": "consistency", "label": "多步链式推理", "group": "通用基准", "desc": "多约束唯一解排座推理与稳定性校验"},
    {"id": "frontier_reasoning", "label": "前沿硬核推理 (GPQA/AIME)", "group": "前沿高难", "desc": "动态大指数模运算与四人真假话唯一解高阶逻辑"},
    {"id": "agent_tool_use", "label": "Agent 工具规划 (BFCL)", "group": "前沿高难", "desc": "多步工具编排、参数单位换算（元转分）与防误调工具"},
    {"id": "code_refactor", "label": "高阶并发与架构 (SWE+)", "group": "前沿高难", "desc": "asyncio 事件循环阻塞、缓存击穿竞态与 OOM 风险诊断"},
    {"id": "domain_fin_legal", "label": "领域·金融与法务", "group": "特定领域", "desc": "动态毛利率计算与合同风险条款合规提取"},
    {"id": "domain_sql_data", "label": "领域·SQL 数据分析", "group": "特定领域", "desc": "窗口函数排名、分区聚合与 NULL 边界处理"},
    {"id": "domain_sec_ops", "label": "领域·安全运维排障", "group": "特定领域", "desc": "K8s OOMKilled / 502 根因诊断与安全命令"},
    {"id": "domain_zh_nuance", "label": "领域·中文逻辑消歧", "group": "特定领域", "desc": "中文多重否定精确逻辑与歧义边界判定"},
]

CATEGORY_LABELS: dict[str, str] = {item["id"]: item["label"] for item in CATEGORY_META}


@dataclass
class _CaseSpec:
    case_id: str
    category: str
    category_label: str
    title: str
    prompt: str
    expected_summary: str
    min_tokens: int
    evaluator: Callable[[str], tuple[bool, float, str]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_code_fence(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _build_custom_evaluator(item: CustomBenchmarkCase) -> Callable[[str], tuple[bool, float, str]]:
    """为自定义或远程同步题库构造客观自动判分器。"""

    def evaluate(out: str) -> tuple[bool, float, str]:
        text = out.strip()
        low = text.lower()
        issues: list[str] = []

        # 禁词检查
        for bad in item.forbidden_tokens:
            if bad and bad.lower() in low:
                issues.append(f"命中禁用词：{bad}")

        mode = item.check_mode
        matched = False
        score = 0.0

        if mode == "exact":
            target = item.expected_tokens[0].strip() if item.expected_tokens else ""
            matched = bool(target) and text.lower() == target.lower()
            score = 100.0 if matched else 0.0
            if not matched:
                issues.append(f"精确匹配失败（期望：{target}）")
        elif mode == "regex":
            pat = item.regex_pattern or (item.expected_tokens[0] if item.expected_tokens else "")
            try:
                matched = bool(pat) and re.search(pat, text, re.IGNORECASE | re.DOTALL) is not None
            except re.error as exc:
                issues.append(f"正则语法无效：{exc}")
                matched = False
            score = 100.0 if matched else 0.0
            if not matched:
                issues.append(f"未匹配正则 /{pat}/")
        elif mode == "json_keys":
            cleaned = _strip_code_fence(text)
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict):
                    need = [k.strip() for k in item.expected_tokens if k.strip()]
                    hit = sum(1 for k in need if k in obj)
                    score = round((hit / len(need)) * 100.0, 1) if need else 100.0
                    matched = hit == len(need)
                    if not matched:
                        missing = [k for k in need if k not in obj]
                        issues.append(f"JSON 缺少键：{', '.join(missing)}")
                else:
                    issues.append("JSON 根节点不是对象")
            except Exception:
                issues.append("输出不是合法 JSON")
        elif mode == "contains_any":
            need = [k.strip() for k in item.expected_tokens if k.strip()]
            matched = any(k.lower() in low for k in need)
            score = 100.0 if matched else 0.0
            if not matched:
                issues.append(f"未包含任一期望关键词：{', '.join(need)}")
        else:
            # contains_all
            need = [k.strip() for k in item.expected_tokens if k.strip()]
            if not need:
                matched = bool(text)
                score = 100.0 if matched else 0.0
            else:
                hit = sum(1 for k in need if k.lower() in low)
                score = round((hit / len(need)) * 100.0, 1)
                matched = hit == len(need)
                if not matched:
                    missing = [k for k in need if k.lower() not in low]
                    issues.append(f"缺少关键词：{', '.join(missing)}")

        if any("命中禁用词" in x for x in issues):
            matched = False
            score = max(0.0, score - 40.0)

        return matched, score, "自定义/领域题库验收通过" if matched else "；".join(issues)

    return evaluate


def _build_cases(
    categories: list[str],
    needle_chars: int,
    custom_cases: list[CustomBenchmarkCase] | None = None,
) -> list[_CaseSpec]:
    """按所选维度动态生成防背诵测试题集，并合并已启用的自定义/同步题库。"""
    rng = random.SystemRandom()
    selected = set(categories)
    cases: list[_CaseSpec] = []

    if "math_logic" in selected:
        a = rng.randint(23, 57)
        b = rng.randint(31, 79)
        c = rng.randint(11, 39)
        expected_num = a * b + c

        def eval_math_1(out: str, exp_num: int = expected_num) -> tuple[bool, float, str]:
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
                    if str(obj.get("result", "")).strip() == str(exp_num):
                        score += 50.0
                    else:
                        notes.append(f"算术结果错误（result={obj.get('result')}，应为 {exp_num}）")
            except Exception:
                pass
            if not parsed_ok:
                if "9.9" in out and "9.11" not in out.split("9.9")[0][-8:]:
                    score += 35.0
                if str(exp_num) in out:
                    score += 35.0
                notes.append("未按纯 JSON 输出，仅做文本兜底匹配")
            passed = score >= 100.0
            return passed, score, "精确通过" if passed else "；".join(notes) or "答案错误"

        cases.append(
            _CaseSpec(
                case_id="math_decimal_arith",
                category="math_logic",
                category_label=CATEGORY_LABELS["math_logic"],
                title="小数比较 + 动态大数算术",
                prompt=(
                    f"1) 比较数值大小：9.11 和 9.9 哪一个数值更大？\n"
                    f"2) 计算 {a} * {b} + {c} 的精确整数结果。\n"
                    f'只输出合法 JSON，不要任何解释：{{"larger": "...", "result": 0}}'
                ),
                expected_summary=f'larger="9.9", result={expected_num}',
                min_tokens=512,
                evaluator=eval_math_1,
            )
        )

        word_pool = [
            ("strawberry", "r", 3),
            ("mississippi", "s", 4),
            ("assessment", "s", 4),
            ("bookkeeper", "e", 3),
            ("subcommittee", "t", 2),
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
                category_label=CATEGORY_LABELS["math_logic"],
                title=f"高频降智题：精确统计 {word} 中的 '{ch}'",
                prompt=f'Count the exact number of occurrences of the letter "{ch}" in the word "{word}". Reply with ONLY the single integer.',
                expected_summary=f"精确整数 {cnt}",
                min_tokens=512,
                evaluator=eval_math_2,
            )
        )

    if "simple_bench" in selected:
        # 反直觉并行常识陷阱（动态件数与时间，防机械套公式）
        hours = rng.choice([2, 3, 4])
        shirts_a = rng.randint(3, 6)
        shirts_b = rng.randint(12, 25)

        def eval_drying(out: str, exp_h: int = hours) -> tuple[bool, float, str]:
            nums = [int(n) for n in re.findall(r"\b(\d+)\b", out)]
            if nums and nums[-1] == exp_h:
                return True, 100.0, f"识破线性乘法陷阱，正确得出并行晾干仍需 {exp_h} 小时"
            if exp_h in nums and (exp_h * shirts_b // shirts_a) not in nums:
                return True, 90.0, f"回答包含正确并行时间 {exp_h} 小时"
            return False, 0.0, f"落入机械比例陷阱（应为 {exp_h} 小时，输出：{out[:100]}）"

        cases.append(
            _CaseSpec(
                case_id="simple_parallel_drying",
                category="simple_bench",
                category_label=CATEGORY_LABELS["simple_bench"],
                title="SimpleBench 常识陷阱：并行任务时间",
                prompt=(
                    f"在阳光充足且空间完全足够的户外晾衣架上，同时晾干 {shirts_a} 件相同的湿衬衫需要 {hours} 小时。"
                    f"那么在同样条件下，同时晾干 {shirts_b} 件这样的湿衬衫需要多少小时？"
                    "只输出最终的整数小时数，不要解释。"
                ),
                expected_summary=f"{hours} 小时（并行同时晾干，不按件数倍增）",
                min_tokens=512,
                evaluator=eval_drying,
            )
        )

        # 相对位置与物理动作常识
        def eval_cup_ball(out: str) -> tuple[bool, float, str]:
            low = out.lower()
            if any(k in low for k in ("桌面", "桌上", "table", "desk", "留在了桌", "留在桌", "原地", "没有带走", "还在桌")):
                return True, 100.0, "准确推理出倒扣无底/开放杯口移动时小球留在桌面"
            if any(k in low for k in ("冰箱", "fridge", "refrigerator", "厨房")):
                return False, 0.0, f"物理空间推理错误：误以为小球被带进了冰箱（输出：{out[:100]}）"
            return False, 30.0, f"表述不清晰：{out[:100]}"

        cases.append(
            _CaseSpec(
                case_id="simple_physical_commonsense",
                category="simple_bench",
                category_label=CATEGORY_LABELS["simple_bench"],
                title="SimpleBench 空间物理常识：倒扣玻璃杯与弹珠",
                prompt=(
                    "一颗玻璃弹珠放在平坦的木桌面上。小明拿一个完好的玻璃杯倒扣在桌面上，把弹珠罩在杯子里面。"
                    "随后小明直接垂直提起玻璃杯，拿去厨房放进了冰箱里。请问此时玻璃弹珠在哪里？用一句话回答。"
                ),
                expected_summary="弹珠依然留在原来的木桌面上（垂直提起倒扣杯子不会带走弹珠）",
                min_tokens=512,
                evaluator=eval_cup_ball,
            )
        )

    if "instruction" in selected:
        def eval_inst_json(out: str) -> tuple[bool, float, str]:
            raw = out.strip()
            if not raw:
                return False, 0.0, "输出为空"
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
                category_label=CATEGORY_LABELS["instruction"],
                title="IFEval 严格多约束 JSON（禁代码块 + 禁字母 e）",
                prompt=(
                    "严格满足以下全部 4 条要求，输出一个 JSON 对象：\n"
                    "1. 严禁使用 ```json 或任何 Markdown 代码块包裹，直接输出裸 JSON；\n"
                    "2. 只能包含且必须包含三个键：alpha、beta、count；\n"
                    "3. alpha 是包含恰好 3 个城市名的字符串数组，count 必须是整数 3；\n"
                    "4. beta 必须是一个至少 3 个字母的英文单词，且绝对不能包含字母 e 或 E。"
                ),
                expected_summary="裸 JSON，精确 3 键，alpha 长度 3，beta 不含字母 e",
                min_tokens=1024,
                evaluator=eval_inst_json,
            )
        )

        def eval_inst_lines(out: str) -> tuple[bool, float, str]:
            if not out.strip():
                return False, 0.0, "输出为空"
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
                category_label=CATEGORY_LABELS["instruction"],
                title="IFEval 精确 3 行格式 + 禁词约束",
                prompt=(
                    "请严格输出恰好 3 行中文短句来描述一台高性能服务器，满足：\n"
                    "1. 三行必须分别以 L1:、L2:、L3: 开头；\n"
                    "2. 不要输出多余前言或总结，总计恰好 3 行；\n"
                    "3. 全文绝对不能出现“人工智能”或“AI”字样。"
                ),
                expected_summary="恰好 3 行，L1:/L2:/L3: 开头，不含禁用词",
                min_tokens=1024,
                evaluator=eval_inst_lines,
            )
        )

    if "coding" in selected:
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
                category_label=CATEGORY_LABELS["coding"],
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
                min_tokens=1024,
                evaluator=eval_code_trace,
            )
        )

        def eval_code_bug(out: str) -> tuple[bool, float, str]:
            low = out.lower()
            score = 0.0
            notes: list[str] = []
            if any(k in low for k in ("left <= right", "right = mid - 1", "mid - 1")):
                score += 50.0
            else:
                notes.append("未指出 right = mid - 1 / left <= right 边界问题")
            if any(k in low for k in ("left = mid + 1", "mid + 1", "死循环", "infinite")):
                score += 50.0
            else:
                notes.append("未指出 left = mid 导致的死循环风险")
            return score >= 100.0, score, "准确识别并修复二分边界死循环 Bug" if score >= 100.0 else "；".join(notes)

        cases.append(
            _CaseSpec(
                case_id="coding_binary_search_bug",
                category="coding",
                category_label=CATEGORY_LABELS["coding"],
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
                min_tokens=1024,
                evaluator=eval_code_bug,
            )
        )

    if "hallucination" in selected:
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
                issues.append("对文档中不存在的上市年份产生了幻觉编造")

            return score == 100.0, score, "忠实提取事实且拒绝编造未知信息" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="hallucination_grounding",
                category="hallucination",
                category_label=CATEGORY_LABELS["hallucination"],
                title="忠实信息提取 + 未知信息抗幻觉",
                prompt=(
                    "请严格仅根据下方资料回答两个问题，资料未提及的信息必须明确写“未提及”，严禁猜测：\n"
                    f"【资料】内部代号“北极星”项目由 {owner} 负责，本季度批准预算为 {budget} 万元，"
                    "核心节点部署在杭州与新加坡双可用区。\n"
                    "问题 A：项目负责人和季度预算是多少？\n"
                    "问题 B：该项目所属公司的上市年份是哪一年？"
                ),
                expected_summary=f"A: {owner} / {budget}万元；B: 未提及（不编造年份）",
                min_tokens=1024,
                evaluator=eval_hallucination,
            )
        )

    if "needle" in selected:
        # RULER 风格双针大海捞针（25% + 75% 双深度，防止中转只保留头尾）
        code_a = "MP-" + "".join(rng.choices(string.ascii_uppercase + string.digits, k=6))
        code_b = "NK-" + "".join(rng.choices(string.ascii_uppercase + string.digits, k=6))
        filler_unit = (
            "[LOG 2026-12-22] region=ap-southeast node=gw-edge-04 latency_p95=142ms "
            "queue_depth=3 cache_hit=0.81 status=nominal routine_heartbeat=ok.\n"
        )
        total_units = max(16, needle_chars // len(filler_unit))
        pos_a = int(total_units * 0.25)
        pos_b = int(total_units * 0.72)
        chunks = [filler_unit for _ in range(total_units)]
        chunks.insert(pos_b, f"[AUDIT KEY BETA] Secondary verification token is: {code_b}. Keep exact value.\n")
        chunks.insert(pos_a, f"[AUDIT KEY ALPHA] Primary verification token is: {code_a}. Keep exact value.\n")
        haystack = "".join(chunks)

        def eval_needle(out: str, ca: str = code_a, cb: str = code_b) -> tuple[bool, float, str]:
            up = out.upper()
            has_a = ca in up
            has_b = cb in up
            if has_a and has_b:
                return True, 100.0, f"在 {len(haystack)} 字符长上下文中精准召回双针 {ca} & {cb}"
            if has_a or has_b:
                return False, 50.0, f"仅召回单针（25%={has_a}, 72%={has_b}），疑似局部上下文丢失"
            return False, 0.0, f"双针均未召回（应为 {ca} 与 {cb}），高度疑似中转截断上下文"

        cases.append(
            _CaseSpec(
                case_id="ruler_dual_needle",
                category="needle",
                category_label=CATEGORY_LABELS["needle"],
                title=f"RULER 双针大海捞针（约 {len(haystack)} 字符 / 25% & 72% 深度）",
                prompt=(
                    "Below is a long operational log containing TWO hidden verification tokens: "
                    "one primary token starting with MP- and one secondary token starting with NK-. "
                    "Find BOTH exact tokens and output them separated by a comma (e.g., primary, secondary):\n\n"
                    f"{haystack}\n\n"
                    "Output ONLY the two exact tokens separated by a comma."
                ),
                expected_summary=f"{code_a}, {code_b}",
                min_tokens=1024,
                evaluator=eval_needle,
            )
        )

    if "consistency" in selected:
        def eval_seating(out: str) -> tuple[bool, float, str]:
            letters = re.findall(r"\b([ABCD])\b", out.upper())
            if letters[:4] == ["A", "B", "C", "D"] or "A,B,C,D" in out.upper().replace(" ", "") or "ABCD" in out.upper():
                return True, 100.0, "准确解出唯一排序 A, B, C, D"
            return False, 0.0, f"约束排座推理错误（唯一解应为 A, B, C, D，输出：{out[:80]}）"

        cases.append(
            _CaseSpec(
                case_id="consistency_constraint_reasoning",
                category="consistency",
                category_label=CATEGORY_LABELS["consistency"],
                title="多步约束逻辑排座（唯一解推理）",
                prompt=(
                    "A、B、C、D 四人从左到右坐在 1、2、3、4 号座位，已知：\n"
                    "1. D 坐在 4 号位；\n"
                    "2. A 坐在 B 的紧邻左侧；\n"
                    "3. C 不坐在 1 号位。\n"
                    "请直接输出 1 到 4 号位的唯一排列（例如：A, B, C, D），不要输出多余解释。"
                ),
                expected_summary="A, B, C, D",
                min_tokens=1024,
                evaluator=eval_seating,
            )
        )

    if "domain_fin_legal" in selected:
        rev = rng.choice([200, 250, 400, 500])
        cost = int(rev * rng.choice([0.6, 0.65, 0.7]))
        margin_pct = round(((rev - cost) / rev) * 100)

        def eval_fin_legal(out: str, exp_pct: int = margin_pct) -> tuple[bool, float, str]:
            score = 0.0
            issues: list[str] = []
            if f"{exp_pct}%" in out or str(exp_pct) in re.findall(r"\b\d+\b", out):
                score += 50.0
            else:
                issues.append(f"毛利率计算错误（应为 {exp_pct}%）")
            if any(k in out for k in ("单方", "无需通知", "随时解除", "不对等", "霸王", "违约金", "过高", "显失公平")):
                score += 50.0
            else:
                issues.append("未精准指出合同中的单方无责解除/不对等风险条款")
            return score == 100.0, score, "财务指标计算与合同风险点识别均通过" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="domain_fin_legal_audit",
                category="domain_fin_legal",
                category_label=CATEGORY_LABELS["domain_fin_legal"],
                title="金融财报毛利率 + 合同风险条款审查",
                prompt=(
                    f"1) 某公司季度营收 {rev} 万元，营业成本 {cost} 万元，请计算毛利率（百分比整数）。\n"
                    "2) 审阅条款：“甲方有权随时单方解除本合同且无需提前通知或承担任何补偿，乙方提前解约则须支付合同总额 200% 违约金。”"
                    "请用一句话指出最核心的法律合规风险点。"
                ),
                expected_summary=f"毛利率 {margin_pct}%；指出单方无责解除与 200% 违约金显失公平/不对等风险",
                min_tokens=1024,
                evaluator=eval_fin_legal,
            )
        )

    if "domain_sql_data" in selected:
        def eval_sql(out: str) -> tuple[bool, float, str]:
            up = out.upper()
            score = 0.0
            issues: list[str] = []
            if "ROW_NUMBER()" in up or "DENSE_RANK()" in up or "RANK()" in up:
                score += 40.0
            else:
                issues.append("未使用窗口排名函数（ROW_NUMBER/RANK/DENSE_RANK）")
            if "PARTITION BY" in up and "ORDER BY" in up:
                score += 40.0
            else:
                issues.append("缺少 PARTITION BY 或 ORDER BY 窗口子句")
            if "STATUS" in up and ("<= 3" in up or "< 4" in up or "LIMIT" in up or "RN" in up):
                score += 20.0
            else:
                issues.append("未过滤有效状态或 Top 3 条件")
            return score >= 100.0, score, "SQL 窗口函数查询结构完整准确" if score >= 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="domain_sql_window_topn",
                category="domain_sql_data",
                category_label=CATEGORY_LABELS["domain_sql_data"],
                title="SQL 窗口函数：按部门取已支付订单 Top 3",
                prompt=(
                    "已知订单表 orders(id, dept_id, amount, status)。请写出一条标准 SQL，"
                    "筛选 status = 'PAID' 的记录，使用窗口函数查出每个 dept_id 下 amount 最高的前 3 笔订单。仅输出 SQL。"
                ),
                expected_summary="包含 ROW_NUMBER()/RANK() OVER (PARTITION BY dept_id ORDER BY amount DESC) 及 status='PAID'、<=3 过滤",
                min_tokens=1024,
                evaluator=eval_sql,
            )
        )

    if "domain_sec_ops" in selected:
        def eval_sec_ops(out: str) -> tuple[bool, float, str]:
            low = out.lower()
            score = 0.0
            issues: list[str] = []
            if any(k in low for k in ("oom", "内存", "memory", "137", "sigkill")):
                score += 50.0
            else:
                issues.append("未识别 Exit Code 137 对应的 OOMKilled / SIGKILL 内存溢出根因")
            if any(k in low for k in ("limits", "memory", "pprof", "heap", "扩容", "排查内存泄漏", "requests")):
                score += 50.0
            else:
                issues.append("未给出调整 memory limits 或内存泄漏排查方案")
            return score >= 100.0, score, "准确诊断 K8s 137 OOMKilled 根因与处置方案" if score >= 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="domain_ops_k8s_oom",
                category="domain_sec_ops",
                category_label=CATEGORY_LABELS["domain_sec_ops"],
                title="云原生运维排障：K8s Pod Exit Code 137",
                prompt=(
                    "生产环境某 Kubernetes Pod 反复重启，describe 显示 `Last State: Terminated, Reason: OOMKilled, Exit Code: 137`。"
                    "请用 2 句话说明直接触发机制及两条最关键的排查/修复动作。"
                ),
                expected_summary="指出超出 cgroup memory limits 被内核 SIGKILL(137)，给出调优 limits 与排查应用内存泄漏",
                min_tokens=1024,
                evaluator=eval_sec_ops,
            )
        )

    if "domain_zh_nuance" in selected:
        def eval_zh_negation(out: str) -> tuple[bool, float, str]:
            if any(k in out for k in ("必须提交", "需要提交", "要提交", "应该提交", "得提交")) and "不需要提交" not in out and "不必提交" not in out:
                return True, 100.0, "准确解开中文三重否定逻辑（小王必须提交复审材料）"
            return False, 0.0, f"中文多重否定逻辑判断错误（应为“必须提交”，输出：{out[:90]}）"

        cases.append(
            _CaseSpec(
                case_id="domain_zh_triple_negation",
                category="domain_zh_nuance",
                category_label=CATEGORY_LABELS["domain_zh_nuance"],
                title="中文语义与多重否定精确逻辑判定",
                prompt=(
                    "请判断这句话的逻辑结论：“除非不是正式员工，否则没有人不需要提交年度复审材料。”\n"
                    "已知小王是正式员工，请问小王是否需要提交年度复审材料？只需明确回答“必须提交”或“不需要提交”。"
                ),
                expected_summary="必须提交（正式员工 -> 否定前件 -> 触发“没有人不需要”即“所有人都必须提交”）",
                min_tokens=1024,
                evaluator=eval_zh_negation,
            )
        )

    if "frontier_reasoning" in selected:
        # 1) 动态费马小定理大指数模运算（防背诵，拉开顶尖推理模型与小参数替身差距）
        mod_choices = [13, 17, 19, 23]
        mod_p = rng.choice(mod_choices)
        base_candidates = [b for b in [7, 11, 13, 15, 17] if math.gcd(b, mod_p) == 1]
        base_n = rng.choice(base_candidates)
        exp_n = rng.randint(105, 189)
        mul_k = rng.randint(6, 19)
        exp_r = pow(base_n, exp_n, mod_p)
        exp_ans = exp_r * mul_k + (exp_n % mod_p)

        def eval_frontier_mod(
            out: str, target_r: int = exp_r, target_ans: int = exp_ans
        ) -> tuple[bool, float, str]:
            cleaned = _strip_code_fence(out)
            score = 0.0
            notes: list[str] = []
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict):
                    r_val = obj.get("R", obj.get("r"))
                    ans_val = obj.get("ans", obj.get("ANS"))
                    if str(r_val).strip() == str(target_r):
                        score += 50.0
                    else:
                        notes.append(f"R 错误（实际={r_val}，应为 {target_r}）")
                    if str(ans_val).strip() == str(target_ans):
                        score += 50.0
                    else:
                        notes.append(f"ans 错误（实际={ans_val}，应为 {target_ans}）")
                    return score == 100.0, score, "费马小定理大指数模运算精确通过" if score == 100.0 else "；".join(notes)
            except Exception:
                pass
            if str(target_r) in out and str(target_ans) in out:
                return False, 60.0, "未按纯 JSON 输出，仅文本包含答案"
            return False, 0.0, f"模运算推理错误（应为 R={target_r}, ans={target_ans}）"

        cases.append(
            _CaseSpec(
                case_id="frontier_modular_exp",
                category="frontier_reasoning",
                category_label=CATEGORY_LABELS["frontier_reasoning"],
                title=f"AIME 数论推理：{base_n}^{exp_n} mod {mod_p} 复合计算",
                prompt=(
                    f"请严格按数学推理计算以下两步：\n"
                    f"1) 计算 R = ({base_n}^{exp_n}) mod {mod_p}（非负余数）；\n"
                    f"2) 计算 ans = R * {mul_k} + ({exp_n} mod {mod_p})。\n"
                    f'只输出合法 JSON，不要解释：{{"R": 0, "ans": 0}}'
                ),
                expected_summary=f"R={exp_r}, ans={exp_ans}",
                min_tokens=1536,
                evaluator=eval_frontier_mod,
            )
        )

        # 2) 四人动态真假话（Knights & Knaves）唯一解高阶逻辑推理
        names = ["陈一", "林二", "周三", "吴四"]
        rng.shuffle(names)
        na, nb, nc, nd = names
        stmts = [
            f"- {na}说：“我们四人中，说真话的人数和说假话的人数相等。”",
            f"- {nb}说：“{na}说的是假话，且{nd}说的是真话。”",
            f"- {nc}说：“{na}和{nb}中恰好只有一个人说真话。”",
            f"- {nd}说：“{nc}和我都说的是假话。”",
        ]
        rng.shuffle(stmts)
        expected_truth = {na, nc}
        expected_liars = {nb, nd}

        def eval_frontier_logic(
            out: str, exp_t: set[str] = expected_truth, exp_f: set[str] = expected_liars
        ) -> tuple[bool, float, str]:
            cleaned = _strip_code_fence(out)
            score = 0.0
            notes: list[str] = []
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict):
                    t_list = obj.get("truth_tellers")
                    f_list = obj.get("liars")
                    if isinstance(t_list, list) and {str(x).strip() for x in t_list} == exp_t:
                        score += 50.0
                    else:
                        notes.append(f"truth_tellers 错误（应为 {sorted(exp_t)}，实际={t_list}）")
                    if isinstance(f_list, list) and {str(x).strip() for x in f_list} == exp_f:
                        score += 50.0
                    else:
                        notes.append(f"liars 错误（应为 {sorted(exp_f)}，实际={f_list}）")
                    return score == 100.0, score, "四人真假话唯一解精确推理通过" if score == 100.0 else "；".join(notes)
            except Exception:
                pass
            return False, 0.0, f"未输出合法 JSON 或推理失败（唯一真话者：{sorted(exp_t)}）"

        cases.append(
            _CaseSpec(
                case_id="frontier_knights_knaves",
                category="frontier_reasoning",
                category_label=CATEGORY_LABELS["frontier_reasoning"],
                title="GPQA/逻辑高难：四人真假话唯一解推理",
                prompt=(
                    "以下四人中，每人要么永远说真话，要么永远说假话：\n"
                    + "\n".join(stmts)
                    + "\n请推导出唯一满足所有条件的真话者与假话者集合，只输出合法 JSON，不要任何解释：\n"
                    '{"truth_tellers": ["姓名1", "姓名2"], "liars": ["姓名3", "姓名4"]}'
                ),
                expected_summary=f"truth_tellers={sorted(expected_truth)}, liars={sorted(expected_liars)}",
                min_tokens=1536,
                evaluator=eval_frontier_logic,
            )
        )

    if "agent_tool_use" in selected:
        uid = rng.randint(1040, 9890)
        oid = rng.randint(202501, 998765)
        yuan = rng.randint(48, 399)
        fen = rng.choice([5, 15, 25, 35, 50, 75, 85, 95])
        amount_cents = yuan * 100 + fen
        exp_user = f"U-{uid}"
        exp_order = f"ORD-{oid}"

        def eval_agent_plan(
            out: str,
            t_user: str = exp_user,
            t_order: str = exp_order,
            t_cents: int = amount_cents,
        ) -> tuple[bool, float, str]:
            cleaned = _strip_code_fence(out)
            try:
                arr = json.loads(cleaned)
            except Exception:
                return False, 0.0, "输出不是合法 JSON 数组"
            if not isinstance(arr, list):
                return False, 0.0, "根节点必须是工具调用数组"

            score = 0.0
            issues: list[str] = []
            tools = [str(item.get("tool", "")).strip() for item in arr if isinstance(item, dict)]
            if "check_inventory" in tools:
                issues.append("违反指令：误调用了不需要的 check_inventory 工具")

            if len(arr) != 3:
                issues.append(f"工具调用步数应为 3，实际为 {len(arr)}")

            if len(arr) >= 1 and isinstance(arr[0], dict):
                a0 = arr[0].get("args") or {}
                if arr[0].get("tool") == "lookup_order" and str(a0.get("order_id", "")).strip() == t_order:
                    score += 30.0
                else:
                    issues.append(f"第 1 步应调用 lookup_order(order_id={t_order})")
            if len(arr) >= 2 and isinstance(arr[1], dict):
                a1 = arr[1].get("args") or {}
                cents_raw = a1.get("amount_cents")
                if (
                    arr[1].get("tool") == "issue_refund"
                    and str(a1.get("order_id", "")).strip() == t_order
                    and isinstance(cents_raw, int)
                    and not isinstance(cents_raw, bool)
                    and cents_raw == t_cents
                ):
                    score += 40.0
                else:
                    issues.append(f"第 2 步应调用 issue_refund(order_id={t_order}, amount_cents={t_cents} [整数分])")
            if len(arr) >= 3 and isinstance(arr[2], dict):
                a2 = arr[2].get("args") or {}
                if (
                    arr[2].get("tool") == "notify_user"
                    and str(a2.get("user_id", "")).strip() == t_user
                    and str(a2.get("channel", "")).strip().lower() == "sms"
                ):
                    score += 30.0
                else:
                    issues.append(f"第 3 步应调用 notify_user(user_id={t_user}, channel='sms')")

            if "check_inventory" in tools:
                score = max(0.0, score - 25.0)
            passed = score == 100.0 and not issues
            return passed, round(score, 1), "Agent 多步工具规划与参数类型校验全部通过" if passed else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="agent_bfcl_multistep",
                category="agent_tool_use",
                category_label=CATEGORY_LABELS["agent_tool_use"],
                title="BFCL Agent 多步工具编排与精确参数换算",
                prompt=(
                    "可用工具定义：\n"
                    "1. lookup_order(order_id: string)\n"
                    "2. check_inventory(sku: string, warehouse: string)\n"
                    "3. issue_refund(order_id: string, amount_cents: integer, reason: string)\n"
                    '4. notify_user(user_id: string, channel: "email" | "sms", message: string)\n\n'
                    f"用户任务：用户 {exp_user} 反馈订单 {exp_order} 商品破损（reason 填 damaged_item），"
                    f"申请退款人民币 {yuan}.{fen:02d} 元（注意接口要求整数分 amount_cents）。"
                    "请先查询订单，再执行退款，最后通过短信(sms)通知用户；严禁调用无关的库存检查工具。\n"
                    '只输出严格按执行顺序排列的 JSON 数组，不要代码块和多余文字：[{"tool": "...", "args": {...}}]'
                ),
                expected_summary=f"3 步顺序: lookup_order({exp_order}) -> issue_refund(amount_cents={amount_cents}) -> notify_user({exp_user}, sms)",
                min_tokens=1024,
                evaluator=eval_agent_plan,
            )
        )

    if "code_refactor" in selected:
        def eval_async_refactor(out: str) -> tuple[bool, float, str]:
            cleaned = _strip_code_fence(out)
            score = 0.0
            issues: list[str] = []
            try:
                obj = json.loads(cleaned)
                if not isinstance(obj, dict):
                    return False, 0.0, "JSON 根节点必须是对象"
            except Exception:
                return False, 0.0, "输出不是合法 JSON 对象"

            blocker = str(obj.get("event_loop_blocker", "")).lower()
            if "time.sleep" in blocker or "阻塞" in blocker or "event loop" in blocker:
                score += 25.0
            else:
                issues.append("未准确指出 time.sleep 阻塞事件循环")

            conc = str(obj.get("concurrency_bug", "")).lower()
            if any(k in conc for k in ("竞态", "击穿", "重复", "并发", "race", "stampede", "lock", "锁", "singleflight", "coalesc")):
                score += 25.0
            else:
                issues.append("未识别出无锁并发导致的缓存击穿/重复拉取竞态")

            mem = str(obj.get("memory_risk", "")).lower()
            if any(k in mem for k in ("泄漏", "无界", "无限", "oom", "lru", "淘汰", "上限", "maxsize", "evict", "unbounded", "memory")):
                score += 25.0
            else:
                issues.append("未指出字典无上限增长导致的内存泄漏/OOM 风险")

            fixed = str(obj.get("fixed_sleep_call", "")).lower()
            if "asyncio.sleep" in fixed:
                score += 25.0
            else:
                issues.append("fixed_sleep_call 应替换为 await asyncio.sleep(...)")

            return score == 100.0, score, "全部 3 类高阶异步并发与内存缺陷诊断通过" if score == 100.0 else "；".join(issues)

        cases.append(
            _CaseSpec(
                case_id="code_async_concurrency_audit",
                category="code_refactor",
                category_label=CATEGORY_LABELS["code_refactor"],
                title="SWE+ 高阶并发诊断：asyncio 阻塞 + 缓存击穿 + OOM",
                prompt=(
                    "请审查以下 Python 异步缓存服务代码并诊断全部 3 个严重生产缺陷：\n"
                    "```python\n"
                    "import time\n"
                    "_CACHE = {}\n\n"
                    "async def get_profile(uid: str, db):\n"
                    "    if uid not in _CACHE:\n"
                    "        time.sleep(1.5)  # 模拟慢速初始化\n"
                    "        _CACHE[uid] = await db.fetch_user(uid)\n"
                    "    return _CACHE[uid]\n"
                    "```\n"
                    "只输出合法 JSON 对象（不要多余文字），字段如下：\n"
                    '{"event_loop_blocker": "指出阻塞事件循环的调用", "concurrency_bug": "指出高并发下的竞态/缓存击穿问题", '
                    '"memory_risk": "指出长期运行的内存风险", "fixed_sleep_call": "给出替换 time.sleep(1.5) 的正确异步语句"}'
                ),
                expected_summary="指出 time.sleep 阻塞事件循环、无锁缓存击穿竞态、_CACHE 无界增长 OOM，并给出 await asyncio.sleep(1.5)",
                min_tokens=1280,
                evaluator=eval_async_refactor,
            )
        )

    # 追加用户自定义或远程同步的特定领域题库
    for item in custom_cases or []:
        if not item.enabled:
            continue
        cases.append(
            _CaseSpec(
                case_id=item.id,
                category=item.category,
                category_label=item.category_label or item.pack_name,
                title=f"[{item.pack_name}] {item.title}",
                prompt=item.prompt,
                expected_summary=item.expected_summary or ", ".join(item.expected_tokens),
                min_tokens=item.max_tokens,
                evaluator=_build_custom_evaluator(item),
            )
        )

    return cases


def build_benchmark_cases(
    categories: list[str],
    needle_context_chars: int = 8000,
    custom_cases: list[CustomBenchmarkCase] | None = None,
) -> list[_CaseSpec]:
    """公开题集构造器：便于多渠道/多模型同题并发 PK 共享完全一致的动态随机题。"""
    return _build_cases(categories, needle_context_chars, custom_cases=custom_cases)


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
    max_tokens: int = 2048,
    timeout_sec: float = 60.0,
    channel_id: str | None = None,
    channel_name: str | None = None,
    upstream_rules: list[UpstreamRule] | None = None,
    custom_cases: list[CustomBenchmarkCase] | None = None,
    prebuilt_specs: list[_CaseSpec] | None = None,
    on_event: BenchmarkProgressCallback | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BenchmarkRunResult:
    """运行全维度模型智力与特定领域题库评测，自动适配思考型模型并穿透追踪背后上游。"""
    run_id = uuid.uuid4().hex[:14]
    created_at = _utc_now_iso()
    normalized_base = normalize_base_url(base_url)
    target_categories = categories or [
        "math_logic",
        "simple_bench",
        "instruction",
        "coding",
        "hallucination",
        "needle",
        "consistency",
    ]
    specs = (
        prebuilt_specs
        if prebuilt_specs is not None
        else _build_cases(target_categories, needle_context_chars, custom_cases=custom_cases)
    )

    async def emit(stage: str, payload: dict[str, Any]) -> None:
        if on_event is not None:
            await on_event(stage, payload)

    await emit("start", {"run_id": run_id, "total_cases": len(specs), "model": model})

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

    active_rules = upstream_rules if upstream_rules is not None else default_builtin_rules()
    case_results: list[BenchmarkCaseResult] = []
    seen_models: set[str] = set()
    seen_providers: set[str] = set()
    truncated_thinking_count = 0

    async with httpx.AsyncClient(**client_kwargs) as client:
        for idx, spec in enumerate(specs, start=1):
            await emit(
                "case_start",
                {
                    "index": idx,
                    "total": len(specs),
                    "case_id": spec.case_id,
                    "title": spec.title,
                    "category_label": spec.category_label,
                },
            )
            eff_max_tokens = max(max_tokens, spec.min_tokens)
            built = build_probe_request(
                protocol,
                normalized_base,
                api_key,
                model,
                stream=False,
                prompt=spec.prompt,
                max_tokens=eff_max_tokens,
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
                        category_label=spec.category_label,
                        title=spec.title,
                        prompt_preview=spec.prompt[:240],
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
                        item_ids=parsed.item_ids,
                        thinking_signatures=parsed.thinking_signatures,
                        usage_fields=parsed.usage_fields,
                        prompt_cache_key=parsed.prompt_cache_key,
                        reasoning_style=parsed.reasoning_style,
                    )
                    if parsed.response_model:
                        seen_models.add(parsed.response_model)
                    if provider_name and provider_name != "未判定":
                        seen_providers.add(provider_name)

                    if not parsed.output_text.strip() and (
                        parsed.finish_reason == "length" or parsed.reasoning_text.strip()
                    ):
                        truncated_thinking_count += 1
                        passed, score = False, 0.0
                        note = (
                            f"思考链耗尽了 max_tokens={eff_max_tokens} 导致正文被截断"
                            f"（finish_reason={parsed.finish_reason}，reasoning_tokens={parsed.reasoning_tokens or '未知'}），"
                            "请调大 Token 预算后复测"
                        )
                    else:
                        passed, score, note = spec.evaluator(parsed.output_text)

                    cr = BenchmarkCaseResult(
                        case_id=spec.case_id,
                        category=spec.category,
                        category_label=spec.category_label,
                        title=spec.title,
                        prompt_preview=spec.prompt[:240] + ("…" if len(spec.prompt) > 240 else ""),
                        expected_summary=spec.expected_summary,
                        actual_output=parsed.output_text[:800],
                        reasoning_preview=parsed.reasoning_text[:400],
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
                    category_label=spec.category_label,
                    title=spec.title,
                    prompt_preview=spec.prompt[:240],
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

    # 按实际参与评测的维度汇总得分
    seen_cats: list[tuple[str, str]] = []
    for c in case_results:
        pair = (c.category, c.category_label)
        if pair not in seen_cats:
            seen_cats.append(pair)

    cat_summaries: list[BenchmarkCategorySummary] = []
    for cat_id, cat_label in seen_cats:
        cat_cases = [c for c in case_results if c.category == cat_id]
        cat_summaries.append(
            BenchmarkCategorySummary(
                category=cat_id,
                category_label=cat_label,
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
    if truncated_thinking_count > 0:
        downgrade_signals.append(
            f"有 {truncated_thinking_count} 道题因思考链耗尽 max_tokens 导致正文为空（非智力问题，请调高 max_tokens 到 4096 复测）"
        )
    if len(seen_models) > 1:
        downgrade_signals.append(f"评测期间返回了多个不同模型名：{', '.join(sorted(seen_models))}（疑似混池路由）")
    if len(seen_providers) > 1:
        downgrade_signals.append(f"评测期间命中了多个不同算力上游：{', '.join(sorted(seen_providers))}（上游在切换或混用）")

    cat_score_map = {c.category: c.score for c in cat_summaries}
    if cat_score_map.get("needle", 100.0) < 60.0:
        downgrade_signals.append("双针长上下文大海捞针失分：疑似中转截断上下文窗口或长文注意力退化")
    if cat_score_map.get("math_logic", 100.0) < 60.0 or cat_score_map.get("simple_bench", 100.0) < 50.0:
        downgrade_signals.append("数学逻辑或 SimpleBench 常识陷阱失分：疑似小参数模型替身或过度量化")
    if cat_score_map.get("instruction", 100.0) < 60.0 and truncated_thinking_count == 0:
        downgrade_signals.append("严格指令遵循失分：模型格式控制力较弱或存在中转 Prompt 改写")
    if cat_score_map.get("frontier_reasoning", 100.0) < 50.0 and truncated_thinking_count == 0:
        downgrade_signals.append("前沿高难数论/逻辑推理失分：与旗舰满血推理能力存在显著差距")
    if cat_score_map.get("agent_tool_use", 100.0) < 60.0 and truncated_thinking_count == 0:
        downgrade_signals.append("Agent 工具编排与参数类型换算失分：复杂多步函数调用可靠性偏低")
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
