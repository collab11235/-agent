"""Render the small set of cards used by the recruiting conversation."""
from __future__ import annotations

LABELS = {
    "advance": "优先面试", "priority_review": "待核验", "backup": "备选",
    "filtered": "岗位不匹配", "other": "处理异常或跳过", "information_needed": "待补资料",
}
STAGES = {
    "queued": "排队", "parsing": "解析", "initial_screen": "初筛",
    "extracting": "提取信息", "screening": "核对条件", "evaluating": "评分",
    "review": "待核验", "done": "已分析", "filtered": "已筛出", "skipped": "已跳过", "error": "失败",
}
ACTIVE = {"queued", "parsing", "initial_screen", "extracting", "screening", "evaluating"}
_MARKDOWN_ESCAPES = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;",
                                  **{char: "\\" + char for char in "\\`*_[]~"}})


def plain(value: object, length: int = 180, *, bounded: bool = False) -> str:
    normalized = " ".join(str(value or "").split())[:length]
    escaped = normalized.translate(_MARKDOWN_ESCAPES)
    if bounded and len(escaped) > length:
        # Shorten the source so an HTML entity or Markdown escape is never cut in half.
        for end in range(len(normalized) - 1, -1, -1):
            prefix = normalized[:end].translate(_MARKDOWN_ESCAPES)
            if len(prefix) < length:
                return prefix + "…"
    return escaped


def button(label: str, operation: str, **values) -> dict:
    return {"tag": "button", "text": {"tag": "plain_text", "content": label}, "type": "default",
            "value": {"op": operation, **values}}


def link(label: str, url: str) -> dict:
    return {"tag": "button", "text": {"tag": "plain_text", "content": label},
            "type": "primary", "url": url}


def card(title: str, lines: list[str], actions: list[dict] | None = None, *, color: str = "blue") -> dict:
    elements = [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)[:7500]}}]
    for start in range(0, len(actions or []), 3):
        elements.append({"tag": "action", "actions": actions[start:start + 3]})
    return {"config": {"wide_screen_mode": True, "update_multi": True},
            "header": {"template": color, "title": {"tag": "plain_text", "content": title[:90]}},
            "elements": elements}


def job_draft(draft: dict, url: str) -> dict:
    parsed = draft.get("parsed") or {}
    structured = parsed.get("structured") or {}
    role = str(structured.get("role_title") or "新岗位")[:60]
    conflicts = structured.get("conflicts") or []
    lines = ["核对岗位要求、原文和评分表后保存。"]
    if conflicts:
        lines.append(f"有 {len(conflicts)} 项冲突需要选择。")
    if parsed.get("summary"):
        lines.append(plain(parsed["summary"], 360))
    return card(f"岗位解析完成 · {role}", lines, [
        link("打开岗位审核", url), button("稍后审查", "later", draft_id=str(draft["id"])),
    ])


def progress(task: dict, snapshot: dict, *, error=False) -> dict:
    progress_rows = snapshot.get("progress") or []
    done = sum(row.get("stage") not in ACTIVE for row in progress_rows)
    count = max(done, (snapshot.get("completed") or 0) + (snapshot.get("failed") or 0)
                + (snapshot.get("filtered") or 0))
    stage_text = {"queued": "排队中", "running": "分析中", "interrupted": "已中断",
                  "failed": "任务失败", "done": "已完成"}
    state = snapshot.get("queue_status") or snapshot.get("status") or "queued"
    total = snapshot.get("total") or task["total"]
    lines = [f"已处理 {min(count, total)} / {total} 份 · {stage_text.get(state, '分析中')}"]
    lines.extend(f"{plain(row.get('file_name'), 60)} · {STAGES.get(row.get('stage'), '处理中')}"
                 for row in progress_rows[:5])
    actions = [button("重新排队", "retry_task", task_id=task["id"])] if error else []
    return card(f"简历分析 · {task['job']}", lines, actions, color="orange" if error else "blue")


def outcome(row: dict) -> dict:
    return row.get("outcome") or {}


