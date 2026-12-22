"""上游归属规则管理与通用多协议上游切换监控路由。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from app.db import ProbeDatabase
from app.probe.engine import run_single_probe
from app.schemas import (
    MonitorGroupCreate,
    MonitorGroupDashboard,
    MonitorGroupPublic,
    MonitorGroupUpdate,
    UpstreamRule,
    UpstreamRuleUpsert,
)

router = APIRouter(prefix="/api", tags=["monitors"])


def _get_db(request: Request) -> ProbeDatabase:
    return request.app.state.db


# ======================== 上游归属规则管理 ========================


@router.get("/rules", response_model=list[UpstreamRule])
async def list_rules(request: Request) -> list[UpstreamRule]:
    return _get_db(request).list_upstream_rules()


@router.post("/rules", response_model=UpstreamRule, status_code=201)
async def create_rule(payload: UpstreamRuleUpsert, request: Request) -> UpstreamRule:
    return _get_db(request).create_upstream_rule(payload)


@router.put("/rules/{rule_id}", response_model=UpstreamRule)
async def update_rule(
    rule_id: str,
    payload: UpstreamRuleUpsert,
    request: Request,
) -> UpstreamRule:
    updated = _get_db(request).update_upstream_rule(rule_id, payload)
    if updated is None:
        raise HTTPException(status_code=404, detail="归属规则不存在")
    return updated


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, request: Request) -> dict[str, bool]:
    ok = _get_db(request).delete_upstream_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail="归属规则不存在")
    return {"ok": True}


@router.post("/rules/reset-builtin", response_model=list[UpstreamRule])
async def reset_builtin_rules(request: Request) -> list[UpstreamRule]:
    return _get_db(request).reset_builtin_rules()


# ======================== 多协议上游切换监控组 ========================


@router.get("/monitors", response_model=list[MonitorGroupPublic])
async def list_monitors(request: Request) -> list[MonitorGroupPublic]:
    return _get_db(request).list_monitor_groups()


@router.post("/monitors", response_model=MonitorGroupPublic, status_code=201)
async def create_monitor(payload: MonitorGroupCreate, request: Request) -> MonitorGroupPublic:
    db = _get_db(request)
    try:
        return db.create_monitor_group(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/monitors/{group_id}", response_model=MonitorGroupPublic)
async def update_monitor(
    group_id: str,
    payload: MonitorGroupUpdate,
    request: Request,
) -> MonitorGroupPublic:
    db = _get_db(request)
    try:
        updated = db.update_monitor_group(group_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    return updated


@router.delete("/monitors/{group_id}")
async def delete_monitor(group_id: str, request: Request) -> dict[str, bool]:
    ok = _get_db(request).delete_monitor_group(group_id)
    if not ok:
        raise HTTPException(status_code=404, detail="监控组不存在")
    return {"ok": True}


@router.get("/monitors/{group_id}/dashboard", response_model=MonitorGroupDashboard)
async def get_monitor_dashboard(
    group_id: str,
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    slot_minutes: int = Query(default=10, ge=5, le=60),
) -> MonitorGroupDashboard:
    dash = _get_db(request).get_monitor_dashboard(group_id, hours=hours, slot_minutes=slot_minutes)
    if dash is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    return dash


@router.post("/monitors/{group_id}/probe-now", response_model=MonitorGroupDashboard)
async def probe_monitor_now(
    group_id: str,
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    slot_minutes: int = Query(default=10, ge=5, le=60),
) -> MonitorGroupDashboard:
    """立即对监控组绑定的全部协议并行执行一次上游归属探测并更新切换日志。"""
    db = _get_db(request)
    group = db.get_monitor_group(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    ch = db.get_channel(group.channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="监控组绑定的渠道不存在")

    rules = db.list_upstream_rules()
    transport = getattr(request.app.state, "http_transport", None)

    results = await asyncio.gather(
        *[
            run_single_probe(
                protocol=proto,
                base_url=ch.base_url,
                api_key=ch.api_key,
                model=group.model,
                proxy_url=ch.proxy_url,
                custom_headers=ch.custom_headers,
                stream=True,
                channel_id=ch.id,
                channel_name=ch.name,
                route_label=f"monitor:{proto.value}",
                transport=transport,
                upstream_rules=rules,
            )
            for proto in group.protocols
        ]
    )

    for res in results:
        db.save_probe_result(res)
        db.record_monitor_observation(group.id, res)

    dash = db.get_monitor_dashboard(group_id, hours=hours, slot_minutes=slot_minutes)
    assert dash is not None
    return dash


@router.get("/monitors/{group_id}/export/state")
async def export_monitor_state(group_id: str, request: Request) -> dict:
    """导出当前监控状态快照 JSON（对应 state.json）。"""
    dash = _get_db(request).get_monitor_dashboard(group_id)
    if dash is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    return dash.model_dump(mode="json")


@router.get("/monitors/{group_id}/export/history")
async def export_monitor_history(
    group_id: str,
    request: Request,
    limit: int = Query(default=500, ge=10, le=2000),
) -> dict:
    """导出监控组原始观测时间序列 JSON（对应 history.json）。"""
    db = _get_db(request)
    group = db.get_monitor_group(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    return {
        "group": group.model_dump(mode="json"),
        "observations": db.export_monitor_observations(group_id, limit=limit),
    }
