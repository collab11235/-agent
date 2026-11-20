from html import escape
from io import BytesIO
import re

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from agents.interview_review import REQUIREMENT_LABELS
from agents.match_summary import MATCH_LABELS
from models.interview import ConfirmedInterview
from models.report_presentation import QUESTION_SOURCES, group_questions, question_follow_ups, question_details
from models.schemas import CandidateResult, DimensionScore, EvaluationResult, InterviewQuestion, ProjectMatch, ScoringDimension
from server.history_view import LABELS

REQUIRED_PATTERN = r"required|必备|核心技能"
TOPIC_LABELS = {"jd": "岗位缺口", "project": "项目缺口", "theme": "主题缺口", "focus": "面试重点"}
PROJECT_LABELS = {"direct": "直接匹配", "transferable": "经验可迁移", "gap": "仍有关键缺口"}
PROJECT_ORDER = {relation: index for index, relation in enumerate(PROJECT_LABELS)}
MATCH_TONES = {"gate_conflict": "low", "needs_review": "medium", "strong": "high", "moderate": "medium", "low": "low"}
GAP_PATTERN = re.compile(r"缺口|差距|不足|短板|待核")
SCORE_NOTE = "按简历中可核对的证据计算，仅供人工筛选参考。"
NO_PROJECT = "简历中暂未找到可核对的相关项目。"
QuestionGroups = list[list[tuple[str, InterviewQuestion]]]


def match_level(score: int) -> tuple[str, str]:
    if score >= 80:
        return "高度匹配", "high"
    if score >= 60:
        return "中度匹配", "medium"
    return "低度匹配", "low"


def report_rating(analysis: EvaluationResult) -> tuple[str, str]:
    if match := analysis.match_summary:
        return f"{MATCH_LABELS[match.verdict]} · 简历证据分 {match.evidence_score} / 100", MATCH_TONES[match.verdict]
    if analysis.needs_review or analysis.fit_score is None:
        return "评分暂缓 · 必备项待核验", "medium"
    level, tone = match_level(analysis.fit_score)
    return f"{level} · {analysis.fit_score} / 100", tone


def _source_text(item) -> str:
    if not item.evidence:
        return "简历未提供可核对的原文。"
    prefix = f"{item.location.label}｜" if item.location else ""
    return f"{prefix}简历原文：{item.evidence}"


def _source_link(item, preview_url: str) -> str:
    if not preview_url or not item.location or not item.location.page:
        return ""
    page = item.location.page
    return f'<a class="source" target="_blank" rel="noreferrer" href="{escape(preview_url)}#page={page}">打开 PDF 第 {page} 页</a>'


def _required_review(analysis: EvaluationResult) -> str:
    if analysis.match_summary:
        return analysis.match_summary.reason
    if analysis.required_checks:
        if analysis.needs_review:
            names = [row.requirement for row in analysis.required_checks if row.status != "supported"]
            return f"优先核验 · {'、'.join(names)}"
        return "必备项均有简历证据"
    rubrics = {item.name: item for item in analysis.rubric}
    for row in analysis.dimensions:
        dimension = rubrics.get(row.name)
        if not dimension:
            continue
        if re.search(REQUIRED_PATTERN, dimension.name + " " + dimension.label, re.I):
            if not row.evidence.strip():
                return "必备项待核实 · 简历缺少可核对的证据"
            if row.score < dimension.max_points:
                return "必备项待核实 · 简历已有部分支持，见分项依据"
            return "必备项有简历证据"
    return ""


def _quick_overview(analysis: EvaluationResult, groups: QuestionGroups, *, include_required: bool = True) -> list[tuple[str, str]]:
    report = analysis.report
    assert report
    pending = [row for row in analysis.required_checks if row.status != "supported"] if include_required else []
    check = min(pending, key=lambda row: (not row.hard_gate, row.status != "conflict" if row.hard_gate else False), default=None)
    gap = (f"{check.requirement}：{check.reason or REQUIREMENT_LABELS[check.status]}" if check else
           next((row.finding for row in report.observations if GAP_PATTERN.search(row.label)), "") or
           next((row.gap for row in report.project_matches if row.gap), "") or
           (next((row.gap for row in analysis.dimensions if row.gap), "") if include_required else ""))
    highlights = [row.finding for row in report.observations if not GAP_PATTERN.search(row.label)][:2]
    return [
        ("主要亮点", "；".join(highlights) or "暂无可核对的亮点。"),
        ("优先核验", gap or "未列出具体缺口，结合分项依据核对。"),
        *([("首要面试问题", groups[0][0][1].question)] if groups else []),
    ]


