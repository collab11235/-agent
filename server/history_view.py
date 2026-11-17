"""Current outcomes and grouping keys derived from saved history, without changing the original analysis."""
import hashlib
import json

from pydantic import ValidationError

from agents.match_summary import summarize_match
from models.schemas import CandidateOutcome, EvaluationResult, ScoreLines, ScoringSchema

LABELS = {
    "advance": "优秀",
    "priority_review": "优先复核",
    "information_needed": "资料待补",
    "backup": "备选",
    "filtered": "岗位不匹配",
    "other": "分析失败或跳过",
}


def outcome_status(verdict, score, lines: ScoreLines, *, legacy_exclusion=False):
    if verdict == "gate_conflict" or legacy_exclusion:
        return "filtered"
    if score is None:
        return "other"
    if score < lines.mismatch_below:
        return "filtered"
    if score > lines.excellent_above:
        return "priority_review" if verdict == "needs_review" else "advance"
    return "backup"


def current_outcome(candidate: dict, confirmation: dict | None = None, *, score_lines: dict | None = None) -> CandidateOutcome:
    lines = ScoreLines.model_validate(score_lines or {})
    initial_analysis = candidate.get("analysis") or {}
    match = initial_analysis.get("match_summary") or {}
    initial = match.get("evidence_score")
    if initial is None:
        initial = candidate.get("score")
    score = initial
    reason = match.get("reason") or candidate.get("screening_reason") or candidate.get("error") or ""
    verdict = match.get("verdict")
    legacy_exclusion = bool(candidate.get("initial_screen") and candidate.get("stage") == "filtered")
    confirmed_at = confirmation.get("confirmed_at") if confirmation else None
    if confirmation:
        accepted = set(confirmation.get("accepted_dimensions") or [])
        changes = {
            row["name"]: row["suggestion"]
            for row in confirmation.get("dimensions") or []
            if row.get("name") in accepted and row.get("suggestion")
        }
        if changes:
            if confirmation.get("score") is not None:
                score = confirmation["score"]
            try:
                analysis = EvaluationResult.model_validate(initial_analysis)
                dimensions = [
                    row.model_copy(update={"score": changes[row.name]["score"], "evidence": changes[row.name]["quote"],
                                           "evidence_status": "verified"})
                    if row.name in changes else row
                    for row in analysis.dimensions
                ]
                updated = summarize_match(
                    ScoringSchema(dimensions=analysis.rubric), dimensions, analysis.required_checks,
                    [row.requirement for row in analysis.required_checks if row.decision_role == "screen"],
                )
                score, verdict, reason = updated.evidence_score, updated.verdict, updated.reason
            except (ValidationError, KeyError, ValueError):
                pass
        if verdict != "gate_conflict" and match.get("verdict") == "gate_conflict":
            verdict, reason = "gate_conflict", match.get("reason") or reason
    status = outcome_status(verdict, score, lines, legacy_exclusion=legacy_exclusion)
    if status == "filtered" and verdict != "gate_conflict" and not legacy_exclusion:
        reason = f"当前分低于本批次的岗位不匹配线（{lines.mismatch_below} 分）。"
    return CandidateOutcome(initial_score=initial, current_score=score, confirmed_at=confirmed_at,
                            status=status, reason=reason)


def history_candidates(batch: dict) -> list[dict]:
    reviews = batch.get("interview_reviews") or {}
    score_lines = (batch.get("configuration") or {}).get("score_lines")
    candidates = [{**item, "outcome": current_outcome(
        item, (reviews.get(item["candidate_id"]) or {}).get("confirmed"),
        score_lines=score_lines,
    ).model_dump()} for item in batch.get("candidates", [])]
    return sorted(candidates, key=lambda item: -item["outcome"]["current_score"]
                  if item["outcome"]["current_score"] is not None else 1)


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def batch_group(batch: dict) -> dict:
    config = batch.get("configuration") or {}
    jd = " ".join((config.get("job_description") or "").split())
    rubric = (config.get("scoring_schema") or {}).get("dimensions") or []
    return {
        "job_name": config.get("job_name") or batch.get("role") or batch.get("title") or "未命名岗位",
        "jd_version": _fingerprint(jd) if jd else f"legacy-{batch['id']}",
        "jd_known": bool(jd),
        "score_lines": ScoreLines.model_validate(config.get("score_lines") or {}).model_dump(),
        "rubric_version": _fingerprint([rubric, sorted(config.get("hard_gates") or []),
                                       ScoreLines.model_validate(config.get("score_lines") or {}).model_dump(),
                                       config.get("decision_policy") or "legacy"]) if rubric else "未记录",
    }


def outcome_counts(rows: list[dict]) -> dict:
    counts = {key: 0 for key in ("passed", "scored", "review", "filtered", "other", "high", "advance", "information_needed")}
    for item in rows:
        result = item["outcome"]
        status = result["status"]
        counts["high"] += status in {"advance", "priority_review"}
        if status == "advance":
            counts["advance"] += 1
            counts["passed"] += 1
        elif status == "backup":
            counts["scored"] += 1
        elif status == "priority_review":
            counts["review"] += 1
        else:
            counts[status] += 1
    return counts
