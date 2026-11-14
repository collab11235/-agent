from html import escape
from io import BytesIO
import re

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from models.schemas import CandidateResult, DimensionScore, EvaluationResult, InterviewQuestion, ScoringDimension

REQUIRED_PATTERN = r"required|必备|核心技能"


def match_level(score: int) -> tuple[str, str]:
    if score >= 80:
        return "高度匹配", "high"
    if score >= 60:
        return "中度匹配", "medium"
    return "低度匹配", "low"


def _short(text: str, length: int = 75) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[:length - 1].rstrip() + "…"


def _lead(text: str) -> str:
    sentence = re.split(r"[。；;]", text, maxsplit=1)[0]
    if len(sentence) > 85:
        clauses = sentence.split("，")
        while len(clauses) > 1 and len("，".join(clauses)) > 85:
            clauses.pop()
        sentence = "，".join(clauses)
    return _short(sentence, 85)


def _priority_cards(analysis: EvaluationResult) -> list[tuple[ScoringDimension, DimensionScore]]:
    scores = {row.name: row for row in analysis.dimensions}
    pairs = [(d, scores[d.name]) for d in analysis.rubric if d.name in scores]
    selected = []
    for pattern in (REQUIRED_PATTERN, r"experience|相关经验|工作经验", r"^theme_"):
        match = next((pair for pair in pairs if re.search(pattern, pair[0].name + " " + pair[0].label, re.I)
                      and pair not in selected), None)
        if match:
            selected.append(match)
    return (selected + [pair for pair in pairs if pair not in selected])[:3]


def _card_text(dimension: ScoringDimension, row: DimensionScore) -> str:
    if not row.evidence.strip():
        return "简历未提供可核对的原文"
    title = dimension.name + " " + dimension.label
    if re.search(REQUIRED_PATTERN, title, re.I):
        return _lead(re.sub(r"^简历自述显示|^简历显示|^简历明确自述", "", row.reason))
    if re.search(r"experience|相关经验|工作经验", title, re.I):
        return _lead(row.evidence)
    if re.search(r"theme_ownership|独立交付", title, re.I):
        responsibility = re.search(r"负责[^。；]+", row.evidence)
        if responsibility:
            return _short(responsibility.group(), 70)
    return _lead(row.reason)


def _priority_questions(analysis: EvaluationResult) -> list[InterviewQuestion]:
    questions = analysis.report.questions if analysis.report else []
    # Keep the model's job-priority order, unless a later question directly
    # addresses a scored gap with stronger evidence overlap.
    gaps = {d.name: d for d in analysis.rubric}

    def weight(question: InterviewQuestion) -> tuple[bool, int]:
        quote = " ".join(question.evidence.split())
        if not quote:
            return False, 0
        relevant = [
            (bool(re.search(REQUIRED_PATTERN, d.name + " " + d.label, re.I)), d.max_points - row.score)
            for row in analysis.dimensions if (d := gaps.get(row.name)) and row.score < d.max_points
            and (evidence := " ".join(row.evidence.split()))
            and (quote in evidence or evidence in quote)
        ]
        return max(relevant, default=(False, 0))
    return sorted(questions, key=weight, reverse=True)[:2]


def _gap_line(analysis: EvaluationResult) -> str:
    if not analysis.report:
        return ""
    gap = next((row for row in analysis.report.observations if row.label == "信息缺口"), None)
    if not gap:
        return ""
    text = re.sub(r"^简历(?:未披露|未说明|缺少|未提供)\s*", "", gap.finding)
    return _short("、".join(text.rstrip("。").split("、")[:3]), 60)


def _required_review(analysis: EvaluationResult) -> str:
    for dimension, row in _priority_cards(analysis):
        if re.search(REQUIRED_PATTERN, dimension.name + " " + dimension.label, re.I):
            if not row.evidence.strip():
                return "必备项待核实 · 简历缺少可核对的证据"
            if row.score < dimension.max_points:
                return "必备项待核实 · 简历已有部分支持，见分项依据"
            return "必备项有简历证据"
    return ""


