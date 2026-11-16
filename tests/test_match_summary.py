from agents.interview_review import verify_requirements
from agents.match_summary import summarize_match
from models.schemas import DimensionScore, RequirementCheck, ScoringDimension, ScoringSchema
from tools.parse_result import SourcePart


def test_gate_conflict_and_missing_evidence_are_separate_from_score():
    rubric = ScoringSchema(dimensions=[ScoringDimension(name="core", label="核心", description="核心职责", max_points=100)])
    scores = [DimensionScore(name="core", score=85, reason="相关项目", evidence="负责上线")]
    gate = {"必须持证"}
    parts = [SourcePart("Word 第 1 段", "负责上线。尚未取得证书。")]
    proposed = [RequirementCheck(requirement="必须持证", status="conflict", evidence="尚未取得证书")]
    checks = verify_requirements(list(gate), proposed, parts, gate)
    result = summarize_match(rubric, scores, checks)
    assert result.evidence_score == 85
    assert result.verdict == "gate_conflict"

    uncovered = verify_requirements(list(gate), proposed, [SourcePart("Word 第 1 段", "负责上线。")], gate)
    assert summarize_match(rubric, scores, uncovered).verdict == "needs_review"
    ordinary = verify_requirements(list(gate), proposed, parts, set())
    assert summarize_match(rubric, scores, ordinary).verdict == "moderate"


def test_low_fit_requires_sufficient_evidence_coverage():
    rubric = ScoringSchema(dimensions=[
        ScoringDimension(name="core", label="核心", description="核心职责", max_points=75),
        ScoringDimension(name="extra", label="其他", description="其他职责", max_points=25),
    ])
    scores = [DimensionScore(name="core", score=20, reason="范围较小", evidence="参与上线"),
              DimensionScore(name="extra", score=0, reason="缺失")]
    assert summarize_match(rubric, scores, []).verdict == "low"
    scores[0].evidence = ""
    result = summarize_match(rubric, scores, [])
    assert result.covered_points == 0
    assert result.verdict == "needs_review"


def test_interview_gaps_do_not_block_a_candidate_with_verified_core_evidence():
    rubric = ScoringSchema(dimensions=[
        ScoringDimension(name="workflow", label="核心工作流", description="编排", max_points=50),
        ScoringDimension(name="integration", label="集成", description="对接", max_points=40),
        ScoringDimension(name="bonus", label="加分", description="额外能力", max_points=10),
    ])
    scores = [DimensionScore(name="workflow", score=40, reason="独立交付", evidence="独立上线"),
              DimensionScore(name="integration", score=30, reason="接口对接", evidence="对接系统"),
              DimensionScore(name="bonus", score=0, reason="待核验", evidence_status="unverified")]
    gap = RequirementCheck(requirement="浏览器抓包", status="missing")
    result = summarize_match(rubric, scores, [gap])
    assert result.verdict == "moderate" and "浏览器抓包" in result.reason
    assert summarize_match(rubric, scores, [gap.model_copy(update={"hard_gate": True})]).verdict == "needs_review"
    scores[0] = scores[0].model_copy(update={"score": 0, "evidence": "", "evidence_status": "unverified"})
    assert summarize_match(rubric, scores, [gap]).verdict == "needs_review"