def _project_facts(project: ProjectMatch) -> list[tuple[str, str]]:
    return [(label, value) for label, value in (
        ("对照岗位要求", "、".join(project.requirements)),
        ("匹配依据", project.relevance), ("个人贡献", project.contribution),
        ("交付成果", project.outcome), ("仍需核验", project.gap),
    ) if value]


def _short_sentence(text: str) -> str:
    line = re.split(r"(?<=[。！？!?])\s*|[\r\n]+", text.strip(), maxsplit=1)[0]
    return line if len(line) <= 82 else f"{line[:81].rstrip()}…"


def _report_appendix(title: str, content: str) -> str:
    return f'<details class="report-appendix"><summary><h2>{title}</h2></summary>{content}</details>'


def _dimension_facts(row: DimensionScore, dimension: ScoringDimension | None) -> list[tuple[str, str]]:
    return [(label, value) for label, value in (
        ("岗位考察", dimension.description if dimension else ""),
        ("得分原因", row.reason), ("尚缺证据", row.gap),
    ) if value]


def _facts_html(facts: list[tuple[str, str]]) -> str:
    return "".join(f"<p><strong>{escape(label)}</strong>　{escape(value)}</p>" for label, value in facts)


def _word_facts(doc, facts: list[tuple[str, str]]) -> None:
    for label, value in facts:
        if value:
            paragraph = doc.add_paragraph()
            paragraph.add_run(_xml_text(f"{label}｜")).bold = True
            paragraph.add_run(_xml_text(value))


def _source_details(item, preview_url: str) -> str:
    if not item.evidence:
        return '<p class="source">简历未提供可核对的原文。</p>'
    quotes = [item, *getattr(item, "evidence_refs", [])]
    content = "".join(f'<p>{escape(_source_text(quote))}</p>{_source_link(quote, preview_url)}' for quote in quotes)
    return ('<details class="context"><summary>查看简历依据</summary>'
            f'{content}</details>')


def _question_context(question: InterviewQuestion, alternative: str) -> list[str]:
    return [line for line in (
        alternative,
        f"{TOPIC_LABELS.get(question.topic, '缺口')}｜{question.gap}" if question.gap else "",
        _source_text(question) if question.evidence else "",
        f"候选人可补充｜{question.candidate_preparation}" if question.candidate_preparation else "",
    ) if line]


def _question_html(group: list[tuple[str, InterviewQuestion]], preview_url: str) -> str:
    _, first = group[0]
    badges = "".join(f'<span class="badge">{QUESTION_SOURCES[source]}</span>' for source in dict.fromkeys(
        source for source, _ in group
    ))
    follow_ups = "".join(
        f'<li><strong>追问</strong>{f"<span>{escape(when)}</span>" if when else ""}{escape(prompt)}</li>'
        for when, prompt in question_follow_ups(group)
    )
    branches = f'<ul class="follow-ups">{follow_ups}</ul>' if follow_ups else ""
    context = "".join(
        "".join(f"<p>{escape(line)}</p>" for line in _question_context(item, alternative))
        + _source_link(item, preview_url)
        for item, alternative in question_details(group)
    )
    details = f'<details class="context"><summary>查看核验依据与补充材料</summary>{context}</details>' if context else ""
    return (f'<article class="question"><header><h3>{escape(first.target)}</h3>{badges}</header>'
            f'<p class="first-question">{escape(first.question)}</p>{branches}{details}</article>')


