"""Render a candidate report directly in the MCP text response."""
import re


def _line(value: str | None, limit: int = 220) -> str:
    value = " ".join((value or "").split())
    if len(value) > limit:
        value = value[:limit - 1] + "…"
    return re.sub(r"([\\`*_{}\[\]<>])", r"\\\1", value)


def report_text(result: dict, ranked: list[dict]) -> str:
    counts = f"已完成 {result['completed']} / {result['total']} 份，失败 {result['failed']} 份。"
    if result["status"] != "done":
        stages = {"queued": "排队", "parsing": "解析文件", "initial_screen": "初筛",
                  "extracting": "提取信息", "screening": "核对条件", "evaluating": "评分与生成报告",
                  "done": "完成", "error": "失败", "filtered": "初筛结束", "skipped": "跳过", "review": "待复核"}
        progress = [f"- {_line(row['file_name'])}：{stages.get(row['stage'], '处理中')}"
                    for row in result.get("progress", [])]
        return "\n".join(["**简历分析进行中**", counts, *progress])
    title = " · ".join(_line(result.get(key)) for key in ("role_title", "theme") if result.get(key))
    lines = ["**简历分析报告**", title, counts, ""]
    if not ranked:
        lines.append("本次没有生成评分报告。")
    for row in ranked:
        score = row["score"]
        level = "高度匹配" if score >= 80 else "中度匹配" if score >= 60 else "低度匹配"
        lines.extend([f"### {_line(row['name'])} · {score}/100 · {level}", ""])
        analysis = row.get("analysis") or {}
        report = analysis.get("report") or {}
        if report.get("summary"):
            lines.extend([f"**综合画像**：{_line(report['summary'], 420)}", ""])
        rubric = {item["name"]: item for item in analysis.get("rubric", [])}
        for item in analysis.get("dimensions", []):
            meta = rubric.get(item["name"], {})
            maximum = meta.get("max_points", "—")
            lines.append(f"- **{_line(meta.get('label') or item['name'])} {item['score']}/{maximum}**：{_line(item.get('reason'))}")
            if item.get("evidence"):
                lines.append(f"  - 简历依据：{_line(item['evidence'])}")
        questions = report.get("questions") or []
        if questions:
            lines.extend(["", "**面试先问**"])
            for item in questions[:2]:
                lines.append(f"- {_line(item.get('question'))}")
                if item.get("follow_up"):
                    lines.append(f"  - 继续追问：{_line(item['follow_up'])}")
        links = f"[打开完整版网页报告]({row['report']})"
        if row.get("download"):
            links += f" · [下载 Word 报告]({row['download']})"
        lines.extend(["", links, ""])
    for row in result.get("results", []):
        if row["stage"] != "done":
            detail = row.get("error") or row.get("screening_reason") or "未产生评分。"
            lines.append(f"- {_line(row['file_name'])}：{_line(detail)}")
    return "\n".join(lines).strip()
