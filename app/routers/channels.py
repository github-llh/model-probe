"""渠道配置管理路由（CRUD + 拉取上游可用模型列表）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.db import ProbeDatabase
from app.probe.engine import fetch_upstream_models
from app.schemas import ChannelCreate, ChannelModelsResponse, ChannelPublic, ChannelUpdate

router = APIRouter(prefix="/api/channels", tags=["channels"])


def _get_db(request: Request) -> ProbeDatabase:
    return request.app.state.db


@router.get("", response_model=list[ChannelPublic])
async def list_channels(request: Request) -> list[ChannelPublic]:
    db = _get_db(request)
    return [c.to_public() for c in db.list_channels()]


@router.post("", response_model=ChannelPublic, status_code=201)
async def create_channel(payload: ChannelCreate, request: Request) -> ChannelPublic:
    db = _get_db(request)
    try:
        record = db.create_channel(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return record.to_public()


@router.put("/{channel_id}", response_model=ChannelPublic)
async def update_channel(
    channel_id: str,
    payload: ChannelUpdate,
    request: Request,
) -> ChannelPublic:
    db = _get_db(request)
    try:
        updated = db.update_channel(channel_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="渠道不存在")
    return updated.to_public()


@router.delete("/{channel_id}")
async def delete_channel(channel_id: str, request: Request) -> dict[str, bool]:
    db = _get_db(request)
    deleted = db.delete_channel(channel_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="渠道不存在")
    return {"ok": True}


@router.post("/{channel_id}/models", response_model=ChannelModelsResponse)
async def refresh_channel_models(channel_id: str, request: Request) -> ChannelModelsResponse:
    """向已保存渠道请求 /v1/models（或 /v1beta/models），成功时自动更新渠道模型列表。"""
    db = _get_db(request)
    ch = db.get_channel(channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="渠道不存在")

    transport = getattr(request.app.state, "http_transport", None)
    resp = await fetch_upstream_models(
        protocol=ch.protocol,
        base_url=ch.base_url,
        api_key=ch.api_key,
        proxy_url=ch.proxy_url,
        custom_headers=ch.custom_headers,
        transport=transport,
    )
    if resp.ok and resp.models:
        merged = list(dict.fromkeys([*([ch.default_model] if ch.default_model else []), *resp.models]))
        db.update_channel(
            channel_id,
            ChannelUpdate(models=merged[:200], default_model=ch.default_model or resp.models[0]),
        )
    return resp
