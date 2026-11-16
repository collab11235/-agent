"""Current outcomes and grouping keys derived from saved history, without changing the original analysis."""
import hashlib
import json

from pydantic import ValidationError

from agents.match_summary import summarize_match
from models.schemas import CandidateOutcome, EvaluationResult, ScoringSchema

LABELS = {
    "advance": "可推进",
    "priority_review": "优先复核",
    "information_needed": "资料待补",
    "filtered": "初筛未过",
    "other": "失败或跳过",
}


def outcome_status(verdict, score, stage):
    if verdict in {"gate_conflict", "low"} or stage == "filtered":
        return "filtered"
    if verdict == "needs_review" or stage == "review":
        return "priority_review" if score is not None and score >= 80 else "information_needed"
    if verdict in {"strong", "moderate"} or stage == "done":
        return "advance"
    return "other"


def current_outcome(candidate: dict, confirmation: dict | None = None) -> CandidateOutcome:
    initial_analysis = candidate.get("analysis") or {}
    match = initial_analysis.get("match_summary") or {}
    initial = match.get("evidence_score")
    if initial is None:
        initial = candidate.get("score")
    score = initial
    reason = match.get("reason") or candidate.get("screening_reason") or candidate.get("error") or ""
    verdict = match.get("verdict")
    stage = candidate.get("stage") or ("done" if candidate.get("score") is not None else None)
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
                stage = None
            except (ValidationError, KeyError, ValueError):
                pass
        if candidate.get("initial_screen") and candidate.get("stage") == "filtered":
            stage = "filtered"
        if verdict != "gate_conflict" and match.get("verdict") == "gate_conflict":
            verdict, reason = "gate_conflict", match.get("reason") or reason
    return CandidateOutcome(initial_score=initial, current_score=score, confirmed_at=confirmed_at,
                            status=outcome_status(verdict, score, stage), reason=reason)


def history_candidates(batch: dict) -> list[dict]:
    reviews = batch.get("interview_reviews") or {}
    candidates = [{**item, "outcome": current_outcome(
        item, (reviews.get(item["candidate_id"]) or {}).get("confirmed"),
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
        "rubric_version": _fingerprint([rubric, sorted(config.get("hard_gates") or []),
                                       config.get("decision_policy") or "legacy"]) if rubric else "未记录",
    }


def outcome_counts(rows: list[dict]) -> dict:
    counts = {key: 0 for key in ("passed", "scored", "review", "filtered", "other", "high", "advance", "information_needed")}
    for item in rows:
        result = item["outcome"]
        score = result["current_score"]
        status = result["status"]
        high = score is not None and score >= 80
        counts["high"] += high
        if status == "advance":
            counts["advance"] += 1
            counts["passed" if high else "scored"] += 1
        elif status == "priority_review":
            counts["review"] += 1
        else:
            counts[status] += 1
    return counts
