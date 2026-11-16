import re

from agents.evidence import locate_quote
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
BROWSER_REQUIREMENT = "浏览器请求分析与自动化（HTTP、抓包与请求处理）"
_CUSTOMER_HEADER = re.compile(r"^客户(?:明确提出的)?(?:需求|要求|偏好|优先条件)(?:\s*[:：]\s*(.*))?$")
_JD_SECTION = re.compile(r"^(?:岗位|工作|任职|招聘)(?:职责|要求|内容|条件)|^(?:必备|加分|优先|薪资|福利|工作地点)")
_LIST_MARKER = re.compile(r"^(?:[-*•]\s*|\d+[.、）)]\s*|[一二三四五六七八九十]+、\s*)")
_METRIC_TIME = re.compile(
    r"(?P<metric>[\u4e00-\u9fff]{2,10})(?:耗时|时间|效率|周期)\s*(?:提升\s*\d+(?:\.\d+)?%\+?\s*[（(]?)?"
    r"\s*(?:从|由)\s*(?:人工|约)?\s*(?P<baseline>\d+(?:\.\d+)?)\s*(?P<unit>小时|分钟|秒)"
    r"\s*(?:缩短至|压缩至|降至|缩短为|压缩到|缩短到)\s*(?:约)?\s*(?P<result>\d+(?:\.\d+)?)\s*(?P<result_unit>小时|分钟|秒)"
)


def metric_conflict_questions(parts: list[SourcePart]) -> list[InterviewQuestion]:
    units = {"小时": 3600, "分钟": 60, "秒": 1}
    for part in parts:
        seen = {}
        for match in _METRIC_TIME.finditer(part.text):
            values = match.groupdict()
            metric = re.sub(r"^(?:并将|已将|将|该|项目)", "", values["metric"])
            baseline = float(values["baseline"]) * units[values["unit"]]
            after = float(values["result"]) * units[values["result_unit"]]
            previous = seen.get((metric, baseline))
            if previous and previous[0] != after:
                first = previous[1]
                second = f"{values['result']} {values['result_unit']}"
                return [InterviewQuestion(
                    target=f"{metric}的成果口径",
                    topic="project",
                    question=f"你在同一页写到「{metric}」的耗时分别缩短到 {first} 和 {second}，请说明各自的统计范围、测量方式和最终验收值。",
                    gap="同一页同一指标与基准的两处结果口径不同，需核实是否属于不同场景。",
                    evidence=match.group(),
                    location=EvidenceLocation(label=part.label, page=part.page),
                )]
            seen[(metric, baseline)] = after, f"{values['result']} {values['result_unit']}"
    return []


def explicit_customer_requirements(jd_text: str) -> list[str]:
    """Read only explicitly labeled customer requirements from the job description."""
    items: list[str] = []
    in_section = False
    section_has_items = False
    for raw in jd_text.splitlines():
        line = raw.strip()
        if not line:
            if section_has_items:
                in_section = False
            continue
        heading = line.startswith("#") or line.startswith("【")
        content = _LIST_MARKER.sub("", line.lstrip("#").strip().replace("**", ""))
        content = content.replace("【", "", 1).replace("】", "", 1) if content.startswith("【") else content
        match = _CUSTOMER_HEADER.fullmatch(content)
        if match:
            in_section = True
            section_has_items = False
            content = match[1] or ""
        elif not in_section or heading or _JD_SECTION.match(content):
            in_section = False
            continue
        entries = [part.strip(" \t。") for part in re.split(r"[；;]", content) if part.strip(" \t。")]
        items.extend(entries)
        section_has_items = section_has_items or bool(entries)
    return list(dict.fromkeys(items))


def jd_requirement_warnings(jd_text: str) -> list[str]:
    explicit = [line for line in jd_text.splitlines()
                if re.search(r"(?:条件|学历要求|学历)\s*[:：]|及以上", line)
                and not re.search(r"优先|不限|可放宽", line)]
    levels = set(re.findall(r"(大专|专科|本科|硕士|博士)", "\n".join(explicit)))
    levels = {"大专" if level == "专科" else level for level in levels}
    return ["JD 中出现不同学历条件，请确认实际门槛。"] if len(levels) > 1 else []


def required_items(job: JobDescriptionStructured, extra: list[str], jd_text: str = "") -> list[str]:
    items = [skill.strip() for skill in job.required_skills if skill.strip()]
    browser_items = {"浏览器请求抓取", "开发者工具抓包分析", "http"}
    if "浏览器" in jd_text and len(browser_items.intersection(item.casefold() for item in items)) >= 2:
        items = [item for item in items if item.casefold() not in browser_items]
        items.append(BROWSER_REQUIREMENT)
    for alternatives, label, same_line in (
        (("javascript", "typescript"), "JavaScript 或 TypeScript（至少一门）",
         r"(?:JavaScript|Javascript).*(?:TypeScript|Typrscript).*?(?:一门|任一|其一)"),
        (("codex", "claude code"), "AI 编程工具实操（如 Codex 或 Claude Code）",
         r"(?:Codex|Claude Code).*?(?:Codex|Claude Code).*?等.*?工具"),
    ):
        if re.search(same_line, jd_text, re.I) and any(item.lower() in alternatives for item in items):
            items = [item for item in items if item.lower() not in alternatives]
            items.append(label)
    if job.min_years_experience:
        items.append(f"至少 {job.min_years_experience} 年相关经验")
    education = job.education_requirements
    if education and education.required and not jd_requirement_warnings(jd_text):
        items.append(" · ".join(value for value in (education.level, education.field) if value) or "岗位要求的学历")
    return list(dict.fromkeys([*items, *extra]))


def locate_evidence(quote: str, parts: list[SourcePart]) -> EvidenceLocation | None:
    match = locate_quote(quote, parts)
    return match[1] if match else None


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
        match = locate_quote(check.evidence, parts) if check else None
        if check and item not in duplicates and check.status != "missing" and match:
            quote, location = match
            checks.append(check.model_copy(update={"evidence": quote, "location": location, "hard_gate": item in hard_gates}))
        else:
            unverified = check and check.status != "missing" and check.evidence
            checks.append(RequirementCheck(
                requirement=item, status="missing", hard_gate=item in hard_gates,
                evidence_status="unverified" if unverified else None,
                reason="发现可能相关的线索，原文引用待核实。" if unverified else "简历中缺少可核对的直接证据。",
            ))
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
    if any(row.requirement == BROWSER_REQUIREMENT for row in checks):
        browser_questions = [item for item in questions if item.topic == "jd" and (
            item.requirement == BROWSER_REQUIREMENT or
            re.search(r"浏览器(?:请求|抓取|自动化)|抓包|^HTTP(?:\s|[\/／：:]|$)", item.target, re.I)
        )]
        if browser_questions:
            first = next((item for item in browser_questions if item.requirement == BROWSER_REQUIREMENT), browser_questions[0])
            questions = [item for item in questions if item not in browser_questions]
            questions.insert(0, first.model_copy(update={"requirement": BROWSER_REQUIREMENT, "target": BROWSER_REQUIREMENT}))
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
