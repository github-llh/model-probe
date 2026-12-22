"""模型智力检测、防降智与长上下文大海捞针评测路由。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.db import ProbeDatabase
from app.enums import ProtocolType
from app.probe.benchmark import CATEGORY_LABELS, run_intelligence_benchmark
from app.schemas import (
    BenchmarkHistorySummary,
    BenchmarkRunRequest,
    BenchmarkRunResult,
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


@router.get("/categories")
async def list_benchmark_categories() -> list[dict[str, str]]:
    return [{"id": k, "label": v} for k, v in CATEGORY_LABELS.items()]


@router.post("/run", response_model=BenchmarkRunResult)
async def run_benchmark(payload: BenchmarkRunRequest, request: Request) -> BenchmarkRunResult:
    """同步运行模型智力检测套件并返回完整评分与逐题证据。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_bench_target(
        db, payload
    )
    transport = getattr(request.app.state, "http_transport", None)
    rules = db.list_upstream_rules()
    result = await run_intelligence_benchmark(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        proxy_url=proxy_url,
        custom_headers=headers,
        categories=payload.categories,
        needle_context_chars=payload.needle_context_chars,
        timeout_sec=payload.timeout_sec,
        channel_id=ch_id,
        channel_name=ch_name,
        upstream_rules=rules,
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
                timeout_sec=payload.timeout_sec,
                channel_id=ch_id,
                channel_name=ch_name,
                upstream_rules=rules,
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


@router.get("/{run_id}", response_model=BenchmarkRunResult)
async def get_benchmark_detail(run_id: str, request: Request) -> BenchmarkRunResult:
    detail = _get_db(request).get_benchmark_detail(run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="评测记录不存在")
    return detail
