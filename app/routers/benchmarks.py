"""模型智力检测、防降智评测与可扩展/远程同步题库管理路由。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.db import ProbeDatabase
from app.enums import ProtocolType
from app.probe.benchmark import (
    BUILTIN_BANK_UPDATED_AT,
    BUILTIN_BANK_VERSION,
    CATEGORY_META,
    build_benchmark_cases,
    run_intelligence_benchmark,
)
from app.schemas import (
    BenchmarkBankInfo,
    BenchmarkHistorySummary,
    BenchmarkPackImportRequest,
    BenchmarkPkRequest,
    BenchmarkRunRequest,
    BenchmarkRunResult,
    CustomBenchmarkCase,
    CustomBenchmarkCaseCreate,
    LeaderboardEntry,
)

router = APIRouter(prefix="/api/benchmarks", tags=["benchmarks"])


def _get_db(request: Request) -> ProbeDatabase:
    return request.app.state.db


def _resolve_bench_target(
    db: ProbeDatabase,
    payload: BenchmarkRunRequest,
) -> tuple[ProtocolType, str, str, str | None, dict[str, str], str | None, str | None]:
    channel = db.get_channel(payload.channel_id) if payload.channel_id else None
    if payload.channel_id and channel is None:
        raise HTTPException(status_code=404, detail=f"渠道不存在: {payload.channel_id}")

    final_protocol = payload.protocol or (channel.protocol if channel else ProtocolType.OPENAI_CHAT)
    final_base_url = (payload.base_url or "").strip() or (channel.base_url if channel else "")
    if not final_base_url:
        raise HTTPException(status_code=422, detail="必须提供 base_url 或选择已保存渠道")

    final_api_key = (
        payload.api_key
        if (payload.api_key is not None and payload.api_key != "")
        else (channel.api_key if channel else "")
    )
    final_proxy = (
        payload.proxy_url.strip()
        if (payload.proxy_url is not None and payload.proxy_url.strip())
        else (channel.proxy_url if channel else None)
    )
    merged_headers = dict(channel.custom_headers if channel else {})
    merged_headers.update(payload.custom_headers)

    return (
        final_protocol,
        final_base_url,
        final_api_key,
        final_proxy,
        merged_headers,
        channel.id if channel else None,
        channel.name if channel else None,
    )


# ======================== 题库版本、自定义题目与远程同步 ========================


@router.get("/bank", response_model=BenchmarkBankInfo)
async def get_benchmark_bank(request: Request) -> BenchmarkBankInfo:
    """获取内置题库版本、全部通用/特定领域维度，以及自定义/远程同步题库列表。"""
    db = _get_db(request)
    custom_all = db.list_custom_benchmark_cases(only_enabled=False)
    return BenchmarkBankInfo(
        builtin_version=BUILTIN_BANK_VERSION,
        builtin_updated_at=BUILTIN_BANK_UPDATED_AT,
        categories=CATEGORY_META,
        custom_cases_count=len(custom_all),
        enabled_custom_cases_count=sum(1 for c in custom_all if c.enabled),
        custom_cases=custom_all,
    )


@router.post("/bank/cases", response_model=CustomBenchmarkCase, status_code=201)
async def create_bank_case(
    payload: CustomBenchmarkCaseCreate,
    request: Request,
) -> CustomBenchmarkCase:
    return _get_db(request).create_custom_benchmark_case(payload)


@router.put("/bank/cases/{case_id}", response_model=CustomBenchmarkCase)
async def update_bank_case(
    case_id: str,
    payload: CustomBenchmarkCaseCreate,
    request: Request,
) -> CustomBenchmarkCase:
    updated = _get_db(request).update_custom_benchmark_case(case_id, payload)
    if updated is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return updated


@router.delete("/bank/cases/{case_id}")
async def delete_bank_case(case_id: str, request: Request) -> dict[str, bool]:
    ok = _get_db(request).delete_custom_benchmark_case(case_id)
    if not ok:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"ok": True}


@router.post("/bank/import", response_model=list[CustomBenchmarkCase])
async def import_bank_pack(
    payload: BenchmarkPackImportRequest,
    request: Request,
) -> list[CustomBenchmarkCase]:
    """导入 JSON 题库包，或从远程 URL（如 GitHub Raw / 内部题库服务）实时拉取同步题库。"""
    db = _get_db(request)
    cases_to_save = list(payload.cases)
    pack_id = payload.pack_id
    pack_name = payload.pack_name
    source_tag = "imported"

    if payload.url and payload.url.strip():
        target_url = payload.url.strip()
        if not target_url.startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="远程题库 URL 必须以 http:// 或 https:// 开头")
        transport = getattr(request.app.state, "http_transport", None)
        kwargs: dict[str, Any] = {"timeout": httpx.Timeout(15.0), "follow_redirects": True}
        if transport is not None:
            kwargs["transport"] = transport
        try:
            async with httpx.AsyncClient(**kwargs) as client:
                resp = await client.get(target_url)
                resp.raise_for_status()
                remote_data = resp.json()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"拉取远程题库失败：{exc}") from exc

        source_tag = f"url:{target_url[:60]}"
        raw_list: list[Any] = []
        if isinstance(remote_data, list):
            raw_list = remote_data
        elif isinstance(remote_data, dict):
            pack_id = pack_id or str(remote_data.get("pack_id") or remote_data.get("id") or "remote-pack")
            pack_name = pack_name or str(remote_data.get("pack_name") or remote_data.get("name") or "远程同步题库")
            raw_list = remote_data.get("cases") or remote_data.get("items") or []

        for entry in raw_list:
            if isinstance(entry, dict):
                cases_to_save.append(CustomBenchmarkCaseCreate.model_validate(entry))

    if not cases_to_save:
        raise HTTPException(status_code=422, detail="未提供可导入的题目列表")

    return db.upsert_imported_benchmark_pack(
        cases_to_save,
        pack_id=pack_id,
        pack_name=pack_name,
        source_tag=source_tag,
    )


# ======================== 智力评测执行与历史 ========================


@router.get("/categories")
async def list_benchmark_categories() -> list[dict[str, str]]:
    return CATEGORY_META


@router.post("/run", response_model=BenchmarkRunResult)
async def run_benchmark(payload: BenchmarkRunRequest, request: Request) -> BenchmarkRunResult:
    """同步运行模型智力检测套件并返回完整评分与逐题证据。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_bench_target(
        db, payload
    )
    transport = getattr(request.app.state, "http_transport", None)
    rules = db.list_upstream_rules()
    custom_cases = db.list_custom_benchmark_cases(only_enabled=True) if payload.include_custom_cases else []

    result = await run_intelligence_benchmark(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        proxy_url=proxy_url,
        custom_headers=headers,
        categories=payload.categories,
        needle_context_chars=payload.needle_context_chars,
        max_tokens=payload.max_tokens,
        timeout_sec=payload.timeout_sec,
        channel_id=ch_id,
        channel_name=ch_name,
        upstream_rules=rules,
        custom_cases=custom_cases,
        transport=transport,
    )
    if payload.save_history:
        db.save_benchmark_run(result)
    return result


