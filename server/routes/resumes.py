"""
POST /api/resumes/process — Upload resumes + trigger async pipeline.
GET  /api/resumes/results/{session_id} — Fetch ranked results.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
from html import escape
from pathlib import Path
from uuid import UUID
import psycopg

import json as _json
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import ModelSettingsError, get_model_config, use_model_config
from models.schemas import (
    AnalysisTheme,
    StartProcessingResponse,
    ScoringSchema,
    normalize_hard_gates,
)
from agents.analysis_theme import build_rubric
from agents.match_summary import MATCH_LABELS
from server.export.analysis import html_report, word_report
from server.storage.configuration import score_line_settings
from agents.jd_agent import parse_job_description
from server.routes.jobs import lookup_job
from agents.orchestrator import (
    close_session,
    create_session,
    get_preview,
    get_progress,
    get_results,
    get_session,
    run_pipeline,
    save_upload_to_temp,
)

logger = get_logger(__name__)
settings = get_settings()
router = APIRouter(prefix="/api/resumes", tags=["resumes"])

ALLOWED_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB per file
MAX_BATCH_FILES = 60
MAX_BATCH_BYTES = 200 * 1024 * 1024


@router.post("/process", response_model=StartProcessingResponse)
async def process_resumes(
    jd_text: str = Form(...),
    files: list[UploadFile] = File(...),
    scoring_schema_json: str | None = Form(None),
    interview_focus: str | None = Form(None, max_length=500),
    round_focus: str = Form("", max_length=500),
    hard_gates_json: str | None = Form(None, max_length=5000),
    saved_job_name: str | None = Form(None),
    force_reanalysis: bool = Form(False),
):
    """
    Accepts the raw JD text + uploaded resume files.
    Parses the JD (or returns from cache), creates a session,
    streams files to disk, then launches the async pipeline.
    """
    if not jd_text.strip():
        raise HTTPException(status_code=400, detail="请输入岗位描述。")
    if not files:
        raise HTTPException(status_code=400, detail="请上传至少一份简历。")
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(status_code=413, detail="每批最多上传 60 份简历。")
    if sum(file.size or 0 for file in files) > MAX_BATCH_BYTES:
        raise HTTPException(status_code=413, detail="每批文件总大小不能超过 200 MiB。")
    saved_rules = []
    saved_focus = ""
    saved_hard_gates = []
    try:
        model_config = await run_in_threadpool(get_model_config)
    except ModelSettingsError as exc:
        raise HTTPException(503, str(exc)) from None
    if not model_config.has_api_key:
        raise HTTPException(422, "请先在设置中配置模型 API，然后再开始分析。")
    # ── Step 1: Parse JD (cached) ──────────────────────────────────────────────
    try:
        if saved_job_name:
            saved = await run_in_threadpool(lookup_job, saved_job_name)
            if not saved or saved.jd_text.replace("\r\n", "\n").strip() != jd_text.replace("\r\n", "\n").strip():
                raise HTTPException(409, "岗位配置已变化，请重新选择已保存岗位。")
            jd_id = hashlib.sha256(saved.jd_text.strip().encode()).hexdigest()
            jd_structured, scoring_schema = saved.structured, saved.scoring_schema
            saved_rules = saved.initial_rules or []
            saved_focus = saved.interview_focus
            saved_hard_gates = saved.hard_gates
        else:
            with use_model_config(model_config):
                jd_id, jd_structured, scoring_schema = await parse_job_description(jd_text)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail="岗位解析失败，请重试。")

    jd_dict = jd_structured.model_dump()
    jd_dict["job_description"] = jd_text.strip()
    try:
        hard_gates = normalize_hard_gates(_json.loads(hard_gates_json)) if hard_gates_json is not None else saved_hard_gates
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "岗位硬门槛须为不超过 10 条的文字列表，每条最多 200 字。") from exc
    jd_dict["hard_gates"] = hard_gates
    if saved_rules:
        jd_dict["review_requirements"] = list(dict.fromkeys(rule.requirement for rule in saved_rules))

    # Use user-supplied schema if provided, otherwise fall back to the generated one
    if scoring_schema_json:
        try:
            scoring_schema_dict = ScoringSchema(**_json.loads(scoring_schema_json)).model_dump()
        except Exception as e:
            raise HTTPException(status_code=400, detail="评分标准格式有误，请检查后重试。")
    else:
        scoring_schema_dict = scoring_schema.model_dump()

    try:
        scoring_schema_dict = build_rubric(ScoringSchema.model_validate(scoring_schema_dict), AnalysisTheme()).model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="岗位评分标准设置有误。") from exc

    focus = (saved_focus if interview_focus is None else interview_focus).strip()
    round_focus = round_focus.strip()
    jd_dict["interview_focus"] = focus
    jd_dict["round_focus"] = round_focus
    job_name = saved_job_name or jd_structured.role_title
    try:
        lines, _ = await run_in_threadpool(score_line_settings, job_name)
    except psycopg.Error:
        raise HTTPException(503, "岗位分数线暂不可用，请重试。") from None
    jd_dict["score_lines"] = lines.model_dump()

    # ── Validate & stream files to disk ───────────────────────────────────────
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    valid_files: list[tuple[str, str, str]] = []
    skipped: list[str] = []

    for upload in files:
        # Detect file type
        suffix = Path(upload.filename or "").suffix.lower()
        content_type = upload.content_type or ""
        if suffix == ".pdf":
            file_type = "pdf"
            ext = ".pdf"
        elif suffix == ".docx":
            file_type = "docx"
            ext = ".docx"
        else:
            logger.warning("skipped_unsupported_file", file=upload.filename, content_type=content_type)
            skipped.append(upload.filename or "unknown")
            continue

        # Stream to temp file
        try:
            file_bytes = await upload.read(MAX_FILE_SIZE + 1)
            if len(file_bytes) == 0:
                logger.warning("skipped_empty_file", file=upload.filename)
                skipped.append(upload.filename or "unknown")
                continue
            if len(file_bytes) > MAX_FILE_SIZE:
                logger.warning("skipped_oversized_file", file=upload.filename, size=len(file_bytes))
                skipped.append(upload.filename or "unknown")
                continue

            tmp_path = await save_upload_to_temp(file_bytes, suffix=ext)
            valid_files.append((tmp_path, upload.filename or f"resume{ext}", file_type))
        except Exception as e:
            logger.error("file_upload_error", file=upload.filename, error=str(e))
            skipped.append(upload.filename or "unknown")

    if not valid_files:
        raise HTTPException(status_code=400, detail="没有可处理的简历。请上传非空且不超过 20 MB 的 PDF 或 DOCX 文件。")

    # ── Create session & launch pipeline asynchronously ───────────────────────
    session_id = create_session(jd_id, len(valid_files), "", jd_structured.role_title)
    with use_model_config(model_config):
        asyncio.create_task(
            run_pipeline(
                valid_files,
                session_id,
                jd_dict,
                scoring_schema_dict,
                force_reanalysis=force_reanalysis,
                configuration_snapshot={
                    "job_name": job_name,
                    "job_description": jd_text,
                    "job": jd_dict,
                    "interview_focus": focus,
                    "round_focus": round_focus,
                    "hard_gates": hard_gates,
                    "scoring_schema": scoring_schema_dict,
                    "score_lines": jd_dict["score_lines"],
                    "decision_policy": "custom-score-lines-v3",
                },
            )
        )

    logger.info(
        "pipeline_started",
        session_id=session_id,
        valid=len(valid_files),
        force_reanalysis=force_reanalysis,
        skipped=len(skipped),
    )

    return StartProcessingResponse(
        session_id=session_id,
        total_files=len(valid_files),
        skipped=skipped,
        message=(
            f"正在处理 {len(valid_files)} 份简历。"
            + (f"已跳过 {len(skipped)} 份文件（{', '.join(skipped)}）。" if skipped else "")
        ),
    )


@router.get("/results/{session_id}")
async def get_session_results(session_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="找不到本次筛选记录。")

    results = get_results(session_id)
    return {
        "session_id": session_id,
        "status": session.status,
        "filtered": session.filtered,
        "progress": get_progress(session_id) if session.status == "processing" else [],
        "theme": session.theme_title,
        "total": session.total_files,
        "completed": session.completed,
        "failed": session.failed,
        "history_saved": session.history_saved,
        "results": [r.model_dump() for r in results],
    }


@router.get("/status/{session_id}", response_class=HTMLResponse)
async def analysis_status(session_id: UUID):
    key = str(session_id)
    session = get_session(key)
    if not session:
        raise HTTPException(status_code=404, detail="该分析记录已过期或不存在。")
    processing = session.status == "processing"
    refresh = '<meta http-equiv="refresh" content="3">' if processing else ""
    label = "分析进行中" if processing else "分析已结束"
    entries = []
    if processing:
        stages = {"queued": "排队", "parsing": "解析文件", "initial_screen": "初筛",
                  "extracting": "提取信息", "screening": "核对条件", "evaluating": "评分与生成报告"}
        entries.extend(
            f"<li>{escape(row['file_name'])} · {stages[row['stage']]}</li>"
            for row in get_progress(key) if row["stage"] in stages
        )
    for candidate in get_results(key):
        if candidate.analysis and candidate.analysis.report:
            base = f"../report/{key}/{UUID(candidate.candidate_id)}"
            name = escape(candidate.name or candidate.file_name)
            match = candidate.analysis.match_summary
            if match:
                status = f"证据分 {match.evidence_score}/100 · {MATCH_LABELS[match.verdict]}"
            else:
                status = f"{candidate.score}/100" if candidate.score is not None else "评分暂缓"
            entries.append(
                f'<li>{name} · {status} · '
                f'<a href="{base}.html">查看完整报告</a> · <a href="{base}.docx">下载 Word</a></li>'
            )
        elif candidate.stage in {"error", "review", "filtered", "skipped"}:
            status = {"error": "失败", "review": "待复核", "filtered": "初筛结束", "skipped": "已跳过"}
            entries.append(f"<li>{escape(candidate.file_name)} · {status[candidate.stage]}</li>")
    return HTMLResponse(
        f'<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{label}</title>'
        '<style>body{font:1rem/1.7 system-ui;max-width:48rem;margin:3rem auto;padding:0 1.2rem}'
        'li{margin:.6rem 0}</style>'
        f'<main><h1>{label}</h1><p>已完成 {session.completed} / {session.total_files} 份，失败 {session.failed} 份。</p>'
        f'<ul>{"".join(entries)}</ul></main></html>',
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                 "X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"},
    )


@router.get("/report/{session_id}/{candidate_id}.{format}")
def export_analysis(session_id: str, candidate_id: str, format: str):
    session = get_session(session_id)
    candidate = next((item for item in get_results(session_id) if item.candidate_id == candidate_id), None)
    if not session or not candidate or not candidate.analysis or not candidate.analysis.report:
        raise HTTPException(404, "报告尚不可用。")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
    if format == "html":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
        preview = f"/api/resumes/preview-file/{session_id}/{candidate_id}" if candidate.preview_available else ""
        return HTMLResponse(html_report(candidate, session.theme_title, session.role_title, preview), headers=headers)
    if format == "docx":
        headers["Content-Disposition"] = 'attachment; filename="hopewise-resume-report.docx"'
        return Response(word_report(candidate, session.theme_title, session.role_title), headers=headers,
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    raise HTTPException(404, "报告格式不受支持。")


@router.get("/preview-file/{session_id}/{candidate_id}")
async def get_resume_preview(session_id: str, candidate_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="找不到本次筛选记录。")

    preview = get_preview(session_id, candidate_id)
    if not preview:
        raise HTTPException(status_code=404, detail="当前简历无法预览。")

    if preview.get("content_type") != "application/pdf":
        raise HTTPException(status_code=404, detail="当前简历无法预览。")

    file_path = preview.get("file_path")
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="当前简历无法预览。")

    return FileResponse(
        path=file_path,
        media_type="application/pdf",
        filename=preview["file_name"],
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/session/{session_id}")
async def delete_resume_session(session_id: str):
    session = get_session(session_id)
    if session and session.status == "processing":
        raise HTTPException(status_code=409, detail="请在本批分析完成后再结束会话。")
    if not close_session(session_id):
        raise HTTPException(status_code=404, detail="找不到本次筛选记录。")
    return {"message": "本次筛选已结束。"}