def _interview_adjustments(review: ConfirmedInterview):
    accepted = set(review.accepted_dimensions)
    changes = {}
    for row in review.dimensions:
        suggestion = row.suggestion
        if (row.name in accepted and row.original_score is not None and suggestion
                and row.original_score != suggestion.score):
            changes.setdefault(suggestion.exchange_index, []).append(
                (row.label, suggestion.score - row.original_score, suggestion.reason, suggestion.quote))
    gain = sum(delta for group in changes.values() for _, delta, _, _ in group if delta > 0)
    loss = sum(-delta for group in changes.values() for _, delta, _, _ in group if delta < 0)
    summary = f"合计加分 {gain}，扣分 {loss}。" if changes else "没有采纳可调分的新证据，保留初评分。"
    assessments = {item.exchange_index: item for item in review.question_assessments}
    rows = [(index, exchange.question, bool(exchange.answer), changes.get(index, []), assessments.get(index))
            for index, exchange in enumerate(review.exchanges, 1) if exchange.kind == "interviewer"]
    return summary, rows


def _html_reassessment(review: ConfirmedInterview) -> str:
    summary, rows = _interview_adjustments(review)
    items = []
    for index, question, answered, changes, assessment in rows:
        detail = "".join(f'<p><strong class="interview-{("gain" if delta > 0 else "loss")}">'
                         f'{escape(label)} {delta:+d} 分</strong>　{escape(reason)}</p>'
                         f'<p class="interview-quote">回答依据：{escape(quote)}</p>'
                         for label, delta, reason, quote in changes)
        neutral = assessment.reason if assessment else "未调分。" if answered else "未记录实际回答。"
        items.append(f'<article class="interview-item"><h3>{index}. {escape(question)}</h3>'
                     f'{detail or f"<p>{escape(neutral)}</p>"}</article>')
    return f'<section class="candidate-overview"><h2>面试复评依据</h2><p>{escape(summary)}</p>{"".join(items)}</section>'


