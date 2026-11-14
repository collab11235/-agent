import pytest

from models.schemas import CandidateResult
from server.export.analysis import html_report, match_level


@pytest.mark.parametrize(("score", "label"), [
    (0, "低度匹配"), (59, "低度匹配"), (60, "中度匹配"),
    (79, "中度匹配"), (80, "高度匹配"), (100, "高度匹配"),
])
def test_match_level(score, label):
    assert match_level(score)[0] == label


def test_high_score_still_surfaces_missing_required_evidence():
    candidate = CandidateResult(
        candidate_id="demo", file_name="sample.docx", analysis={
            "fit_score": 80, "explanation": [], "report": {"summary": "自动化经验"},
            "dimensions": [{"name": "required", "score": 0, "reason": "待核实"}],
            "rubric": [{"name": "required", "label": "必备技能", "description": "故障恢复", "max_points": 20}],
        },
    )
    html = html_report(candidate, "独立交付", "Python 开发")
    assert "高度匹配" in html
    assert "必备项待核实 · 简历缺少可核对的证据" in html
    assert "Python 开发" in html
    assert "<details class='detail'>" in html
