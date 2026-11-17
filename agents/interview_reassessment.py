import unicodedata

from models.interview import InterviewDimension, InterviewDraft, InterviewExchange, InterviewModelOutput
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
    return InterviewDraft(
        exchanges=exchanges,
        original_score=analysis.match_summary.evidence_score if analysis.match_summary else analysis.fit_score,
        dimensions=[
            InterviewDimension(
                name=item.name, label=item.label, max_points=item.max_points,
                original_score=original[item.name].score if item.name in original else None,
                suggestion=suggestions.get(item.name) if item.name not in ambiguous else None,
            )
            for item in analysis.rubric
        ],
        follow_ups=output.follow_ups,
    )
