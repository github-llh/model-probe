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
                            channel_id=ch.id,
                            channel_name=ch.name,
                            route_label=f"monitor:{proto.value}",
                            upstream_rules=rules,
                        )
                        for proto in grp.protocols
                    ]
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