@router.post("/run/stream")
async def run_benchmark_stream(payload: BenchmarkRunRequest, request: Request) -> StreamingResponse:
    """SSE 实时逐题推送模型智力评测进度、单题得分与最终综合报告。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_bench_target(
        db, payload
    )
    transport = getattr(request.app.state, "http_transport", None)
    rules = db.list_upstream_rules()
    custom_cases = db.list_custom_benchmark_cases(only_enabled=True) if payload.include_custom_cases else []

    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def on_event(stage: str, data: dict[str, Any]) -> None:
        await queue.put((stage, data))

    async def runner() -> None:
        try:
            res = await run_intelligence_benchmark(
                protocol=protocol,
                base_url=base_url,
                api_key=api_key,
                model=payload.model.strip(),
                proxy_url=proxy_url,
                custom_headers=headers,
                categories=payload.categories,
                needle_context_chars=payload.needle_context_chars,
                max_tokens=payload.max_tokens,
                timeout_sec=payload.timeout_sec,
                channel_id=ch_id,
                channel_name=ch_name,
                upstream_rules=rules,
                custom_cases=custom_cases,
                on_event=on_event,
                transport=transport,
            )
            if payload.save_history:
                db.save_benchmark_run(res)
        except Exception as exc:
            await queue.put(("error", {"message": str(exc)}))
        finally:
            await queue.put(None)

    async def event_gen() -> AsyncGenerator[str, None]:
        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev, data = item
                yield f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/history", response_model=list[BenchmarkHistorySummary])
async def list_benchmark_history(
    request: Request,
    limit: int = Query(default=40, ge=1, le=200),
) -> list[BenchmarkHistorySummary]:
    return _get_db(request).list_benchmark_history(limit=limit)


@router.get("/leaderboard", response_model=list[LeaderboardEntry])
async def get_benchmark_leaderboard(
    request: Request,
    sort_by: str = Query(default="best_score"),
    model_filter: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[LeaderboardEntry]:
    """按渠道+模型聚合历史智力评测并生成多维度可排序排行榜。"""
    return _get_db(request).get_benchmark_leaderboard(
        sort_by=sort_by,
        model_filter=model_filter,
        limit=limit,
    )


@router.post("/pk", response_model=list[BenchmarkRunResult])
async def run_benchmark_pk(
    payload: BenchmarkPkRequest,
    request: Request,
) -> list[BenchmarkRunResult]:
    """一键多渠道/多模型同题并发 PK：共享完全相同的动态随机题集保证 100% 公平对比。"""
    db = _get_db(request)
    transport = getattr(request.app.state, "http_transport", None)
    rules = db.list_upstream_rules()
    shared_specs = build_benchmark_cases(
        payload.categories,
        needle_context_chars=payload.needle_context_chars,
    )
    if not shared_specs:
        raise HTTPException(status_code=422, detail="所选评测维度未生成任何有效题目")

    resolved_targets = []
    for t in payload.targets:
        ch = db.get_channel(t.channel_id) if t.channel_id else None
        if t.channel_id and ch is None:
            raise HTTPException(status_code=404, detail=f"渠道不存在: {t.channel_id}")
        proto = t.protocol or (ch.protocol if ch else ProtocolType.OPENAI_CHAT)
        base_url = (t.base_url or "").strip() or (ch.base_url if ch else "")
        if not base_url:
            raise HTTPException(status_code=422, detail=f"目标 {t.model} 缺少 base_url 或渠道")
        api_key = t.api_key if (t.api_key is not None and t.api_key != "") else (ch.api_key if ch else "")
        proxy_url = (
            t.proxy_url.strip()
            if (t.proxy_url is not None and t.proxy_url.strip())
            else (ch.proxy_url if ch else None)
        )
        headers = dict(ch.custom_headers if ch else {})
        resolved_targets.append(
            (
                proto,
                base_url,
                api_key,
                t.model.strip(),
                proxy_url,
                headers,
                ch.id if ch else None,
                t.channel_name or (ch.name if ch else None),
            )
        )

    results = await asyncio.gather(
        *[
            run_intelligence_benchmark(
                protocol=proto,
                base_url=base_url,
                api_key=api_key,
                model=model_name,
                proxy_url=proxy_url,
                custom_headers=headers,
                categories=payload.categories,
                needle_context_chars=payload.needle_context_chars,
                max_tokens=payload.max_tokens,
                timeout_sec=payload.timeout_sec,
                channel_id=ch_id,
                channel_name=ch_name,
                upstream_rules=rules,
                prebuilt_specs=shared_specs,
                transport=transport,
            )
            for proto, base_url, api_key, model_name, proxy_url, headers, ch_id, ch_name in resolved_targets
        ]
    )

    if payload.save_history:
        for res in results:
            db.save_benchmark_run(res)

    ranked = sorted(results, key=lambda r: (-r.overall_score, r.avg_latency_ms))
    return ranked


@router.get("/{run_id}", response_model=BenchmarkRunResult)
async def get_benchmark_detail(run_id: str, request: Request) -> BenchmarkRunResult:
    detail = _get_db(request).get_benchmark_detail(run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return detail


@router.delete("/{run_id}")
async def delete_benchmark_run(run_id: str, request: Request) -> dict[str, bool]:
    ok = _get_db(request).delete_benchmark_run(run_id)
    if not ok:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return {"ok": True}
