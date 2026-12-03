"""Owner-scoped report excerpts for the local Feishu worker."""
from __future__ import annotations

import asyncio
import json
from secrets import compare_digest
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from agents.llm_client import build_chain, invoke_with_retry
from core.model_settings import get_model_config, use_model_config
from server.routes.history import read_batch
from server.storage import feishu_settings


router = APIRouter(prefix="/api/feishu/internal", tags=["feishu"])


class PriorTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=1000)


class ReportQuestion(BaseModel):
    batch_id: UUID
    candidate_id: UUID
    question: str = Field(min_length=1, max_length=1500)
    recent: list[PriorTurn] = Field(default_factory=list, max_length=6)


class ReportAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=900)
    evidence_ids: list[str] = Field(default_factory=list, max_length=4)


def report_evidence(row: dict, review: dict) -> list[dict]:
    analysis = row.get("analysis") or {}
    items = []
    for entry in [*(analysis.get("dimensions") or []), *(analysis.get("required_checks") or [])]:
        quote = str(entry.get("evidence") or "").strip()
        if not quote or entry.get("evidence_status") == "unverified":
            continue
        location = entry.get("location") or {}
        if not location and entry.get("evidence_status") != "verified":
            continue
        items.append({"id": f"R{len(items) + 1}", "label": entry.get("name") or entry.get("requirement"),
                      "quote": quote[:350], "source": location.get("label") or "简历",
                      "page": location.get("page")})
        if len(items) == 16:
            break

    confirmed = review.get("confirmed") or {}
    exchanges = confirmed.get("exchanges") or []
    for entry in (confirmed.get("question_assessments") or [])[:8]:
        number = entry.get("exchange_index") or 0
        quote = entry.get("quote") or ""
        if quote and 0 < number <= len(exchanges) and quote in exchanges[number - 1].get("answer", ""):
            items.append({"id": f"I{number}", "label": exchanges[number - 1]["question"],
                          "quote": quote[:350], "source": f"已审核面试问答第 {number} 题"})
    return items


@router.post("/report-question")
async def report_question(body: ReportQuestion, x_hopewise_internal_token: str = Header(default="")):
    try:
        token = (await run_in_threadpool(feishu_settings.load_config)).internal_token
    except (psycopg.Error, feishu_settings.FeishuConfigError):
        raise HTTPException(503, "飞书接入配置暂不可用。") from None
    if not token or not compare_digest(token.encode(), x_hopewise_internal_token.encode()):
        raise HTTPException(403, "该接口仅供授权的飞书服务使用。")
    batch = await run_in_threadpool(read_batch, body.batch_id)
    target = str(body.candidate_id)
    row = next((entry for entry in batch["candidates"] if entry["candidate_id"] == target), None)
    if row is None:
        raise HTTPException(404, "当前批次找不到该候选人。")
    review = (batch.get("interview_reviews") or {}).get(target) or {}
    evidence = report_evidence(row, review)
    insufficient = {"answer": "当前报告没有足够的证据回答这个问题，可以在面试时核实。", "evidence": []}
    if not evidence:
        return insufficient
    try:
        config = await run_in_threadpool(get_model_config)
        async with asyncio.timeout(30):
            with use_model_config(config):
                result = await invoke_with_retry(build_chain("feishu_report_question", ReportAnswer), {
                    "job": str(batch.get("role") or "")[:100],
                    "question": body.question, "recent": json.dumps([x.model_dump() for x in body.recent], ensure_ascii=False),
                    "evidence": json.dumps(evidence, ensure_ascii=False),
                })
        answer = ReportAnswer.model_validate(result)
    except Exception:
        raise HTTPException(502, "报告问答暂不可用，仍可查看原报告和推荐理由。") from None
    allowed = {item["id"]: item for item in evidence}
    if not answer.evidence_ids or any(ref not in allowed for ref in answer.evidence_ids):
        return insufficient
    return {"answer": answer.answer, "evidence": [allowed[ref] for ref in dict.fromkeys(answer.evidence_ids)]}
