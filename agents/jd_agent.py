"""
STEP 1 — Job Description → Structured JSON (ONE-TIME LLM CALL)
The result is persisted in a disk cache keyed by SHA-256 of the JD text.
Subsequent calls with the same JD return immediately from cache.
"""
from __future__ import annotations

import hashlib
import json

import diskcache
from pydantic import ValidationError

from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import get_model_config, use_model_config
from models.schemas import JobDescriptionStructured, ScoringSchema, confirmed_job_text
from agents.llm_client import build_chain, invoke_with_retry
from agents.scoring_schema_agent import generate_scoring_schema

logger = get_logger(__name__)
settings = get_settings()

_cache = diskcache.Cache(settings.CACHE_DIR)
_COLLECTION_FIELDS = {"required_skills", "preferred_skills", "responsibilities", "keywords", "weighting_signals"}


def _get_jd_chain():
    return build_chain("jd_parsing", JobDescriptionStructured)


def _hash_jd(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


async def parse_job_description(jd_text: str) -> tuple[str, JobDescriptionStructured, ScoringSchema]:
    """
    Parse a job description into structured JSON and generate a scoring schema.

    Returns:
        (jd_id, JobDescriptionStructured, ScoringSchema)
        jd_id is the SHA-256 hash used as cache key for both JD and schema.

    LLM calls are made ONLY when the JD has not been seen before.
    """
    jd_id = _hash_jd(jd_text)
    config = get_model_config()

    # ── Cache hit ──────────────────────────────────────────────────────────────
    cache_key = f"jd:cited-v1:zh-CN:{config.cache_key}:{jd_id}"
    if cache_key in _cache:
        logger.info("jd_cache_hit", jd_id=jd_id)
        cached_dict = _cache[cache_key]
        structured = JobDescriptionStructured(**cached_dict)
    else:
        # ── Cache miss → LLM call ─────────────────────────────────────────────
        logger.info("jd_cache_miss_calling_llm", jd_id=jd_id, chars=len(jd_text))
        chain = _get_jd_chain()

        try:
            raw_output = await invoke_with_retry(chain, {"job_description": jd_text})
            structured = JobDescriptionStructured.model_validate({
                key: value for key, value in raw_output.items() if value is not None or key not in _COLLECTION_FIELDS
            })
            structured.prescreen = type(structured.prescreen)()
            structured.citations = [ref for ref in structured.citations if ref.quote.strip() and ref.quote in jd_text]
            # Only a person can choose a reading, including when the model supplied one.
            for conflict in structured.conflicts:
                conflict.selected = None
            if structured.conflicts:
                confirmed_job_text(jd_text, [c.model_copy(update={"selected": c.quotes[0]}) for c in structured.conflicts])
        except ValidationError as e:
            logger.error("jd_validation_error", jd_id=jd_id, issues=e.error_count())
            raise
        except Exception as e:
            logger.error("jd_llm_error", jd_id=jd_id, error=str(e))
            raise

        # ── Persist to cache ───────────────────────────────────────────────────
        _cache[cache_key] = structured.model_dump()
        logger.info("jd_parsed_and_cached", jd_id=jd_id, role=structured.role_title)

    with use_model_config(config):
        scoring_schema = await generate_scoring_schema(structured, "cited-v1:" + jd_id)
    return jd_id, structured, scoring_schema
