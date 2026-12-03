"""Model-backed interpretation for Feishu recruiting messages."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from secrets import compare_digest

import psycopg
from fastapi import APIRouter, Header, HTTPException
from starlette.concurrency import run_in_threadpool

from agents.llm_client import build_chain, invoke_with_retry
from core.logging_config import get_logger
from core.model_settings import get_model_config, use_model_config
from feishu_bot.language import LanguageDecision, LanguageRequest
from server.storage import feishu_settings


router = APIRouter(prefix="/api/feishu/internal", tags=["feishu"])
logger = get_logger(__name__)
_CHINA_TIME = timezone(timedelta(hours=8))
_SOURCE_ARGUMENTS = {"parse_job": "job_text", "import_interview": "question"}


async def interpret_language(body: LanguageRequest) -> LanguageDecision:
    """Return a validated decision for a trusted caller without executing it."""
    inputs = {
        "today": datetime.now(_CHINA_TIME).date().isoformat(),
        "context": json.dumps(body.context, ensure_ascii=False, separators=(",", ":")),
        "text": json.dumps(body.text, ensure_ascii=False),
    }
    try:
        async with asyncio.timeout(20):
            config = await run_in_threadpool(get_model_config)
            with use_model_config(config):
                raw = await invoke_with_retry(build_chain("feishu_conversation", LanguageDecision), inputs)
            decision = LanguageDecision.model_validate(raw)
            for call in decision.calls:
                field = _SOURCE_ARGUMENTS.get(call.name)
                excerpt = getattr(call.arguments, field) if field else None
                if excerpt is not None and excerpt not in body.text:
                    raise ValueError("导入片段不在本轮消息原文中。")
            return decision
    except Exception as error:
        logger.warning("feishu_language_interpretation_failed", error_type=type(error).__name__)
        raise HTTPException(502, "飞书对话理解暂不可用，请稍后重试。") from None


@router.post("/interpret", response_model=LanguageDecision)
async def interpret(body: LanguageRequest, x_hopewise_internal_token: str = Header(default="")) -> LanguageDecision:
    try:
        token = (await run_in_threadpool(feishu_settings.load_config)).internal_token
    except (psycopg.Error, feishu_settings.FeishuConfigError):
        raise HTTPException(503, "飞书接入配置暂不可用。") from None
    if not token or not compare_digest(token.encode(), x_hopewise_internal_token.encode()):
        raise HTTPException(403, "该接口仅供授权的飞书服务使用。")
    return await interpret_language(body)
