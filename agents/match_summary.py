import re

from models.schemas import DimensionScore, MatchSummary, RequirementCheck, ScoringSchema


MATCH_LABELS = {
    "gate_conflict": "不符合岗位门槛",
    "needs_review": "需核实后再判断",
    "strong": "可推进，带问题面试",
    "moderate": "可推进，带问题面试",
    "low": "匹配度偏低",
}


def summarize_match(
    rubric: ScoringSchema, dimensions: list[DimensionScore], checks: list[RequirementCheck],
    review_requirements: list[str] | None = None,
) -> MatchSummary:
    scores = {row.name: row for row in dimensions}
    covered = sum(item.max_points for item in rubric.dimensions if scores[item.name].evidence)
    score = sum(row.score for row in dimensions)
    core = [item for item in rubric.dimensions if not re.search(r"bonus|preferred|加分|优先条件", f"{item.name} {item.label}", re.I)] or rubric.dimensions
    core_total = sum(item.max_points for item in core)
    core_covered = sum(item.max_points for item in core if scores[item.name].evidence)
    core_score = sum(scores[item.name].score for item in core)
    pending_core = any(scores[item.name].evidence_status == "unverified" for item in core)
    confirmations = set(review_requirements or [])
    gate_conflicts = [check.requirement for check in checks if check.hard_gate and check.status == "conflict"]
    blocking = [check.requirement for check in checks if (check.hard_gate or check.requirement in confirmations)
                and check.status != "supported"]
    follow_ups = [check.requirement for check in checks if check.status != "supported" and check.requirement not in blocking]
    gap_note = f"面试优先补证：{'、'.join(follow_ups[:2])}。" if follow_ups else "面试可复核个人职责及交付结果。"

    if gate_conflicts:
        verdict, reason = "gate_conflict", f"简历原文与已确认的门槛冲突：{'、'.join(gate_conflicts[:2])}。"
    elif blocking:
        verdict, reason = "needs_review", f"先核实已确认需核验的条件：{'、'.join(blocking[:2])}。"
    elif pending_core:
        verdict, reason = "needs_review", "核心分项的引用未能定位到原文，核实后再判断。"
    elif core_covered < core_total * 0.60:
        verdict, reason = "needs_review", "核心职责的原文证据覆盖不足，先核实缺少证据的分项。"
    elif score >= 60 and core_score >= core_total * 0.60:
        verdict = "strong" if score >= 80 and not follow_ups else "moderate"
        reason = f"已有可核对的核心职责证据。{gap_note}"
    elif core_covered >= core_total * 0.75 and core_score < core_covered * 0.60:
        verdict, reason = "low", "已核对的核心职责证据显示能力深度或交付范围与岗位有差距。"
    else:
        verdict, reason = "needs_review", f"已有相关经历，核心匹配度仍需核实。{gap_note}"
    return MatchSummary(evidence_score=score, covered_points=covered, verdict=verdict, reason=reason)
