"""
Resume processing for one file. After parsing,
one model response supplies the candidate profile, evidence, and interview questions.

Progress events are sent to the WebSocket manager at each stage transition.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from time import perf_counter
from typing import Any, Optional

import diskcache
from langgraph.graph import StateGraph, START, END
from typing_extensions import TypedDict
from pydantic import ValidationError

from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import get_model_config
from agents.match_summary import summarize_match
from models.schemas import EvaluationResult, JobDescriptionStructured, ResumeAssessment, ScoringSchema
from agents.interview_review import (
    common_questions, locate_evidence, prioritize_questions, required_items, verify_requirements,
)
from tools.parse_result import SourcePart
from agents.analysis_theme import grounded_report, match_evidence, validate_dimensions
from tools.pdf_tool import parse_pdf
from tools.docx_tool import parse_docx
from tools.ocr_tool import parse_with_ocr
from agents.llm_client import build_chain, invoke_with_retry
from server.ws.manager import manager

logger = get_logger(__name__)
_settings = get_settings()

OCR_CONFIDENCE_THRESHOLD = 0.5  # trigger OCR when primary confidence < this

# Combined model response cache, scoped to model, prompt, text and rubric.
_eval_cache = diskcache.Cache(_settings.CACHE_DIR)
_prompt_dir = Path(__file__).resolve().parents[1] / "prompts"


def _model_cache_key(prompt: str, inputs: str) -> str:
    revision = hashlib.sha256((_prompt_dir / f"{prompt}.yaml").read_bytes()).hexdigest()
    return f"{prompt}:v3:{get_model_config().cache_key}:{revision}:{inputs}"

# ─── Lazy chain builders ───────────────────────────────────────────────────────
def _get_eval_chain():
    return build_chain("evaluation", ResumeAssessment)


# ─── LangGraph State ──────────────────────────────────────────────────────────

class ResumeState(TypedDict):
    # ── Inputs ──
    file_name: str
    file_path: str          # path to temp file on disk
    file_type: str          # "pdf" | "docx"
    file_hash: str          # SHA-256 of raw file bytes
    session_id: str
    candidate_id: str
    jd_structured: dict     # JobDescriptionStructured.model_dump()
    scoring_schema: dict    # ScoringSchema.model_dump()

    # ── Parsing stage ──
    raw_text: Optional[str]
    source_parts: list[SourcePart]
    parse_method: str       # "primary" | "ocr" | "failed"
    parse_error: Optional[str]

    resume_structured: Optional[dict]

    # ── Screening stage ──
    screening_reason: Optional[str]
    screening_outcome: str

    # ── Evaluation stage ──
    evaluation: Optional[dict]

    # ── Final ──
    stage: str              # queued|parsing|extracting|screening|evaluating|done|error|skipped|filtered|review
    error: Optional[str]


# ─── Helper ───────────────────────────────────────────────────────────────────

async def _emit(session_id: str, candidate_id: str, stage: str, message: str, data: dict | None = None):
    from agents.orchestrator import update_stage
    update_stage(session_id, candidate_id, stage)
    await manager.send(session_id, {
        "type": "progress",
        "session_id": session_id,
        "candidate_id": candidate_id,
        "stage": stage,
        "message": message,
        "data": data or {},
    })


# ─── Graph Nodes ──────────────────────────────────────────────────────────────

async def parse_file_node(state: ResumeState) -> dict[str, Any]:
    """STEP 2a: Read file bytes and extract raw text."""
    await _emit(state["session_id"], state["candidate_id"], "parsing",
                f"正在解析 {state['file_name']}…")

    try:
        with open(state["file_path"], "rb") as f:
            file_bytes = f.read()
    except OSError as e:
        logger.error("file_read_error", file=state["file_name"], error=str(e))
        return {
            "raw_text": None,
            "parse_method": "failed",
            "parse_error": f"Cannot read file: {e}",
            "stage": "error",
            "error": "无法读取此简历文件。",
        }

    if state["file_type"] == "pdf":
        result = await asyncio.to_thread(parse_pdf, file_bytes, state["file_name"])
        if result.confidence < OCR_CONFIDENCE_THRESHOLD and not result.error:
            logger.info("low_confidence_falling_back_to_ocr",
                        file=state["file_name"], confidence=result.confidence)
            await _emit(state["session_id"], state["candidate_id"], "parsing",
                        f"文本提取置信度为 {result.confidence:.0%}，正在识别图片文字…")
            result = await asyncio.to_thread(parse_with_ocr, file_bytes, state["file_name"])
    elif state["file_type"] == "docx":
        result = await asyncio.to_thread(parse_docx, file_bytes, state["file_name"])
    else:
        return {
            "raw_text": None,
            "parse_method": "failed",
            "parse_error": "此简历的文件格式不受支持。",
            "stage": "error",
            "error": "此简历的文件格式不受支持。",
        }

    if result.error or not result.text.strip():
        return {
            "raw_text": None,
            "parse_method": "failed",
            "parse_error": result.error or "Empty text extracted",
            "stage": "error",
            "error": "未能提取简历文本，请检查文件内容。",
        }

    return {
        "raw_text": result.text,
        "source_parts": result.parts,
        "parse_method": result.method,
        "parse_error": None,
        "stage": "evaluating",
    }


async def evaluate_node(state: ResumeState) -> dict[str, Any]:
    await _emit(state["session_id"], state["candidate_id"], "evaluating",
                "正在核对岗位证据并生成面试问题…")

    resume_text = state["raw_text"] or ""
    text_hash = hashlib.sha256(resume_text.encode()).hexdigest()
    job = state["jd_structured"]
    rubric = ScoringSchema.model_validate(state["scoring_schema"])
    hard_gates = job.get("hard_gates", [])
    items = list(dict.fromkeys([
        *hard_gates,
        *required_items(JobDescriptionStructured.model_validate(job), job.get("review_requirements", [])),
    ]))
    rubric_json = rubric.model_dump_json()
    focus = {key: job[key] for key in ("interview_focus", "round_focus") if job.get(key)}
    job_json = json.dumps({key: value for key, value in job.items()
                          if key not in {"interview_focus", "round_focus"}}, ensure_ascii=False, sort_keys=True)
    focus_json = json.dumps(focus, ensure_ascii=False)
    job_hash = hashlib.sha256(f"{job_json}\n{rubric_json}\n{focus_json}".encode()).hexdigest()
    cache_key = _model_cache_key("evaluation", f"{text_hash}:{job_hash}")
    started = perf_counter()
    cached = False
    try:
        raw = _eval_cache.get(cache_key) if state.get("file_hash") else None
        cached = raw is not None
        if not cached:
            raw = await invoke_with_retry(_get_eval_chain(), {
                "jd_json": job_json,
                "resume_text": resume_text,
                "scoring_schema_json": rubric_json,
                "required_items_json": json.dumps(items, ensure_ascii=False),
                "focus_json": focus_json,
            })
        assessment = ResumeAssessment.model_validate(raw)
        if assessment.report is None:
            raise ValueError("分析报告缺失")

        parts = state["source_parts"]
        checks = verify_requirements(items, assessment.required_checks, parts, set(hard_gates))
        scores = []
        for row in validate_dimensions(rubric, assessment):
            if match_evidence(row.evidence, resume_text):
                scores.append(row.model_copy(update={"location": locate_evidence(row.evidence, parts)}))
            else:
                scores.append(row.model_copy(update={
                    "score": 0, "evidence": "", "location": None,
                    "reason": "简历中缺少可核对的直接证据，建议面试核实。",
                    "gap": "简历未给出该维度的直接证据。",
                }))

        report = grounded_report(assessment.report.model_dump(), resume_text)
        for item in [*report.observations, *report.questions]:
            item.location = locate_evidence(item.evidence, parts)
        report.observations = report.observations[:3]
        report.questions = prioritize_questions(report.questions, checks)
        projects = {}
        for item in report.project_matches:
            location = locate_evidence(item.evidence, parts)
            if location and item.title.strip():
                projects.setdefault(item.title.strip(), item.model_copy(update={"location": location}))
        report.project_matches = list(projects.values())
        score_map = {row.name: row.reason for row in scores}
        priority_dimensions = sorted(rubric.dimensions, key=lambda dim: -dim.max_points)[:3]
        match = summarize_match(rubric, scores, checks)
        needs_review = match.verdict in {"gate_conflict", "needs_review"}
        evaluation = EvaluationResult(
            fit_score=None if needs_review else match.evidence_score,
            explanation=[score_map[dim.name] for dim in priority_dimensions],
            dimensions=scores, rubric=rubric.dimensions, report=report,
            required_checks=checks, common_questions=common_questions(items),
            match_summary=match,
        )
        if not cached and state.get("file_hash"):
            _eval_cache[cache_key] = assessment.model_dump()

        resume = assessment.resume.model_dump()
        return {
            "resume_structured": resume,
            "evaluation": evaluation.model_dump(),
            "stage": "review" if needs_review else "done",
            "screening_outcome": "review" if needs_review else "ranked",
            "screening_reason": match.reason if needs_review else None,
            "error": None,
        }
    except ValidationError as exc:
        logger.warning("resume_assessment_invalid", file=state["file_name"], issues=exc.error_count())
        return {"stage": "error", "error": "模型返回的分析格式有误，请重试。"}
    except Exception as exc:
        logger.warning("resume_assessment_failed", file=state["file_name"], error_type=type(exc).__name__)
        return {"stage": "error", "error": "简历分析失败，请重试。"}
    finally:
        logger.info("resume_stage_time", stage="evaluation", cached=cached,
                    seconds=round(perf_counter() - started, 3))


def build_resume_graph():
    builder = StateGraph(ResumeState)
    builder.add_node("parse_file", parse_file_node)
    builder.add_node("evaluate", evaluate_node)
    builder.add_edge(START, "parse_file")
    builder.add_conditional_edges(
        "parse_file", lambda state: "end" if state["stage"] == "error" else "evaluate",
        {"evaluate": "evaluate", "end": END},
    )
    builder.add_edge("evaluate", END)
    return builder.compile()


# Compiled once, reused for all resumes
resume_graph = build_resume_graph()
