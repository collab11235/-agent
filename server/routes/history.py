from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from core.config import get_settings
from models.schemas import CandidateResult
from server.export.analysis import html_report, word_report
from server.storage import history

router = APIRouter(prefix="/api/history", tags=["history"])


class BatchEdit(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    status: Literal["pending", "reviewed", "archived"]
    note: str = Field(default="", max_length=1500)


def _access(operation, *args):
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "分析历史需要配置 PostgreSQL。")
    try:
        return operation(*args)
    except psycopg.Error:
        raise HTTPException(503, "历史记录暂时无法访问。") from None


@router.get("")
def list_history():
    return _access(history.list_batches)


@router.get("/{key}")
def read_batch(key: UUID):
    row = _access(history.get_batch, key)
    if row is None:
        raise HTTPException(404, "找不到该分析批次。")
    return row


@router.patch("/{key}", status_code=204)
def edit_batch(key: UUID, edit: BatchEdit):
    title = edit.title.strip()
    if not title:
        raise HTTPException(422, "请填写批次名称。")
    if not _access(history.update_batch, key, {**edit.model_dump(), "title": title}):
        raise HTTPException(404, "找不到该分析批次。")


@router.delete("/{key}", status_code=204)
def remove_batch(key: UUID):
    if not _access(history.delete_batch, key):
        raise HTTPException(404, "找不到该分析批次。")


@router.get("/{key}/report/{candidate_id}.{format}")
def report(key: UUID, candidate_id: UUID, format: Literal["html", "docx"]):
    row = read_batch(key)
    candidate = next((c for c in row["candidates"] if c["candidate_id"] == str(candidate_id)), None)
    if not candidate or not candidate.get("analysis") or not candidate["analysis"].get("report"):
        raise HTTPException(404, "该候选人没有完整报告。")
    model = CandidateResult.model_validate(candidate)
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
    if format == "html":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
        return HTMLResponse(html_report(model, row["theme"], row["role"]), headers=headers)
    headers["Content-Disposition"] = 'attachment; filename="hopewise-resume-report.docx"'
    return Response(word_report(model, row["theme"], row["role"]), headers=headers,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
