"""轻量异步后台巡检调度器：支持单渠道定时巡检与多协议上游切换监控组定时探测。"""

from __future__ import annotations

import asyncio
import logging
import time

from app.db import ProbeDatabase
from app.probe.engine import run_single_probe

logger = logging.getLogger(__name__)


class MonitorScheduler:
    """基于 asyncio 的零依赖定时巡检器，随 FastAPI lifespan 启停。"""

    def __init__(self, db: ProbeDatabase, tick_seconds: float = 15.0) -> None:
        self._db = db
        self._tick_seconds = tick_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._last_channel_run: dict[str, float] = {}
        self._last_group_run: dict[str, float] = {}

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="model-probe-monitor")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self._tick_once()
            except Exception as exc:
                logger.warning("定时巡检周期异常: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._tick_seconds)
            except asyncio.TimeoutError:
                continue

    async def _tick_once(self) -> None:
        now = time.monotonic()
        rules = self._db.list_upstream_rules()

        # 1. 多协议上游切换监控组定时探测
        groups = [g for g in self._db.list_monitor_groups() if g.enabled and g.protocols]
        for grp in groups:
            if (now - self._last_group_run.get(grp.id, 0.0)) < grp.interval_sec:
                continue
            ch = self._db.get_channel(grp.channel_id)
            if ch is None:
                continue
            self._last_group_run[grp.id] = now
            try:
                results = await asyncio.gather(
                    *[
                        run_single_probe(
                            protocol=proto,
                            base_url=ch.base_url,
                            api_key=ch.api_key,
                            model=grp.model,
                            proxy_url=ch.proxy_url,
                            custom_headers=ch.custom_headers,
                            stream=True,
                            deep_penetrate=(len(grp.protocols) == 1),
                            channel_id=ch.id,
                            channel_name=ch.name,
                            route_label=f"monitor:{proto.value}",
                            upstream_rules=rules,
                        )
                        for proto in grp.protocols
                    ]
                )
                from app.enums import ProbeStatus
                from app.schemas import PenetrationProbeEvidence

                direct_hits = [
                    r
                    for r in results
                    if r.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
                    and r.fingerprint.inferred_provider_id != "unclassified"
                ]
                if len({r.fingerprint.inferred_provider_id for r in direct_hits}) == 1 and direct_hits:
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
                                )
                            )
                for res in results:
                    self._db.save_probe_result(res)
                    self._db.record_monitor_observation(grp.id, res)
            except Exception as exc:
                logger.warning("监控组 %s 定时探测异常: %s", grp.name, exc)

        # 2. 单渠道健康巡检
        channels = [c for c in self._db.list_channels() if c.monitor_enabled and c.default_model]
        for ch in channels:
            if (now - self._last_channel_run.get(ch.id, 0.0)) < ch.monitor_interval_sec:
                continue
            self._last_channel_run[ch.id] = now
            try:
                result = await run_single_probe(
                    protocol=ch.protocol,
                    base_url=ch.base_url,
                    api_key=ch.api_key,
                    model=ch.default_model,
                    proxy_url=ch.proxy_url,
                    custom_headers=ch.custom_headers,
                    stream=True,
                    channel_id=ch.id,
                    channel_name=ch.name,
                    route_label="monitor",
                    upstream_rules=rules,
                )
                self._db.save_probe_result(result)
            except Exception as exc:
                logger.warning("巡检渠道 %s 失败: %s", ch.name, exc)