def html_report(candidate: CandidateResult, theme: str, role: str = "", preview_url: str = "",
                *, reassessment: ConfirmedInterview | None = None) -> str:
    analysis = candidate.analysis
    assert analysis and analysis.report
    rating, tone = report_rating(analysis)
    name = escape(candidate.name or candidate.file_name)
    match = analysis.match_summary
    current = candidate.outcome
    groups = group_questions(analysis.report.questions, analysis.common_questions)
    questions = "".join(_question_html(group, preview_url) for group in groups)
    required = current.reason if current and current.confirmed_at else _required_review(analysis)
    required_html = f'<p class="requirements-note">{escape(required)}</p>' if required else ""
    checks = "".join(
        f'<details class="detail"><summary>{escape(row.requirement)} · {"引用待核实" if row.evidence_status == "unverified" else REQUIREMENT_LABELS[row.status]}'
        f'{" · 硬性条件" if row.hard_gate else " · 需先核实" if row.decision_role == "screen" else " · 面试补证" if row.decision_role == "interview" else ""}</summary>'
        f'<p>{escape(row.reason)}</p><p class="source">{escape(_source_text(row))}</p>'
        f'{_source_link(row, preview_url)}</details>'
        for row in sorted(analysis.required_checks, key=lambda item: item.status == "supported")
    )
    checks_html = _report_appendix("岗位必备项", required_html + checks) if checks or required else ""
    if current and current.current_score is not None:
        tone = {"advance": "high", "filtered": "low"}.get(current.status, "medium")
        current_label = "当前分" if current.confirmed_at else "简历证据分"
        rating_html = (f'<span>{LABELS[current.status]}</span><strong>{current.current_score}<small> / 100</small></strong>'
                       f'<span>{current_label}</span>')
    elif match:
        coverage = f'<span>证据覆盖权重：{match.covered_points} / 100</span>' if match.covered_points is not None else ''
        rating_html = (f'<span>{escape(MATCH_LABELS[match.verdict])}</span>'
                       f'<strong>{match.evidence_score}<small> / 100</small></strong><span>简历证据分</span>{coverage}')
    elif analysis.needs_review or analysis.fit_score is None:
        rating_html = f'<strong class="deferred">{escape(rating)}</strong>'
    else:
        level, _ = match_level(analysis.fit_score)
        rating_html = f'<span>{level}</span><strong>{analysis.fit_score}<small> / 100</small></strong><span>简历证据分</span>'
    observation_cards = []
    for row in analysis.report.observations:
        tone_class = " gap" if GAP_PATTERN.search(row.label) else ""
        limit = f'<p class="attention"><strong>待核实</strong>　{escape(row.limit)}</p>' if row.limit else ""
        evidence = (f'<details class="context"><summary>查看简历依据</summary>'
                    f'<p>{escape(_source_text(row))}</p>{_source_link(row, preview_url)}</details>') if row.evidence else ""
        observation_cards.append(
            f'<article class="observation{tone_class}"><h3>{escape(row.label)}</h3>'
            f'<p>{escape(row.finding)}</p>{limit}{evidence}</article>'
        )
    rubric = {item.name: item for item in analysis.rubric}
    score_rows = []
    for row in analysis.dimensions:
        dimension = rubric.get(row.name)
        if not match and not dimension:
            continue
        label = escape(dimension.label if dimension else row.name)
        score = ("引用待核实，暂不计分" if row.evidence_status == "unverified" else
                 f"{row.score} / {dimension.max_points}" if dimension else f"{row.score}")
        if match:
            facts = _facts_html(_dimension_facts(row, dimension))
            items = "".join(f"<li>{escape(anchor)}</li>" for anchor in (dimension.anchors if dimension else []))
            anchors = f'<details class="context"><summary>查看评分标准</summary><ul>{items}</ul></details>' if items else ""
            score_rows.append(f'<article class="detail"><h3>{label}　{score}</h3>{facts}'
                              f'{_source_details(row, preview_url)}{anchors}</article>')
        else:
            score_rows.append(f"<details class='detail'><summary>{label}　{score}</summary>"
                              f'<p>{escape(row.reason)}</p><p class="source">{escape(_source_text(row))}</p>'
                              f'{_source_link(row, preview_url)}</details>')
    scores_title = '岗位要求与评分依据' if match else '评分依据'
    scores_html = _report_appendix(scores_title, "".join(score_rows)) if score_rows else ""
    projects = sorted(analysis.report.project_matches, key=lambda item: PROJECT_ORDER[item.relation])
    project_rows = []
    for project in projects:
        fields = [
            ("对应 JD", "、".join(project.requirements) or "详见匹配依据"),
            ("本人贡献" if project.contribution else "匹配依据", project.contribution or project.relevance),
            ("待核实", project.gap or "暂无明确待核实事项"),
        ]
        grid = "".join(f'<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>' for label, value in fields)
        outcome = f'<p class="project-outcome"><strong>交付成果</strong>　{escape(project.outcome)}</p>' if project.outcome else ""
        pending = project.evidence_status == "unverified"
        project_tone = "gap" if pending else project.relation
        label = "匹配待核实" if pending else PROJECT_LABELS[project.relation]
        project_rows.append(f'<article class="detail project project-card-{project_tone}"><h3>{escape(project.title)} '
                            f'<span class="badge project-{project_tone}">{label}</span></h3>'
                            f'<dl class="project-grid">{grid}</dl>{outcome}{_source_details(project, preview_url)}</article>')
    projects_html = (f'<section><h2>过往项目与岗位对照</h2>{"".join(project_rows) or f"<p>{NO_PROJECT}</p>"}</section>'
                     if match or project_rows else "")
    observations = f'<div class="observations">{"".join(observation_cards)}</div>' if observation_cards else ""
    overview_facts = _quick_overview(analysis, groups, include_required=False)
    paragraphs = [line.strip() for line in analysis.report.summary.splitlines() if line.strip()]
    points = [_short_sentence(paragraphs[i] if len(paragraphs) > i else fallback) for i, fallback in enumerate((
        "简历未提供可概括的经历。", overview_facts[0][1], overview_facts[1][1],
    ))]
    quick_cards = "".join(
        f'<article class="overview-card {tone_name}"><h3><span>0{index}</span>{label}</h3><p>{escape(point)}</p></article>'
        for index, (point, tone_name, label) in enumerate(zip(points, ("experience", "highlight", "gap"),
                                                            ("过往经历", "岗位亮点", "优先核实")), start=1)
    )
    first_question = (f'<p class="overview-question"><strong>{escape(overview_facts[2][0])}</strong>'
                      f'{escape(overview_facts[2][1])}</p>') if len(overview_facts) > 2 else ""
    summary_details = (f'<details class="context"><summary>查看总结依据与首要面试问题</summary>'
                       f'{observations}{first_question}</details>') if observations or first_question else ""
    score = current.current_score if current else match.evidence_score if match else analysis.fit_score
    status = LABELS[current.status] if current else MATCH_LABELS[match.verdict] if match else match_level(score)[0] if score is not None else rating
    match_metric = f"{score} / 100 · {status}" if score is not None else status
    confirmation = ""
    if current and current.confirmed_at and current.current_score is not None:
        initial = current.initial_score if current.initial_score is not None else "—"
        confirmation = f'<p>已确认复评 {initial} → {current.current_score} 分。确认时间 {escape(current.confirmed_at)}。分项原文保留初评依据。</p>'
    reason = current.reason if current and current.reason else f"{points[1]} {points[2]}"
    items = "".join(f'<li><strong>{escape(point.title)}</strong><div>{escape(point.detail)}</div></li>'
                    for point in current.match_points) if current else ""
    explanation = f'<ol class="match-points">{items}</ol>' if items else f'<p>{escape(reason)}</p>'
    cutoff = (f'<span class="cutoff">不匹配线 {current.mismatch_below} 分</span>'
              if current and current.mismatch_below is not None else "")
    job_card = (f'<article class="match-card job-match"><h3>岗位匹配</h3><header><strong>{escape(match_metric)}</strong>'
                f'{cutoff}</header>{explanation}{confirmation}</article>')
    customer_card = ""
    customer_checks = analysis.customer_checks
    if customer_checks:
        hits = sum(item.status == "supported" for item in customer_checks)
        pending = next((item for item in customer_checks if item.status != "supported"), None)
        note = f"{REQUIREMENT_LABELS[pending.status]} · {pending.requirement}" if pending else "各项均有简历证据。"
        details = "".join(f'<li><strong>{escape(item.requirement)}</strong> · {REQUIREMENT_LABELS[item.status]}'
                          f'{_source_details(item, preview_url)}</li>' for item in customer_checks)
        customer_card = (f'<article class="match-card"><h3>客户明确提出的要求</h3>'
                         f'<strong>{hits} / {len(customer_checks)} 项有证据</strong><p>{escape(note)}</p>'
                         f'<details class="context"><summary>查看客户要求对照</summary><ul>{details}</ul></details></article>')
    warnings = "".join(f'<p class="attention">{escape(warning)}</p>' for warning in analysis.jd_warnings)
    matching_html = (f'<section class="candidate-overview"><h2>匹配结论</h2>{warnings}'
                     f'<div class="match-grid">{job_card}{customer_card}</div></section>')
    score_note = f'<p class="score-note">{SCORE_NOTE}</p>' if match else ''
    source_labels = {"model": "本轮调用模型", "cache": "复用缓存结果"}
    source_label = source_labels.get(analysis.analysis_source or "", "")
    source_note = f'<p class="score-note">{source_label}</p>' if source_label else ''
    interview = _report_appendix("面试提问与追问", f'<div class="question-grid">{questions or "<p>暂无面试问题。</p>"}</div>')
    review_html = _html_reassessment(reassessment) if reassessment else ""
    detail_sections = matching_html + review_html + projects_html + scores_html + interview + checks_html if reassessment else (
        projects_html + matching_html + scores_html + interview + checks_html)
    hero = f"""
<div class="overview">
<header class="hero"><div><p class="eyebrow">{escape(' · '.join(part for part in (role, theme) if part))}</p><h1>{name}</h1>
<p class="hero-context">{escape(points[0])}</p>{score_note}{source_note}</div>
<div class="score {tone}">{rating_html}</div></header>
<section class="candidate-overview"><h2>候选人总结</h2>
<div class="overview-grid">{quick_cards}</div>{summary_details}</section>
</div>
{detail_sections}
"""
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>简历分析 Agent · 候选人报告</title>
<style>
.interview-item{border:1px solid #d9e5e3;border-radius:10px;padding:10px 13px;margin-top:9px;background:#f8fbfa}
.interview-item h3{font-size:15px}.interview-gain{color:#12634f}.interview-loss{color:#9c3727}
.interview-quote{font-size:13px;color:#52686a}
*{box-sizing:border-box}body{margin:0;background:#f1f4f5;color:#223437;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1120px;margin:auto;padding:30px 24px 54px}h1,h2,h3,p{margin:0;overflow-wrap:anywhere}
.hero{display:flex;align-items:center;justify-content:space-between;gap:24px;background:#173d3d;color:white;border-radius:19px;padding:26px 30px}
.eyebrow{color:#b7dcd3;font-size:13px}.hero h1{font-size:36px;line-height:1.2;margin:5px 0}.hero-context{color:#d9efe9}
.requirements-note{font-size:14px;font-weight:650;color:#315145;margin:0 0 12px}
.score-note{font-size:12px;color:#cce7e0;margin-top:5px}
.score{background:#e6f4ec;color:#114837;min-width:132px;padding:10px 14px;border-radius:12px;display:grid;text-align:center;font-size:13px;font-weight:650}
.score.medium{background:#fff0cd;color:#704313}.score.low{background:#f8e6e1;color:#773a30}
.score strong{font-size:37px;line-height:1.17}.score small{font-size:13px;font-weight:500}
.score strong.deferred{font-size:16px}
h2{font-size:20px;margin-bottom:10px}h3{font-size:14px}section{margin-top:20px}
.detail,.report-appendix{background:white;border:1px solid #dce5e4;border-radius:12px}
.candidate-overview{padding:clamp(16px,3vw,28px);background:white;border:1px solid #dce5e4;border-radius:18px}
.overview-grid,.project-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.overview-card{padding:12px 13px;border:1px solid;border-radius:11px;break-inside:avoid}
.overview-card h3{display:flex;align-items:center;gap:7px;font-size:14px;margin-bottom:5px}
.overview-card h3 span{padding:2px 6px;border-radius:5px;background:#ffffffaf;font-size:12px;font-variant-numeric:tabular-nums}
.overview-card p{font-size:14px;color:#263b39}
.overview-card.experience{color:#234d76;background:#eef5fc;border-color:#d2e1f3}
.overview-card.highlight{color:#09513d;background:#e9f8ef;border-color:#a3d8b7;border-left-color:#197853}
.overview-card.gap{color:#713f0b;background:#fff5d9;border-color:#efd18c;border-left-color:#b97916}
.overview-question{display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:14px;padding:12px 14px;background:#f2f7f6;border-radius:10px}
summary{cursor:pointer;font-weight:650;color:#22675b}summary:focus-visible{outline:2px solid #22675b;outline-offset:3px}
.report-appendix{margin-top:8px;padding:9px 13px}.report-appendix:first-of-type{margin-top:15px}
.report-appendix>summary h2{display:inline-block;margin:0;font-size:15px}.report-appendix[open]>summary{margin-bottom:10px}
.question-grid{display:grid;gap:12px}
.question{border:1px solid #d5e5e4;border-radius:12px;background:#f7faf9;padding:14px 16px}
.question header{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-bottom:8px}
.question h3{font-size:15px;color:#1b5049}
.badge{background:#e7f0ed;border-radius:12px;color:#2c5a53;padding:2px 8px;font-size:11px;font-weight:650}
.project.detail{padding:14px 16px;margin-bottom:10px;border-left-width:4px}.project h3{font-size:17px;display:flex;flex-wrap:wrap;align-items:center;gap:7px}
.project-card-direct{border-left-color:#4e9b72}.project-direct{background:#e6f4ec;color:#114837}
.project-card-transferable{border-left-color:#6091b9}.project-transferable{background:#eaf2fb;color:#234d76}
.project-card-gap{border-left-color:#c68b39}.project-gap{background:#fff0cd;color:#704313}
.project-grid{margin:10px 0 0}.project-grid>div{padding:8px 10px;border-radius:8px;background:#f3f7f6;overflow-wrap:anywhere}
.project-grid>div:last-child{background:#fff8e9}.project-grid dt{font-weight:700;font-size:13px}.project-grid dd{margin:2px 0 0;font-size:14px}
.project-outcome{font-size:13px;color:#304c47}
.match-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:10px}
.match-card{min-width:0;padding:11px 13px;border:1px solid #dce5e4;background:#f5f8f7;border-radius:11px}
.match-card>strong{display:block;margin:3px 0;font-size:21px;color:#184f46;font-variant-numeric:tabular-nums}.match-card p{font-size:14px;color:#39534e}
.job-match header{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap}.job-match header strong{font-size:26px;color:#184f46}
.cutoff{font-size:16px;color:#506660}.match-points{padding-left:1.65em;margin:14px 0 0;font-size:18px;line-height:1.55}
.match-points li+li{margin-top:12px}.match-points li::marker{font-weight:700}.job-match>p{font-size:18px}
.first-question{font-size:17px;line-height:1.5;font-weight:650;color:#283c41}
.follow-ups{list-style:none;margin:10px 0 0;padding:0 0 0 12px;border-left:2px solid #a7d3c4}
.follow-ups li+li,.context p{margin-top:5px}.follow-ups strong,.follow-ups span{font-size:12px;margin-right:7px;color:#37675e}
.context{margin-top:9px;font-size:13px}.context p{color:#496361}
.source{font-size:12px;color:#496361}
.observations{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.observation{padding:14px 16px;background:#f9fcfa;border:1px solid #dce5e4;border-left:4px solid #267666;border-radius:10px;break-inside:avoid}
.observation.gap{background:#fffaf0;border-color:#f1dfbb;border-left-color:#b48036}.observation.gap h3{color:#704313}
.observation h3{font-size:18px;color:#173d3d;margin-bottom:5px}.attention{color:#704313;background:#fff5dc;padding:5px 8px;margin-top:6px;border-radius:5px;font-size:13px}
@media(max-width:680px){.observations,.overview-grid,.project-grid,.match-grid{grid-template-columns:1fr}}
.detail{padding:9px 13px;margin-bottom:6px}.detail p{margin-top:5px}
@media(max-width:680px){main{padding:15px 12px}.hero{padding:16px;gap:12px;align-items:flex-start}.hero h1{font-size:24px}.score{min-width:95px}.score strong{font-size:26px}}
@media print{body{background:white;font-size:11px}main{padding:0}.hero,.overview-card{print-color-adjust:exact}.detail,.question{break-inside:avoid}}
</style><main>
""" + hero + "</main></html>"


def word_report(candidate: CandidateResult, theme: str, role: str = "",
                *, reassessment: ConfirmedInterview | None = None) -> bytes:
    doc = Document()
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        style = doc.styles[name]
        style.font.name = "Microsoft YaHei"
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        style.font.color.rgb = RGBColor.from_string("243346")
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading("简历分析 Agent · 候选人报告", 0)
    analysis = candidate.analysis
    assert analysis and analysis.report
    match = analysis.match_summary
    rating, _ = report_rating(analysis)
    current = candidate.outcome
    if current and current.current_score is not None:
        label = "当前分" if current.confirmed_at else "简历证据分"
        rating = f"{LABELS[current.status]} · {label} {current.current_score} / 100"
    doc.add_heading(_xml_text(candidate.name or candidate.file_name), 1)
    if match:
        if role or theme:
            doc.add_paragraph(_xml_text(" · ".join(filter(None, (role, theme)))))
        doc.add_heading(_xml_text(rating), 2)
        if match.covered_points is not None:
            doc.add_paragraph(f"证据覆盖权重：{match.covered_points} / 100")
        doc.add_paragraph(SCORE_NOTE)
    else:
        doc.add_paragraph(_xml_text(" · ".join(part for part in (role, theme, rating) if part)))
    if current and current.reason:
        doc.add_heading("匹配结论", 2)
        if current.mismatch_below is not None:
            doc.add_paragraph(f"不匹配线 {current.mismatch_below} 分")
        if current.match_points:
            for number, point in enumerate(current.match_points, 1):
                line = doc.add_paragraph()
                line.add_run(_xml_text(f"{number}. {point.title}")).bold = True
                line.add_run(_xml_text("\n" + point.detail)).font.size = Pt(14)
        else:
            doc.add_paragraph(_xml_text(current.reason))
    if current and current.confirmed_at and current.current_score is not None:
        initial = current.initial_score if current.initial_score is not None else "—"
        doc.add_paragraph(_xml_text(f"已确认复评 {initial} → {current.current_score} 分。确认时间 {current.confirmed_at}。"))
    if reassessment:
        summary, rows = _interview_adjustments(reassessment)
        doc.add_heading("面试复评依据", 2)
        doc.add_paragraph(summary)
        for index, question, answered, changes, assessment in rows:
            doc.add_heading(_xml_text(f"{index}. {question}"), 3)
            for label, delta, reason, quote in changes:
                doc.add_paragraph(_xml_text(f"{label} {delta:+d} 分　{reason}"))
                doc.add_paragraph(_xml_text(f"回答依据：{quote}"))
            if not changes:
                reason = assessment.reason if assessment else "未调分。" if answered else "未记录实际回答。"
                doc.add_paragraph(_xml_text(reason))
        doc.add_paragraph("分项原文保留初评依据。")
    required = current.reason if current and current.confirmed_at else _required_review(analysis)
    if required:
        doc.add_paragraph(_xml_text(required))
    doc.add_heading("候选人亮点与差距", 1)
    groups = group_questions(analysis.report.questions, analysis.common_questions)
    if match:
        _word_facts(doc, [("匹配概况", analysis.report.summary), *_quick_overview(analysis, groups)])
    else:
        doc.add_paragraph(_xml_text(analysis.report.summary))
    for row in analysis.report.observations:
        doc.add_heading(_xml_text(row.label), 2)
        doc.add_paragraph(_xml_text(row.finding))
        if row.limit:
            doc.add_paragraph(_xml_text(f"待核实｜{row.limit}"))
        if row.evidence:
            doc.add_paragraph(_xml_text(_source_text(row)))
    if not match:
        _word_questions(doc, groups)
    if analysis.required_checks:
        doc.add_heading("岗位必备项", 1)
        for row in sorted(analysis.required_checks, key=lambda item: item.status == "supported"):
            gate_label = " · 硬性条件" if row.hard_gate else ""
            doc.add_heading(_xml_text(f"{row.requirement} · {REQUIREMENT_LABELS[row.status]}{gate_label}"), 2)
            doc.add_paragraph(_xml_text(row.reason))
            doc.add_paragraph(_xml_text(_source_text(row)))
    if analysis.dimensions:
        doc.add_heading("岗位要求与评分依据" if match else "评分依据", 1)
        rubric = {item.name: item for item in analysis.rubric}
        for row in analysis.dimensions:
            dimension = rubric.get(row.name)
            label = f"{dimension.label}　{row.score} / {dimension.max_points}" if dimension else f"{row.name}　{row.score}"
            doc.add_heading(_xml_text(label), 2)
            if match:
                _word_facts(doc, _dimension_facts(row, dimension))
            else:
                doc.add_paragraph(_xml_text(row.reason))
            doc.add_paragraph(_xml_text(_source_text(row)))
            if match and dimension and dimension.anchors:
                doc.add_paragraph("评分标准")
                for anchor in dimension.anchors:
                    doc.add_paragraph(_xml_text(anchor), style="List Bullet")
    if match or analysis.report.project_matches:
        doc.add_heading("过往项目与岗位对照", 1)
        if not analysis.report.project_matches:
            doc.add_paragraph(NO_PROJECT)
        for project in analysis.report.project_matches:
            doc.add_heading(_xml_text(f"{project.title} · {PROJECT_LABELS[project.relation]}"), 2)
            _word_facts(doc, _project_facts(project))
            doc.add_paragraph(_xml_text(_source_text(project)))
    if match:
        _word_questions(doc, groups)
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def _word_questions(doc, groups: QuestionGroups) -> None:
    doc.add_heading("面试提问与追问", 1)
    if not groups:
        doc.add_paragraph("暂无面试问题。")
    for group in groups:
        _, first = group[0]
        sources = " · ".join(QUESTION_SOURCES[source] for source in dict.fromkeys(source for source, _ in group))
        doc.add_heading(_xml_text(f"{first.target} · {sources}"), 2)
        doc.add_paragraph(_xml_text(first.question))
        for when, prompt in question_follow_ups(group):
            doc.add_paragraph(_xml_text("｜".join(filter(None, ("追问", when, prompt)))), style="List Bullet")
        for item, alternative in question_details(group):
            for line in _question_context(item, alternative):
                doc.add_paragraph(_xml_text(line))


def _xml_text(text: str) -> str:
    return "".join(c for c in text if c in "\t\n\r" or " " <= c <= "\ud7ff" or "\ue000" <= c <= "\ufffd" or ord(c) >= 0x10000)
