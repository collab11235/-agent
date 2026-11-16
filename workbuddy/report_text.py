"""Render a candidate report directly in the MCP text response."""
import re
from agents.match_summary import MATCH_LABELS

from models.report_presentation import QUESTION_SOURCES, group_questions, question_details, question_follow_ups
from models.schemas import InterviewQuestion

TOPIC_LABELS = {"jd": "岗位缺口", "project": "项目缺口", "theme": "主题缺口", "focus": "面试重点"}


def _line(value: str | None, limit: int = 220) -> str:
    value = " ".join((value or "").split())
    if len(value) > limit:
        value = value[:limit - 1] + "…"
    return re.sub(r"([\\`*_{}\[\]<>])", r"\\\1", value)


def report_text(result: dict, ranked: list[dict]) -> str:
    counts = f"已完成 {result['completed']} / {result['total']} 份，失败 {result['failed']} 份。"
    if result["status"] != "done":
        stages = {"queued": "排队", "parsing": "解析文件",
                  "extracting": "提取信息", "screening": "核对条件", "evaluating": "评分与生成报告",
                  "done": "完成", "error": "失败", "filtered": "已过滤", "skipped": "跳过", "review": "待复核"}
        progress = [f"- {_line(row['file_name'])}：{stages.get(row['stage'], '处理中')}"
                    for row in result.get("progress", [])]
        return "\n".join(["**简历分析进行中**", counts, *progress])
    title = " · ".join(_line(result.get(key)) for key in ("role_title", "theme") if result.get(key))
    lines = ["**简历分析报告**", title, counts, ""]
    if not ranked:
        lines.append("本次没有生成评分报告。")
    for row in ranked:
        score = row["score"]
        match = row.get("match_summary") or (row.get("analysis") or {}).get("match_summary")
        if match:
            rating = f"证据分 {match['evidence_score']}/100 · {MATCH_LABELS[match['verdict']]}"
        elif score is None:
            rating = "评分暂缓 · 必备项待核验"
        else:
            level = "高度匹配" if score >= 80 else "中度匹配" if score >= 60 else "低度匹配"
            rating = f"{score}/100 · {level}"
        lines.extend([f"### {_line(row['name'])} · {rating}", ""])
        analysis = row.get("analysis") or {}
        report = analysis.get("report") or {}
        if match:
            lines.append(_line(match["reason"]))
        for project in report.get("project_matches") or []:
            lines.append(f"- **{_line(project['title'])}**｜{_line(project['relevance'])}")
            if project.get("gap"):
                lines.append(f"  - 项目差距｜{_line(project['gap'])}")
        if report.get("summary"):
            lines.extend(["**候选人亮点与差距**", _line(report["summary"], 420), ""])
        for item in report.get("observations") or []:
            lines.append(f"- **{_line(item['label'])}**｜{_line(item.get('finding'))}")
            if item.get("limit"):
                lines.append(f"  - 待核实｜{_line(item['limit'])}")
        groups = group_questions(
            [InterviewQuestion.model_validate(item) for item in report.get("questions") or []],
            [InterviewQuestion.model_validate(item) for item in analysis.get("common_questions") or []],
        )
        if groups:
            lines.extend(["", "**面试提问与追问**"])
        for group in groups:
            _, first = group[0]
            sources = " · ".join(QUESTION_SOURCES[source] for source in dict.fromkeys(source for source, _ in group))
            lines.append(f"- **{_line(first.target)}**（{sources}）")
            lines.append(f"  - 首问｜{_line(first.question)}")
            for when, prompt in question_follow_ups(group):
                branch = "　".join(_line(value) for value in (when, prompt) if value)
                lines.append(f"  - 追问｜{branch}")
            for item, alternative in question_details(group):
                if alternative:
                    lines.append(f"  - {_line(alternative)}")
                if item.gap:
                    lines.append(f"  - {TOPIC_LABELS.get(item.topic, '缺口')}｜{_line(item.gap)}")
                if item.evidence:
                    lines.append(f"  - 简历原文｜「{_line(item.evidence, len(item.evidence))}」")
                if item.candidate_preparation:
                    lines.append(f"  - 候选人可补充｜{_line(item.candidate_preparation)}")

        labels = {"supported": "有简历证据", "partial": "部分支持", "missing": "未披露", "conflict": "明确冲突"}
        if analysis.get("required_checks"):
            lines.extend(["", "**岗位必备项**"])
        for check in analysis.get("required_checks", []):
            lines.append(f"- **{_line(check['requirement'])}** · {labels.get(check['status'], '待核实')}：{_line(check.get('reason'))}")
        rubric = {item["name"]: item for item in analysis.get("rubric", [])}
        if analysis.get("dimensions"):
            lines.extend(["", "**评分依据**"])
        for item in analysis.get("dimensions", []):
            meta = rubric.get(item["name"], {})
            maximum = meta.get("max_points", "—")
            lines.append(f"- **{_line(meta.get('label') or item['name'])} {item['score']}/{maximum}**：{_line(item.get('reason'))}")
            if item.get("evidence"):
                lines.append(f"  - 简历依据：{_line(item['evidence'])}")
        links = f"[打开完整版网页报告]({row['report']})"
        if row.get("download"):
            links += f" · [下载 Word 报告]({row['download']})"
        lines.extend(["", links, ""])
    for row in result.get("results", []):
        if not (row.get("analysis") or {}).get("report"):
            detail = row.get("error") or row.get("screening_reason") or "未产生评分。"
            lines.append(f"- {_line(row['file_name'])}：{_line(detail)}")
    return "\n".join(lines).strip()
