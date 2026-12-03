import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone
from html import escape
from tempfile import SpooledTemporaryFile
from typing import Literal
from urllib.parse import quote
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

import psycopg
from fastapi import APIRouter, HTTPException, Response, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from agents.interview_import import (
    apply_classifications,
    assemble_preview,
    model_turn_data,
    report_questions,
    transcript_turns,
)
from agents.interview_reassessment import interview_draft
from server.interview_tasks import report_progress
from agents.llm_client import build_chain, invoke_with_retry
from core.config import get_settings
from core.model_settings import ModelSettingsError, get_model_config, use_model_config
from models.interview import (
    INTERVIEW_REVIEW_BATCH_SIZE,
    MAX_TRANSCRIPT_TURNS_FOR_MODEL,
    ConfirmedInterview,
    InterviewConfirmation,
    InterviewDraft,
    InterviewGeneration,
    InterviewImport,
    InterviewImportModelOutput,
    InterviewImportPreview,
    InterviewManagement,
    InterviewModelOutput,
    InterviewPublication,
    InterviewRecord,
)
from models.analysis_feedback import AnalysisFeedback
from models.schemas import CandidateResult
from server.export.analysis import html_report, word_report
from server.history_view import batch_group, current_outcome, history_candidates, outcome_counts
from server.storage import configuration, history
from tools.docx_tool import parse_docx

router = APIRouter(prefix="/api/history", tags=["history"])
ReportFormat = Literal["html", "docx"]
ArchiveFormat = Literal["html", "docx", "pdf", "original_docx"]
BatchStatus = Literal["pending", "in_progress", "reviewed", "completed", "archived"]
REPORT_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}


class BatchEdit(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    status: BatchStatus
    note: str = Field(default="", max_length=1500)


class BatchStatusEdit(BaseModel):
    status: BatchStatus


class CandidateFollowUp(BaseModel):
    status: Literal["awaiting_interview", "interviewed", "reviewed"]


class JobBoardSettings(BaseModel):
    display_name: str = Field(max_length=150)
    status: Literal["open", "paused", "closed"] = "open"
    hidden: bool = False


class QuestionReview(BaseModel):
    status: Literal["pending", "verified"]
    note: str = Field(default="", max_length=1000)


class CandidateReview(BaseModel):
    revision: int = Field(default=0, ge=0)
    note: str = Field(default="", max_length=1500)
    questions: dict[str, QuestionReview] = Field(default_factory=dict, max_length=8)


class ReportDownload(BaseModel):
    candidate_ids: set[UUID] = Field(min_length=1)
    formats: set[ArchiveFormat] = Field(min_length=1)


class CandidateReportRef(BaseModel):
    batch_id: UUID
    candidate_id: UUID


class CrossBatchDownload(BaseModel):
    candidates: list[CandidateReportRef] = Field(min_length=1)
    formats: set[ArchiveFormat] = Field(min_length=1)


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


@router.get("/job-board")
def read_job_board(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"settings": _access(configuration.load_all, "history_job_board")}


@router.put("/job-board", status_code=204)
def update_job_board(job: str, update: JobBoardSettings):
    if not job.strip() or not update.display_name.strip():
        raise HTTPException(422, "请填写岗位名称。")
    data = {**update.model_dump(), "display_name": update.display_name.strip()}
    _access(configuration.write, "history_job_board", job.strip().lower(), data)


@router.delete("/job-board", status_code=204)
def remove_job_history(job: str, keep_profile: bool = False):
    if not job.strip():
        raise HTTPException(422, "请填写岗位名称。")
    try:
        _access(history.delete_job_history, job.strip().lower(), keep_profile)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/candidate-index")
def candidate_index():
    entries = []
    for row in _access(history.list_candidate_batches):
        group = batch_group(row)
        configuration_snapshot = row.get("configuration") or {}
        for candidate in history_candidates(row):
            entries.append({
                **group, "batch_id": row["id"], "batch_title": row["title"], "created_at": row["created_at"],
                **{key: candidate.get(key) for key in (
                    "candidate_id", "name", "file_name", "outcome", "has_report", "resume_fingerprint", "stage", "screening_outcome",
                )},
                "has_original_pdf": bool(candidate.get("has_original_pdf")),
                "has_original_docx": bool(candidate.get("has_original_docx")),
                "has_retry_original": bool(candidate.get("has_retry_original") or candidate.get("has_original_pdf")),
                "has_retry_configuration": all(configuration_snapshot.get(key)
                                               for key in ("job", "job_description", "scoring_schema")),
                "follow_up_status": (row.get("candidate_follow_up") or {}).get(candidate["candidate_id"], "awaiting_interview"),
            })
    return {"candidates": entries}


@router.get("/{key}")
def read_batch(key: UUID):
    return _read_batch(key)


def _read_batch(key: UUID, *, include_cached_interviews=False):
    row = _access(history.get_batch, key)
    if row is None:
        raise HTTPException(404, "找不到该分析批次。")
    row = {"id": str(key), **row}
    if not include_cached_interviews and isinstance(row.get("interview_reviews"), dict):
        row["interview_reviews"] = {
            candidate: {field: value for field, value in record.items() if field != "recent_drafts"}
            for candidate, record in row["interview_reviews"].items()
        }
    candidates = history_candidates(row)
    return {**row, **batch_group(row), "counts": outcome_counts(candidates), "candidates": candidates}


@router.put("/{key}/candidates/{candidate_id}/original")
def restore_original(key: UUID, candidate_id: UUID, file: UploadFile):
    content = file.file.read(20 * 1024 * 1024 + 1)
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "单份简历不能超过 20 MiB。")
    try:
        return _access(history.restore_original, key, candidate_id, content)
    except KeyError:
        raise HTTPException(404, "候选人记录不存在。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/{key}/candidates/{candidate_id}/original.pdf")
