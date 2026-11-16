from models.interview import InterviewDimension, InterviewDraft, InterviewExchange, InterviewModelOutput
from models.schemas import EvaluationResult


def interview_draft(
    analysis: EvaluationResult, exchanges: list[InterviewExchange], output: InterviewModelOutput
) -> InterviewDraft:
    rubric = {dimension.name: dimension for dimension in analysis.rubric}
    original = {dimension.name: dimension.score for dimension in analysis.dimensions}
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
        if suggestion.name in suggestions:
            ambiguous.add(suggestion.name)
        suggestions[suggestion.name] = suggestion
    return InterviewDraft(
        exchanges=exchanges,
        original_score=analysis.match_summary.evidence_score if analysis.match_summary else analysis.fit_score,
        dimensions=[
            InterviewDimension(
                name=item.name, label=item.label, max_points=item.max_points, original_score=original.get(item.name),
                suggestion=suggestions.get(item.name) if item.name not in ambiguous else None,
            )
            for item in analysis.rubric
        ],
        follow_ups=output.follow_ups,
    )
