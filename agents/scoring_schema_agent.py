"""
Generates a JD-specific scoring schema (dimensions + weights) via LLM.
Cached per JD hash — generated only once per unique JD.
"""
from __future__ import annotations

import diskcache
from pydantic import ValidationError

from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import get_model_config
from models.schemas import JobDescriptionStructured, ScoringDimension, ScoringSchema
from agents.analysis_theme import generate_score_examples
from agents.llm_client import build_chain, invoke_with_retry

logger = get_logger(__name__)
settings = get_settings()

_schema_cache = diskcache.Cache(settings.CACHE_DIR)


def _get_schema_chain():
    return build_chain("scoring_schema", ScoringSchema)


def _fallback_schema(jd: JobDescriptionStructured) -> ScoringSchema:
    required = "、".join(jd.required_skills[:8]) or jd.role_title
    duties = "；".join(jd.responsibilities[:3]) or jd.role_title
    bonus = "、".join(jd.preferred_skills[:6])
    dimensions = [
        ScoringDimension(name="core_delivery", label="核心职责与能力", description=f"核对岗位能力：{required}。职责：{duties}。", max_points=40 if bonus else 50),
        ScoringDimension(name="project_relevance", label="项目相关性", description="核对过往职责、项目复杂度和可迁移能力。", max_points=30),
        ScoringDimension(name="outcomes", label="成果与个人贡献", description="核对交付结果、验收方式和本人职责。", max_points=20),
    ]
    if bonus:
        dimensions.append(ScoringDimension(name="preferred_skills", label="岗位加分项", description=f"核对优先条件：{bonus}。", max_points=10))
    return ScoringSchema(dimensions=[row.model_copy(update={"anchors": generate_score_examples(row, row.max_points)})
                                     for row in dimensions], generation_source="fallback")


def _validated_schema(raw: dict, jd: JobDescriptionStructured) -> ScoringSchema:
    try:
        schema = ScoringSchema.model_validate(raw)
    except ValidationError:
        return _fallback_schema(jd)
    rows = schema.dimensions
    if (not 3 <= len(rows) <= 6 or len({row.name for row in rows}) != len(rows)
            or any(row.max_points <= 0 or not all(value.strip() for value in (row.name, row.label, row.description)) for row in rows)):
        return _fallback_schema(jd)
    total = sum(row.max_points for row in rows)
    weights = [row.max_points for row in rows]
    if total != 100:
        shares = [divmod(100 * row.max_points, total) for row in rows]
        min_weight = int(any(whole == 0 for whole, _ in shares))
        if min_weight:
            shares = [divmod((100 - len(rows)) * row.max_points, total) for row in rows]
        weights = [whole + min_weight for whole, _ in shares]
        for index in sorted(range(len(rows)), key=lambda i: -shares[i][1])[:100 - sum(weights)]:
            weights[index] += 1
    return schema.model_copy(update={
        "dimensions": [row.model_copy(update={"max_points": weight, "anchors": generate_score_examples(row, weight)})
                       for row, weight in zip(rows, weights)],
    })


async def generate_scoring_schema(jd: JobDescriptionStructured, jd_hash: str) -> ScoringSchema:
    """
    Generate a scoring schema for the given JD.
    Returns from cache if the same JD was processed before.
    """
    cache_key = f"schema:zh-CN:five-level:{get_model_config().cache_key}:{jd_hash}"
    if cache_key in _schema_cache:
        logger.info("schema_cache_hit", jd_hash=jd_hash)
        schema = _validated_schema(_schema_cache[cache_key], jd)
        _schema_cache[cache_key] = schema.model_dump()
        return schema

    logger.info("schema_cache_miss_calling_llm", jd_hash=jd_hash)
    chain = _get_schema_chain()

    try:
        raw = await invoke_with_retry(chain, {"jd_json": jd.model_dump_json()})
        dimensions = raw.get("dimensions") if isinstance(raw, dict) else None
        schema = _validated_schema({"dimensions": dimensions, "generation_source": "ai"}, jd)
    except Exception as e:
        logger.error("schema_llm_error", jd_hash=jd_hash, error=str(e))
        raise

    _schema_cache[cache_key] = schema.model_dump()
    logger.info("schema_generated_and_cached", jd_hash=jd_hash, dims=len(schema.dimensions))
    return schema
