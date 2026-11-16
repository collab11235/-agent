from models.schemas import DimensionScore, MatchSummary, RequirementCheck, ScoringSchema


MATCH_LABELS = {
    "gate_conflict": "不符合岗位门槛",
    "needs_review": "需核实",
    "strong": "适合进一步面试",
    "moderate": "可进一步了解",
    "low": "匹配度偏低",
}


def summarize_match(
    rubric: ScoringSchema, dimensions: list[DimensionScore], checks: list[RequirementCheck]
) -> MatchSummary:
    scores = {row.name: row for row in dimensions}
    covered = sum(item.max_points for item in rubric.dimensions if scores[item.name].evidence)
    score = sum(row.score for row in dimensions)
    gate_conflicts = [check.requirement for check in checks if check.hard_gate and check.status == "conflict"]
    gaps = [check.requirement for check in checks if check.status in {"missing", "partial"}]
    core_conflicts = [check.requirement for check in checks if not check.hard_gate and check.status == "conflict"]

    if gate_conflicts:
        verdict, reason = "gate_conflict", f"简历原文与已确认的门槛冲突：{'、'.join(gate_conflicts[:2])}。"
    elif gaps:
        verdict, reason = "needs_review", f"需补充关键要求的证据：{'、'.join(gaps[:2])}。"
    elif covered < 60:
        verdict, reason = "needs_review", "简历原文覆盖的评分权重不足，先核实未覆盖的维度。"
    elif score < 60 or len(core_conflicts) >= 2:
        verdict, reason = "low", "现有证据显示岗位能力存在明显差距，详见分项对照。"
    elif score >= 80 and not core_conflicts:
        verdict, reason = "strong", "已提供关键岗位证据，可进一步核实项目职责和成果。"
    else:
        verdict, reason = "moderate", "有相关经历，建议重点核实分项中列出的差距。"
    return MatchSummary(evidence_score=score, covered_points=covered, verdict=verdict, reason=reason)
