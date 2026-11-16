import asyncio
import json
import re
from datetime import datetime, timezone
from io import BytesIO
from typing import Literal
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

import psycopg
from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from agents.interview_import import (
    apply_classifications,
    assemble_preview,
    model_turn_data,
    report_questions,
    transcript_turns,
)
from agents.interview_reassessment import interview_draft
from agents.llm_client import build_chain, invoke_with_retry
from core.config import get_settings
from core.model_settings import ModelSettingsError, get_model_config, use_model_config
from models.interview import (
    MAX_TRANSCRIPT_TURNS_FOR_MODEL,
    ConfirmedInterview,
    InterviewConfirmation,
    InterviewGeneration,
    InterviewImport,
    InterviewImportModelOutput,
    InterviewImportPreview,
    InterviewModelOutput,
    InterviewRecord,
)
from models.schemas import CandidateResult
from server.export.analysis import html_report, word_report
from server.storage import history

router = APIRouter(prefix="/api/history", tags=["history"])
ReportFormat = Literal["html", "docx"]
REPORT_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}


class BatchEdit(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    status: Literal["pending", "reviewed", "archived"]
    note: str = Field(default="", max_length=1500)


class QuestionReview(BaseModel):
    status: Literal["pending", "verified"]
    note: str = Field(default="", max_length=1000)


class CandidateReview(BaseModel):
    revision: int = Field(default=0, ge=0)
    note: str = Field(default="", max_length=1500)
    questions: dict[str, QuestionReview] = Field(default_factory=dict, max_length=8)


class ReportDownload(BaseModel):
    candidate_ids: set[UUID] = Field(min_length=1)
    formats: set[ReportFormat] = Field(min_length=1)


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
    def order(candidate):
        score = candidate.get("score")
        match = (candidate.get("analysis") or {}).get("match_summary") or {}
        return score is None, -(match.get("evidence_score", score) or 0)

    candidates = sorted(row["candidates"], key=order)
    return {**row, "candidates": candidates}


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


@router.put("/{key}/candidates/{candidate_id}/review", response_model=CandidateReview)
def record_candidate_review(key: UUID, candidate_id: UUID, review: CandidateReview):
    try:
        saved = _access(history.save_candidate_review, key, candidate_id, review.model_dump())
    except history.CandidateReviewConflict:
        raise HTTPException(409, "复核记录已有更新，请重新载入。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if saved is None:
        raise HTTPException(404, "找不到该候选人的分析报告。")
    return saved


def _saved_report(candidate: dict | None) -> CandidateResult:
    if candidate is None:
        raise HTTPException(404, "该候选人没有完整报告。")
    try:
        model = CandidateResult.model_validate(candidate)
    except ValidationError:
        raise HTTPException(422, "该候选人的历史报告格式无法读取。") from None
    if model.analysis is None or model.analysis.report is None:
        raise HTTPException(404, "该候选人没有完整报告。")
    return model


def _interview_context(key: UUID, candidate_id: UUID, revision: int):
    batch = read_batch(key)
    candidate = _saved_report(next((row for row in batch["candidates"] if row["candidate_id"] == str(candidate_id)), None))
    record = InterviewRecord.model_validate(batch.get("interview_reviews", {}).get(str(candidate_id), {}))
    if record.revision != revision:
        raise HTTPException(409, "面试复评已有更新，请重新打开候选人。")
    return batch, candidate.analysis, record


def _save_interview(key: UUID, candidate_id: UUID, record: InterviewRecord):
    try:
        saved = _access(history.save_interview_review, key, candidate_id, record.revision, record.model_dump(mode="json"))
    except history.CandidateReviewConflict:
        raise HTTPException(409, "面试复评已有更新，请重新打开候选人。") from None
    if saved is None:
        raise HTTPException(404, "找不到该候选人的分析报告。")
    return saved


@router.post("/{key}/candidates/{candidate_id}/interview/import", response_model=InterviewImportPreview)
async def preview_interview_import(key: UUID, candidate_id: UUID, request: InterviewImport, response: Response):
    if not request.text.strip():
        raise HTTPException(422, "请填写或上传面试转写文本。")
    response.headers["Cache-Control"] = "no-store"
    batch = await run_in_threadpool(read_batch, key)
    candidate = _saved_report(next((row for row in batch["candidates"] if row["candidate_id"] == str(candidate_id)), None))
    matches = report_questions(candidate.analysis)
    lines = request.text.splitlines()
    turns = transcript_turns(lines, matches)
    preview = assemble_preview(lines, turns, matches)
    if not request.use_model or all(turn.type != "unknown" for turn in turns):
        return preview
    if len(turns) > MAX_TRANSCRIPT_TURNS_FOR_MODEL:
        preview.warning = "转写段落过多，已保留规则预览。可分段识别或手动整理。"
        return preview

    try:
        config = await run_in_threadpool(get_model_config)
        if not config.has_api_key:
            preview.warning = "尚未配置模型 API，未识别原文可手动整理。"
            return preview
        async with asyncio.timeout(45):
            with use_model_config(config):
                raw = await invoke_with_retry(build_chain("interview_import", InterviewImportModelOutput), {
                    "turns_json": json.dumps(model_turn_data(turns), ensure_ascii=False),
                })
        classified = apply_classifications(turns, InterviewImportModelOutput.model_validate(raw))
    except Exception:
        preview.warning = "模型识别未完成，已保留规则预览和待手动整理的原文。"
        return preview

    model_preview = assemble_preview(lines, classified, matches, fixed_exchanges=tuple(preview.exchanges))
    if model_preview.exchanges == preview.exchanges:
        preview.warning = "模型没有找到可补充的完整问答，未识别原文可手动整理。"
        return preview
    model_preview.method = "model"
    return model_preview


@router.post("/{key}/candidates/{candidate_id}/interview", response_model=InterviewRecord)
async def generate_interview(key: UUID, candidate_id: UUID, request: InterviewGeneration):
    batch, analysis, record = await run_in_threadpool(_interview_context, key, candidate_id, request.revision)
    if not analysis or not analysis.rubric:
        raise HTTPException(422, "该历史报告没有岗位评分标准，无法复评。")
    if not any(row.kind == "interviewer" and row.answer for row in request.exchanges):
        raise HTTPException(422, "至少填写一道面试官提问和候选人的实际回答。")
    try:
        config = await run_in_threadpool(get_model_config)
    except ModelSettingsError as exc:
        raise HTTPException(503, str(exc)) from None
    if not config.has_api_key:
        raise HTTPException(422, "请在设置页先配置模型 API。")

    scores = {row.name: row for row in analysis.dimensions}
    rubric = [
        {**item.model_dump(), "original_score": scores[item.name].score,
         "original_evidence": scores[item.name].evidence}
        for item in analysis.rubric if item.name in scores
    ]
    exchanges = [
        {"index": index, **row.model_dump(exclude={"matched_question"})}
        for index, row in enumerate(request.exchanges, 1) if row.kind == "interviewer" and row.answer
    ]
    try:
        async with asyncio.timeout(90):
            with use_model_config(config):
                raw = await invoke_with_retry(build_chain("interview_reassessment", InterviewModelOutput), {
                    "job_json": json.dumps({"role": batch["role"], "jd": batch["configuration"].get("job_description", "")},
                                           ensure_ascii=False),
                    "rubric_json": json.dumps(rubric, ensure_ascii=False),
                    "exchanges_json": json.dumps(exchanges, ensure_ascii=False),
                })
        output = InterviewModelOutput.model_validate(raw)
    except Exception:
        raise HTTPException(502, "生成面试复评失败，请检查模型配置后重试。") from None
    record.draft = interview_draft(analysis, request.exchanges, output)
    return await run_in_threadpool(_save_interview, key, candidate_id, record)


@router.post("/{key}/candidates/{candidate_id}/interview/confirm", response_model=InterviewRecord)
def confirm_interview(key: UUID, candidate_id: UUID, request: InterviewConfirmation):
    _, _, record = _interview_context(key, candidate_id, request.revision)
    draft = record.draft
    if draft is None:
        raise HTTPException(409, "请先生成面试复评。")
    eligible = {
        row.name: row.suggestion.score - row.original_score
        for row in draft.dimensions if row.suggestion is not None and row.original_score is not None
    }
    if request.dimensions - eligible.keys():
        raise HTTPException(422, "只能确认当前草稿中有回答证据的维度。")
    record.confirmed = ConfirmedInterview(
        **draft.model_dump(), accepted_dimensions=sorted(request.dimensions),
        score=None if draft.original_score is None else draft.original_score + sum(eligible[name] for name in request.dimensions),
        confirmed_at=datetime.now(timezone.utc).isoformat(),
    )
    record.draft = None
    return _save_interview(key, candidate_id, record)


@router.get("/{key}/report/{candidate_id}.{format}")
def report(key: UUID, candidate_id: UUID, format: ReportFormat):
    row = read_batch(key)
    candidate = next((c for c in row["candidates"] if c["candidate_id"] == str(candidate_id)), None)
    model = _saved_report(candidate)
    headers = REPORT_HEADERS.copy()
    if format == "html":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
        return HTMLResponse(html_report(model, row["theme"], row["role"]), headers=headers)
    headers["Content-Disposition"] = 'attachment; filename="hopewise-resume-report.docx"'
    return Response(word_report(model, row["theme"], row["role"]), headers=headers,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.post("/{key}/reports")
def download_reports(key: UUID, download: ReportDownload):
    batch = read_batch(key)
    selected_ids = {str(candidate_id) for candidate_id in download.candidate_ids}
    selected = [candidate for candidate in batch["candidates"] if candidate["candidate_id"] in selected_ids]
    if len(selected) != len(selected_ids):
        raise HTTPException(404, "所选候选人不在该分析批次中。")
    reports = [_saved_report(candidate) for candidate in selected]

    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for index, candidate in enumerate(reports, start=1):
            label = candidate.name or re.sub(r"\.[^.]+$", "", candidate.file_name)
            safe_label = re.sub(r"[^\w .-]", "_", label)[:55].strip(" .") or "candidate"
            filename = f"{index:02d}-{safe_label}"
            if "html" in download.formats:
                archive.writestr(f"{filename}.html", html_report(candidate, batch["theme"], batch["role"]))
            if "docx" in download.formats:
                archive.writestr(f"{filename}.docx", word_report(candidate, batch["theme"], batch["role"]))
    headers = {**REPORT_HEADERS, "Content-Disposition": f'attachment; filename="resume-reports-{key}.zip"'}
    return Response(buffer.getvalue(), headers=headers, media_type="application/zip")
