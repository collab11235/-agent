"""Deterministic reads of the batches attached to an authenticated Feishu context."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from feishu_bot import cards
from feishu_bot.resume_api import BackendError
from server.storage import job_drafts


_SHANGHAI = ZoneInfo("Asia/Shanghai")
_FILTERS = ("scope", "job", "date_from", "date_to", "follow_up_status", "match_status",
            "min_score", "max_score", "sort", "limit", "case_id")
_FOLLOW_UP = {"awaiting_interview": "待面试", "interviewed": "已面试", "reviewed": "已审核"}
_TASK_STATUS = {"queued": "排队中", "running": "分析中", "processing": "分析中", "done": "已完成",
                "failed": "异常待处理", "interrupted": "待重排"}
_DRAFT_STATUS = {"review": "待审岗位", "failed": "岗位解析失败", "parsing": "岗位解析中"}


def _input_error(message):
    from feishu_bot.conversation import UserMessage

    return UserMessage(message)


def _filters(event, ctx, arguments):
    previous = ctx.get("dialogue", {}).get("filters") or {}
    filters = {key: previous[key] for key in _FILTERS if key in previous} if arguments.get("inherit_filters") else {}
    for key in _FILTERS:
        if key in arguments:
            if arguments[key] is None:
                filters.pop(key, None)
            else:
                filters[key] = arguments[key]
    if not arguments.get("case_id") and (arguments.get("scope") or _reference(event).get("case_id")):
        filters.pop("case_id", None)
    if arguments.get("case_id") is not None:
        filters["scope"] = "current"
    for key in ("date_from", "date_to"):
        if key in filters:
            try:
                value = filters[key]
                parsed = (value if type(value) is date else date.fromisoformat(value)).isoformat()
                if isinstance(value, str) and parsed != value:
                    raise ValueError
                filters[key] = parsed
            except (TypeError, ValueError):
                raise _input_error("日期请用 YYYY-MM-DD 格式。") from None
    if filters.get("date_from") and filters.get("date_to") and filters["date_from"] > filters["date_to"]:
        raise _input_error("开始日期不能晚于结束日期。")
    if filters.get("min_score", 0) > filters.get("max_score", 100):
        raise _input_error("最低分不能高于最高分。")
    return filters


def _reference(event):
    reference = event.get("reply_context") or {}
    if event.get("target_message_id") and not reference:
        raise _input_error("没能定位被回复的工作台卡片，请直接说岗位名或重新查询候选人。")
    return reference


def _case_items(event, ctx, filters, *, default_scope="current", pinned=None):
    cases = ctx.get("cases", {})
    reply_case = _reference(event).get("case_id")
    requested = filters.get("case_id")
    if any(key not in cases for key in (reply_case, requested) if key):
        raise _input_error("当前会话中找不到这个任务，请从自己的岗位或候选人列表选择。")
    if requested and reply_case and requested != reply_case:
        raise _input_error("指定任务与被回复的卡片不同，请单独发送查询。")
    explicit = reply_case or requested
    if explicit:
        return [(explicit, cases[explicit])]
    if pinned and filters.get("scope") != "current":
        return [(key, case) for key, case in cases.items()
                if any(task.get("id") == pinned.get("batch_id") for task in case.get("tasks", []))]
    scope = filters.get("scope") or default_scope
    if scope == "mine":
        return list(cases.items())
    key = ctx.get("active")
    return [(key, cases[key])] if key in cases else []


def _named(items, query, label):
    if not query:
        return items
    target = query.strip().casefold()
    exact = [item for item in items if label(item).casefold() == target]
    return exact or [item for item in items if target in label(item).casefold()]


def _timestamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _dated(instant, filters):
    lower, upper = filters.get("date_from"), filters.get("date_to")
    if not (lower or upper):
        return True
    if instant is None:
        return False
    local_date = instant.astimezone(_SHANGHAI).date().isoformat()
    return (not lower or local_date >= lower) and (not upper or local_date <= upper)


def _batch_rows(conversation, ctx, case_items, filters, *, batch_ids=None):
    from feishu_bot.conversation import update_aliases

    known_archives = set(ctx.get("dialogue", {}).get("known_archives", []))
    rows, missing = [], 0
    matched_cases = _named(case_items, filters.get("job"), lambda item: item[1].get("job") or "")
    for case_id, case in matched_cases:
        visible = []
        aliases = dict(case.get("aliases") or {})
        for task in case.get("tasks", []):
            batch_id = task["id"]
            if task["status"] != "done" and batch_id not in known_archives:
                continue
            if batch_ids is not None and batch_id not in batch_ids:
                continue
            try:
                batch = conversation.api.history(batch_id)
            except BackendError as error:
                if error.status != 404:
                    raise
                missing += 1
                continue

            candidates = batch.get("candidates") or []
            follow_up = batch.get("candidate_follow_up") or {}
            reviews = batch.get("interview_reviews") or {}
            replacement = task.get("replacement_alias")
            update_aliases({"aliases": aliases}, candidates, replacement)
            if replacement and candidates:
                visible = [row for row in visible if row["alias"] != replacement]
            timestamp = _timestamp(batch.get("created_at") or task.get("created_at"))
            for candidate in candidates:
                candidate_id = str(candidate["candidate_id"])
                record = reviews.get(candidate_id) or {}
                visible.append({**candidate, "candidate_id": candidate_id, "batch_id": batch_id, "case_id": case_id,
                                "alias": aliases[candidate_id], "job": case.get("job") or task["job"],
                                "archived_at": timestamp, "follow_up_status": follow_up.get(candidate_id, "awaiting_interview"),
                                "review": record, "review_pending": bool(record.get("draft") or
                                    candidate_id in case.get("dirty_reviews", []))})
        rows.extend(visible)
    return rows, missing


def _filtered_rows(rows, filters):
    def matches(row):
        outcome = cards.outcome(row)
        score = outcome.get("current_score")
        return (_dated(row["archived_at"], filters)
                and ("follow_up_status" not in filters or row["follow_up_status"] == filters["follow_up_status"])
                and ("match_status" not in filters or outcome.get("status") == filters["match_status"])
                and ("min_score" not in filters or (score is not None and score >= filters["min_score"]))
                and ("max_score" not in filters or (score is not None and score <= filters["max_score"])))

    return [row for row in rows if matches(row)]


def _targeted_rows(rows, target):
    target = target.casefold()
    exact = [row for row in rows if target in {row["alias"].casefold(), (row.get("name") or "").casefold()}]
    return exact or [row for row in rows if target in (row.get("name") or "").casefold()]


def _sorted_rows(rows, sort):
    newest = lambda row: row["archived_at"] or datetime.min.replace(tzinfo=timezone.utc)
    if sort in {"newest", "oldest"}:
        dated = [row for row in rows if row["archived_at"] is not None]
        undated = [row for row in rows if row["archived_at"] is None]
        return sorted(dated, key=newest, reverse=sort == "newest") + undated
    ordered = sorted(rows, key=newest, reverse=True)

    def score_rank(row):
        score = cards.outcome(row).get("current_score")
        return score is None, (score or 0) * (1 if sort == "score_asc" else -1)

    return sorted(ordered, key=score_rank)


def _candidate_ref(row):
    return {field: row[field] for field in ("batch_id", "candidate_id", "alias")}


def _remember_case(ctx, case_id):
    dialogue = ctx.setdefault("dialogue", {})
    if case_id:
        dialogue["last_query_case_id"] = case_id
    else:
        dialogue.pop("last_query_case_id", None)


def _remember_list(ctx, filters, rows, visible, case_id):
    _remember_case(ctx, case_id)
    dialogue = ctx["dialogue"]
    dialogue["filters"] = filters
    dialogue["candidate_ids"] = [_candidate_ref(row) for row in visible]
    if len(rows) == 1:
        dialogue["candidate"] = _candidate_ref(rows[0])
    else:
        dialogue.pop("candidate", None)


def _card_reply(event, payload, case_id, *, row=None, visible=None):
    if payload["kind"] != "card":
        return payload
    reference = {"tenant_key": event["tenant_key"], "open_id": event["open_id"], "case_id": case_id,
                 "candidate": row["alias"] if row else None}
    if row:
        reference.update(batch_id=row["batch_id"], candidate_id=row["candidate_id"])
    if visible is not None:
        reference["candidate_ids"] = [_candidate_ref(item) for item in visible]
    return {**payload, "reference": reference}


def _case_id(case_items, rows=()):
    ids = {row["case_id"] for row in rows} or {case_id for case_id, _ in case_items}
    return next(iter(ids)) if len(ids) == 1 else None


def _search(conversation, event, ctx, arguments, filters):
    from feishu_bot.conversation import show

    default_scope = "mine" if any(key in filters for key in ("job", "date_from", "date_to")) else "current"
    scope = filters.get("scope") or default_scope
    cases = _case_items(event, ctx, filters, default_scope=default_scope)
    if not cases and scope == "current":
        raise _input_error("当前没有可查询的任务，请先选择岗位，也可查询自己的历史批次。")
    rows, missing = _batch_rows(conversation, ctx, cases, filters)
    rows = _filtered_rows(rows, filters)
    if arguments.get("candidate"):
        rows = _targeted_rows(rows, arguments["candidate"])
    rows = _sorted_rows(rows, filters.get("sort"))
    visible = rows[:filters.get("limit", 6)]
    case_id = _case_id(cases, rows)
    remembered = {**filters, "scope": scope}
    if len(cases) == 1 and (_reference(event).get("case_id") or scope == "current"):
        remembered.update(case_id=cases[0][0], scope="current")
    _remember_list(ctx, remembered, rows, visible, case_id)
    lines = [f"找到 {len(rows)} 位候选人。" if len(visible) == len(rows) else
             f"找到 {len(rows)} 位候选人，本次显示前 {len(visible)} 位。"]
    if missing:
        lines.append(f"有 {missing} 个批次已删除或不可查看，统计仅包含可读批次。")
    for index, row in enumerate(visible, 1):
        job = cards.plain(row["job"], 40, bounded=True)
        status = _FOLLOW_UP.get(row["follow_up_status"], "跟进状态未知")
        lines.append(f"{index}. {job} · {status}\n" + cards.candidate_line(row, completion_limits=(42, 85)))
    return _card_reply(event, show(cards.card("候选人查询", lines)), case_id,
                       row=rows[0] if len(rows) == 1 else None, visible=visible)


def _pinned_candidate(event, ctx, arguments):
    reply = _reference(event)
    dialogue = ctx.get("dialogue", {})
    ordinal = arguments.get("ordinal")
    target = arguments.get("candidate")
    if ordinal is not None:
        visible = reply.get("candidate_ids", []) if reply else dialogue.get("candidate_ids", [])
        if not 1 <= ordinal <= len(visible):
            raise _input_error("该序号不在可定位的候选人列表里，请重新查询或说候选人姓名。")
        return visible[ordinal - 1], target
    if not target and reply.get("candidate_id") and reply.get("batch_id"):
        return reply, None
    if not target and reply.get("candidate"):
        return None, reply["candidate"]
    if not target and not reply and not any(arguments.get(key) is not None for key in _FILTERS):
        if "candidate_ids" in dialogue and not dialogue.get("candidate"):
            raise _input_error("请先说候选人的姓名、代号或序号。")
        return dialogue.get("candidate"), None
    return None, target


def resolve_candidate(conversation, event, ctx, arguments):
    """Resolve an authorized case and its exact row from a name, alias, or remembered ordinal."""
    pinned, target = _pinned_candidate(event, ctx, arguments)
    filters = _filters(event, ctx, arguments)
    reply = _reference(event)
    referenced = [pinned] if pinned else reply.get("candidate_ids") if not reply.get("case_id") else None
    default_scope = "mine" if referenced is not None or any(key in filters for key in ("job", "date_from", "date_to")) else "current"
    cases = _case_items(event, ctx, filters, default_scope=default_scope, pinned=pinned)
    pairs = {(entry["batch_id"], entry["candidate_id"]) for entry in referenced} if referenced is not None else None
    batch_ids = {batch_id for batch_id, _ in pairs} if pairs is not None else None
    rows, _ = _batch_rows(conversation, ctx, cases, filters, batch_ids=batch_ids)
    if pairs is not None:
        rows = [row for row in rows if (row["batch_id"], row["candidate_id"]) in pairs]
    rows = _filtered_rows(rows, filters)
    if target:
        rows = _targeted_rows(rows, target)
    if len(rows) > 1 and target:
        rows = _sorted_rows(rows, filters.get("sort"))
        visible = rows[:6]
        _remember_list(ctx, filters, rows, visible, _case_id(cases, rows))
        options = "、".join(f"{index}. {row['job'][:40]}的 {row['alias']}（{(row.get('name') or row['file_name'])[:40]}）"
                           for index, row in enumerate(visible, 1))
        raise _input_error(f"有 {len(rows)} 位同名或代号相同的候选人。请说序号或同时说岗位和代号。{options}")
    if len(rows) != 1:
        raise _input_error("无法唯一定位候选人，请先查候选人列表，再说姓名、代号或序号。")
    row = rows[0]
    return ctx["cases"][row["case_id"]], row


def _details(conversation, event, ctx, arguments):
    from feishu_bot.conversation import show

    case, row = resolve_candidate(conversation, event, ctx, arguments)
    dialogue = ctx.setdefault("dialogue", {})
    question = arguments.get("question")
    if question:
        # The existing question pipeline stores turns by candidate ID within a case.
        # Give it only the turns for this exact pair, including across replacement batches.
        candidate_id = row["candidate_id"]
        prior = dialogue.get("report_thread") or {}
        ref = _candidate_ref(row)
        turns = prior.get("turns", []) if prior.get("candidate") == ref else []
        view = {**case, "recent": {candidate_id: turns}}
        payload = conversation.follow_up(view, row, question)
        dialogue["report_thread"] = {"candidate": ref, "turns": view["recent"][candidate_id]}
    else:
        payload = show(cards.card(f"推荐理由 · {row['alias']}", [
            cards.plain(row["job"]), cards.candidate_line(row), *cards.evidence_lines(row),
        ]))
    _remember_case(ctx, row["case_id"])
    dialogue["candidate"] = _candidate_ref(row)
    return _card_reply(event, payload, row["case_id"], row=row)


def _drafts(event, cases):
    from feishu_bot.conversation import owner

    ids = {case["draft_id"] for _, case in cases if case.get("draft_id")}
    if not ids:
        return {}
    draft_owner = owner(event)
    drafts = {str(draft["id"]): draft for draft in job_drafts.list_drafts(draft_owner, limit=max(20, len(ids)))
              if str(draft["id"]) in ids}
    for draft_id in ids - drafts.keys():
        if draft := job_drafts.get_draft(draft_owner, draft_id):
            drafts[draft_id] = draft
    return drafts


def _job_name(case, drafts):
    draft = drafts.get(case.get("draft_id")) or {}
    structured = ((draft.get("parsed") or {}).get("structured") or {})
    return case.get("job") or structured.get("role_title") or "未命名岗位"


def _case_timestamp(conversation, case):
    task = (case.get("tasks") or [None])[-1]
    if task:
        if task["status"] == "done":
            try:
                batch = conversation.api.history(task["id"])
            except BackendError as error:
                if error.status != 404:
                    raise
            else:
                if batch.get("created_at"):
                    return _timestamp(batch["created_at"])
        if task.get("created_at"):
            return _timestamp(task["created_at"])
    return _timestamp(case.get("created_at"))


def _filtered_cases(conversation, cases, filters, drafts):
    matched = _named(cases, filters.get("job"), lambda item: _job_name(item[1], drafts))
    if filters.get("date_from") or filters.get("date_to"):
        matched = [item for item in matched if _dated(_case_timestamp(conversation, item[1]) or
                   _timestamp((drafts.get(item[1].get("draft_id")) or {}).get("created_at")), filters)]
    return matched


def _pending(conversation, event, ctx, filters):
    from feishu_bot.conversation import show, text

    cases = _case_items(event, ctx, filters, default_scope="mine")
    drafts = _drafts(event, cases)
    cases = _filtered_cases(conversation, cases, filters, drafts)
    pending = []
    for case_id, case in reversed(cases):
        draft = drafts.get(case.get("draft_id")) or {}
        tasks = case.get("tasks") or []
        state = _DRAFT_STATUS.get(draft.get("status"))
        if not state and tasks and tasks[-1]["status"] != "done":
            state = _TASK_STATUS.get(tasks[-1]["status"], "分析中")
        if not state and (case.get("previews") or case.get("dirty_reviews")):
            state = "面试记录待处理"
        if not state and (case.get("files") or not tasks):
            state = "收集简历" if case.get("job") else "待选择岗位"
        if state:
            pending.append((case_id, case, state))
    if not pending:
        return text("符合当前查询范围的待处理任务为 0 个。")
    lines = [f"有 {len(pending)} 个待处理任务。"]
    actions = []
    for index, (case_id, case, state) in enumerate(pending[:min(filters.get("limit", 8), 8)], 1):
        lines.append(f"{index}. {cards.plain(_job_name(case, drafts))} · {state} · 待提交 {len(case.get('files', []))} 份")
        actions.append(cards.button(f"继续任务 {index}", "resume_case", case_id=case_id))
    case_id = pending[0][0] if len(pending) == 1 else None
    _remember_case(ctx, case_id)
    return _card_reply(event, show(cards.card("我的待处理", lines, actions)), case_id)


def _jobs(conversation, event, ctx, filters):
    from feishu_bot.conversation import show, text

    if not any(key in filters for key in ("scope", "case_id", "date_from", "date_to")) and not _reference(event).get("case_id"):
        if not filters.get("job") and not filters.get("limit"):
            return _card_reply(event, conversation.jobs(), None)
        names = [job["name"] for job in conversation.api.jobs()]
        title = "已保存岗位"
    else:
        cases = _case_items(event, ctx, filters, default_scope="mine")
        drafts = _drafts(event, cases)
        cases = _filtered_cases(conversation, cases, filters, drafts)
        names = list(dict.fromkeys(_job_name(case, drafts) for _, case in cases if _job_name(case, drafts) != "未命名岗位"))
        title = "我的岗位"
    names = _named(names, filters.get("job"), lambda name: name)
    if not names:
        return text("符合条件的岗位为 0 个。")
    lines = [f"找到 {len(names)} 个岗位。", *(cards.plain(name) for name in names[:filters.get("limit", 12)])]
    return _card_reply(event, show(cards.card(title, lines)), None)


def _progress(conversation, event, ctx, filters):
    from feishu_bot.conversation import show, text

    default_scope = "mine" if any(key in filters for key in ("job", "date_from", "date_to")) else "current"
    cases = _case_items(event, ctx, filters, default_scope=default_scope)
    drafts = _drafts(event, cases)
    cases = _filtered_cases(conversation, cases, filters, drafts)
    if not cases:
        return {**text("当前查询范围内没有任务。"), "_task_completed": False}
    statuses = []
    known_archives = []
    for case_id, case in reversed(cases):
        task = (case.get("tasks") or [None])[-1]
        if task:
            try:
                snapshot = conversation.api.results(task["id"])
            except BackendError as error:
                if error.status != 404:
                    raise
                state, snapshot = "批次已删除或不可查看", None
            else:
                state = snapshot.get("queue_status") or snapshot.get("status") or task["status"]
                state = _TASK_STATUS.get(state, "分析中")
        else:
            draft = drafts.get(case.get("draft_id")) or {}
            state, snapshot = _DRAFT_STATUS.get(draft.get("status"), "等待提交简历"), None
        completed = bool(snapshot and (task["status"] == "done" or
                         (snapshot.get("status") == "done" and snapshot.get("history_saved"))))
        if completed and task["status"] != "done":
            known_archives.append(task["id"])
        statuses.append((case_id, case, task, snapshot, state, completed))

    case_id = _case_id(cases)
    _remember_case(ctx, case_id)
    ctx["dialogue"]["known_archives"] = known_archives
    if len(statuses) == 1 and statuses[0][3] is not None:
        _, _, task, snapshot, state, _ = statuses[0]
        payload = show(cards.progress(task, snapshot, error=state in {"异常待处理", "待重排"}))
    else:
        lines = []
        for _, case, task, snapshot, state, _ in statuses[:filters.get("limit", 8)]:
            title = cards.plain(_job_name(case, drafts))
            if snapshot:
                count = sum(snapshot.get(key, 0) or 0 for key in ("completed", "failed", "filtered"))
                state += f" · 已处理 {min(count, task['total'])} / {task['total']} 份"
            else:
                state += f" · 待提交 {len(case.get('files', []))} 份"
            lines.append(f"{title} · {state}")
        payload = show(cards.card("分析进度", lines))
    return {**_card_reply(event, payload, case_id), "_task_completed": all(item[-1] for item in statuses)}


def run_query(conversation, event, ctx, name: str, arguments: dict) -> dict | None:
    """Execute a registered scoped read. Unrecognized names belong to other workflow tools."""
    if name == "candidate_details":
        return _details(conversation, event, ctx, arguments)
    if name not in {"search_candidates", "get_progress", "get_pending", "list_jobs"}:
        return None
    filters = _filters(event, ctx, arguments)
    if name == "search_candidates":
        return _search(conversation, event, ctx, arguments, filters)
    if name == "get_progress":
        return _progress(conversation, event, ctx, filters)
    if name == "get_pending":
        return _pending(conversation, event, ctx, filters)
    return _jobs(conversation, event, ctx, filters)
