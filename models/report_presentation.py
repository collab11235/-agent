from collections.abc import Iterator

from models.schemas import InterviewQuestion


QUESTION_SOURCES = {"personal": "候选人专属", "common": "同岗通用"}


def _normalized(text: str) -> str:
    return " ".join(text.split()).strip("。？！?!")


def group_questions(
    personal: list[InterviewQuestion], common: list[InterviewQuestion],
) -> list[list[tuple[str, InterviewQuestion]]]:
    groups: list[list[tuple[str, InterviewQuestion]]] = []
    for source, questions in (("personal", personal), ("common", common)):
        for question in questions:
            target, first = _normalized(question.target), _normalized(question.question)
            requirement = _normalized(question.requirement)
            for group in groups:
                existing_source, existing = group[0]
                same_question = (target, first) == (_normalized(existing.target), _normalized(existing.question))
                same_requirement = (
                    source == "common" and existing_source == "personal" and existing.topic == "jd"
                    and requirement and requirement == _normalized(existing.requirement)
                )
                if same_question or same_requirement:
                    group.append((source, question))
                    break
            else:
                groups.append([(source, question)])
    return groups


def question_follow_ups(group: list[tuple[str, InterviewQuestion]]) -> Iterator[tuple[str, str]]:
    seen = set()
    for _, question in group:
        branches = [(branch.when, branch.question) for branch in question.follow_ups]
        if not branches and question.follow_up.strip():
            branches.append(("", question.follow_up))
        for when, prompt in branches:
            key = (_normalized(when), _normalized(prompt))
            if key[1] and key not in seen:
                seen.add(key)
                yield when, prompt


def question_details(group: list[tuple[str, InterviewQuestion]]) -> Iterator[tuple[InterviewQuestion, str]]:
    first = _normalized(group[0][1].question)
    for source, item in group:
        alternative = f"{QUESTION_SOURCES[source]}问法｜{item.question}" if _normalized(item.question) != first else ""
        if alternative or item.gap or item.evidence or item.candidate_preparation:
            yield item, alternative