def sections(candidate: CandidateResult) -> list[tuple[str, list[tuple[str, list[str]]]]]:
    analysis = candidate.analysis
    assert analysis and analysis.report
    report = analysis.report
    rubric = {dimension.name: dimension for dimension in analysis.rubric}
    scored_quotes = {" ".join(row.evidence.split()) for row in analysis.dimensions if row.evidence}
    return [
        ("评分依据", [(f"{rubric[row.name].label}　{row.score} / {rubric[row.name].max_points}",
                     [f"简历原文：{row.evidence}" if row.evidence else "简历未提供可核对的原文。", row.reason])
                    for row in analysis.dimensions]),
        ("多维观察", [(row.label, [row.finding, f"原文：{row.evidence}" if row.evidence and
                                  " ".join(row.evidence.split()) not in scored_quotes else "",
                                  f"待核实：{row.limit}" if row.limit else ""])
                      for row in report.observations]),
        ("面试核验", [(f"{index}. {row.target}", [
            f"首问：{row.question}", f"追问：{row.follow_up}", f"观察点：{row.signals}",
            f"触发原文：{row.evidence}" if row.evidence else "简历未提供直接证据。",
        ]) for index, row in enumerate(report.questions, 1)]),
    ]


def html_report(candidate: CandidateResult, theme: str, role: str = "") -> str:
    analysis = candidate.analysis
    assert analysis and analysis.report
    level, tone = match_level(analysis.fit_score)
    name = escape(candidate.name or candidate.file_name)
    cards = []
    for i, (dimension, row) in enumerate(_priority_cards(analysis), 1):
        pct = 100 * row.score / dimension.max_points if dimension.max_points else 0
        excerpt = _card_text(dimension, row)
        evidence = f"<p class='source'>简历原文：{escape(row.evidence)}</p>" if row.evidence else ""
        cards.append(f'<article class="card"><div class="card-title"><h3>{i:02}　{escape(dimension.label)}</h3>'
                     f'<strong>{row.score}<small> / {dimension.max_points}</small></strong></div>'
                     f'<meter min="0" max="100" value="{pct:.2f}" aria-label="{escape(dimension.label)}得分比例"></meter>'
                     f'<p>{escape(excerpt)}</p><details><summary>查看评分理由</summary>'
                     f'{evidence}<p>{escape(row.reason)}</p></details></article>')
    questions = []
    for question in _priority_questions(analysis):
        source = f"简历线索：{_short(question.evidence, 68)}" if question.evidence else "简历未提供直接证据。"
        questions.append(f'<article class="question"><h3>{escape(_short(question.target, 42))}</h3>'
                         f'<p>{escape(question.question)}</p><p class="source">{escape(source)}</p></article>')
    gap = _gap_line(analysis)
    gap_html = f'<p class="gap"><strong>待核实</strong>　{escape(gap)}</p>' if gap else ""
    required = _required_review(analysis)
    required_html = f'<p class="required">{escape(required)}</p>' if required else ""
    observation_cards = [
        f'<article class="observation"><h3>{escape(row.label)}</h3>'
        f'<p>{escape(_short(re.split(r"[；;]|但(?:未|不|缺)", row.finding, maxsplit=1)[0], 95))}</p>'
        + (f'<p class="attention"><strong>待核实</strong> {escape(_short(row.limit, 85))}</p>' if row.limit else "")
        + "</article>"
        for row in analysis.report.observations
    ]
    observations = "".join(observation_cards[:4])
    more_observations = (
        '<details class="detail more"><summary>查看更多观察</summary><div class="observations">'
        + "".join(observation_cards[4:]) + "</div></details>"
        if len(observation_cards) > 4 else ""
    )
    hero = f"""
<div class="overview">
<header class="hero"><div><p class="eyebrow">{escape(' · '.join(part for part in (role, theme) if part))}</p><h1>{name}</h1>
<p class="hero-summary">{escape(_lead(analysis.report.summary))}</p>{required_html}</div>
<div class="score {tone}"><span>{level}</span><strong>{analysis.fit_score}<small> / 100</small></strong><span>简历证据分</span></div></header>
<section><h2>综合画像</h2><div class="cards">{''.join(cards)}</div>{gap_html}</section>
<section class="interview"><h2>面试先问</h2>{''.join(questions) or '<p>暂无优先问题。</p>'}</section>
</div>
<section><h2>多维观察</h2><div class="observations">{observations}</div>{more_observations}</section>
"""
    body = []
    for heading, items in sections(candidate):
        detail_heading = "观察原文与完整说明" if heading == "多维观察" else heading
        body.append(f"<section><h2>{escape(detail_heading)}</h2>")
        if not items:
            body.append("<p>暂无可展示内容。</p>")
        for label, paragraphs in items:
            body.append(f"<details class='detail'><summary>{escape(label)}</summary>")
            body.extend(f"<p>{escape(p)}</p>" for p in paragraphs if p)
            body.append("</details>")
        body.append("</section>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>简历分析 Agent · 候选人报告</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f1f4f5;color:#223437;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:1120px;margin:auto;padding:30px 24px 54px}h1,h2,h3,p{margin:0;overflow-wrap:anywhere}
.hero{display:flex;align-items:center;justify-content:space-between;gap:24px;background:#173d3d;color:white;border-radius:19px;padding:26px 30px}
.eyebrow{color:#b7dcd3;font-size:13px}.hero h1{font-size:36px;line-height:1.2;margin:5px 0 10px}.hero-summary{max-width:58ch;color:#e1eeeb}
.required{font-size:13px;font-weight:650;color:#ffe5a9;margin-top:7px}
.score{background:#e6f4ec;color:#114837;min-width:132px;padding:10px 14px;border-radius:12px;display:grid;text-align:center;font-size:13px;font-weight:650}
.score.medium{background:#fff0cd;color:#704313}.score.low{background:#f8e6e1;color:#773a30}
.score strong{font-size:37px;line-height:1.17}.score small,.card small{font-size:13px;font-weight:500}
h2{font-size:20px;margin-bottom:10px}h3{font-size:14px}section{margin-top:20px}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.card,.detail,.interview{background:white;border:1px solid #dce5e4;border-radius:12px}
.card{padding:12px 15px}.card-title{display:flex;align-items:baseline;justify-content:space-between;gap:8px}.card-title strong{white-space:nowrap}
meter{display:block;width:100%;height:12px;margin:5px 0 7px;accent-color:#267666}meter::-webkit-meter-optimum-value{background:#267666}
summary{cursor:pointer;font-weight:650;color:#22675b}summary:focus-visible{outline:2px solid #22675b;outline-offset:3px}
.card summary{font-size:12px;margin-top:5px}.gap{margin-top:9px;color:#704313;font-size:13px}
.interview{padding:12px 16px}.question{border-left:3px solid #c29148;padding-left:10px;margin:6px 0 10px}.question h3{color:#704313}
.source{font-size:12px;color:#496361}
.observations{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.more,.more .observations{margin-top:10px}
.observation{padding:14px 16px;background:#fff;border:1px solid #dce5e4;border-left:4px solid #267666;border-radius:10px;break-inside:avoid}
.observation h3{font-size:18px;color:#173d3d;margin-bottom:5px}.attention{color:#704313;background:#fff5dc;padding:5px 8px;margin-top:6px;border-radius:5px;font-size:13px}
@media(max-width:680px){.observations{grid-template-columns:1fr}}
.detail{padding:9px 13px;margin-bottom:6px}.detail p{margin-top:5px}
@media(max-width:680px){main{padding:15px 12px}.hero{padding:16px;gap:12px;align-items:flex-start}.hero h1{font-size:24px}.score{min-width:95px}.score strong{font-size:26px}.cards{grid-template-columns:1fr}}
@media print{body{background:white;font-size:11px}main{padding:0}.hero{print-color-adjust:exact}.overview{break-after:page}.card,.detail,.question{break-inside:avoid}.card details{display:none}.detail::details-content{content-visibility:visible}}
</style><main>
""" + hero + "".join(body) + "</main></html>"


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
    level, _ = match_level(analysis.fit_score)
    doc.add_heading(_xml_text(candidate.name or candidate.file_name), 1)
    doc.add_paragraph(_xml_text(" · ".join(part for part in (role, theme, f"{analysis.fit_score} / 100", level) if part)))
    required = _required_review(analysis)
    if required:
        doc.add_paragraph(_xml_text(required))
    doc.add_heading("综合画像", 1)
    doc.add_paragraph(_xml_text(_lead(analysis.report.summary)))
    for i, (dimension, row) in enumerate(_priority_cards(analysis), 1):
        doc.add_heading(_xml_text(f"{i}. {dimension.label}　{row.score} / {dimension.max_points}"), 2)
        doc.add_paragraph(_xml_text(_card_text(dimension, row)))
    gap = _gap_line(analysis)
    if gap:
        doc.add_paragraph(_xml_text(f"待核实：{gap}"))
    doc.add_heading("面试先问", 1)
    for question in _priority_questions(analysis):
        doc.add_paragraph(_xml_text(question.question))
    doc.add_page_break()
    for heading, items in sections(candidate):
        doc.add_heading(heading, 1)
        if not items:
            doc.add_paragraph("暂无可展示内容。")
        for label, paragraphs in items:
            doc.add_heading(_xml_text(label), 2)
            for paragraph in paragraphs:
                if paragraph:
                    doc.add_paragraph(_xml_text(paragraph))
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def _xml_text(text: str) -> str:
    return "".join(c for c in text if c in "\t\n\r" or " " <= c <= "\ud7ff" or "\ue000" <= c <= "\ufffd" or ord(c) >= 0x10000)
