"""
Resume processing for one file. After parsing,
one model response supplies the candidate profile, evidence, and interview questions.

Progress events are sent to the WebSocket manager at each stage transition.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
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
from agents.prescreen import screen_resume
from agents.match_summary import summarize_match
from models.schemas import ScoreLines
from server.history_view import outcome_status
from agents.evidence import locate_quote, verified_quotes
from agents.evidence_repair import repair_scores
from models.schemas import EvidenceReference, EvaluationResult, JobDescriptionStructured, ResumeAssessment, ScoringSchema
from agents.interview_review import (
    common_questions, explicit_customer_requirements, jd_requirement_warnings, metric_conflict_questions, prioritize_questions, required_items, verify_requirements,
)
from tools.parse_result import SourcePart
from agents.analysis_theme import grounded_report, validate_dimensions
from tools.pdf_tool import parse_pdf
from tools.docx_tool import parse_docx
from tools.ocr_tool import OCR_UNAVAILABLE, parse_with_ocr
from agents.llm_client import ModelCallError, build_chain, invoke_with_retry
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
    force_reanalysis: bool
    model_access_failed: bool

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
            ocr = await asyncio.to_thread(parse_with_ocr, file_bytes, state["file_name"])
            if ocr.confidence > result.confidence or not result.text.strip():
                result = ocr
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
            "error": OCR_UNAVAILABLE if result.error == OCR_UNAVAILABLE else "未能提取简历文本，请检查文件内容。",
        }

    if re.match(r"简历分析\s*Agent\s*(?:[·•]\s*)?候选人报告", result.text.lstrip()) and "评分依据" in result.text:
        return {"stage": "error", "error": "这个文件是已生成的候选人分析报告，请上传原始简历。"}

    job = state["jd_structured"]
    policy = job.get("prescreen") or {}
    if (policy.get("conditions") or policy.get("skip_unrelated")) and not job.get("manual_prescreen_override"):
        await _emit(state["session_id"], state["candidate_id"], "initial_screen", "正在初筛岗位条件…")
        reason = await screen_resume(job, result.text)
        if reason:
            return {"stage": "skipped", "parse_method": result.method,
                    "screening_outcome": "prescreen_skip", "screening_reason": reason}
    return {
        "raw_text": result.text,
        "source_parts": result.parts,
        "parse_method": result.method,
        "parse_error": None,
        "stage": "evaluating",
    }


async def evaluate_node(state: ResumeState) -> dict[str, Any]:
    resume_text = state["raw_text"] or ""
    text_hash = hashlib.sha256(resume_text.encode()).hexdigest()
    job = state["jd_structured"]
    rubric = ScoringSchema.model_validate(state["scoring_schema"])
    hard_gates = job.get("hard_gates", [])
    jd_text = job.get("job_description", "")
    items = list(dict.fromkeys([
        *hard_gates,
        *required_items(JobDescriptionStructured.model_validate(job), job.get("review_requirements", []), jd_text),
    ]))
    customer_items = explicit_customer_requirements(job.get("job_description", ""))
    rubric_json = rubric.model_dump_json()
    focus = {key: job[key] for key in ("interview_focus", "round_focus") if job.get(key)}
    job_json = json.dumps({key: value for key, value in job.items()
                          if key not in {"interview_focus", "round_focus", "score_lines"}}, ensure_ascii=False, sort_keys=True)
    focus_json = json.dumps(focus, ensure_ascii=False)
    job_hash = hashlib.sha256(f"{job_json}\n{rubric_json}\n{focus_json}".encode()).hexdigest()
    cache_key = _model_cache_key("evaluation", f"{text_hash}:{job_hash}")
    started = perf_counter()
    cached = False
    try:
        force_reanalysis = state.get("force_reanalysis", False)
        raw = _eval_cache.get(cache_key) if state.get("file_hash") and not force_reanalysis else None
        cached = raw is not None
        await _emit(state["session_id"], state["candidate_id"], "evaluating",
                    "正在复用相同条件的分析结果…" if cached else "正在调用模型核对岗位证据并生成面试问题…")
        if not cached:
            raw = await invoke_with_retry(_get_eval_chain(), {
                "jd_json": job_json,
                "resume_text": resume_text,
                "scoring_schema_json": rubric_json,
                "required_items_json": json.dumps(items, ensure_ascii=False),
                "customer_items_json": json.dumps(customer_items, ensure_ascii=False),
                "focus_json": focus_json,
            })
        assessment = ResumeAssessment.model_validate(raw)
        if assessment.report is None:
            raise ValueError("分析报告缺失")

        parts = state["source_parts"]
        checks = verify_requirements(items, assessment.required_checks, parts, set(hard_gates))
        required_for_decision = set(hard_gates) | set(job.get("review_requirements", []))
        for check in checks:
            check.decision_role = "screen" if check.requirement in required_for_decision else "interview"
        customer_checks = verify_requirements(customer_items, assessment.customer_checks, parts, set())
        proposed_scores = validate_dimensions(rubric, assessment)
        if not cached:
            proposed_scores = await repair_scores(proposed_scores, rubric, parts)
            assessment.scores = proposed_scores
        scores = []
        for row in proposed_scores:
            quotes = verified_quotes(row.evidence, row.evidence_parts, parts)
            if quotes:
                scores.append(row.model_copy(update={
                    "evidence": quotes[0][0], "location": quotes[0][1], "evidence_parts": [],
                    "evidence_refs": [EvidenceReference(evidence=quote, location=loc) for quote, loc in quotes[1:]],
                    "evidence_status": "verified",
                }))
            else:
                pending = bool(row.evidence.strip() or row.evidence_parts or row.score > 0)
                scores.append(row.model_copy(update={
                    "score": 0, "evidence": "", "location": None,
                    "evidence_parts": [], "evidence_refs": [], "evidence_status": "unverified" if pending else None,
                    "reason": "模型识别到线索，但未能定位连续原文，暂不计分。" if pending else "简历中缺少可核对的直接证据。",
                    "gap": "请人工核实相关原文。" if pending else "简历未给出该维度的直接证据。",
                }))

        report = grounded_report(assessment.report.model_dump(), resume_text, parts)
        report.observations = report.observations[:3]
        report.questions = prioritize_questions([*metric_conflict_questions(parts), *report.questions], checks)
        projects = {}
        for item in report.project_matches:
            title = item.title.strip()
            quotes = verified_quotes(item.evidence, item.evidence_parts, parts)
            if title and quotes:
                projects.setdefault(title, item.model_copy(update={
                    "evidence": quotes[0][0], "location": quotes[0][1], "evidence_parts": [],
                    "evidence_refs": [EvidenceReference(evidence=quote, location=loc) for quote, loc in quotes[1:]],
                    "evidence_status": "verified",
                }))
            elif len(title) >= 4 and (located := locate_quote(title, parts)):
                projects.setdefault(title, item.model_copy(update={
                    "evidence": located[0], "location": located[1], "evidence_parts": [], "evidence_refs": [],
                    "evidence_status": "unverified", "relevance": "项目名称可在简历中定位，匹配依据待核实。",
                    "relation": "gap", "contribution": "", "outcome": "", "gap": "请复核该项目的实际职责和成果。", "requirements": [],
                }))
        report.project_matches = list(projects.values())
        score_map = {row.name: row.reason for row in scores}
        priority_dimensions = sorted(rubric.dimensions, key=lambda dim: -dim.max_points)[:3]
        match = summarize_match(rubric, scores, checks, job.get("review_requirements"))
        status = outcome_status(match.verdict, match.evidence_score, ScoreLines.model_validate(job.get("score_lines") or {}))
        filtered = status == "filtered"
        needs_review = status == "priority_review"
        evaluation = EvaluationResult(
            fit_score=None if needs_review or filtered else match.evidence_score,
            explanation=[score_map[dim.name] for dim in priority_dimensions],
            dimensions=scores, rubric=rubric.dimensions, report=report,
            required_checks=checks, common_questions=common_questions(items),
            customer_checks=customer_checks,
            match_summary=match, analysis_source="cache" if cached else "model",
            jd_warnings=jd_requirement_warnings(jd_text),
        )
        if not cached and state.get("file_hash"):
            _eval_cache[cache_key] = assessment.model_dump()

        resume = assessment.resume.model_dump()
        return {
            "resume_structured": resume,
            "evaluation": evaluation.model_dump(),
            "stage": "filtered" if filtered else "review" if needs_review else "done",
            "screening_outcome": "filtered" if filtered else "review" if needs_review else "ranked",
            "screening_reason": match.reason if needs_review else None,
            "error": None,
        }
    except ModelCallError as exc:
        logger.warning("resume_model_call_failed", file=state["file_name"], http_status=exc.status)
        return {"stage": "error", "model_access_failed": exc.authorization_failed,
                "error": "模型服务拒绝访问，请检查模型权限后重试。" if exc.authorization_failed else str(exc)}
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
        "parse_file", lambda state: "end" if state["stage"] in {"error", "skipped"} else "evaluate",
        {"evaluate": "evaluate", "end": END},
    )
    builder.add_edge("evaluate", END)
    return builder.compile()


# Compiled once, reused for all resumes
resume_graph = build_resume_graph()