def original_resume_pdf(key: UUID, candidate_id: UUID, download: bool = False):
    original = _access(history.get_original_pdf, key, candidate_id)
    if original is None:
        raise HTTPException(404, "这条记录没有保存原始 PDF 简历。")
    filename, content = original
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    disposition = "attachment" if download else "inline"
    headers = {**REPORT_HEADERS, "Content-Disposition": f"{disposition}; filename=resume.pdf; filename*=UTF-8''{quote(filename, safe='')}"}
    return Response(content, media_type="application/pdf", headers=headers)


@router.get("/{key}/candidates/{candidate_id}/original.docx")
def original_resume_docx(key: UUID, candidate_id: UUID, download: bool = False):
    original = _access(history.get_original_docx, key, candidate_id)
    if original is None:
        raise HTTPException(404, "这条记录没有保存原始 DOCX 简历。")
    filename, content = original
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if download:
        headers = {**REPORT_HEADERS, "Content-Disposition":
                   f"attachment; filename=resume.docx; filename*=UTF-8''{quote(filename, safe='')}"}
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers=headers)
    parsed = parse_docx(content, filename)
    if parsed.error:
        raise HTTPException(422, "原始 DOCX 无法预览，请下载原件查看。")
    body = "".join(f"<p>{escape(part.text)}</p>" for part in parsed.parts)
    download_url = f"/api/history/{key}/candidates/{candidate_id}/original.docx?download=true"
    page = (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{escape(filename)}</title>'
            '<style>body{font:16px/1.8 "Microsoft YaHei",sans-serif;max-width:800px;margin:40px auto;'
            'padding:0 24px;color:#172033}header{display:flex;justify-content:space-between;gap:20px;'
            'align-items:center;border-bottom:1px solid #dbe3ee;padding-bottom:18px}h1{font-size:21px}'
            'a{color:#1454ad}main p{white-space:pre-wrap;overflow-wrap:anywhere;margin:14px 0}</style>'
            f'<header><h1>{escape(filename)}</h1><a href="{download_url}">下载原始 DOCX</a></header>'
            f'<main>{body}</main></html>')
    return HTMLResponse(page, headers={**REPORT_HEADERS, "Content-Security-Policy":
                        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"})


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


@router.delete("/{key}/candidates/{candidate_id}", status_code=204)
def remove_candidate(key: UUID, candidate_id: UUID):
    if not _access(history.delete_candidate, key, candidate_id):
        raise HTTPException(404, "找不到该候选人。")


@router.patch("/{key}/status", status_code=204)
def edit_batch_status(key: UUID, edit: BatchStatusEdit):
    if not _access(history.update_batch, key, edit.model_dump()):
        raise HTTPException(404, "找不到该分析批次。")


@router.put("/{key}/candidates/{candidate_id}/follow-up", response_model=CandidateFollowUp)
def edit_candidate_follow_up(key: UUID, candidate_id: UUID, edit: CandidateFollowUp):
    if not _access(history.save_candidate_follow_up, key, candidate_id, edit.status):
        raise HTTPException(404, "找不到该候选人。")
    return edit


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
    batch = _read_batch(key, include_cached_interviews=True)
    candidate = _saved_report(next((row for row in batch["candidates"] if row["candidate_id"] == str(candidate_id)), None))
    record = InterviewRecord.model_validate(batch.get("interview_reviews", {}).get(str(candidate_id), {}))
    if record.revision != revision:
        raise HTTPException(409, "面试复评已有更新，请重新打开候选人。")
    return batch, candidate.analysis, record


def _save_interview(key: UUID, candidate_id: UUID, record: InterviewRecord):
    payload = record.model_dump(mode="json")
    payload["recent_drafts"] = [draft.model_dump(mode="json") for draft in record.recent_drafts]
    try:
        saved = _access(history.save_interview_review, key, candidate_id, record.revision, payload)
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
    await report_progress("正在识别问答", 0, len(turns))
    preview = assemble_preview(lines, turns, matches)
    if not request.use_model or all(turn.type != "unknown" for turn in turns):
        return preview

    try:
        config = await run_in_threadpool(get_model_config)
        if not config.has_api_key:
            preview.warning = "尚未配置模型 API，未识别原文可手动整理。"
            return preview
        classified = list(turns)
        with use_model_config(config):
            for start in range(0, len(turns), MAX_TRANSCRIPT_TURNS_FOR_MODEL):
                chunk = turns[start:start + MAX_TRANSCRIPT_TURNS_FOR_MODEL]
                if all(turn.type != "unknown" for turn in chunk):
                    continue
                async with asyncio.timeout(45):
                    raw = await invoke_with_retry(build_chain("interview_import", InterviewImportModelOutput), {
                        "turns_json": json.dumps(model_turn_data(chunk), ensure_ascii=False),
                    })
                classified[start:start + len(chunk)] = apply_classifications(chunk, InterviewImportModelOutput.model_validate(raw))
                await report_progress("正在识别问答", start + len(chunk), len(turns))
    except Exception:
        preview.warning = "模型识别未完成，已保留规则预览和待手动整理的原文。"
        return preview

    model_preview = assemble_preview(lines, classified, matches, fixed_exchanges=tuple(preview.exchanges))
    if model_preview.exchanges == preview.exchanges:
        preview.warning = "模型没有找到可补充的完整问答，未识别原文可手动整理。"
        return preview
    model_preview.method = "model"
    return model_preview


async def _review_interview(job: dict, rubric: list, exchanges: list) -> InterviewModelOutput:
    async def review(rows, *, aggregate=False):
        async with asyncio.timeout(90):
            raw = await invoke_with_retry(build_chain("interview_reassessment", InterviewModelOutput), {
                "job_json": json.dumps(job, ensure_ascii=False),
                "rubric_json": json.dumps(rubric, ensure_ascii=False),
                "exchanges_json": json.dumps(rows, ensure_ascii=False),
                "review_mode": "aggregate" if aggregate else "questions",
            })
        return InterviewModelOutput.model_validate(raw)

    if len(exchanges) <= INTERVIEW_REVIEW_BATCH_SIZE:
        await report_progress("正在逐题复评", 0, len(exchanges))
        return await review(exchanges)
    assessments = []
    for start in range(0, len(exchanges), INTERVIEW_REVIEW_BATCH_SIZE):
        chunk = exchanges[start:start + INTERVIEW_REVIEW_BATCH_SIZE]
        await report_progress("正在逐题复评", start, len(exchanges))
        output = await review(chunk)
        indices = [row.exchange_index for row in output.question_assessments]
        expected = {row["index"] for row in chunk}
        if len(indices) != len(expected) or set(indices) != expected:
            raise ValueError("逐题复核未覆盖本批全部问答，请重试。")
        assessments.extend(output.question_assessments)
        await report_progress("正在逐题复评", start + len(chunk), len(exchanges))
    await report_progress("正在汇总评分", len(exchanges), len(exchanges))
    combined = await review(exchanges, aggregate=True)
    return combined.model_copy(update={"question_assessments": assessments})


@router.post("/{key}/candidates/{candidate_id}/interview", response_model=InterviewRecord)
async def generate_interview(key: UUID, candidate_id: UUID, request: InterviewGeneration):
    return await _generate_interview(key, candidate_id, request, apply=False)


@router.post("/{key}/candidates/{candidate_id}/interview/reassess", response_model=InterviewRecord)
async def reassess_interview(key: UUID, candidate_id: UUID, request: InterviewGeneration):
    return await _generate_interview(key, candidate_id, request, apply=True)


async def _generate_interview(key: UUID, candidate_id: UUID, request: InterviewGeneration, *, apply: bool):
    batch, analysis, record = await run_in_threadpool(_interview_context, key, candidate_id, request.revision)
    if not analysis or not analysis.rubric:
        raise HTTPException(422, "该历史报告没有岗位评分标准，无法复评。")
    if not any(row.kind == "interviewer" and row.answer for row in request.exchanges):
        raise HTTPException(422, "至少填写一道面试官提问和候选人的实际回答。")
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
    job = {"role": batch["role"], "jd": (batch.get("configuration") or {}).get("job_description", "")}
    payload = {"policy": "interview-questions-v3-long", "job": job, "rubric": rubric, "score_lines": batch["score_lines"],
               "exchanges": [[row.kind, *(" ".join(value.split()) for value in (row.question, row.answer, row.reference))]
                             for row in request.exchanges]}
    input_key = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if record.draft and record.draft.input_key == input_key and not apply and record.draft.exchanges == request.exchanges:
        return record
    reused = next((item for item in (record.draft, record.confirmed, *record.recent_drafts)
                   if item and item.input_key == input_key), None)
    if reused:
        draft = InterviewDraft.model_validate(reused.model_dump()).model_copy(update={"exchanges": request.exchanges})
    else:
        try:
            config = await run_in_threadpool(get_model_config)
        except ModelSettingsError as exc:
            raise HTTPException(503, str(exc)) from None
        if not config.has_api_key:
            raise HTTPException(422, "请在设置页先配置模型 API。")
        try:
            with use_model_config(config):
                output = await _review_interview(job, rubric, exchanges)
        except Exception:
            raise HTTPException(502, "生成面试复评失败，请检查模型配置后重试。") from None
        draft = interview_draft(analysis, request.exchanges, output).model_copy(update={"input_key": input_key})
    confirmed = _prepare_publication(batch, candidate_id, draft)
    draft = draft.model_copy(update={"proposed_score": confirmed.score, "original_score": confirmed.original_score})
    record.recent_drafts = [draft, *(item for item in record.recent_drafts if item.input_key != input_key)][:5]
    if apply:
        record.confirmed = confirmed
        record.draft = None
    else:
        record.draft = draft
    return await run_in_threadpool(_save_interview, key, candidate_id, record)


@router.post("/{key}/candidates/{candidate_id}/interview/confirm", response_model=InterviewRecord)
def confirm_interview(key: UUID, candidate_id: UUID, request: InterviewConfirmation):
    _, analysis, record = _interview_context(key, candidate_id, request.revision)
    draft = record.draft
    if draft is None:
        raise HTTPException(409, "请先生成面试复评。")
    record.confirmed = _apply_interview(draft, request.dimensions)
    record.draft = None
    return _save_interview(key, candidate_id, record)


@router.post("/{key}/candidates/{candidate_id}/interview/publish", response_model=InterviewRecord)
def publish_interview(key: UUID, candidate_id: UUID, request: InterviewPublication):
    batch, _, record = _interview_context(key, candidate_id, request.revision)
    if record.draft is None:
        raise HTTPException(409, "请先生成面试复评。")
    record.confirmed = _prepare_publication(batch, candidate_id, record.draft)
    record.draft = None
    return _save_interview(key, candidate_id, record)


@router.post("/{key}/candidates/{candidate_id}/interview/manage", response_model=InterviewRecord)
def manage_interview(key: UUID, candidate_id: UUID, request: InterviewManagement):
    _, _, record = _interview_context(key, candidate_id, request.revision)
    target = record.draft if request.action == "discard_draft" else record.confirmed
    if target is None:
        raise HTTPException(409, "该复评记录已移除，请重新打开候选人。")
    if request.action == "discard_draft":
        record.draft = None
    else:
        record.confirmed = None
    if target.input_key:
        record.recent_drafts = [draft for draft in record.recent_drafts if draft.input_key != target.input_key]
    return _save_interview(key, candidate_id, record)


def _prepare_publication(batch: dict, candidate_id: UUID, draft: InterviewDraft) -> ConfirmedInterview:
    accepted = {row.name for row in draft.dimensions if row.suggestion is not None
                and row.original_score is not None and row.suggestion.score != row.original_score}
    confirmed = _apply_interview(draft, accepted)
    candidate = next(row for row in batch["candidates"] if row["candidate_id"] == str(candidate_id))
    outcome = current_outcome(candidate, confirmed.model_dump(mode="json"), score_lines=batch["score_lines"])
    return confirmed.model_copy(update={"score": outcome.current_score, "original_score": outcome.initial_score,
                                        "proposed_score": outcome.current_score})


def _apply_interview(draft: InterviewDraft, dimensions: set[str]) -> ConfirmedInterview:
    eligible = {
        row.name: row.suggestion.score - row.original_score
        for row in draft.dimensions if row.suggestion is not None and row.original_score is not None
    }
    if dimensions - eligible.keys():
        raise HTTPException(422, "只能确认当前草稿中有回答证据的维度。")
    base = draft.original_score
    return ConfirmedInterview(
        **draft.model_dump(), accepted_dimensions=sorted(dimensions),
        score=None if base is None else base + sum(eligible[name] for name in dimensions),
        confirmed_at=datetime.now(timezone.utc).isoformat(),
    )


@router.get("/{key}/report/{candidate_id}.{format}")
def report(key: UUID, candidate_id: UUID, format: ReportFormat):
    row = read_batch(key)
    candidate = next((c for c in row["candidates"] if c["candidate_id"] == str(candidate_id)), None)
    model = _saved_report(candidate)
    interview = _report_interview(row, str(candidate_id))
    headers = REPORT_HEADERS.copy()
    if format == "html":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"
        return HTMLResponse(html_report(model, row["theme"], row["role"], reassessment=interview), headers=headers)
    headers["Content-Disposition"] = 'attachment; filename="hopewise-resume-report.docx"'
    return Response(word_report(model, row["theme"], row["role"], reassessment=interview), headers=headers,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.post("/{key}/reports")
def download_reports(key: UUID, download: ReportDownload):
    batch = read_batch(key)
    selected_ids = {str(candidate_id) for candidate_id in download.candidate_ids}
    selected = [candidate for candidate in batch["candidates"] if candidate["candidate_id"] in selected_ids]
    if len(selected) != len(selected_ids):
        raise HTTPException(404, "所选候选人不在该分析批次中。")
    return _download_archive([(candidate, batch) for candidate in selected], download.formats, f"resume-reports-{key}")


@router.post("/candidate-reports")
def download_cross_batch_reports(download: CrossBatchDownload):
    batches = {}
    selected = []
    seen = set()
    for ref in download.candidates:
        key = ref.batch_id, ref.candidate_id
        if key in seen:
            continue
        seen.add(key)
        if ref.batch_id not in batches:
            batches[ref.batch_id] = read_batch(ref.batch_id)
        batch = batches[ref.batch_id]
        candidate = next((row for row in batch["candidates"] if row["candidate_id"] == str(ref.candidate_id)), None)
        if candidate is None:
            raise HTTPException(404, "所选候选人不在该分析批次中。")
        selected.append((candidate, batch))
    return _download_archive(selected, download.formats, "resume-reports-cross-batch")


def _download_archive(selected, formats, name):
    buffer = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    wants_report = bool(formats.intersection({"html", "docx"}))
    try:
        with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
            for index, (row, batch) in enumerate(selected, start=1):
                analysis = row.get("analysis")
                has_report = isinstance(analysis, dict) and analysis.get("report") is not None
                if wants_report and (has_report or formats.isdisjoint({"pdf", "original_docx"})):
                    candidate = _saved_report(row)
                    interview = _report_interview(batch, candidate.candidate_id)
                    label = candidate.name or re.sub(r"\.[^.]+$", "", candidate.file_name)
                    filename = _archive_filename(index, label, 55)
                    if "html" in formats:
                        archive.writestr(f"{filename}.html", html_report(candidate, batch["theme"], batch["role"], reassessment=interview))
                    if "docx" in formats:
                        archive.writestr(f"{filename}.docx", word_report(candidate, batch["theme"], batch["role"], reassessment=interview))
                if "pdf" in formats and row.get("has_original_pdf"):
                    original = _access(history.get_original_pdf, UUID(batch["id"]), UUID(row["candidate_id"]))
                    if original:
                        original_name, content = original
                        stem = re.sub(r"\.pdf$", "", original_name, flags=re.IGNORECASE)
                        archive.writestr(f"{_archive_filename(index, stem, 150)}.pdf", content)
                if "original_docx" in formats and row.get("has_original_docx"):
                    original = _access(history.get_original_docx, UUID(batch["id"]), UUID(row["candidate_id"]))
                    if original:
                        original_name, content = original
                        stem = re.sub(r"\.docx$", "", original_name, flags=re.IGNORECASE)
                        archive.writestr(f"原始简历/{_archive_filename(index, stem, 150)}.docx", content)
            if not archive.namelist():
                raise HTTPException(404, "所选候选人没有可下载的文件。")
        headers = {**REPORT_HEADERS, "Content-Disposition": f'attachment; filename="{name}.zip"',
                   "Content-Length": str(buffer.tell())}
        buffer.seek(0)
        return StreamingResponse(iter(lambda: buffer.read(64 * 1024), b""), headers=headers,
                                 media_type="application/zip", background=BackgroundTask(buffer.close))
    except BaseException:
        buffer.close()
        raise


def _archive_filename(index, label, limit):
    safe_label = re.sub(r"[^\w .-]", "_", label)[:limit].strip(" .") or "candidate"
    return f"{index:02d}-{safe_label}"


def _report_interview(batch: dict, candidate_id: str) -> ConfirmedInterview | None:
    confirmed = (batch.get("interview_reviews") or {}).get(candidate_id, {}).get("confirmed")
    if not confirmed:
        return None
    try:
        return ConfirmedInterview.model_validate(confirmed)
    except ValidationError:
        return None


@router.post("/{key}/candidates/{candidate_id}/analysis-feedback")
def record_analysis_feedback(key: UUID, candidate_id: UUID, feedback: AnalysisFeedback):
    try:
        saved = _access(history.save_analysis_feedback, key, candidate_id, feedback.model_dump(mode="json"))
    except history.CandidateReviewConflict:
        raise HTTPException(409, "请求编号已用于另一条反馈，请刷新后重试。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if saved is None:
        raise HTTPException(404, "找不到对应的候选人报告。")
    return saved


class FeedbackDecision(BaseModel):
    status: Literal["accepted", "dismissed"]
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator('reason')
    @classmethod
    def require_reason(cls, value):
        if not value.strip():
            raise ValueError('请填写审核理由。')
        return value.strip()


@router.put("/{key}/candidates/{candidate_id}/analysis-feedback/{request_id}")
def review_analysis_feedback(key: UUID, candidate_id: UUID, request_id: UUID, decision: FeedbackDecision):
    saved = _access(history.review_analysis_feedback, key, candidate_id, request_id, decision.status, decision.reason)
    if saved is None:
        raise HTTPException(404, "找不到对应的反馈。")
    return saved


@router.get("/{key}/analysis-feedback/dataset")
def feedback_dataset(key: UUID):
    batch = _access(history.get_batch, key)
    if batch is None:
        raise HTTPException(404, "找不到分析批次。")
    samples = [
        {"candidate_id": candidate_id, "resume_fingerprint": next(
            (candidate.get("resume_fingerprint") for candidate in batch.get("candidates", [])
             if candidate["candidate_id"] == candidate_id), None), **record}
        for candidate_id, records in batch.get("analysis_feedback", {}).items()
        for record in records
        if record.get("status") == "accepted" and record["kind"] != "new_information"
    ]
    body = json.dumps({"schema_version": 1, "batch_id": str(key), "samples": samples}, ensure_ascii=False, indent=2)
    return Response(body, media_type="application/json", headers={
        **REPORT_HEADERS, "Content-Disposition": f'attachment; filename="analysis-feedback-{key}.json"',
    })


@router.get("/{key}/analysis-feedback/results")
def feedback_results(key: UUID):
    batch = _access(history.get_batch, key)
    if batch is None:
        raise HTTPException(404, "找不到分析批次。")
    payload = {"configuration": batch.get("configuration", {}), "candidates": [
        {field: item.get(field) for field in ("candidate_id", "resume_fingerprint", "analysis")}
        for item in batch.get("candidates", [])
    ]}
    return Response(json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json", headers={
        **REPORT_HEADERS, "Content-Disposition": f'attachment; filename="analysis-results-{key}.json"',
    })
