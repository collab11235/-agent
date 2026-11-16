from agents.interview_reassessment import interview_draft
from models.interview import InterviewExchange, InterviewModelOutput
from models.schemas import EvaluationResult


def test_only_grounded_candidate_answers_in_valid_dimensions_can_change_scores():
    analysis = EvaluationResult.model_validate({
        "fit_score": 55, "explanation": [],
        "rubric": [
            {"name": "recovery", "label": "故障恢复", "description": "", "max_points": 50},
            {"name": "operations", "label": "服务运维", "description": "", "max_points": 50},
        ],
        "dimensions": [{"name": "recovery", "score": 20, "reason": ""},
                       {"name": "operations", "score": 35, "reason": ""}],
    })
    exchanges = [InterviewExchange(question="如何处理异常？", answer="我回滚后核对错误率。", reference="记录上线指标"),
                 InterviewExchange(kind="candidate", question="如何值班？", answer="每周轮值。")]
    model = InterviewModelOutput.model_validate({"dimensions": [
        {"name": "recovery", "score": 37, "reason": "说明了恢复验证。", "exchange_index": 1, "quote": "核对错误率"},
        {"name": "operations", "score": 45, "reason": "引用反问回复。", "exchange_index": 2, "quote": "每周轮值"},
        {"name": "operations", "score": 45, "reason": "引用参考答案。", "exchange_index": 1, "quote": "记录上线指标"},
        {"name": "operations", "score": 51, "reason": "超出维度上限。", "exchange_index": 1, "quote": "核对错误率"},
    ]})
    draft = interview_draft(analysis, exchanges, model)
    assert draft.original_score == 55
    assert draft.dimensions[0].suggestion.score == 37
    assert draft.dimensions[1].suggestion is None
