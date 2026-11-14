from agents.analysis_theme import build_rubric, validate_dimensions, grounded_report
from models.schemas import AnalysisTheme, DimensionEvaluation, ScoringSchema
import pytest


BASE = ScoringSchema(dimensions=[
    {"name": "python", "label": "Python", "description": "项目经验", "max_points": 60},
    {"name": "sql", "label": "SQL", "description": "查询能力", "max_points": 40},
])


def test_theme_keeps_job_requirements_and_changes_ranking():
    a = build_rubric(BASE, AnalysisTheme(preset="delivery"))
    b = build_rubric(BASE, AnalysisTheme(preset="impact"))
    assert sum(d.max_points for d in a.dimensions) == 100
    assert [d.name for d in a.dimensions[:2]] == ["python", "sql"]
    assert all(d.max_points > 0 for d in a.dimensions)
    assert [d.name for d in a.dimensions] != [d.name for d in b.dimensions]
    def score(rubric, strong):
        rows = [{"name": d.name, "reason": "示例", "score": d.max_points if d.name in strong else 0}
                for d in rubric.dimensions]
        return sum(d.score for d in validate_dimensions(rubric, DimensionEvaluation(scores=rows)))
    assert score(a, {"python", "theme_ownership"}) > score(a, {"python", "theme_impact"})
    assert score(b, {"python", "theme_impact"}) > score(b, {"python", "theme_ownership"})


def test_duplicate_or_missing_scores_are_not_rankable():
    with pytest.raises(ValueError):
        validate_dimensions(BASE, DimensionEvaluation(scores=[
            {"name": "python", "score": 60, "reason": "A"},
            {"name": "python", "score": 60, "reason": "B"},
        ]))


def test_invented_quote_never_appears_as_resume_evidence():
    out = grounded_report({
        "summary": "Python 数据自动化",
        "observations": [
            {"label": "技能", "finding": "Python", "evidence": "用 Python 做月报", "limit": "职责未说明"},
            {"label": "成果", "finding": "提升 90%", "evidence": "提升了 90%", "limit": ""},
        ],
        "questions": [],
    }, "某项目\n用  Python 做月报")
    assert [item.label for item in out.observations] == ["技能"]
