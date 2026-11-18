import unicodedata

from models.interview import InterviewDimension, InterviewDraft, InterviewExchange, InterviewModelOutput, QuestionAssessment
from models.schemas import EvaluationResult


def _evidence_key(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(character for character in normalized if not character.isspace()
                   and not unicodedata.category(character).startswith("P"))


def interview_draft(
    analysis: EvaluationResult, exchanges: list[InterviewExchange], output: InterviewModelOutput
) -> InterviewDraft:
    rubric = {dimension.name: dimension for dimension in analysis.rubric}
    original = {dimension.name: dimension for dimension in analysis.dimensions}
    suggestions = {}
    ambiguous = set()
    for suggestion in output.dimensions:
        criterion = rubric.get(suggestion.name)
        if criterion is None or suggestion.name not in original:
            continue
        if not 0 <= suggestion.score <= criterion.max_points or suggestion.exchange_index > len(exchanges):
            continue
        exchange = exchanges[suggestion.exchange_index - 1]
        quote = " ".join(suggestion.quote.split())
        if exchange.kind != "interviewer" or not quote or quote not in " ".join(exchange.answer.split()):
            continue
        prior_evidence = _evidence_key(original[suggestion.name].evidence)
        if prior_evidence and _evidence_key(exchange.answer) == prior_evidence and not exchange.reference:
            continue
        if suggestion.name in suggestions:
            ambiguous.add(suggestion.name)
        suggestions[suggestion.name] = suggestion
    verified_suggestions = {name: item for name, item in suggestions.items() if name not in ambiguous}
    assessments = {}
    for item in output.question_assessments:
        if item.exchange_index > len(exchanges) or item.status == "unanswered":
            continue
        exchange = exchanges[item.exchange_index - 1]
        quote = " ".join(item.quote.split())
        if exchange.kind != "interviewer" or not exchange.answer or (quote and quote not in " ".join(exchange.answer.split())):
            continue
        if item.status in {"supports", "new_evidence", "conflict"} and not quote:
            continue
        assessments.setdefault(item.exchange_index, item.model_copy(update={
            "dimension_names": list(dict.fromkeys(name for name in item.dimension_names if name in rubric)),
        }))
    question_assessments = []
    for index, exchange in enumerate(exchanges, 1):
        if exchange.kind != "interviewer":
            continue
        if not exchange.answer.strip():
            question_assessments.append(QuestionAssessment(exchange_index=index, status="unanswered",
                reason="没有记录候选人的实际回答，保留初评分。"))
            continue
        related = [suggestion for suggestion in verified_suggestions.values() if suggestion.exchange_index == index]
        assessed = assessments.get(index)
        if related:
            if assessed and assessed.status in {"supports", "new_evidence", "conflict"}:
                question_assessments.append(assessed)
            else:
                first = related[0]
                question_assessments.append(QuestionAssessment(exchange_index=index,
                    status="new_evidence" if first.score > original[first.name].score else
                        "conflict" if first.score < original[first.name].score else "supports",
                    reason=first.reason[:400], quote=first.quote, dimension_names=[item.name for item in related[:12]]))
            continue
        if assessed:
            question_assessments.append(assessed)
            continue
        repeated = any(_evidence_key(row.evidence) == _evidence_key(exchange.answer)
                       for row in original.values() if row.evidence.strip())
        question_assessments.append(QuestionAssessment(exchange_index=index,
            status="supports" if repeated else "insufficient",
            reason="回答重复了初评已有证据，保留初评分。" if repeated else "没有形成可核对的单题结论，保留该题原分。"))
    return InterviewDraft(
        exchanges=exchanges,
        original_score=analysis.match_summary.evidence_score if analysis.match_summary else analysis.fit_score,
        dimensions=[
            InterviewDimension(
                name=item.name, label=item.label, max_points=item.max_points,
                original_score=original[item.name].score if item.name in original else None,
                suggestion=verified_suggestions.get(item.name),
            )
            for item in analysis.rubric
        ],
        follow_ups=output.follow_ups,
        question_assessments=question_assessments,
    )
