from html import escape
from io import BytesIO
import re

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from agents.interview_review import REQUIREMENT_LABELS
from models.report_presentation import QUESTION_SOURCES, group_questions, question_follow_ups, question_details
from models.schemas import CandidateResult, EvaluationResult, InterviewQuestion

REQUIRED_PATTERN = r"required|必备|核心技能"
TOPIC_LABELS = {"jd": "岗位缺口", "project": "项目缺口", "theme": "主题缺口", "focus": "面试重点"}


def match_level(score: int) -> tuple[str, str]:
    if score >= 80:
        return "高度匹配", "high"
    if score >= 60:
        return "中度匹配", "medium"
    return "低度匹配", "low"


def report_rating(analysis: EvaluationResult) -> tuple[str, str]:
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


def html_report(candidate: CandidateResult, theme: str, role: str = "", preview_url: str = "") -> str:
    analysis = candidate.analysis
    assert analysis and analysis.report
    rating, tone = report_rating(analysis)
    name = escape(candidate.name or candidate.file_name)
    questions = "".join(_question_html(group, preview_url) for group in group_questions(
        analysis.report.questions, analysis.common_questions
    ))
    required = _required_review(analysis)
    required_html = f'<p class="required">{escape(required)}</p>' if required else ""
    checks = "".join(
        f'<details class="detail"><summary>{escape(row.requirement)} · {REQUIREMENT_LABELS[row.status]}</summary>'
        f'<p>{escape(row.reason)}</p><p class="source">{escape(_source_text(row))}</p>'
        f'{_source_link(row, preview_url)}</details>'
        for row in sorted(analysis.required_checks, key=lambda item: item.status == "supported")
    )
    checks_html = f'<section><h2>岗位必备项</h2>{checks}</section>' if checks else ""
    if analysis.needs_review or analysis.fit_score is None:
        rating_html = f'<strong class="deferred">{escape(rating)}</strong>'
    else:
        level, _ = match_level(analysis.fit_score)
        rating_html = f'<span>{level}</span><strong>{analysis.fit_score}<small> / 100</small></strong><span>简历证据分</span>'
    observation_cards = []
    for row in analysis.report.observations:
        tone_class = " gap" if re.search(r"缺口|差距|不足|短板|待核", row.label) else ""
        limit = f'<p class="attention"><strong>待核实</strong>　{escape(row.limit)}</p>' if row.limit else ""
        evidence = (f'<details class="context"><summary>查看简历依据</summary>'
                    f'<p>{escape(_source_text(row))}</p>{_source_link(row, preview_url)}</details>') if row.evidence else ""
        observation_cards.append(
            f'<article class="observation{tone_class}"><h3>{escape(row.label)}</h3>'
            f'<p>{escape(row.finding)}</p>{limit}{evidence}</article>'
        )
    rubric = {item.name: item for item in analysis.rubric}
    scores = "".join(
        f"<details class='detail'><summary>{escape(dimension.label)}　{row.score} / {dimension.max_points}</summary>"
        f'<p>{escape(row.reason)}</p><p class="source">{escape(_source_text(row))}</p>'
        f'{_source_link(row, preview_url)}</details>'
        for row in analysis.dimensions if (dimension := rubric.get(row.name))
    )
    scores_html = f'<section><h2>评分依据</h2>{scores}</section>' if scores else ""
    hero = f"""
<div class="overview">
<header class="hero"><div><p class="eyebrow">{escape(' · '.join(part for part in (role, theme) if part))}</p><h1>{name}</h1>
{required_html}</div>
<div class="score {tone}">{rating_html}</div></header>
<section><h2>候选人亮点与差距</h2><p class="profile">{escape(analysis.report.summary)}</p>
<div class="observations">{''.join(observation_cards)}</div></section>
<section class="interview"><h2>面试提问与追问</h2><div class="question-grid">{questions or '<p>暂无面试问题。</p>'}</div></section>
</div>
{checks_html}{scores_html}
"""
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>简历分析 Agent · 候选人报告</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f1f4f5;color:#223437;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1120px;margin:auto;padding:30px 24px 54px}h1,h2,h3,p{margin:0;overflow-wrap:anywhere}
.hero{display:flex;align-items:center;justify-content:space-between;gap:24px;background:#173d3d;color:white;border-radius:19px;padding:26px 30px}
.eyebrow{color:#b7dcd3;font-size:13px}.hero h1{font-size:36px;line-height:1.2;margin:5px 0}.profile{font-size:16px;margin-bottom:12px;max-width:75ch}
.required{font-size:13px;font-weight:650;color:#ffe5a9;margin-top:7px}
.score{background:#e6f4ec;color:#114837;min-width:132px;padding:10px 14px;border-radius:12px;display:grid;text-align:center;font-size:13px;font-weight:650}
.score.medium{background:#fff0cd;color:#704313}.score.low{background:#f8e6e1;color:#773a30}
.score strong{font-size:37px;line-height:1.17}.score small{font-size:13px;font-weight:500}
.score strong.deferred{font-size:16px}
h2{font-size:20px;margin-bottom:10px}h3{font-size:14px}section{margin-top:20px}
.detail,.interview{background:white;border:1px solid #dce5e4;border-radius:12px}
summary{cursor:pointer;font-weight:650;color:#22675b}summary:focus-visible{outline:2px solid #22675b;outline-offset:3px}
.interview{padding:20px clamp(12px,3vw,24px)}.question-grid{display:grid;gap:12px}
.question{border:1px solid #d5e5e4;border-radius:12px;background:#f7faf9;padding:14px 16px}
.question header{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-bottom:8px}
.question h3{font-size:15px;color:#1b5049}
.badge{background:#e7f0ed;border-radius:12px;color:#2c5a53;padding:2px 8px;font-size:11px;font-weight:650}
.first-question{font-size:17px;line-height:1.5;font-weight:650;color:#283c41}
.follow-ups{list-style:none;margin:10px 0 0;padding:0 0 0 12px;border-left:2px solid #a7d3c4}
.follow-ups li+li,.context p{margin-top:5px}.follow-ups strong,.follow-ups span{font-size:12px;margin-right:7px;color:#37675e}
.context{margin-top:9px;font-size:13px}.context p{color:#496361}
.source{font-size:12px;color:#496361}
.observations{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.observation{padding:14px 16px;background:#f9fcfa;border:1px solid #dce5e4;border-left:4px solid #267666;border-radius:10px;break-inside:avoid}
.observation.gap{background:#fffaf0;border-color:#f1dfbb;border-left-color:#b48036}.observation.gap h3{color:#704313}
.observation h3{font-size:18px;color:#173d3d;margin-bottom:5px}.attention{color:#704313;background:#fff5dc;padding:5px 8px;margin-top:6px;border-radius:5px;font-size:13px}
@media(max-width:680px){.observations{grid-template-columns:1fr}}
.detail{padding:9px 13px;margin-bottom:6px}.detail p{margin-top:5px}
@media(max-width:680px){main{padding:15px 12px}.hero{padding:16px;gap:12px;align-items:flex-start}.hero h1{font-size:24px}.score{min-width:95px}.score strong{font-size:26px}}
@media print{body{background:white;font-size:11px}main{padding:0}.hero{print-color-adjust:exact}.detail,.question{break-inside:avoid}}
</style><main>
""" + hero + "</main></html>"


def word_report(candidate: CandidateResult, theme: str, role: str = "") -> bytes:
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
    rating, _ = report_rating(analysis)
    doc.add_heading(_xml_text(candidate.name or candidate.file_name), 1)
    doc.add_paragraph(_xml_text(" · ".join(part for part in (role, theme, rating) if part)))
    required = _required_review(analysis)
    if required:
        doc.add_paragraph(_xml_text(required))
    doc.add_heading("候选人亮点与差距", 1)
    doc.add_paragraph(_xml_text(analysis.report.summary))
    for row in analysis.report.observations:
        doc.add_heading(_xml_text(row.label), 2)
        doc.add_paragraph(_xml_text(row.finding))
        if row.limit:
            doc.add_paragraph(_xml_text(f"待核实｜{row.limit}"))
        if row.evidence:
            doc.add_paragraph(_xml_text(_source_text(row)))
    doc.add_heading("面试提问与追问", 1)
    groups = group_questions(analysis.report.questions, analysis.common_questions)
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
    if analysis.required_checks:
        doc.add_heading("岗位必备项", 1)
        for row in analysis.required_checks:
            doc.add_heading(_xml_text(f"{row.requirement} · {REQUIREMENT_LABELS[row.status]}"), 2)
            doc.add_paragraph(_xml_text(row.reason))
            doc.add_paragraph(_xml_text(_source_text(row)))
    if analysis.dimensions:
        doc.add_heading("评分依据", 1)
        rubric = {item.name: item for item in analysis.rubric}
        for row in analysis.dimensions:
            dimension = rubric.get(row.name)
            label = f"{dimension.label}　{row.score} / {dimension.max_points}" if dimension else f"{row.name}　{row.score}"
            doc.add_heading(_xml_text(label), 2)
            doc.add_paragraph(_xml_text(row.reason))
            doc.add_paragraph(_xml_text(_source_text(row)))
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def _xml_text(text: str) -> str:
    return "".join(c for c in text if c in "\t\n\r" or " " <= c <= "\ud7ff" or "\ue000" <= c <= "\ufffd" or ord(c) >= 0x10000)
