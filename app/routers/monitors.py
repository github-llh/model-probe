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
    SwitchChangelogItem,
    SwitchChangelogPatch,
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
                # 若监控组仅配置了单协议，则开启自动穿透；多协议则直接复合同源结果避免重复请求
                deep_penetrate=(len(group.protocols) == 1),
                channel_id=ch.id,
                channel_name=ch.name,
                route_label=f"monitor:{proto.value}",
                transport=transport,
                upstream_rules=rules,
            )
            for proto in group.protocols
        ]
    )

    # 同源多协议穿透关联：当某条协议被网关改写未透传底层特征，而同轮其他协议已穿透命中一致上游时，自动补充穿透关联证据
    from app.enums import ProbeStatus
    from app.schemas import PenetrationProbeEvidence

    direct_hits = [
        r
        for r in results
        if r.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
        and r.fingerprint.inferred_provider_id != "unclassified"
    ]
    unique_hit_ids = {r.fingerprint.inferred_provider_id for r in direct_hits}
    if len(unique_hit_ids) == 1 and direct_hits:
        ref = direct_hits[0]
        peer_names = ", ".join(r.protocol.value for r in direct_hits)
        for res in results:
            if (
                res.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
                and res.fingerprint.inferred_provider_id == "unclassified"
            ):
                fp = res.fingerprint
                fp.inferred_provider_id = ref.fingerprint.inferred_provider_id
                fp.inferred_provider_name = ref.fingerprint.inferred_provider_name
                fp.inferred_provider_color = ref.fingerprint.inferred_provider_color
                fp.attribution_source = "cross_protocol"
                fp.confidence = max(fp.confidence, 0.85)
                note = f"本协议顶层 ID 被改写，经同轮 {peer_names} 协议穿透确认底层上游为 {ref.fingerprint.inferred_provider_name}"
                fp.attribution_evidences = list(dict.fromkeys([note, *fp.attribution_evidences]))[:8]
                fp.penetration_evidences.append(
                    PenetrationProbeEvidence(
                        method="cross_protocol",
                        label=f"同源跨协议穿透 ({peer_names})",
                        status="hit",
                        inferred_provider_id=ref.fingerprint.inferred_provider_id,
                        inferred_provider_name=ref.fingerprint.inferred_provider_name,
                        inferred_provider_color=ref.fingerprint.inferred_provider_color,
                        summary=note,
                        extracted={
                            "source_protocols": [r.protocol.value for r in direct_hits],
                            "thinking_signatures": ref.fingerprint.thinking_signatures[:3],
                            "item_ids": ref.fingerprint.item_ids[:3],
                        },
                    )
                )
                fp.verdict_summary = f"{fp.gateway_label} · 跨协议穿透确认：{fp.inferred_provider_name}"

    for res in results:
        db.save_probe_result(res)
        db.record_monitor_observation(group.id, res)

    dash = db.get_monitor_dashboard(group_id, hours=hours, slot_minutes=slot_minutes)
    assert dash is not None
    return dash


@router.post("/monitors/{group_id}/recompute", response_model=MonitorGroupDashboard)
async def recompute_monitor_history(
    group_id: str,
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    slot_minutes: int = Query(default=10, ge=5, le=60),
) -> MonitorGroupDashboard:
    """按当前生效的归属规则重算该监控组全部历史观测，清理旧规则误报并重建切换日志。"""
    db = _get_db(request)
    stats = db.recompute_monitor_group(group_id)
    if stats is None:
        raise HTTPException(status_code=404, detail="监控组不存在")
    dash = db.get_monitor_dashboard(group_id, hours=hours, slot_minutes=slot_minutes)
    assert dash is not None
    return dash


@router.patch("/monitors/switches/{event_id}", response_model=SwitchChangelogItem)
async def patch_switch_event(
    event_id: str,
    payload: SwitchChangelogPatch,
    request: Request,
) -> SwitchChangelogItem:
    """更新单条上游切换记录的人工备注。"""
    updated = _get_db(request).update_switch_event_note(event_id, payload.user_note)
    if updated is None:
        raise HTTPException(status_code=404, detail="切换记录不存在")
    return updated


@router.delete("/monitors/switches/{event_id}")
async def delete_switch_event(event_id: str, request: Request) -> dict[str, bool]:
    """删除单条误报或过期的上游切换记录。"""
    ok = _get_db(request).delete_switch_event(event_id)
    if not ok:
        raise HTTPException(status_code=404, detail="切换记录不存在")
    return {"ok": True}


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
