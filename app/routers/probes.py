"""模型探测路由：即时深检、SSE 实时探测、直连 vs 代理对比、并发压测与批量矩阵。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.config import settings
from app.db import ProbeDatabase
from app.enums import ProtocolType
from app.probe.engine import (
    fetch_upstream_models,
    run_batch_matrix,
    run_concurrency_probe,
    run_proxy_compare,
    run_single_probe,
)
from app.probe.prompt_audit import run_hidden_prompt_audit
from app.schemas import (
    BatchMatrixRequest,
    BatchMatrixResponse,
    ChannelModelsResponse,
    ConcurrencyProbeRequest,
    ConcurrencyProbeResponse,
    ProbeResult,
    PromptAuditHistorySummary,
    PromptAuditReport,
    PromptAuditRequest,
    ProxyCompareRequest,
    ProxyCompareResponse,
    QuickProbeRequest,
)
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/probes", tags=["probes"])


class AdhocModelsRequest(BaseModel):
    """临时不保存渠道直接拉取上游模型列表的请求。"""

    channel_id: str | None = None
    protocol: ProtocolType | None = None
    base_url: str | None = None
    api_key: str | None = None
    proxy_url: str | None = None
    custom_headers: dict[str, str] = Field(default_factory=dict)


def _get_db(request: Request) -> ProbeDatabase:
    return request.app.state.db


def _resolve_target(
    db: ProbeDatabase,
    *,
    channel_id: str | None,
    protocol: ProtocolType | None,
    base_url: str | None,
    api_key: str | None,
    proxy_url: str | None,
    custom_headers: dict[str, str],
) -> tuple[ProtocolType, str, str, str | None, dict[str, str], str | None, str | None]:
    """合并已保存渠道与本次临时覆盖字段。"""
    channel = db.get_channel(channel_id) if channel_id else None
    if channel_id and channel is None:
        raise HTTPException(status_code=404, detail=f"渠道不存在: {channel_id}")

    final_protocol = protocol or (channel.protocol if channel else ProtocolType.OPENAI_CHAT)
    final_base_url = (base_url or "").strip() or (channel.base_url if channel else "")
    if not final_base_url:
        raise HTTPException(status_code=422, detail="必须提供 base_url 或选择已保存渠道")

    final_api_key = api_key if (api_key is not None and api_key != "") else (channel.api_key if channel else "")
    final_proxy = (
        proxy_url.strip()
        if (proxy_url is not None and proxy_url.strip())
        else (channel.proxy_url if channel else None)
    )
    merged_headers = dict(channel.custom_headers if channel else {})
    merged_headers.update(custom_headers)

    return (
        final_protocol,
        final_base_url,
        final_api_key,
        final_proxy,
        merged_headers,
        channel.id if channel else None,
        channel.name if channel else None,
    )


@router.post("/models", response_model=ChannelModelsResponse)
async def fetch_adhoc_models(payload: AdhocModelsRequest, request: Request) -> ChannelModelsResponse:
    """临时拉取指定上游的可用模型列表，便于快速选择模型做探测。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, _, _ = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=payload.proxy_url,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    return await fetch_upstream_models(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        proxy_url=proxy_url,
        custom_headers=headers,
        transport=transport,
    )


@router.post("/quick", response_model=ProbeResult)
async def quick_probe(payload: QuickProbeRequest, request: Request) -> ProbeResult:
    """同步返回完整结果的单点深检接口。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=payload.proxy_url,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    route_label = payload.route_label or ("proxy" if proxy_url else "direct")
    result = await run_single_probe(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        proxy_url=proxy_url,
        custom_headers=headers,
        timeout_sec=payload.timeout_sec,
        stream=payload.stream,
        deep_penetrate=payload.deep_penetrate,
        capabilities=payload.capabilities,
        channel_id=ch_id,
        channel_name=ch_name,
        route_label=route_label,
        transport=transport,
        upstream_rules=db.list_upstream_rules(),
    )
    if payload.save_history:
        db.save_probe_result(result)
    return result


@router.post("/quick/stream")
async def quick_probe_stream(payload: QuickProbeRequest, request: Request) -> StreamingResponse:
    """通过 SSE 实时推送每个探测阶段进度，并在末尾返回完整 ProbeResult。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=payload.proxy_url,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    route_label = payload.route_label or ("proxy" if proxy_url else "direct")

    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def on_event(stage: str, detail: dict[str, Any]) -> None:
        await queue.put((stage, detail))

    async def runner() -> None:
        try:
            result = await run_single_probe(
                protocol=protocol,
                base_url=base_url,
                api_key=api_key,
                model=payload.model.strip(),
                proxy_url=proxy_url,
                custom_headers=headers,
                timeout_sec=payload.timeout_sec,
                stream=payload.stream,
                deep_penetrate=payload.deep_penetrate,
                capabilities=payload.capabilities,
                channel_id=ch_id,
                channel_name=ch_name,
                route_label=route_label,
                on_event=on_event,
                transport=transport,
                upstream_rules=db.list_upstream_rules(),
            )
            if payload.save_history:
                db.save_probe_result(result)
            await queue.put(("result", result.model_dump(mode="json")))
        except Exception as exc:
            await queue.put(("error", {"message": str(exc)}))
        finally:
            await queue.put(None)

    async def event_generator() -> AsyncGenerator[str, None]:
        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev_name, ev_data = item
                yield f"event: {ev_name}\ndata: {json.dumps(ev_data, ensure_ascii=False)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/compare-proxy", response_model=ProxyCompareResponse)