def ranked(rows: list[dict], *, final=False, focus: str = "") -> list[dict]:
    def evidence_for_focus(row):
        if not focus:
            return 0
        accepted = set((row.get("outcome") or {}).get("accepted_dimensions") or [])
        dims = (row.get("analysis") or {}).get("dimensions") or []
        return int(any(focus in str(item.get("name", "")) or focus in str(item.get("evidence", ""))
                       for item in dims if item.get("evidence_status") != "unverified" and item.get("evidence"))
                   or focus in accepted)

    active = list(row for row in rows if row.get("analysis") and row.get("stage") not in {"error", "skipped", "filtered"}
                  and outcome(row).get("status") in {"advance", "backup"}
                  and ((row.get("analysis") or {}).get("match_summary") or {}).get("verdict") != "gate_conflict"
                  and (final or ((row.get("analysis") or {}).get("match_summary") or {}).get("verdict") != "needs_review")
                  and outcome(row).get("current_score") is not None
                  and not any(item.get("hard_gate") and item.get("status") != "supported"
                              for item in (row.get("analysis") or {}).get("required_checks") or []))
    if final:
        active = [row for row in active if outcome(row).get("confirmed_at") and not row.get("review_pending")]
    return sorted(active, key=lambda row: (-evidence_for_focus(row), -outcome(row)["current_score"],
                                            row.get("alias", "")))


def candidate_line(row: dict, *, completion_limits: tuple[int, int] | None = None) -> str:
    info = outcome(row)
    points = info.get("match_points") or []
    label = LABELS.get(info.get("status"), "待核验")
    score = info.get("current_score")
    score_text = f" · {score} 分" if score is not None else ""
    note = points[0].get("title", "") + "：" + points[0].get("detail", "") if points else info.get("reason", "")
    name = row.get("name") or row.get("file_name")
    if completion_limits:
        name_length, reason_length = completion_limits
        name = plain(name, name_length, bounded=True)
        note = plain(note or "暂无已记录的匹配理由。", reason_length, bounded=True)
        score_text = score_text or " · 评分未生成"
    else:
        name = plain(name, 65)
        note = plain(note, 150)
    return f"**{plain(row['alias'])}｜{name}** · {label}{score_text}\n{note}"


def completion(case: dict, rows: list[dict], result: dict, *, upload_skipped: int = 0) -> dict:
    preferred = ranked(rows)[:min(3, case.get("interview_count", 3))]
    counts = sum(row.get("stage") == "error" for row in rows)
    reviewed = sum(row.get("stage") == "review" or outcome(row).get("status") in
                   {"priority_review", "information_needed"} for row in rows)
    skipped = upload_skipped + sum(row.get("stage") == "skipped" for row in rows)
    total = (result.get("total") or len(rows)) + upload_skipped
    lines = [f"已处理 {len(rows) + upload_skipped} / {total} 份 · 待核验 {reviewed} · 失败 {counts} · 跳过 {skipped}",
             f"招聘 {case.get('hire_count', 1)} 人 · 计划面试 {case.get('interview_count', 3)} 人"]
    if not preferred:
        lines.append("这批暂时没有证据充分的推荐人选。可查看全部结果和待核验项。")
    preferred_aliases = {row["alias"] for row in preferred}
    ordered = preferred + [row for row in rows if row["alias"] not in preferred_aliases]
    # Keep every row within one card even for batches of 60 and escaped characters.
    limits = (65, 150) if len(ordered) <= 25 else (22, 60)
    lines.extend(candidate_line(row, completion_limits=limits) for row in ordered)
    actions = [button("全部结果", "list", case_id=case["id"]),
               button("比较候选人", "compare", case_id=case["id"])]
    if preferred:
        actions.append(button("生成面试提纲", "plan", case_id=case["id"], candidate=preferred[0]["alias"]))
    if counts:
        actions.append(button("查看失败件", "failures", case_id=case["id"]))
    return card(f"分析完成 · {case['job']}", lines, actions, color="green")


