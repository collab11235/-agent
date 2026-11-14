"""
STEP 2 + STEP 3 — Resume Processing LangGraph Pipeline (PER RESUME)

Graph: START → parse_file → llm_extract → evaluate → END
       Error edges skip remaining nodes and land on END.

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
from models.schemas import ResumeStructured, EvaluationResult, DimensionEvaluation, ScoringSchema
from agents.analysis_theme import grounded_report, match_evidence, validate_dimensions
from agents.initial_screen import HardRequirement, find_conflict
from tools.pdf_tool import parse_pdf
from tools.docx_tool import parse_docx
from tools.ocr_tool import parse_with_ocr
from agents.llm_client import build_chain, invoke_with_retry
from agents.graduation_screening import evaluate_graduation_year_filter
from server.ws.manager import manager

logger = get_logger(__name__)
_settings = get_settings()

OCR_CONFIDENCE_THRESHOLD = 0.5  # trigger OCR when primary confidence < this

# Evaluation result cache — keyed by (file_hash, jd_hash)
_eval_cache = diskcache.Cache(_settings.CACHE_DIR)
_extract_cache = diskcache.Cache(_settings.CACHE_DIR)
_prompt_dir = Path(__file__).resolve().parents[1] / "prompts"
_provider = hashlib.sha256(_settings.XAI_BASE_URL.encode()).hexdigest()


def _model_cache_key(prompt: str, inputs: str) -> str:
    revision = hashlib.sha256((_prompt_dir / f"{prompt}.yaml").read_bytes()).hexdigest()
    return f"{prompt}:v2:{_provider}:{_settings.MODEL_NAME}:{revision}:{inputs}"

# ─── Lazy chain builders ───────────────────────────────────────────────────────
_resume_chain = None
_eval_chain = None


def _get_resume_chain():
    global _resume_chain
    if _resume_chain is None:
        _resume_chain = build_chain("resume_parsing", ResumeStructured)
    return _resume_chain


def _get_eval_chain():
    global _eval_chain
    if _eval_chain is None:
        _eval_chain = build_chain("evaluation", DimensionEvaluation)
    return _eval_chain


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
    graduation_filter: dict
    initial_rules: list[dict]

    # ── Parsing stage ──
    raw_text: Optional[str]
    parse_method: str       # "primary" | "ocr" | "failed"
    parse_confidence: float
    parse_error: Optional[str]

    # ── LLM extraction stage ──
    resume_structured: Optional[dict]
    llm_error: Optional[str]

    # ── Screening stage ──
    screening_reason: Optional[str]
    screening_outcome: str
    graduation_year_info: Optional[dict]
    initial_screen: Optional[dict]

    # ── Evaluation stage ──
    evaluation: Optional[dict]
    eval_error: Optional[str]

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
            "parse_confidence": 0.0,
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
            "parse_confidence": 0.0,
            "parse_error": "此简历的文件格式不受支持。",
            "stage": "error",
            "error": "此简历的文件格式不受支持。",
        }

    if result.error or not result.text.strip():
        return {
            "raw_text": None,
            "parse_method": "failed",
            "parse_confidence": 0.0,
            "parse_error": result.error or "Empty text extracted",
            "stage": "error",
            "error": "未能提取简历文本，请检查文件内容。",
        }

    return {
        "raw_text": result.text,
        "parse_method": result.method,
        "parse_confidence": result.confidence,
        "parse_error": None,
        "stage": "extracting",
    }


async def llm_extract_node(state: ResumeState) -> dict[str, Any]:
    """STEP 2b: Send parsed text to LLM → structured ResumeJSON."""
    await _emit(state["session_id"], state["candidate_id"], "extracting",
                "正在提取简历信息…")

    started = perf_counter()
    text_hash = hashlib.sha256((state["raw_text"] or "").encode()).hexdigest()
    cache_key = _model_cache_key("resume_parsing", text_hash)
    try:
        cached = _extract_cache.get(cache_key) if state.get("file_hash") else None
        raw = cached if cached is not None else await invoke_with_retry(_get_resume_chain(), {"resume_text": state["raw_text"]})
        structured = ResumeStructured(**raw)
        if cached is None and state.get("file_hash"):
            _extract_cache[cache_key] = structured.model_dump()
        logger.info("resume_stage_time", stage="extraction", cached=cached is not None, seconds=round(perf_counter() - started, 3))
        return {
            "resume_structured": structured.model_dump(),
            "llm_error": None,
            "stage": "screening",
        }
    except ValidationError as e:
        logger.error("resume_validation_error", file=state["file_name"], error=str(e))
        return {
            "resume_structured": None,
            "llm_error": f"Validation error: {e}",
            "stage": "error",
            "error": "模型返回的简历信息格式有误，请重试。",
        }
    except Exception as e:
        logger.error("resume_llm_error", file=state["file_name"], error=str(e))
        return {
            "resume_structured": None,
            "llm_error": str(e),
            "stage": "error",
            "error": "模型提取简历信息失败，请重试。",
        }


async def screen_candidate_node(state: ResumeState) -> dict[str, Any]:
    """STEP 2c: Apply optional graduation-year screening before evaluation."""
    await _emit(
        state["session_id"],
        state["candidate_id"],
        "screening",
        "正在检查毕业年份…",
    )

    screening = evaluate_graduation_year_filter(
        jd_structured=state["jd_structured"],
        resume_structured=state["resume_structured"] or {},
        config_dict=state.get("graduation_filter"),
    )

    return {
        "screening_reason": screening["screening_reason"],
        "screening_outcome": screening["screening_outcome"],
        "graduation_year_info": screening["graduation_year_info"],
        "stage": screening["stage"],
        "error": None,
    }


async def evaluate_node(state: ResumeState) -> dict[str, Any]:
    """STEP 3: Evaluate candidate fit against JD using per-dimension scoring."""
    await _emit(state["session_id"], state["candidate_id"], "evaluating",
                "正在计算岗位匹配分数…")

    # Build cache key from file content hash + JD content hash
    jd_hash = hashlib.sha256(json.dumps(
        {"job": state["jd_structured"], "rubric": state["scoring_schema"]},
        sort_keys=True, ensure_ascii=False,
    ).encode()).hexdigest()
    text_hash = hashlib.sha256((state.get("raw_text") or "").encode()).hexdigest()
    cache_key = _model_cache_key("evaluation", f"{text_hash}:{jd_hash}")
    started = perf_counter()
    cached = False
    try:
        # ── Cache hit: return persisted evaluation ────────────────────────────
        if state.get("file_hash") and cache_key in _eval_cache:
            cached = True
            cached_eval = _eval_cache[cache_key]
            logger.info("eval_cache_hit", file=state["file_name"])
            evaluation = EvaluationResult(**cached_eval)
        else:
            jd_json = json.dumps(state["jd_structured"], ensure_ascii=False)
            resume_text = state.get("raw_text") or ""
            scoring_schema_json = json.dumps(state["scoring_schema"], ensure_ascii=False)

            raw = await invoke_with_retry(_get_eval_chain(), {
                "jd_json": jd_json,
                "resume_text": resume_text,
                "scoring_schema_json": scoring_schema_json,
            })
            dim_eval = DimensionEvaluation(**raw)

            # ── Assemble score from dimensions (pure Python) ──────────────────
            rubric = ScoringSchema.model_validate(state["scoring_schema"])
            scores = validate_dimensions(rubric, dim_eval)
            scores = [
                row if match_evidence(row.evidence, resume_text) else row.model_copy(update={
                    "score": 0, "evidence": "", "reason": "简历中缺少可核对的直接证据，建议面试核实。",
                })
                for row in scores
            ]
            if dim_eval.report is None:
                raise ValueError("分析报告缺失")
            report = grounded_report(dim_eval.report.model_dump(), resume_text)
            fit_score = sum(row.score for row in scores)

            # Top 3 bullets: from dimensions with highest max_points
            top3_names = [d.name for d in sorted(rubric.dimensions, key=lambda d: -d.max_points)[:3]]
            score_map = {ds.name: ds.reason for ds in scores}
            explanation = [score_map.get(n, "暂无该维度的评分理由。") for n in top3_names]

            evaluation = EvaluationResult(
                fit_score=fit_score, explanation=explanation,
                dimensions=scores, rubric=rubric.dimensions, report=report,
            )

            # Persist result for future uploads of the same resume+JD pair
            if state.get("file_hash"):
                _eval_cache[cache_key] = evaluation.model_dump()

        logger.info("resume_stage_time", stage="evaluation", cached=cached, seconds=round(perf_counter() - started, 3))
        # Extract candidate name for the result
        personal = state["resume_structured"].get("personal_info", {})
        first = personal.get("first_name") or ""
        last = personal.get("last_name") or ""
        name = f"{first} {last}".strip() or None

        result_data = {
            "candidate_id": state["candidate_id"],
            "file_name": state["file_name"],
            "name": name,
            "email": personal.get("email"),
            "phone": personal.get("phone"),
            "score": evaluation.fit_score,
            "explanation": evaluation.explanation,
            "analysis": evaluation.model_dump(),
            "stage": "done",
            "parse_method": state["parse_method"],
            "error": None,
            "screening_outcome": state.get("screening_outcome", "ranked"),
            "screening_reason": state.get("screening_reason"),
            "graduation_year_info": state.get("graduation_year_info"),
            "preview_available": state.get("file_type") == "pdf",
        }

        # Emit final result
        await manager.send(state["session_id"], {
            "type": "result",
            "session_id": state["session_id"],
            "candidate_id": state["candidate_id"],
            "result": result_data,
        })

        return {
            "evaluation": evaluation.model_dump(),
            "eval_error": None,
            "stage": "done",
            "error": None,
        }
    except ValidationError as e:
        logger.error("eval_validation_error", file=state["file_name"], error=str(e))
        return {
            "evaluation": None,
            "eval_error": str(e),
            "stage": "error",
            "error": "模型返回的评分格式有误，请重试。",
        }
    except Exception as e:
        logger.error("eval_llm_error", file=state["file_name"], error=str(e))
        return {
            "evaluation": None,
            "eval_error": str(e),
            "stage": "error",
            "error": "简历评分失败，请重试。",
        }


# ─── Conditional routing ──────────────────────────────────────────────────────

async def initial_screen_node(state: ResumeState) -> dict:
    await _emit(state["session_id"], state["candidate_id"], "initial_screen", "正在核对岗位硬条件…")
    if state.get("parse_method") == "ocr" or state.get("parse_confidence", 0) < 1:
        return {}
    rules = [HardRequirement.model_validate(item) for item in state["initial_rules"]]
    conflict = find_conflict(state.get("raw_text") or "", rules)
    if conflict is None:
        return {}
    rule, quote = conflict
    return {
        "stage": "filtered", "screening_outcome": "filtered",
        "screening_reason": f"硬条件「{rule.requirement}」与简历自述有明确冲突。",
        "initial_screen": {"requirement": rule.requirement, "evidence": quote},
    }


def route_after_parse(state: ResumeState) -> str:
    if state.get("parse_method") == "failed" or state.get("stage") == "error":
        return "end_error"
    return "initial_screen" if state.get("initial_rules") else "llm_extract"


def route_after_initial(state: ResumeState) -> str:
    return "end_final" if state.get("initial_screen") else "llm_extract"


def route_after_extract(state: ResumeState) -> str:
    if state.get("stage") == "error" or state.get("resume_structured") is None:
        return "end_error"
    return "screen_candidate"


def route_after_screen(state: ResumeState) -> str:
    if state.get("stage") == "evaluating":
        return "evaluate"
    return "end_final"


# ─── Graph compilation ────────────────────────────────────────────────────────

def build_resume_graph():
    builder = StateGraph(ResumeState)

    builder.add_node("parse_file", parse_file_node)
    builder.add_node("check_hard_requirements", initial_screen_node)
    builder.add_node("llm_extract", llm_extract_node)
    builder.add_node("screen_candidate", screen_candidate_node)
    builder.add_node("evaluate", evaluate_node)

    builder.add_edge(START, "parse_file")
    builder.add_conditional_edges(
        "parse_file",
        route_after_parse,
        {"llm_extract": "llm_extract", "initial_screen": "check_hard_requirements", "end_error": END},
    )
    builder.add_conditional_edges("check_hard_requirements", route_after_initial, {"llm_extract": "llm_extract", "end_final": END})
    builder.add_conditional_edges(
        "llm_extract",
        route_after_extract,
        {"screen_candidate": "screen_candidate", "end_error": END},
    )
    builder.add_conditional_edges(
        "screen_candidate",
        route_after_screen,
        {"evaluate": "evaluate", "end_final": END},
    )
    builder.add_edge("evaluate", END)

    return builder.compile()


# Compiled once, reused for all resumes
resume_graph = build_resume_graph()