async def compare_proxy(payload: ProxyCompareRequest, request: Request) -> ProxyCompareResponse:
    """直连 vs 自定义代理出口双路对比探测。"""
    db = _get_db(request)
    protocol, base_url, api_key, _, headers, ch_id, ch_name = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=None,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    resp = await run_proxy_compare(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        proxy_url=payload.proxy_url.strip(),
        custom_headers=headers,
        timeout_sec=payload.timeout_sec,
        stream=payload.stream,
        deep_penetrate=payload.deep_penetrate,
        capabilities=payload.capabilities,
        channel_id=ch_id,
        channel_name=ch_name,
        transport=transport,
        upstream_rules=db.list_upstream_rules(),
    )
    db.save_probe_result(resp.direct)
    db.save_probe_result(resp.proxied)
    return resp


@router.post("/concurrency", response_model=ConcurrencyProbeResponse)
async def concurrency_probe(
    payload: ConcurrencyProbeRequest,
    request: Request,
) -> ConcurrencyProbeResponse:
    """并发压测：识别限流拐点、延迟分位数与上游轮询飘移。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=payload.proxy_url,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    bounded = min(payload.concurrency, settings.max_concurrency)
    return await run_concurrency_probe(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        concurrency=bounded,
        proxy_url=proxy_url,
        custom_headers=headers,
        timeout_sec=payload.timeout_sec,
        stream=payload.stream,
        channel_id=ch_id,
        channel_name=ch_name,
        transport=transport,
        upstream_rules=db.list_upstream_rules(),
    )


@router.post("/batch", response_model=BatchMatrixResponse)
async def batch_matrix(payload: BatchMatrixRequest, request: Request) -> BatchMatrixResponse:
    """批量多渠道/多模型横向对比探测。"""
    db = _get_db(request)
    resolved_targets = []
    for item in payload.targets:
        protocol, base_url, api_key, proxy_url, headers, ch_id, ch_name = _resolve_target(
            db,
            channel_id=item.channel_id,
            protocol=item.protocol,
            base_url=item.base_url,
            api_key=item.api_key,
            proxy_url=item.proxy_url,
            custom_headers=item.custom_headers,
        )
        enriched = item.model_copy(
            update={"channel_id": ch_id, "channel_name": item.channel_name or ch_name}
        )
        resolved_targets.append((enriched, protocol, base_url, api_key, proxy_url, headers))

    transport = getattr(request.app.state, "http_transport", None)
    bounded = min(payload.concurrency, settings.max_concurrency)
    batch = await run_batch_matrix(
        resolved_targets=resolved_targets,
        concurrency=bounded,
        timeout_sec=payload.timeout_sec,
        stream=payload.stream,
        deep_penetrate=payload.deep_penetrate,
        capabilities=payload.capabilities,
        transport=transport,
        upstream_rules=db.list_upstream_rules(),
    )
    if payload.save_history:
        for res in batch.results:
            db.save_probe_result(res)
    return batch


@router.post("/audit-prompt", response_model=PromptAuditReport)
async def audit_hidden_prompt(
    payload: PromptAuditRequest,
    request: Request,
) -> PromptAuditReport:
    """15 路隐藏 Prompt 注入与模型验真底裤深度审计，自动持久化保存报告。"""
    db = _get_db(request)
    protocol, base_url, api_key, proxy_url, headers, _, _ = _resolve_target(
        db,
        channel_id=payload.channel_id,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        proxy_url=payload.proxy_url,
        custom_headers=payload.custom_headers,
    )
    transport = getattr(request.app.state, "http_transport", None)
    report = await run_hidden_prompt_audit(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=payload.model.strip(),
        proxy_url=proxy_url,
        custom_headers=headers,
        timeout_sec=payload.timeout_sec,
        upstream_rules=db.list_upstream_rules(),
        transport=transport,
    )
    db.save_prompt_audit(report)
    return report


@router.get("/audit-prompt/history", response_model=list[PromptAuditHistorySummary])
async def list_prompt_audit_history(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> list[PromptAuditHistorySummary]:
    """列出已持久化的 15 路底裤透视审计报告历史。"""
    return _get_db(request).list_prompt_audits(limit=limit)


@router.get("/audit-prompt/{audit_id}", response_model=PromptAuditReport)
async def get_prompt_audit_detail(audit_id: str, request: Request) -> PromptAuditReport:
    """获取单次 15 路底裤透视完整报告详情。"""
    rep = _get_db(request).get_prompt_audit(audit_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="取证报告不存在")
    return rep


@router.delete("/audit-prompt/{audit_id}")
async def delete_prompt_audit(audit_id: str, request: Request) -> dict[str, bool]:
    """删除单条 15 路底裤透视历史报告。"""
    ok = _get_db(request).delete_prompt_audit(audit_id)
    if not ok:
        raise HTTPException(status_code=404, detail="取证报告不存在")
    return {"ok": True}