def evidence_lines(row: dict, focus: str = "") -> list[str]:
    info = outcome(row)
    lines = []
    dims = (row.get("analysis") or {}).get("dimensions") or []
    rubric = {item["name"]: item.get("label") or item["name"]
              for item in (row.get("analysis") or {}).get("rubric") or []}
    dims = sorted(dims, key=lambda item: (
        bool(focus and focus in (str(item.get("evidence") or "")
                                + str(rubric.get(item.get("name"), "")))), int(item.get("score") or 0),
    ), reverse=True)
    for item in dims:
        evidence = item.get("evidence")
        if not evidence or item.get("evidence_status") == "unverified":
            continue
        location = item.get("location") or {}
        source = f"第 {location['page']} 页" if location.get("page") else location.get("label") or "简历"
        lines.append(f"{plain(rubric.get(item.get('name'), item.get('name')), 60)} · {plain(source, 60)}："
                     f"「{plain(evidence, 180)}」")
        if len(lines) >= 2:
            break
    missing = [item for item in (row.get("analysis") or {}).get("required_checks") or []
               if item.get("status") != "supported"]
    if missing:
        lines.append("待核验：" + "、".join(plain(item.get("requirement"), 70) for item in missing[:3]))
    if not lines:
        lines.append(plain(info.get("reason") or "当前报告没有可定位的证据。"))
    return lines


def interview_plan(case: dict, row: dict) -> dict:
    analysis = row.get("analysis") or {}
    report = analysis.get("report") or {}
    lines = ["**通用题 · 10 分钟**"]
    common = analysis.get("common_questions") or []
    lines.extend([f"{index}. {plain(q['question'], 260)}" for index, q in enumerate(common[:2], 1)]
                 or ["讲一个和岗位核心职责相关的项目，你负责了哪些环节？"])
    lines.append("**个人问题 · 15 分钟**")
    questions = report.get("questions") or []
    for index, question in enumerate(questions[:3], 1):
        lines.append(f"{index}. {plain(question['question'], 260)}")
        if question.get("evidence"):
            location = question.get("location") or {}
            source = f"第 {location['page']} 页" if location.get("page") else location.get("label") or "简历"
            lines.append(f"来源 · {plain(source, 60)}：{plain(question['evidence'], 150)}")
        follow_up = (question.get("follow_ups") or [{}])[0].get("question") or question.get("follow_up")
        if follow_up:
            lines.append("追问：" + plain(follow_up, 200))
    if not questions:
        lines.append("请选一个最贴近岗位的项目，讲清本人负责部分和实际结果。")
    lines.append("**候选人反问 · 5 分钟**")
    return card(f"面试提纲 · {row['alias']}", lines, [
        button("上传面试记录", "transcript", case_id=case["id"], candidate=row["alias"]),
        button("查看候选人", "detail", case_id=case["id"], candidate=row["alias"]),
    ])


def interview_preview(case: dict, row: dict, preview: dict, *, supplemental=False) -> dict:
    turns = preview.get("exchanges") or []
    lines = [f"整理出 {len(turns)} 组问答，{len(preview.get('unresolved') or [])} 个未识别或超限片段。"]
    if preview.get("warning"):
        lines.append(plain(preview["warning"], 250))
    for number, exchange in enumerate(turns[:5], 1):
        lines.append(f"**{number}. {plain(exchange.get('question'), 150)}**")
        lines.append(f"答：{plain(exchange.get('answer'), 170) or '未记录'}")
    if len(turns) > 5:
        lines.append("发送「查看完整问答」可继续核对其余内容。")
    return card(("复测问答待核对" if supplemental else "面试问答待核对") + f" · {row['alias']}", lines, [
        button("仅复评已核对部分" if preview.get("unresolved") else "确认问答并复评", "generate_review",
               case_id=case["id"], candidate=row["alias"], preview_id=preview["preview_id"],
               confirm_partial=bool(preview.get("unresolved"))),
        button("重新导入", "redo", case_id=case["id"], candidate=row["alias"]),
    ])


def review_draft(case: dict, row: dict, record: dict) -> dict:
    draft = record.get("draft") or {}
    lines = [f"初评 {plain(draft.get('original_score')) or '待核实'} · "
             f"建议复评 {plain(draft.get('proposed_score')) or '待核实'}"]
    lines.extend(f"第 {point['exchange_index']} 题：{plain(point['reason'], 180)}"
                 for point in (draft.get("question_assessments") or [])[:5])
    lines.extend("复测建议：" + plain(text, 200) for text in (draft.get("follow_ups") or [])[:3])
    return card(f"复评草稿 · {row['alias']} · 待审核", lines, [
        button("确认复评", "publish_review", case_id=case["id"], candidate=row["alias"],
               revision=record["revision"]),
        button("补充复测", "supplement", case_id=case["id"], candidate=row["alias"]),
        button("只重做此人", "redo", case_id=case["id"], candidate=row["alias"]),
    ], color="orange")
