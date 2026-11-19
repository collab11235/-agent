"""
HopeWise Resume Copilot  |  FastAPI Application Entry Point
Handles REST routes + WebSocket for real-time progress.
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress

import psycopg
from fastapi import FastAPI, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_settings
from core.logging_config import get_logger, setup_logging
from core.model_settings import ModelSettingsError, load_model_config
from server.analysis_queue import run_queue
from server.routes import history, jobs, resumes, settings as settings_router, themes, export as export_router
from server.routes.flywheel import router as flywheel_router
from server.ws.manager import manager

setup_logging()
logger = get_logger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(settings.CACHE_DIR, exist_ok=True)
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    logger.info("ai_afs_started", model=settings.MODEL_NAME, concurrency=settings.MAX_CONCURRENCY)
    worker = asyncio.create_task(run_queue()) if settings.DATABASE_URL else None
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        logger.info("ai_afs_shutdown")


app = FastAPI(
    title="简历分析 Agent",
    description="AI-powered Resume Filtering & Candidate Ranking System",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── REST Routers ──────────────────────────────────────────────────────────────
app.include_router(jobs.router)
app.include_router(themes.router)
app.include_router(history.router)
app.include_router(flywheel_router)
app.include_router(resumes.router)
app.include_router(export_router.router)
app.include_router(settings_router.router)


# ── WebSocket ─────────────────────────────────────────────────────────────────
@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    await manager.connect(session_id, websocket)
    logger.info("ws_client_connected", session_id=session_id)
    try:
        while True:
            # Keep connection alive; actual messages are sent server → client
            await websocket.receive_text()
    except WebSocketDisconnect:
        logger.info("ws_client_disconnected", session_id=session_id)
    finally:
        await manager.disconnect(session_id)


# ── Health check ──────────────────────────────────────────────────────────────
@app.get("/health")
async def health():
    try:
        model = load_model_config().model
    except ModelSettingsError:
        model = None
    return {"status": "ok", "app": "简历分析 Agent", "model": model}


@app.get("/api/status")
def system_status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not settings.DATABASE_URL:
        return {"status": "error", "detail": "尚未配置历史数据库。"}
    try:
        with psycopg.connect(settings.DATABASE_URL, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        return {"status": "error", "detail": "无法连接历史数据库。"}
    return {"status": "ok", "detail": "服务和历史数据库可访问。"}
