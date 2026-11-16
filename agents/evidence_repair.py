"""One bounded pass to reselect resume excerpts for unverified score dimensions."""
import asyncio
import json
import re

from pydantic import BaseModel, Field

from agents.evidence import verified_quotes
from agents.llm_client import build_chain
from core.logging_config import get_logger
from core.model_settings import get_model_config
from models.schemas import DimensionScore, ScoringSchema
from tools.parse_result import SourcePart

logger = get_logger(__name__)


class SourceLines(BaseModel):
    page: str
    start: int = Field(ge=1)
    end: int = Field(ge=1)


class RepairedScore(DimensionScore):
    citations: list[SourceLines] = Field(default_factory=list, max_length=4)


class RepairedDimensions(BaseModel):
    scores: list[RepairedScore] = Field(default_factory=list)


def _evidence_pages(row: DimensionScore, pages: list[SourcePart]) -> list[SourcePart]:
    compact = re.sub(r"\s+", "", " ".join([row.evidence, *row.evidence_parts, row.reason])).casefold()
    tokens = list(dict.fromkeys(compact[start:start + 12] for start in range(0, min(len(compact), 480) - 11, 6)))
    ranked = sorted(pages, key=lambda part: -sum(token in re.sub(r"\s+", "", part.text).casefold() for token in tokens))
    return [SourcePart(part.label, part.text[:6500], part.page) for part in ranked[:3]]


async def repair_scores(rows: list[DimensionScore], rubric: ScoringSchema,
                        parts: list[SourcePart]) -> list[DimensionScore]:
    pending = [row for row in rows if row.score > 0 and not verified_quotes(row.evidence, row.evidence_parts, parts)]
    if not pending or not parts or not get_model_config().has_api_key:
        return rows

    windows = {row.name: _evidence_pages(row, parts) for row in pending}
    ids = {part.label: f"P{index}" for index, part in enumerate(parts, 1)}
    rubric_rows = {item.name: item for item in rubric.dimensions}
    request = {
        "dimensions": [{"dimension": rubric_rows[row.name].model_dump(), "previous_score": row.score,
                        "pages": [ids[part.label] for part in windows[row.name]]} for row in pending],
        "page_lines": {ids[part.label]: [f"{index} | {line}" for index, line in enumerate(part.text.splitlines(), 1)]
                       for selected in windows.values() for part in selected},
    }
    try:
        async with asyncio.timeout(60):
            chain = build_chain("evidence_repair", RepairedDimensions)
            raw = await chain.ainvoke({"repair_json": json.dumps(request, ensure_ascii=False)})
            proposed = RepairedDimensions.model_validate(raw).scores
    except Exception as exc:
        logger.info("evidence_repair_unavailable", error_type=type(exc).__name__)
        return rows

    repairs = {row.name: row for row in proposed}
    if len(repairs) != len(proposed):
        return rows
    result = []
    for row in rows:
        repair = repairs.get(row.name) if row.name in windows else None
        if repair and repair.citations:
            pages = {ids[part.label]: part.text.splitlines() for part in windows[row.name]}
            excerpts = []
            for citation in repair.citations:
                lines = pages.get(citation.page.strip().upper(), [])
                if not citation.start <= citation.end <= min(citation.start + 3, len(lines)):
                    excerpts = []
                    break
                excerpts.append("\n".join(lines[citation.start - 1:citation.end]).strip())
            if not excerpts or not all(excerpts):
                result.append(row)
                continue
            repair = repair.model_copy(update={"evidence": excerpts[0], "evidence_parts": excerpts[1:]})
        if (repair and repair.reason.strip() and repair.score > 0 and
                verified_quotes(repair.evidence, repair.evidence_parts, windows[row.name])):
            payload = repair.model_dump(exclude={"citations"})
            payload["score"] = min(repair.score, row.score)
            result.append(DimensionScore.model_validate(payload))
        else:
            result.append(row)
    logger.info("evidence_repair_finished", attempted=len(pending), proposed=len(proposed),
                citations=sum(len(item.citations) for item in proposed), recovered=sum(a is not b for a, b in zip(rows, result)))
    return result
