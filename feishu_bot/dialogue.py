"""Translate recruiting dialogue into the existing, scoped workflow tools."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from core.logging_config import get_logger
from feishu_bot import cards
from feishu_bot.conversation import UserMessage, show, text
from feishu_bot.conversation_queries import resolve_candidate, run_query
from feishu_bot.language import LanguageDecision
from feishu_bot.resume_api import BackendError
from tools.resume_parser import parse_resume

logger = get_logger(__name__)

READ_TOOLS = {"search_candidates", "candidate_details", "get_progress", "list_jobs", "get_pending"}
CANDIDATE_TOOLS = {"interview_plan", "retry_candidate", "import_interview", "reopen_review", "open_report",
                   "file_original", "file_report", "show_exchanges"}
WRITE_TOOLS = {"start_analysis", "select_job", "parse_job", "retry_task", "retry_candidate", "import_interview",
               "reopen_review", "notify_preference", "await_input", "add_attachment_as_jd", "select_case",
               "retry_jd", "cancel_input", "file_original", "file_report"}
# Retain known shortcuts when the model is unavailable. Free-form text is never sent to a write fallback.
OFFLINE_SHORTCUTS = {"帮助", "/help", "进度", "继续刚才", "待办", "选择岗位", "开始分析", "全部结果", "取消"}


def interpretation_context(ctx, event, default_scope):
    dialogue = ctx.get("dialogue", {})
    cases = ctx.get("cases", {})
    reply = event.get("reply_context") or {}
    important = [ctx.get("active"), reply.get("case_id"), dialogue.get("last_query_case_id")]
    case_ids = list(dict.fromkeys(key for key in [*important, *reversed(cases)] if key in cases))[:8]
    last_query = {key: dialogue[key] for key in ("filters", "candidate_ids", "candidate", "last_query_case_id")
                  if key in dialogue}
    if "candidate_ids" in last_query:
        last_query["candidate_ids"] = last_query["candidate_ids"][:12]
    return {
        "today": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
        "default_scope": default_scope,
        "active_case": ctx.get("active"),
        "reply_case": reply.get("case_id"),
        "reply_candidate": reply.get("candidate"),
        "last_query": last_query,
        "cases": [{"case_id": case_id, "job": cases[case_id].get("job"),
                   "draft_id": cases[case_id].get("draft_id"),
                   "tasks": [{"id": task["id"], "status": task["status"]} for task in cases[case_id]["tasks"][-4:]],
                   "attachments": [file["name"] for file in cases[case_id]["files"][-4:]] if case_id in important else []}
                  for case_id in case_ids],
        "pending_input": ctx.get("intent"),
        "recent": dialogue.get("recent", [])[-6:],
    }


def workflow_case(event, ctx, args, *, match_job=True):
    cases = ctx.get("cases", {})
    replied = (event.get("reply_context") or {}).get("case_id")
    case_id = args.get("case_id") or replied
    if replied and args.get("case_id") and case_id != replied:
        raise UserMessage("你回复的卡片和所指的批次不同。请告诉我这次要处理哪一批。")
    if case_id:
        if case_id not in cases:
            raise UserMessage("没找到该批次。请从你的历史卡片打开，或告诉我岗位名称。")
        return cases[case_id]
    job = args.get("job") if match_job else None
    active = cases.get(ctx.get("active"))
    if job:
        matching = [case for case in cases.values() if job.casefold() in (case.get("job") or "").casefold()]
        if len(matching) == 1:
            return matching[0]
        if not matching:
            raise UserMessage("还没有找到这个岗位的飞书批次。")
        raise UserMessage("这个岗位有多个批次。请回复其中一张卡片，或说要查哪一次。")
    if active:
        return active
    raise UserMessage("当前还没选定岗位。你可以发岗位说明，或告诉我想用哪个已保存岗位。")


def job_name(conversation, name):
    if not name:
        raise UserMessage("你想使用哪个岗位？")
    jobs = [item["name"] for item in conversation.api.jobs()]
    exact = [job for job in jobs if job.casefold() == name.casefold()]
    matches = exact or [job for job in jobs if name.casefold() in job.casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise UserMessage("找到多个岗位，请选一个：" + "、".join(matches[:5]))
    raise UserMessage("还没找到这个已保存岗位。可以发岗位说明，先生成审核草稿。")


def use_attachment_as_jd(conversation, event, ctx, args):
    case = workflow_case(event, ctx, args)
    name = args.get("file_name")
    files = [entry for entry in case["files"] if not name or entry["name"].casefold() == name.casefold()]
    if not files:
        raise UserMessage("没有找到这份暂存附件，请发一下岗位说明文件。")
    if len(files) != 1:
        raise UserMessage("我收到了多份文件。你想把哪一份作为岗位说明？")
    item = files[0]
    with conversation.open_spool(item) as stream:
        result = parse_resume(stream.read(), Path(item["name"]).name)
    if result.error or not result.text.strip():
        raise UserMessage("这份文件没有可读文字。请发可读版本或粘贴岗位说明。")
    ctx["active"] = case["id"]
    reply = conversation.new_jd(event, ctx, result.text.strip())
    case["files"].remove(item)
    return reply


def workflow_action(conversation, event, ctx, name, args, phrase):
    if name == "notify_preference":
        quiet = args.get("quiet")
        if quiet is None:
            raise UserMessage("你想只在完成时看提醒，还是也想看处理中进度？")
        ctx["quiet"] = quiet
        return text("已改为只在完成或异常时提醒。" if quiet else "已恢复处理中进度。")
    if name == "cancel_input":
        ctx.pop("intent", None)
        return text("已结束这轮输入。你可以继续查看原来的岗位和待办。")
    if name == "parse_job":
        return conversation.new_jd(event, ctx, args.get("job_text") or phrase)
    if name == "add_attachment_as_jd":
        return use_attachment_as_jd(conversation, event, ctx, args)
    if name == "select_job":
        return conversation.choose_job(event, ctx, job_name(conversation, args.get("job")))
    if name == "await_input" and args.get("draft_kind") == "jd":
        ctx["intent"] = {"kind": "jd"}
        return text("把岗位说明发给我就行，文字、PDF 和 DOCX 都可以。")

    if name in CANDIDATE_TOOLS or name == "await_input":
        case, row = resolve_candidate(conversation, event, ctx, args)
        ctx["dialogue"]["candidate"] = {key: row[key] for key in ("batch_id", "candidate_id", "alias")}
        if name == "interview_plan":
            return show(cards.interview_plan(case, row))
        if name == "open_report":
            return conversation.open_report(case, row)
        if name in {"file_original", "file_report"}:
            return conversation.file_payload(row, "original" if name == "file_original" else "report")
        if name == "show_exchanges":
            return conversation.show_exchanges(case, row)
        if name == "retry_candidate":
            current = conversation.select_row(case, row["alias"])
            if (current["batch_id"], current["candidate_id"]) != (row["batch_id"], row["candidate_id"]):
                raise UserMessage("这位候选人已有新的记录。请先查询最新结果再重试。")
            return conversation.action({**event, "action": {"op": "retry_file", "case_id": case["id"],
                                                          "candidate": row["alias"]}}, ctx)
        current = conversation.select_row(case, row["alias"])
        if (current["batch_id"], current["candidate_id"]) != (row["batch_id"], row["candidate_id"]):
            raise UserMessage("这位候选人已有新的记录。请先查询最新结果再处理面试记录。")
        ctx["active"] = case["id"]
        mode = "redo" if name == "reopen_review" else args.get("draft_kind") or "interview"
        prepared = conversation.request_transcript(ctx, case, row["alias"], "transcript" if mode == "interview" else mode)
        if name == "import_interview":
            return conversation.import_interview(ctx, case, args.get("question") or phrase, ctx["intent"])
        return prepared

    if name == "start_analysis" and args.get("job"):
        expected = job_name(conversation, args["job"])
        case = workflow_case(event, ctx, args, match_job=False)
        actual = conversation.batch_job(event, case)
        if actual and actual.casefold() != expected.casefold():
            raise UserMessage(f"这些文件目前归在「{actual}」。请先选择「{expected}」对应的批次。")
        if not actual and case.get("draft_id"):
            raise UserMessage("这批简历绑定的岗位尚待审核。请先在工作台确认岗位。")
        case["job"] = expected
    else:
        case = workflow_case(event, ctx, args)
    ctx["active"] = case["id"]
    if name == "collection_wait":
        return text(f"已收 {len(case['files'])} 份待提交简历，继续发文件就行。等你说可以开始再一起分析。")
    if name == "start_analysis":
        if args.get("focus"):
            case["focus"] = args["focus"]
        return conversation.queue_batch(event, ctx, case)
    if name == "select_case":
        return conversation.current(event, ctx)
    if name == "open_review":
        return conversation.open_job(event, case)
    if name == "open_current":
        return conversation.open_current(event, ctx, case)
    if name == "retry_jd":
        return conversation.action({**event, "action": {"op": "retry_jd", "case_id": case["id"],
                                                     "draft_id": case.get("draft_id")}}, ctx)
    if name == "retry_task":
        task = next((task for task in reversed(case["tasks"]) if task["status"] in {"failed", "interrupted"}), None)
        if not task:
            raise UserMessage("这个批次没有需要重排的任务。")
        return conversation.retry_task(ctx, task["id"])
    if name in {"compare_candidates", "compare_final"}:
        for key in ("hire_count", "interview_count", "focus"):
            if args.get(key) is not None:
                case[key] = args[key]
        aliases = None
        if args.get("candidates"):
            aliases = [resolve_candidate(conversation, event, ctx, {"case_id": case["id"], "candidate": candidate})[1]["alias"]
                       for candidate in args["candidates"]]
            case["comparison_candidates"] = aliases
        return conversation.compare(case, final=name == "compare_final", preferred=aliases or case.get("comparison_candidates"))
    raise UserMessage("暂时还不能在对话中完成这个操作。")


def combine(replies):
    if len(replies) == 1:
        return replies[0]
    if any(reply["kind"] == "file" for reply in replies):
        return next(reply for reply in replies if reply["kind"] == "file")
    lines, actions = [], []
    for reply in replies:
        if reply["kind"] == "text":
            lines.append(cards.plain(reply["text"], 900))
            continue
        card = reply["card"]
        lines.append("**" + cards.plain(card["header"]["title"]["content"]) + "**")
        for element in card["elements"]:
            if element.get("tag") == "div":
                lines.append(element["text"]["content"])
            actions.extend(element.get("actions", []))
    result = show(cards.card("为你查到这些", lines, actions))
    if reference := next((reply["reference"] for reply in reversed(replies) if reply.get("reference")), None):
        result["reference"] = reference
    return result


def run_dialogue(conversation, event, ctx, preferences):
    phrase = str(event.get("text") or "").strip()
    if not phrase:
        return conversation.help()
    pending = ctx.get("intent") or {}
    if len(phrase) > 20_000 and pending.get("kind") in {"transcript", "supplement"}:
        case = workflow_case(event, ctx, {"case_id": pending.get("case_id")})
        return conversation.import_interview(ctx, case, phrase, pending)
    if len(phrase) > 20_000:
        raise UserMessage("这段文字较长。请分段发送，或把岗位说明作为 PDF 或 DOCX 上传。")
    try:
        raw = conversation.api.interpret(phrase, interpretation_context(ctx, event, preferences.default_scope))
        decision = LanguageDecision.model_validate(raw)
    except (BackendError, ValidationError):
        if phrase in OFFLINE_SHORTCUTS:
            return conversation.handle_legacy(event, ctx)
        return text("我暂时没能理解这条消息。你可以重说一遍，或直接上传 PDF、DOCX。")

    dialogue = ctx.setdefault("dialogue", {})
    executed = []
    if decision.kind != "tools":
        reply = text(decision.reply)
        description = reply["text"]
    else:
        if sum(call.name in WRITE_TOOLS for call in decision.calls) > 1:
            return text("我听到了多个需要操作的请求。你希望我先处理哪一个？")
        replies, previous_completed, progress_scope = [], False, {}
        for call in decision.calls:
            if call.requires_previous_completed and not previous_completed:
                break
            args = call.arguments.model_dump(mode="json", exclude_unset=True)
            if call.requires_previous_completed and not any(args.get(key) for key in ("case_id", "job", "scope")):
                args.update(progress_scope)
            if (call.name == "search_candidates" and not any(args.get(key) for key in ("scope", "job", "case_id", "inherit_filters"))):
                args["scope"] = preferences.default_scope
            active_before = ctx.get("active")
            if call.name in READ_TOOLS:
                part = run_query(conversation, event, ctx, call.name, args)
            else:
                part = workflow_action(conversation, event, ctx, call.name, args, phrase)
            if call.name == "get_progress":
                ref = part.get("reference") or {}
                progress_scope = {key: args[key] for key in ("case_id", "job", "scope", "date_from", "date_to") if args.get(key)}
                if ref.get("case_id"):
                    progress_scope["case_id"] = ref["case_id"]
            if active_before != ctx.get("active") and call.name in {"start_analysis", "select_job", "select_case", "parse_job", "add_attachment_as_jd"}:
                for key in ("filters", "candidate_ids", "candidate", "last_query_case_id"):
                    dialogue.pop(key, None)
            previous_completed = bool(part.pop("_task_completed", False))
            replies.append(part)
            executed.append(call.name)
        reply = combine(replies) if replies else text("需要先确认这批任务是否已完成。")
        description = reply.get("text") or (reply.get("card") or {}).get("header", {}).get("title", {}).get("content") or "已提交文件回传。"
    logger.info("feishu_dialogue_resolved", message=event.get("message_id"), kind=decision.kind, tools=executed)
    user_text = "已提交岗位或面试原文。" if {"parse_job", "import_interview"}.intersection(executed) else phrase[:500]
    dialogue["recent"] = [*dialogue.get("recent", [])[-4:], {"role": "user", "text": user_text},
                          {"role": "assistant", "text": description[:500]}]
    return reply
