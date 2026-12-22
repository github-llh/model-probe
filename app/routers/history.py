"""历史记录、状态大盘、上游突变告警与 CSV/JSON 导出路由。"""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.db import ProbeDatabase
from app.enums import ProbeStatus
from app.schemas import (
    ChannelStatusOverview,
    DriftAlertItem,
    HistorySummaryItem,
    ProbeResult,
)

router = APIRouter(prefix="/api", tags=["history"])


def _get_db(request: Request) -> ProbeDatabase:
    return request.app.state.db


@router.get("/history", response_model=list[HistorySummaryItem])
async def list_history(
    request: Request,
    channel_id: str | None = None,
    model: str | None = None,
    status: ProbeStatus | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[HistorySummaryItem]:
    db = _get_db(request)
    return db.list_history(channel_id=channel_id, model=model, status=status, limit=limit)


@router.get("/history/{probe_id}", response_model=ProbeResult)
async def get_history_detail(probe_id: str, request: Request) -> ProbeResult:
    db = _get_db(request)
    detail = db.get_probe_detail(probe_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="探测记录不存在")
    return detail


@router.get("/history/export/csv", response_class=PlainTextResponse)
async def export_history_csv(
    request: Request,
    channel_id: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
) -> PlainTextResponse:
    """导出脱敏探测历史为 CSV 表格。"""
    db = _get_db(request)
    items = db.list_history(channel_id=channel_id, limit=limit)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "created_at",
            "channel_name",
            "protocol",
            "base_url",
            "model",
            "response_model",
            "model_match",
            "route_label",
            "status",
            "http_status",
            "resolved_ip",
            "gateway_label",
            "ttft_ms",
            "total_ms",
            "tps",
            "suspected_fake_stream",
            "status_reason",
        ]
    )
    for it in items:
        writer.writerow(
            [
                it.id,
                it.created_at,
                it.channel_name or "",
                it.protocol.value,
                it.base_url,
                it.model,
                it.response_model or "",
                "" if it.model_match is None else str(it.model_match),
                it.route_label,
                it.status.value,
                it.http_status or "",
                it.resolved_ip or "",
                it.gateway_label,
                it.ttft_ms if it.ttft_ms is not None else "",
                it.total_ms,
                it.tps if it.tps is not None else "",
                it.suspected_fake_stream,
                it.status_reason,
            ]
        )
    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="model-probe-history.csv"'},
    )


@router.get("/status/overview", response_model=list[ChannelStatusOverview])
async def status_overview(
    request: Request,
    points: int = Query(default=30, ge=5, le=60),
) -> list[ChannelStatusOverview]:
    db = _get_db(request)
    return db.get_status_overview(points_limit=points)


@router.get("/alerts", response_model=list[DriftAlertItem])
async def list_alerts(
    request: Request,
    only_unacked: bool = False,
    limit: int = Query(default=100, ge=1, le=300),
) -> list[DriftAlertItem]:
    db = _get_db(request)
    return db.list_alerts(only_unacked=only_unacked, limit=limit)


@router.post("/alerts/ack-all")
async def ack_all_alerts(request: Request) -> dict[str, int]:
    count = _get_db(request).acknowledge_all_alerts()
    return {"acknowledged": count}


@router.post("/alerts/{alert_id}/ack")
async def ack_alert(alert_id: str, request: Request) -> dict[str, bool]:
    db = _get_db(request)
    ok = db.acknowledge_alert(alert_id)
    if not ok:
        raise HTTPException(status_code=404, detail="告警不存在")
    return {"ok": True}
