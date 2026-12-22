"""Model Probe FastAPI 应用入口（API + 单端口前端静态产物托管）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import ProbeDatabase
from app.routers import benchmarks, channels, history, monitors, probes
from app.scheduler import MonitorScheduler


def create_app(
    *,
    db_path: Path | None = None,
    enable_scheduler: bool | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """构建 FastAPI 实例，支持测试场景注入独立数据库与自定义 Mock 传输层。"""
    resolved_db_path = db_path or settings.db_path
    use_scheduler = settings.enable_scheduler if enable_scheduler is None else enable_scheduler

    db = ProbeDatabase(resolved_db_path)
    scheduler = MonitorScheduler(db)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        if use_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()

    app = FastAPI(
        title="Model Probe",
        version="0.1.0",
        description="大模型上游链路透视与全维度状态检测台",
        lifespan=lifespan,
    )
    app.state.db = db
    app.state.scheduler = scheduler
    app.state.http_transport = http_transport

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5179",
            "http://localhost:5179",
            f"http://{settings.host}:{settings.port}",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, object]:
        dist_ready = (settings.frontend_dist_dir / "index.html").is_file()
        return {
            "ok": True,
            "service": "model-probe",
            "version": "0.1.0",
            "frontend_ready": dist_ready,
        }

    app.include_router(channels.router)
    app.include_router(probes.router)
    app.include_router(history.router)
    app.include_router(monitors.router)
    app.include_router(benchmarks.router)

    dist_dir = settings.frontend_dist_dir
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            return HTMLResponse(status_code=404, content="Not Found")
        index_html = dist_dir / "index.html"
        if index_html.is_file():
            candidate = dist_dir / full_path
            if full_path and candidate.is_file() and dist_dir in candidate.resolve().parents:
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))
        return HTMLResponse(
            content=(
                "<html><body style='font-family:system-ui;padding:32px'>"
                "<h2>Model Probe 后端已启动</h2>"
                "<p>尚未检测到前端构建产物 <code>app/static/dist/index.html</code>。</p>"
                "<p>请运行 <code>cd web &amp;&amp; pnpm build</code>，或直接访问 "
                "<a href='/docs'>/docs</a> 查看 API 文档。</p>"
                "</body></html>"
            )
        )

    return app


app = create_app()
