"""Only skip a full analysis when a short screening answer cites verifiable evidence."""
import json
from pydantic import BaseModel, Field
from agents.llm_client import build_chain, invoke_with_retry
from models.schemas import PrescreenPolicy
from core.logging_config import get_logger

logger = get_logger(__name__)


class Decision(BaseModel):
    rule: str = ""
    evidence: str = Field(default="", max_length=400)
    reason: str = Field(default="", max_length=250)


async def suggest_conditions(text: str) -> PrescreenPolicy:
    chain = build_chain("prescreen_defaults", PrescreenPolicy)
    raw = await invoke_with_retry(chain, {"text": text})
    return PrescreenPolicy(conditions=raw["conditions"])


async def screen_resume(job: dict, text: str) -> str:
    policy = PrescreenPolicy.model_validate(job["prescreen"])
    rules = list(policy.conditions)
    if policy.skip_unrelated:
        rules.append("已披露经历方向明显不相关")
    # A partial document is insufficient to establish a conflict.
    if not rules or len(text) > 16000:
        return ""
    try:
        raw = await invoke_with_retry(build_chain("prescreen_check", Decision), {
            "rules": json.dumps(rules, ensure_ascii=False),
            "duties": json.dumps(job.get("responsibilities", []), ensure_ascii=False),
            "text": text,
        })
        result = Decision.model_validate(raw)
        if result.rule in rules and result.evidence.strip() and result.evidence in text and result.reason.strip():
            return f"初筛跳过 · {result.rule}。{result.reason} 简历原文：“{result.evidence}”"
    except Exception as exc:
        logger.warning("prescreen_deferred", error_type=type(exc).__name__)
    return ""
