"""
Main orchestrator: manages session state, file handling, concurrency,
and drives the LangGraph pipeline for each resume.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import uuid
from pathlib import Path
from time import monotonic
from typing import Any

from core.config import get_settings
from core.logging_config import get_logger
from models.schemas import CandidateResult, ProcessedCandidateRecord, ResumeStructured, SessionInfo
from agents.resume_agent import resume_graph, ResumeState
from server.ws.manager import manager
from server.storage.history import save_batch
from server.history_view import current_outcome

logger = get_logger(__name__)
settings = get_settings()

ALLOWED_EXTENSIONS = {".pdf", ".docx"}

# ─── In-memory session store (single-process) ─────────────────────────────────
_sessions: dict[str, SessionInfo] = {}
_results: dict[str, list[ProcessedCandidateRecord]] = {}
_previews: dict[str, dict[str, dict[str, str]]] = {}
_worker_limit = asyncio.Semaphore(max(1, settings.MAX_CONCURRENCY))
_progress: dict[str, dict[str, dict]] = {}


def create_session(jd_hash: str, total_files: int, theme_title: str = "通用简历分析", role_title: str = "",
                   *, session_id: str | None = None) -> str:
    session_id = session_id or str(uuid.uuid4())
    _sessions[session_id] = SessionInfo(
        session_id=session_id,
        jd_hash=jd_hash,
        total_files=total_files,
        theme_title=theme_title,
        role_title=role_title,
    )
    _results[session_id] = []
    _previews[session_id] = {}
    _progress[session_id] = {}
    return session_id


def get_session(session_id: str) -> SessionInfo | None:
    return _sessions.get(session_id)


def get_progress(session_id: str) -> list[dict]:
    return list(_progress.get(session_id, {}).values())


def track_progress(session_id: str, candidate_id: str, stage: str, file_name: str) -> None:
    if session_id in _progress:
        _progress[session_id][candidate_id] = {
            "candidate_id": candidate_id, "stage": stage, "file_name": file_name,
        }


def update_stage(session_id: str, candidate_id: str, stage: str) -> None:
    item = _progress.get(session_id, {}).get(candidate_id)
    if item:
        item["stage"] = stage


def get_results(session_id: str) -> list[CandidateResult]:
    records = _results.get(session_id, [])
    candidates = [record.candidate for record in records]
    return sorted(candidates, key=lambda r: (r.score is not None, r.evidence_score if r.evidence_score is not None else -1),
                  reverse=True)


def get_export_records(session_id: str) -> list[ProcessedCandidateRecord]:
    records = _results.get(session_id, [])
    return sorted(records, key=lambda row: (row.candidate.score is not None,
                                           row.candidate.evidence_score if row.candidate.evidence_score is not None else -1),
                  reverse=True)


def get_preview(session_id: str, candidate_id: str) -> dict[str, str] | None:
    return _previews.get(session_id, {}).get(candidate_id)


def close_session(session_id: str) -> bool:
    session = _sessions.pop(session_id, None)
    previews = _previews.pop(session_id, {})
    _results.pop(session_id, None)
    _progress.pop(session_id, None)

    for preview in previews.values():
        file_path = preview.get("file_path")
        if not file_path:
            continue
        try:
            os.unlink(file_path)
        except OSError:
            logger.warning("preview_file_cleanup_failed", session_id=session_id, file_path=file_path)

    return session is not None


def _build_initial_state(
    file_path: str,
    file_name: str,
    file_type: str,
    session_id: str,
    candidate_id: str,
    jd_dict: dict[str, Any],
    scoring_schema_dict: dict[str, Any],
    file_hash: str = "",
    force_reanalysis: bool = False,
) -> ResumeState:
    return ResumeState(
        file_name=file_name,
        file_path=file_path,
        file_type=file_type,
        file_hash=file_hash,
        session_id=session_id,
        candidate_id=candidate_id,
        jd_structured=jd_dict,
        scoring_schema=scoring_schema_dict,
        force_reanalysis=force_reanalysis,
        model_access_failed=False,
        raw_text=None,
        source_parts=[],
        parse_method="primary",
        parse_error=None,
        resume_structured=None,
        screening_reason=None,
        screening_outcome="ranked",
        evaluation=None,
        stage="queued",
        error=None,
    )


async def _process_single_resume(
    file_path: str,
    file_name: str,
    file_type: str,
    session_id: str,
    candidate_id: str,
    jd_dict: dict[str, Any],
    scoring_schema_dict: dict[str, Any],
    semaphore: asyncio.Semaphore,
    file_hash: str = "",
    force_reanalysis: bool = False,
    model_blocked: asyncio.Event | None = None,
) -> ProcessedCandidateRecord:
    """Run the LangGraph pipeline for one resume under the concurrency semaphore."""
    async with semaphore:
        logger.info("resume_processing_start", file=file_name, session=session_id)

        # Emit queued → parsing transition
        await manager.send(session_id, {
            "type": "progress",
            "session_id": session_id,
            "candidate_id": candidate_id,
            "stage": "queued",
            "message": f"Starting {file_name}…",
            "data": {"file_name": file_name},
        })

        initial_state = _build_initial_state(
            file_path, file_name, file_type, session_id, candidate_id,
            jd_dict, scoring_schema_dict, file_hash, force_reanalysis=force_reanalysis,
        )

        try:
            if model_blocked is not None and model_blocked.is_set():
                final_state = {**initial_state, "stage": "error", "error": "本批模型权限异常，未提交分析。权限恢复后请重试此文件。"}
            else:
                final_state = await resume_graph.ainvoke(initial_state)
                if model_blocked is not None and final_state.get("model_access_failed"):
                    model_blocked.set()
        except Exception as e:
            logger.error("graph_invocation_error", file=file_name, error=str(e))
            final_state = {**initial_state, "stage": "error", "error": "处理简历时出错，请重试。"}

        if file_type == "pdf":
            _previews.setdefault(session_id, {})[candidate_id] = {
                "file_path": file_path,
                "file_name": file_name,
                "content_type": "application/pdf",
            }

        # Build CandidateResult from final state
        record = _state_to_record(final_state, candidate_id, file_name)
        result = record.candidate
        await _publish_record(session_id, record)

        logger.info("resume_processing_done", file=file_name, stage=result.stage, score=result.score)
        return record


def _state_to_record(state: dict, candidate_id: str, file_name: str) -> ProcessedCandidateRecord:
    evaluation = state.get("evaluation") or {}
    resume = state.get("resume_structured") or {}
    personal = resume.get("personal_info", {}) if isinstance(resume, dict) else {}

    first = personal.get("first_name") or ""
    last = personal.get("last_name") or ""
    name = f"{first} {last}".strip() or None

    stage = state.get("stage", "error")
    if state.get("error") and stage != "done":
        stage = "error"

    candidate = CandidateResult(
            candidate_id=candidate_id,
            resume_fingerprint=state.get("file_hash") or None,
            file_name=file_name,
            name=name,
            email=personal.get("email"),
            phone=personal.get("phone"),
            score=evaluation.get("fit_score") if stage == "done" else None,
            explanation=evaluation.get("explanation", []),
            analysis=evaluation or None,
            stage=stage,
            error=state.get("error"),
            parse_method=state.get("parse_method"),
            screening_outcome="error" if stage == "error" else state.get("screening_outcome", "ranked"),
            screening_reason=state.get("screening_reason"),
            preview_available=state.get("file_type") == "pdf" and stage != "skipped",
    )
    candidate.outcome = current_outcome(candidate.model_dump(), score_lines=(state.get("jd_structured") or {}).get("score_lines"))
    return ProcessedCandidateRecord(
        candidate=candidate,
        resume_structured=ResumeStructured.model_validate(resume if isinstance(resume, dict) else {}),
    )


async def _publish_record(session_id: str, record: ProcessedCandidateRecord) -> None:
    session = _sessions[session_id]
    result = record.candidate
    _results[session_id].append(record)
    track_progress(session_id, result.candidate_id, result.stage, result.file_name)
    if result.stage in {"done", "review"}:
        session.completed += 1
    elif result.stage == "filtered":
        session.filtered += 1
    elif result.stage == "error":
        session.failed += 1
    await manager.send(session_id, {
        "type": "result", "session_id": session_id, "candidate_id": result.candidate_id,
        "result": result.model_dump(),
    })


async def run_pipeline(
    files: list[tuple[str, str, str]],  # [(file_path, file_name, file_type), ...]
    session_id: str,
    jd_dict: dict[str, Any],
    scoring_schema_dict: dict[str, Any],
    configuration_snapshot: dict | None = None,
    *,
    force_reanalysis: bool = False,
) -> None:
    """
    Process all resumes concurrently (up to MAX_CONCURRENCY at once).
    Updates session state and results store. Sends WebSocket completion event.
    """
    started = monotonic()
    session = _sessions.get(session_id)
    if not session:
        logger.error("session_not_found", session_id=session_id)
        return

    # ── Deduplicate by SHA-256 hash ───────────────────────────────────────────
    seen_hashes: dict[str, str] = {}   # hash → first file_name
    unique_files: list[tuple[str, str, str, str]] = []  # (path, name, type, hash)
    original_paths: dict[str, str] = {}
    duplicate_paths: list[str] = []
    skipped = 0

    for file_path, file_name, file_type in files:
        try:
            with open(file_path, "rb") as f:
                file_hash = hashlib.file_digest(f, "sha256").hexdigest()
        except OSError:
            await _publish_record(session_id, ProcessedCandidateRecord(candidate=CandidateResult(
                candidate_id=str(uuid.uuid4()), file_name=file_name, stage="error",
                error="无法读取已上传文件。", screening_outcome="error",
            )))
            continue

        if file_hash in seen_hashes:
            original = seen_hashes[file_hash]
            dup_record = ProcessedCandidateRecord(
                candidate=CandidateResult(
                    candidate_id=str(uuid.uuid4()),
                    resume_fingerprint=file_hash,
                    file_name=file_name,
                    stage="skipped",
                    error=f"与「{original}」重复，已跳过",
                    screening_outcome="duplicate",
                    screening_reason=f"与「{original}」重复，已跳过",
                ),
            )
            original_paths[dup_record.candidate.candidate_id] = file_path
            duplicate_paths.append(file_path)
            await _publish_record(session_id, dup_record)
            skipped += 1
            logger.warning("duplicate_file_skipped", file=file_name, original=original)
        else:
            seen_hashes[file_hash] = file_name
            unique_files.append((file_path, file_name, file_type, file_hash))

    tasks = []
    model_blocked = asyncio.Event()
    candidate_ids = []
    for file_path, file_name, file_type, file_hash in unique_files:
        candidate_id = str(uuid.uuid4())
        candidate_ids.append(candidate_id)
        track_progress(session_id, candidate_id, "queued", file_name)
        task = _process_single_resume(
            file_path, file_name, file_type, session_id, candidate_id,
            jd_dict, scoring_schema_dict, _worker_limit, file_hash, force_reanalysis=force_reanalysis,
            model_blocked=model_blocked,
        )
        tasks.append(task)

    # Run all resumes with bounded concurrency
    completed_results = await asyncio.gather(*tasks, return_exceptions=True)

    for (file_path, file_name, file_type, file_hash), candidate_id, res in zip(unique_files, candidate_ids, completed_results):
        if file_type == "pdf" or isinstance(res, BaseException) or res.candidate.stage in {"error", "skipped"}:
            original_paths[candidate_id] = file_path
        if isinstance(res, BaseException):
            logger.error("task_exception", session_id=session_id, error=str(res))
            if _progress[session_id][candidate_id]["stage"] not in {"done", "review", "filtered", "error"}:
                await _publish_record(session_id, ProcessedCandidateRecord(candidate=CandidateResult(
                    candidate_id=candidate_id, file_name=file_name, stage="error", resume_fingerprint=file_hash,
                    error="处理简历时出错，请重试。", screening_outcome="error",
                )))
    if settings.DATABASE_URL:
        try:
            await asyncio.to_thread(
                save_batch, session, get_results(session_id), configuration_snapshot or {},
                round(monotonic() - started, 2),
                original_paths,
            )
            session.history_saved = True
        except Exception as exc:
            logger.error("history_save_failed", session_id=session_id, error_type=type(exc).__name__)
    for path in duplicate_paths + [path for path, _, kind, _ in unique_files if kind != "pdf"]:
        try:
            os.unlink(path)
        except OSError:
            logger.warning("resume_temporary_file_cleanup_failed", session_id=session_id)
    session.status = "done"

    await manager.send(session_id, {
        "type": "complete",
        "session_id": session_id,
        "total": session.total_files,
        "completed": session.completed,
        "failed": session.failed,
        "skipped": skipped,
    })

    logger.info(
        "pipeline_complete",
        session_id=session_id,
        total=session.total_files,
        completed=session.completed,
        failed=session.failed,
        skipped=skipped,
    )


async def save_upload_to_temp(file_bytes: bytes, suffix: str) -> str:
    """Write uploaded bytes to a temp file and return the path."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=settings.UPLOAD_DIR) as tmp:
        tmp.write(file_bytes)
        return tmp.name
