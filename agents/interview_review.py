from models.schemas import (
    EvidenceLocation, InterviewQuestion, JobDescriptionStructured, RequirementCheck,
)
from tools.parse_result import SourcePart


REQUIREMENT_LABELS = {
    "supported": "有简历证据",
    "partial": "部分支持",
    "missing": "未披露",
    "conflict": "明确冲突",
}


def required_items(job: JobDescriptionStructured, extra: list[str]) -> list[str]:
    items = [skill.strip() for skill in job.required_skills if skill.strip()]
    if job.min_years_experience:
        items.append(f"至少 {job.min_years_experience} 年相关经验")
    education = job.education_requirements
    if education and education.required:
        items.append(" · ".join(value for value in (education.level, education.field) if value) or "岗位要求的学历")
    return list(dict.fromkeys([*items, *extra]))


def locate_evidence(quote: str, parts: list[SourcePart]) -> EvidenceLocation | None:
    needle = " ".join(quote.split())
    if not needle:
        return None
    for part in parts:
        text = " ".join(part.text.split())
        start = text.find(needle)
        if start >= 0:
            excerpt = ""
            if part.page is None:
                left = max(0, start - 90)
                right = min(len(text), start + len(needle) + 90)
                excerpt = ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")
            return EvidenceLocation(label=part.label, page=part.page, excerpt=excerpt)
    return None


def verify_requirements(
    items: list[str], proposed: list[RequirementCheck], parts: list[SourcePart], hard_gates: set[str]
) -> list[RequirementCheck]:
    by_requirement = {}
    duplicates = set()
    for check in proposed:
        if check.requirement in by_requirement:
            duplicates.add(check.requirement)
        by_requirement[check.requirement] = check
    checks = []
    for item in items:
        check = by_requirement.get(item)
        location = locate_evidence(check.evidence, parts) if check else None
        if check and item not in duplicates and check.status != "missing" and location:
            checks.append(check.model_copy(update={"location": location, "hard_gate": item in hard_gates}))
        else:
            checks.append(RequirementCheck(requirement=item, status="missing", hard_gate=item in hard_gates,
                                           reason="简历中缺少可核对的直接证据。"))
    return checks


def common_questions(items: list[str]) -> list[InterviewQuestion]:
    questions = [
        InterviewQuestion(
            target=item, requirement=item,
            question=f"请举一个能说明「{item}」的实际经历。你负责了什么，交付结果是什么？",
            follow_up="请说明时间、具体动作和结果是如何验证的。",
        )
        for item in items[:2]
    ]
    examples = [
        InterviewQuestion(target="个人贡献", question="请选一个相关项目，讲讲你独立负责的部分。",
                          follow_up="哪项决定由你做出？遇到困难时怎么处理？"),
        InterviewQuestion(target="结果核验", question="请举一个结果可以核查的例子。你是怎么确认它的？",
                          follow_up="当时的基线和验收标准是什么？"),
    ]
    return (questions + examples)[:2]


def prioritize_questions(questions: list[InterviewQuestion], checks: list[RequirementCheck]) -> list[InterviewQuestion]:
    unresolved = {check.requirement: check for check in checks if check.status != "supported"}
    covered = {question.requirement for question in questions}
    missing_questions = sorted(
        (check for item, check in unresolved.items() if item not in covered), key=lambda check: not check.hard_gate,
    )
    fallbacks = [
        InterviewQuestion(
            target=check.requirement, requirement=check.requirement, topic="jd", gap=check.reason,
            candidate_preparation=f"准备一段与「{check.requirement}」直接相关的经历，列出你承担的任务和交付结果。",
            question=f"你有哪些直接符合「{check.requirement}」的经历？请举一个具体例子。",
            follow_ups=[
                {"when": "若有直接经历", "question": "你具体负责哪部分，怎样确认交付结果？"},
                {"when": "若没有直接经历", "question": "有没有相近的经历？其中哪些做法能用到这项工作？"},
            ],
            evidence=check.evidence, location=check.location,
        )
        for check in missing_questions[:2]
    ]
    hard_gaps = {item for item, check in unresolved.items() if check.hard_gate}
    ordered = sorted([*questions, *fallbacks],
                     key=lambda question: (question.requirement not in hard_gaps, question.requirement not in unresolved))
    reserved = [next((index for index, question in enumerate(ordered) if question.topic == topic), None)
                for topic in ("project", "focus", "theme")]
    selected = {index for index in reserved if index is not None}
    for index in range(len(ordered)):
        if len(selected) == 6:
            break
        selected.add(index)
    return [ordered[index] for index in sorted(selected)]
