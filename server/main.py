"""
HopeWise Resume Copilot  |  FastAPI Application Entry Point
Handles REST routes + WebSocket for real-time progress.
"""
from __future__ import annotations

import asyncio
from importlib.util import find_spec
import os
import subprocess
import sys
from contextlib import asynccontextmanager, suppress

import psycopg
from fastapi import FastAPI, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_settings
from core.logging_config import get_logger, setup_logging
from core.model_settings import ModelSettingsError, load_model_config
from server.analysis_queue import run_queue
from server.interview_tasks import run_worker as run_interview_worker
from server.routes.interview_tasks import router as interview_tasks_router
from server.routes import history, jobs, resumes, settings as settings_router, themes, export as export_router
from server.routes.flywheel import router as flywheel_router
from server.routes.feishu_internal import router as feishu_internal_router
from server.routes.feishu_language import router as feishu_language_router
from server.routes.feishu_settings import router as feishu_settings_router
from server.routes.job_drafts import router as job_drafts_router
from server.ws.manager import manager
from server.storage import feishu_settings

setup_logging()
logger = get_logger(__name__)
settings = get_settings()


async def stop_feishu_worker(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            await asyncio.to_thread(process.wait, 5)
        except subprocess.TimeoutExpired:
            process.kill()
            await asyncio.to_thread(process.wait)


async def supervise_feishu():
    """Apply settings changes to the child, without restarting the workbench."""
    process = None
    revision = None
    retry_at = 0.0
    clock = asyncio.get_running_loop().time
    try:
        while True:
            try:
                config = await asyncio.to_thread(feishu_settings.load_config)
                if revision != config.revision:
                    await stop_feishu_worker(process)
                    process, revision, retry_at = None, config.revision, 0.0
                if process and process.poll() is not None:
                    process, retry_at = None, clock() + 12
                    current_state, _ = await asyncio.to_thread(feishu_settings.listener_status, config)
                    if current_state != "error":
                        await asyncio.to_thread(feishu_settings.record_listener, revision, "error",
                                                "监听进程已退出，后台将尝试重新启动。")
                if config.enabled and config.configured and process is None and clock() >= retry_at:
                    retry_at = clock() + 12
                    if find_spec("lark_oapi") is None:
                        await asyncio.to_thread(feishu_settings.record_listener, revision, "error",
                                                "当前 Python 未安装飞书 SDK，请安装 requirements-feishu.txt。")
                    else:
                        await asyncio.to_thread(feishu_settings.record_listener, revision, "starting")
                        process = subprocess.Popen(
                            [sys.executable, "-m", "feishu_bot.main", "--revision", revision],
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                        )
            except (psycopg.Error, OSError, feishu_settings.FeishuConfigError) as error:
                if clock() >= retry_at:
                    logger.warning("feishu_supervisor_unavailable", error_type=type(error).__name__)
                    retry_at = clock() + 12
            await asyncio.sleep(1)
    finally:
        await stop_feishu_worker(process)


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(settings.CACHE_DIR, exist_ok=True)
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    logger.info("ai_afs_started", model=settings.MODEL_NAME, concurrency=settings.MAX_CONCURRENCY)
    worker = asyncio.create_task(run_queue()) if settings.DATABASE_URL else None
    interview_worker = asyncio.create_task(run_interview_worker()) if settings.DATABASE_URL else None
    bot = asyncio.create_task(supervise_feishu()) if settings.DATABASE_URL else None
    try:
        yield
    finally:
        if interview_worker:
            interview_worker.cancel()
            with suppress(asyncio.CancelledError):
                await interview_worker
        if bot:
            bot.cancel()
            with suppress(asyncio.CancelledError):
                await bot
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
app.include_router(interview_tasks_router)
app.include_router(flywheel_router)
app.include_router(resumes.router)
app.include_router(export_router.router)
app.include_router(settings_router.router)
app.include_router(job_drafts_router)
app.include_router(feishu_internal_router)
app.include_router(feishu_language_router)
app.include_router(feishu_settings_router)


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
