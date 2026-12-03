"""Recruiting conversation shared by text commands and Feishu card actions."""
from __future__ import annotations

import hashlib
import re
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import NAMESPACE_URL, uuid5

from feishu_bot import cards
from feishu_bot.resume_api import BackendError
from server.storage import job_drafts
from tools.ocr_tool import OCR_UNAVAILABLE
from tools.resume_parser import parse_resume


MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_BATCH_BYTES = 200 * 1024 * 1024
MAX_FILES = 60
MAX_TRANSCRIPT_BYTES = 120_000
STAGED_RESUME_SECONDS = 7 * 24 * 3600


class UserMessage(ValueError):
    """An input issue that can be explained to the requester."""


def text(message: str) -> dict:
    return {"kind": "text", "text": message}


def show(card: dict) -> dict:
    return {"kind": "card", "card": card}


def owner(event: dict):
    return job_drafts.DraftOwner(event["tenant_key"], event["chat_id"], event["open_id"])


def event_key(event: dict) -> str:
    key = event.get("event_id") if event.get("kind") == "action" else event.get("message_id")
    return hashlib.sha256("|".join((event["tenant_key"], event["chat_id"], event["open_id"], str(key))).encode()).hexdigest()


def create_case(event, ctx, job=""):
    key = str(uuid5(NAMESPACE_URL, "hopewise-case:" + event_key(event)))
    case = {"id": key, "job": job, "created_at": datetime.now(timezone.utc).isoformat(),
            "hire_count": 1, "interview_count": 3, "files": [], "tasks": [],
            "aliases": {}, "previews": {}, "dirty_reviews": [], "recent": {}}
    ctx.setdefault("cases", {})[key] = case
    ctx["active"] = key
    return case


def active_case(event, ctx, create=False):
    explicit = (event.get("action") or {}).get("case_id") or (event.get("reply_context") or {}).get("case_id")
    key = explicit or ctx.get("active")
    case = ctx.setdefault("cases", {}).get(key)
    if case is None:
        if explicit or not create:
            raise UserMessage("先发送一份 JD，或说「选择岗位」。")
        return create_case(event, ctx)
    ctx["active"] = case["id"]
    return case


def alias(index: int) -> str:
    return chr(65 + index) if index < 26 else f"候选人{index + 1}"


def update_aliases(case, candidates, replacement=None):
    known = case["aliases"]
    for candidate in sorted(candidates, key=lambda x: (x.get("file_name", ""), str(x["candidate_id"]))):
        key = str(candidate["candidate_id"])
        if key not in known:
            used = set(known.values())
            label = next(alias(i) for i in range(len(used) + 1) if alias(i) not in used)
            known[key] = replacement or label


def parse_number(token):
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    result = digits[token] if token in digits else int(token)
    if not 1 <= result <= 60:
        raise UserMessage("人数应在 1 至 60 之间。")
    return result


class Conversation:
    def __init__(self, api, transport, directory: Path, workbench_url: str, save_pending=None, dialogue_preferences=None):
        url = urlsplit(workbench_url)
        local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not (url.scheme == "https" or local) or not url.hostname or any(
            (url.username, url.password, url.query, url.fragment)
        ) or url.path not in {"", "/"}:
            raise ValueError("FEISHU_WORKBENCH_URL 必须是可授权访问的工作台 HTTPS 源或本机回环地址。")
        self.api = api
        self.transport = transport
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.web = workbench_url.rstrip("/")
        self.public_workbench = not local
        self.save_pending = save_pending
        self.dialogue_preferences = dialogue_preferences

    def url(self, **params):
        return f"{self.web}/?{urlencode(params)}"

    @staticmethod
    def help():
        return text("发送「解析岗位」和 JD，或说「选择岗位」。上传 PDF/DOCX 后说「开始分析」。"
                    "可随时问「进度」「继续刚才」或「打开岗位审核」。")

    @staticmethod
    def targets(phrase):
        return list(dict.fromkeys(re.findall(r"(?<![A-Za-z0-9])(?:候选人\d+|[A-Z])(?![A-Za-z0-9])", phrase)))

    def handle(self, event, ctx):
        if event["kind"] == "text" and self.dialogue_preferences:
            preferences = self.dialogue_preferences()
            if preferences.enabled:
                from feishu_bot.dialogue import run_dialogue

                return run_dialogue(self, event, ctx, preferences)
        return self.handle_legacy(event, ctx)

    def handle_legacy(self, event, ctx):
        if event["kind"] == "action":
            return self.action(event, ctx)
        if event["kind"] == "file":
            return self.attachment(event, ctx)
        phrase = str(event.get("text") or "").strip()
        if not phrase or phrase in {"帮助", "/help"}:
            return self.help()
        if phrase in {"待办", "我的待处理", "有哪些没做完"}:
            return self.pending(event, ctx)
        if phrase in {"继续", "继续刚才", "进度", "查进度", "我做到哪了", "到哪一步了"}:
            return self.current(event, ctx)
        if phrase in {"选择岗位", "查看岗位", "选岗位"}:
            return self.jobs()
        if phrase in {"沿用上次的岗位", "沿用上次岗位"}:
            previous = next((x for x in reversed(list(ctx.get("cases", {}).values())) if x["job"]), None)
            return self.choose_job(event, ctx, previous["job"], new=True) if previous else self.jobs()
        choice = re.match(r"^(?:选岗位|选择岗位)[ ：:]+(.+)$", phrase)
        if choice:
            return self.choose_job(event, ctx, choice[1])
        if phrase in {"解析岗位", "解析JD", "解析 JD", "新建岗位", "生成岗位"}:
            ctx["intent"] = {"kind": "jd"}
            return text("请粘贴岗位 JD，或上传 PDF/DOCX。我会发送原工作台审核入口。")
        command = re.match(r"^(?:解析岗位|解析\s*JD|新建岗位|生成岗位)[：:\s]+(.+)$", phrase, re.S | re.I)
        if command:
            return self.new_jd(event, ctx, command[1].strip())
        if phrase in {"只在完成时提醒", "完成时提醒", "别发这么多进度，只在完成时提醒"}:
            ctx["quiet"] = True
            return text("仅主动提醒完成或异常。可随时说「进度」。")
        if phrase in {"恢复进度提醒", "显示进度"}:
            ctx["quiet"] = False
            return text("已恢复进度卡更新。")
        if phrase in {"取消", "取消当前操作"}:
            ctx.pop("intent", None)
            return text("已结束本轮输入。说「继续刚才」可回到任务。")
        if phrase in {"稍后审查", "稍后处理"}:
            return text("可在「我的待处理」找回草稿。")
        if phrase in {"识别", "识别简历"}:
            return text("上传 PDF 或 DOCX 后会自动回复识别结果。")

        intent = ctx.get("intent") or {}
        if intent.get("kind") == "jd":
            return self.new_jd(event, ctx, phrase)
        case = active_case(event, ctx)
        remove = re.fullmatch(r"(?:撤下|移除|删除待提交)[：:\s]+(.+)", phrase)
        if remove:
            index = remove[1].strip()
            matches = [item for n, item in enumerate(case["files"], 1) if index in {str(n), item["name"]}]
            if len(matches) != 1:
                raise UserMessage("请用「移除 文件名」或「移除 1」，只能移除尚未提交的附件。")
            case["files"].remove(matches[0])
            return text(f"已从待提交列表移除 {matches[0]['name']}。")
        if phrase in {"打开岗位审核", "打开审核"}:
            return self.open_job(event, case)
        if phrase in {"打开这个链接", "打开这个", "打开链接"}:
            if event.get("target_message_id") and not event.get("reply_context"):
                raise UserMessage("没能定位到被回复的工作台卡片，请说「打开岗位审核」或「打开 A 的报告」。")
            return self.open_current(event, ctx, case)
        targets = self.targets(phrase)
        reference = event.get("reply_context") or {}
        target = targets[0] if len(targets) == 1 else reference.get("candidate")
        if phrase.startswith("打开") and "报告" in phrase:
            name = phrase[2:].removesuffix("的报告").strip()
            return self.open_report(case, self.select_row(case, target or name or None))
        if phrase in {"开始分析", "分析简历", "开始批量分析"}:
            return self.queue_batch(event, ctx, case)
        if phrase in {"重新排队", "重排", "重试任务"}:
            task = next((item for item in reversed(case["tasks"]) if item["status"] in {"failed","interrupted"}), None)
            if not task:
                raise UserMessage("目前没有可重排的任务。")
            return self.retry_task(ctx, task["id"])
        if phrase in {"查看失败件", "失败件", "全部结果", "查看全部", "候选人列表"}:
            return self.show_rows(case, failures="失败件" in phrase)
        if phrase in {"查看完整问答", "查看问答"}:
            return self.show_exchanges(case, self.select_row(case, target))

        if intent.get("kind") in {"transcript", "supplement"}:
            return self.import_interview(ctx, case, phrase, intent)
        if ("重做" in phrase or "重新导入" in phrase) and ("复盘" in phrase or "面试" in phrase):
            return self.request_transcript(ctx, case, target, "redo")
        if "撤销复评" in phrase:
            row = self.select_row(case, target)
            record = self.record(row)
            if not record.get("confirmed"):
                raise UserMessage("这位候选人目前没有已确认的复评。")
            return show(cards.card("核对撤销操作", [f"将撤销 {row['alias']} 的确认复评。"], [
                cards.button("确认撤销", "revoke_review", case_id=case["id"],
                             candidate=row["alias"], revision=record["revision"])]))
        if "上传" in phrase and ("面试" in phrase or "记录" in phrase):
            return self.request_transcript(ctx, case, target, "transcript")
        if "补充复测" in phrase or "补录复测" in phrase:
            return self.request_transcript(ctx, case, target, "supplement")
        if any(key in phrase for key in ("面试提纲", "怎么问", "出题")):
            return show(cards.interview_plan(case, self.select_row(case, target)))
        if any(name in phrase for name in ("原件", "原简历", "Word", "复评报告")):
            candidates = self.rows(case)
            names = {row["alias"] for row in candidates if row.get("name") and row["name"] in phrase}
            picks = set(targets) | names
            if not picks and target:
                picks.add(target)
            if len(picks) != 1:
                raise UserMessage("请带候选人代号或完整姓名，或回复该候选人的详情卡。")
            return self.file_payload(self.select_row(case, picks.pop()),
                                     "report" if "报告" in phrase or "Word" in phrase else "original")
        hires = re.search(r"(?:只招|改招|还招|招)\s*([1-9][0-9]*|[一二两三四五六七八九十])\s*(?:人|位)?", phrase)
        panel = re.search(r"(?:先面|面试|挑|选|推荐|最好|最好的)\s*([1-9][0-9]*|[一二两三四五六七八九十])\s*(?:人|位|个)", phrase)
        focus = re.search(r"(?:优先看|重点看|只看最擅长)[：:\s]*([^，。；]+)", phrase)
        if hires:
            case["hire_count"] = parse_number(hires[1])
        if panel:
            case["interview_count"] = parse_number(panel[1])
        if focus:
            case["focus"] = focus[1].strip()[:100]
        if any(word in phrase for word in ("终选", "最终", "录用建议")):
            return self.compare(case, final=True)
        if hires or panel or focus or any(word in phrase for word in
                                          ("比较", "谁更适合", "谁更优秀", "谁更值得", "优先面试", "推荐理由")):
            if len(targets) > 1:
                case["comparison_candidates"] = targets
            elif "比较" in phrase and not hires:
                case.pop("comparison_candidates", None)
            return self.compare(case, preferred=targets or case.get("comparison_candidates"))
        if target and ("打开" in phrase or "查看" in phrase):
            return self.detail(case, self.select_row(case, target))
        return self.follow_up(case, self.select_row(case, target), phrase)

    def action(self, event, ctx):
        args = event.get("action") or {}
        op = args.get("op")
        if op == "choose_job":
            return self.choose_job(event, ctx, str(args["job"]))
        if op == "later":
            return text("草稿已保留。说「我的待处理」可重新打开。")
        if op == "retry_task":
            return self.retry_task(ctx, str(args["task_id"]))
        case = active_case(event, ctx)
        if op == "resume_case":
            return self.current(event, ctx)
        if op == "retry_jd":
            draft = job_drafts.get_draft(owner(event), case.get("draft_id")) if case.get("draft_id") else None
            if not draft or str(draft["id"]) != args.get("draft_id") or not job_drafts.start_parse(
                owner(event), case["draft_id"], draft["revision"]
            ):
                raise UserMessage("草稿状态已变化，请打开最新状态。")
            return text("已重新安排岗位解析。")
        if op == "start":
            if args.get("generation", 0) != case.get("batch_generation", 0):
                raise UserMessage("这张提交卡已经用过。请说「进度」或为新一批发送「开始分析」。")
            return self.queue_batch(event, ctx, case)
        if op in {"compare", "final"}:
            return self.compare(case, final=op == "final")
        if op in {"list", "failures"}:
            return self.show_rows(case, failures=op == "failures", page=max(0, int(args.get("page", 0))))
        row = self.select_row(case, args.get("candidate"))
        if op == "detail":
            return self.detail(case, row)
        if op == "plan":
            return show(cards.interview_plan(case, row))
        if op in {"transcript", "supplement", "redo"}:
            return self.request_transcript(ctx, case, row["alias"], op)
        if op == "generate_review":
            return self.generate_review(case, row, args.get("preview_id"), bool(args.get("confirm_partial")))
        if op in {"publish_review", "revoke_review"}:
            return self.commit_review(case, row, op, int(args["revision"]))
        if op == "retry_file":
            try:
                return self.retry_file(event, case, row)
            except BackendError as error:
                if error.status != 422 or "原始简历未保存" not in str(error):
                    raise
                if not row.get("resume_fingerprint"):
                    raise UserMessage("该旧记录没有原件指纹。请开启新批次提交，避免关联错候选人。") from None
                ctx["intent"] = {"kind": "retry_upload", "case_id": case["id"], "candidate": row["alias"]}
                return text(f"请上传 {row['alias']} 原来那份 PDF 或 DOCX，将核对原文件指纹后重试。")
        if op in {"original", "report"}:
            return self.file_payload(row, op)
        if op == "confirm_selection":
            return self.confirm_selection(case, row, int(args["revision"]), args.get("snapshot"))
        raise UserMessage("该卡片操作暂不可用。说「继续刚才」获取当前入口。")

    def new_jd(self, event, ctx, original):
        if not 1 <= len(original) <= 20_000:
            raise UserMessage("请提供 1 至 20,000 字符的岗位 JD。")
        current = ctx.get("cases", {}).get(ctx.get("active"))
        case = current if current and not current.get("job") and not current.get("draft_id") else create_case(event, ctx)
        draft = job_drafts.create_draft(owner(event), event_key(event), original)
        case["draft_id"] = str(draft["id"])
        ctx.pop("intent", None)
        return text("JD 已收到，正在后台解析。完成后会发岗位审核入口。")

    def jobs(self):
        available = self.api.jobs()
        if not available:
            return text("还没有已保存岗位。请发送「解析岗位」和 JD。")
        return show(cards.card("选择已保存岗位", [cards.plain(job["name"]) for job in available[:12]], [
            cards.button(job["name"][:40], "choose_job", job=job["name"]) for job in available[:9]
        ]))

    def choose_job(self, event, ctx, name, new=False):
        match = next((item for item in self.api.jobs() if item["name"].casefold() == name.strip().casefold()), None)
        if not match:
            raise UserMessage("没有找到这个已保存岗位。可说「选择岗位」查看。")
        current = ctx.get("cases", {}).get(ctx.get("active"))
        if current and not new and not current.get("draft_id") and current.get("job") in {"", match["name"]}:
            case = current
            case["job"] = match["name"]
        else:
            case = create_case(event, ctx, match["name"])
        ctx.pop("intent", None)
        return self.ready(case)

    @staticmethod
    def ready(case):
        return show(cards.card(f"岗位已就绪 · {case['job']}",
                               [f"已收到 {len(case['files'])} 份待提交简历。可继续上传 PDF 或 DOCX。"],
                               [cards.button("开始分析", "start", case_id=case["id"],
                                             generation=case.get("batch_generation", 0))]))

    def attachment(self, event, ctx):
        name = str(event.get("file_name") or "").replace("\\", "/").rsplit("/", 1)[-1]
        suffix = Path(name).suffix.lower()
        intent = ctx.get("intent") or {}
        if intent.get("kind") == "retry_upload":
            case = active_case(event, ctx)
            if case["id"] != intent["case_id"] or suffix not in {".pdf", ".docx"}:
                raise UserMessage("请在该批次补传原始 PDF 或 DOCX。")
            row = self.select_row(case, intent["candidate"])
            data = self.transport.download_file(event["message_id"], event["file_key"], max_bytes=MAX_FILE_BYTES)
            expected = row.get("resume_fingerprint")
            if not expected or hashlib.sha256(data).hexdigest() != expected:
                raise UserMessage("补传文件与原记录不匹配。请上传原来那份简历。")
            result = self.retry_file(event, case, row, replacement=(name[:240], data))
            ctx.pop("intent", None)
            return result
        if intent.get("kind") in {"transcript", "supplement"}:
            if suffix != ".txt":
                raise UserMessage("面试记录请发 UTF-8 TXT，或直接粘贴文本。")
            data = self.transport.download_file(event["message_id"], event["file_key"], max_bytes=MAX_TRANSCRIPT_BYTES)
            try:
                content = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise UserMessage("请把面试记录另存为 UTF-8 的 TXT 后再发。") from None
            return self.import_interview(ctx, active_case(event, ctx), content, intent)
        if suffix not in {".pdf", ".docx"}:
            raise UserMessage("请上传 PDF 或 DOCX。旧版 DOC 请先另存。")
        case = active_case(event, ctx, create=True)
        existing = next((item for item in case["files"] if item["message_id"] == event["message_id"]), None)
        if existing:
            return text("这份附件已登记。")
        if intent.get("kind") != "jd" and len(case["files"]) >= MAX_FILES:
            raise UserMessage("每批最多 60 份。请提交当前批次后再上传。")
        data = self.transport.download_file(event["message_id"], event["file_key"], max_bytes=MAX_FILE_BYTES)
        if not data or len(data) > MAX_FILE_BYTES:
            raise UserMessage("附件为空或超过单份 20 MiB 上限。")
        if not data.startswith(b"%PDF-" if suffix == ".pdf" else b"PK\x03\x04"):
            raise UserMessage("文件与扩展名不符，请重新导出为 PDF 或 DOCX。")
        parsed = parse_resume(data, name)
        if intent.get("kind") == "jd":
            if parsed.error or not parsed.text.strip():
                raise UserMessage("这份 JD 无法提取文字，请直接粘贴原文。")
            return self.new_jd(event, ctx, parsed.text.strip())
        if sum(item["size"] for item in case["files"]) + len(data) > MAX_BATCH_BYTES:
            raise UserMessage("本批附件合计最多 200 MiB。")
        spool_key = f"{event_key(event)}{suffix}"
        destination = self.directory / spool_key
        temporary = destination.with_suffix(".part")
        temporary.write_bytes(data)
        temporary.replace(destination)
        case["files"].append({"path": spool_key, "name": name[:240],
                              "size": len(data), "message_id": event["message_id"],
                              "expires_at": time.time() + STAGED_RESUME_SECONDS})
        if parsed.error or not parsed.text.strip():
            note = OCR_UNAVAILABLE if parsed.error == OCR_UNAVAILABLE else "暂未提取到可读文字。"
            return text(f"{note} 原件已登记。可在批次里查看处理结果，或上传可读版本。")
        method = "扫描件 OCR" if parsed.method == "ocr" else ("PDF 文字" if suffix == ".pdf" else "Word 文字")
        follow = "发「开始分析」即可提交。" if case["job"] else "请先审核岗位草稿，或选择已有岗位。"
        first_line = next((part.strip() for part in parsed.text.splitlines() if part.strip()), "")
        safe_excerpt = re.sub(r"[\w.+-]+@[\w.-]+\.\w+|(?<!\d)1[3-9]\d{9}(?!\d)",
                              "〔已省略联系方式〕", first_line)[:90]
        return text(f"已识别并登记：{name[:100]}（{method}，约 {len(parsed.text)} 字）。原件暂存 7 天。\n"
                    f"提取示例：{safe_excerpt}\n{follow}")

    def batch_job(self, event, case):
        if not case["job"] and case.get("draft_id"):
            draft = job_drafts.get_draft(owner(event), case["draft_id"])
            if draft and draft["status"] == "saved":
                case["job"] = draft["saved_job_name"]
        return case["job"]

    def open_spool(self, item):
        if item.get("expires_at", float("inf")) <= time.time():
            raise UserMessage("有待提交附件已过期，请重新上传。")
        path = item.get("path") or ""
        if not re.fullmatch(r"[0-9a-f]{64}\.(?:pdf|docx)", path):
            raise UserMessage("暂存附件标识无效，请重新上传。")
        try:
            return (self.directory / path).open("rb")
        except FileNotFoundError:
            raise UserMessage("暂存附件已不可用，请重新上传。") from None

    def queue_batch(self, event, ctx, case):
        job = self.batch_job(event, case)
        if not job:
            raise UserMessage("岗位尚未确认保存。简历已收好，先说「打开岗位审核」。")
        if not case["files"]:
            raise UserMessage("本次还没有待处理的简历。请先上传 PDF 或 DOCX。")
        previous = case if any(item["type"] == "batch" for item in case["tasks"]) else None
        key = event_key(event)
        pending = case.get("pending_submit") or {}
        if pending.get("key") != key:
            pending = {"key": key, "jd_text": self.api.job(job)["jd_text"]}
            case["pending_submit"] = pending
            if self.save_pending:
                self.save_pending(event["tenant_key"], event["chat_id"], event["open_id"], ctx)
        with ExitStack() as stack:
            files = [("files", (item["name"], stack.enter_context(self.open_spool(item)))) for item in case["files"]]
            result = self.api.submit(job, files, key, case.get("focus", ""), jd_text=pending["jd_text"])
        case.pop("pending_submit", None)
        case["batch_generation"] = case.get("batch_generation", 0) + 1
        if previous:
            case = create_case(event, ctx, job)
            for field in ("hire_count", "interview_count", "focus"):
                if field in previous:
                    case[field] = previous[field]
            previous["files"] = []
        else:
            case["files"] = []
        task = {"id": result["session_id"], "total": result["total_files"], "job": job, "type": "batch",
                "status": "processing", "card_key": key, "reply_to": event.get("message_id"),
                "created_at": datetime.now(timezone.utc).isoformat(), "generation": 0,
                "initial_skipped": result.get("skipped", [])}
        case["tasks"].append(task)
        return show(cards.progress(task, {"queue_status": "queued"}))

    def retry_task(self, ctx, task_id):
        task = next((item for case in ctx.get("cases", {}).values() for item in case["tasks"]
                     if item["id"] == task_id), None)
        if not task or task["status"] not in {"interrupted", "failed"}:
            raise UserMessage("任务已经重新排队，或当前不允许重排。")
        try:
            self.api.retry(task_id)
        except BackendError as error:
            if error.status not in {400, 409} or self.api.results(task_id)["status"] not in {"processing", "done"}:
                raise
        task.update(status="processing", generation=task["generation"] + 1, signature="")
        return text("已重新排队，将继续跟踪同一个任务。")

    def retry_file(self, event, case, row, replacement=None):
        if row.get("stage") != "error":
            raise UserMessage("当前候选人没有失败的简历。")
        if any(t.get("replacement_alias") == row["alias"] and t["status"] == "processing" for t in case["tasks"]):
            raise UserMessage("此文件已在重试。")
        if replacement:
            result = self.api.retry_candidate(row["batch_id"], row["candidate_id"], event_key(event), replacement)
        else:
            result = self.api.retry_candidate(row["batch_id"], row["candidate_id"], event_key(event))
        task = {"id": result["session_id"], "total": 1, "job": case["job"], "type": "retry",
                "status": "processing", "card_key": event_key(event), "reply_to": event.get("message_id"),
                "created_at": datetime.now(timezone.utc).isoformat(), "generation": 0, "replacement_alias": row["alias"]}
        case["tasks"].append(task)
        return show(cards.progress(task, {"queue_status": "queued"}))

    def rows(self, case):
        output = []
        for task in case["tasks"]:
            if task["status"] != "done":
                continue
            batch = self.api.history(task["id"])
            update_aliases(case, batch["candidates"], task.get("replacement_alias"))
            if task.get("replacement_alias") and batch["candidates"]:
                output = [row for row in output if row["alias"] != task["replacement_alias"]]
            for row in batch["candidates"]:
                candidate_id = str(row["candidate_id"])
                record = (batch.get("interview_reviews") or {}).get(candidate_id) or {}
                output.append({**row, "candidate_id": candidate_id, "batch_id": task["id"],
                               "alias": case["aliases"][candidate_id], "review": record,
                               "review_pending": bool(record.get("draft") or candidate_id in case["dirty_reviews"])})
        return output

    def select_row(self, case, target=None):
        rows = self.rows(case)
        target = target or case.get("selected")
        matches = [row for row in rows if target in {row["alias"], row.get("name")} and target]
        if not target and len(rows) == 1:
            matches = rows
        if len(matches) != 1:
            raise UserMessage("请在「全部结果」选择候选人，或写候选人代号，例如 A。")
        case["selected"] = matches[0]["alias"]
        return matches[0]

    def show_rows(self, case, failures=False, page=0):
        rows = [row for row in self.rows(case) if not failures or row.get("stage") == "error"]
        selected = rows[page * 6:page * 6 + 6]
        if not selected:
            raise UserMessage("没有更多符合条件的结果。")
        actions = [cards.button(f"{row['alias']} " + ("重试" if failures else "查看"),
                                "retry_file" if failures else "detail", case_id=case["id"],
                                candidate=row["alias"]) for row in selected]
        if (page + 1) * 6 < len(rows):
            actions.append(cards.button("下一页", "failures" if failures else "list",
                                        case_id=case["id"], page=page + 1))
        return show(cards.card("失败简历" if failures else "候选人列表",
                               [cards.candidate_line(row) for row in selected], actions))

    def compare(self, case, final=False, preferred=None):
        rows = self.rows(case)
        if preferred:
            rows = [row for row in rows if row["alias"] in preferred]
        if not rows:
            raise UserMessage("当前没有可比较的结果。可以先完成批量分析。")
        ordered = cards.ranked(rows, final=final, focus="" if final else case.get("focus", ""))
        limit = case["hire_count"] if final else case["interview_count"]
        focus = case.get("focus", "")
        lines = [f"招聘 {case['hire_count']} 人 · 计划面试 {case['interview_count']} 人"]
        lines.append("口径：" + ("岗位原定要求和已审核复评" if final else
                               f"本轮优先关注「{cards.plain(focus)}」" if focus else "岗位要求和简历证据"))
        if not ordered:
            lines.append("暂时没有可作为首选的报告。可以先核验核心要求或确认复评。")
        for index, row in enumerate(ordered[:min(limit + 1, 6)]):
            labels = ("首选", "备选") if final else ("建议面试", "备选")
            lines.append(f"**{labels[index >= limit]} · {cards.plain(row['alias'])}**")
            lines.extend(cards.evidence_lines(row, "" if final else focus))
            if final:
                review = row["review"].get("confirmed") or {}
                points = [item for item in review.get("question_assessments", []) if item.get("quote")]
                if points:
                    lines.append(f"面试证据 · 第 {points[0]['exchange_index']} 题：「{cards.plain(points[0]['quote'])}」")
        if len(ordered) >= 2 and abs(cards.outcome(ordered[0])["current_score"] -
                                     cards.outcome(ordered[1])["current_score"]) <= 3:
            lines.append("前两位结果接近，可用同一道题复测最重要的职责。")
        remaining = [row["alias"] for row in rows if row not in ordered]
        if remaining:
            lines.append(("复评未确认或待核验：" if final else "待核验、未达要求或失败：") + "、".join(remaining[:12]))
        if final:
            snapshot = self.selection_snapshot(case, rows)
            case["selection_snapshot"] = snapshot
            actions = [cards.button(f"确认并取原件 {item['alias']}", "confirm_selection",
                                    case_id=case["id"], candidate=item["alias"],
                                    revision=item["review"]["revision"],
                                    snapshot=snapshot) for item in ordered[:min(limit, 5)]]
            if ordered:
                actions.append(cards.button("取 Word 复评报告", "report", case_id=case["id"],
                                            candidate=ordered[0]["alias"]))
            actions.append(cards.button("重新比较", "compare", case_id=case["id"]))
        else:
            actions = [cards.button(f"面试提纲 {item['alias']}", "plan", case_id=case["id"],
                                    candidate=item["alias"]) for item in ordered[:2]]
            actions.append(cards.button("全部结果", "list", case_id=case["id"]))
        return show(cards.card("终选建议 · 已审核复评" if final else "候选人比较", lines, actions))

    def detail(self, case, row):
        return show(cards.card(f"推荐理由 · {row['alias']}", [cards.candidate_line(row), *cards.evidence_lines(row)], [
            cards.button("生成面试提纲", "plan", case_id=case["id"], candidate=row["alias"]),
            cards.button("回传原简历", "original", case_id=case["id"], candidate=row["alias"]),
            cards.button("只重做此人复盘", "redo", case_id=case["id"], candidate=row["alias"]),
        ]))

    def follow_up(self, case, row, phrase):
        key = row["candidate_id"]
        notes = case["recent"].get(key, [])[-6:]
        result = self.api.ask(row["batch_id"], key, phrase[:1500], notes)
        lines = [cards.plain(result["answer"], 900)]
        for ref in result.get("evidence") or []:
            location = f"第 {ref['page']} 页" if ref.get("page") else ref["source"]
            lines.append(f"﹒{cards.plain(location, 80)}：「{cards.plain(ref['quote'], 180)}」")
        case["recent"][key] = [*notes, {"role": "user", "text": phrase[:1000]},
                               {"role": "assistant", "text": result["answer"][:1000]}][-6:]
        return show(cards.card(f"报告追问 · {row['alias']}", lines))

    @staticmethod
    def record(row):
        return row.get("review") or {"revision": 0, "draft": None, "confirmed": None}

    def request_transcript(self, ctx, case, target, mode):
        row = self.select_row(case, target)
        if not (row.get("analysis") or {}).get("report"):
            raise UserMessage("这位候选人没有可复评的报告。")
        pending = mode == "redo"
        if pending:
            if row["candidate_id"] not in case["dirty_reviews"]:
                case["dirty_reviews"].append(row["candidate_id"])
            case["previews"].pop(row["candidate_id"], None)
            case.get("confirmed_selection", {}).pop(row["alias"], None)
            if case.get("final_card_key"):
                case["final_invalidated"] = True
        ctx["intent"] = {"kind": "supplement" if mode == "supplement" else "transcript",
                         "case_id": case["id"], "candidate": row["alias"]}
        note = "此人的复评和相关终选建议已标记待复核。" if pending else ""
        return text(f"{note}请粘贴 {row['alias']} 的{'复测' if mode == 'supplement' else '面试'}记录，或发 UTF-8 TXT。")

    def import_interview(self, ctx, case, original, intent):
        if intent.get("case_id") != case["id"]:
            raise UserMessage("请切回开始上传面试记录时的批次。")
        row = self.select_row(case, intent["candidate"])
        if not 1 <= len(original.strip()) <= 30000:
            raise UserMessage("面试记录需在 30,000 字符内，请整理后再发。")
        supplemental = intent["kind"] == "supplement"
        raw = self.api.interview(row["batch_id"], row["candidate_id"], "import",
                                 {"text": original, "use_model": True})
        record = self.record(row)
        base = ((record.get("draft") or record.get("confirmed") or {}).get("exchanges") or []) if supplemental else []
        items = [*base, *(raw.get("exchanges") or [])]
        if len(items) > 20:
            raw["warning"] = "已有问答和补充合计超过 20 组。请精简或分开整理后重新导入。"
        digest = hashlib.sha256((original + str(record["revision"]) + str(supplemental)).encode()).hexdigest()
        preview = {**raw, "exchanges": items, "revision": record["revision"], "preview_id": digest,
                   "original": original, "supplemental": supplemental}
        case["previews"][row["candidate_id"]] = preview
        ctx.pop("intent", None)
        return show(cards.interview_preview(case, row, preview, supplemental=supplemental))

    def show_exchanges(self, case, row):
        preview = case["previews"].get(row["candidate_id"])
        if not preview:
            raise UserMessage("还没有导入的待核对问答。")
        lines = []
        for number, item in enumerate((preview.get("exchanges") or [])[:20], 1):
            position = f"（原文第 {item['start_line']}–{item['end_line']} 行）" if item.get("start_line") else ""
            lines.append(f"{number}. {cards.plain(item.get('question'), 110)}{position}")
            lines.append("答：" + cards.plain(item.get("answer"), 130))
        unknown = len(preview.get("unresolved") or [])
        if unknown:
            lines.append(f"有 {unknown} 段未识别或超限。要纳入这些内容，请先补录再重新导入。")
            original = preview.get("original", "")
            search_from = 0
            for chunk in preview["unresolved"][:4]:
                position = original.find(chunk, search_from)
                line = f"第 {original.count(chr(10), 0, position) + 1} 行" if position >= 0 else "未定位"
                if position >= 0:
                    search_from = position + len(chunk)
                lines.append(f"{line}：{cards.plain(chunk, 110)}")
        return show(cards.card(f"逐题核对 · {row['alias']}", lines, [
            cards.button("仅复评已核对部分" if unknown else "确认问答并复评", "generate_review",
                         case_id=case["id"], candidate=row["alias"], preview_id=preview["preview_id"],
                         confirm_partial=bool(unknown)),
            cards.button("重新导入", "redo", case_id=case["id"], candidate=row["alias"]),
        ]))

    def generate_review(self, case, row, preview_id, confirm_partial=False):
        preview = case["previews"].get(row["candidate_id"])
        if not preview or preview_id != preview["preview_id"]:
            raise UserMessage("请打开该候选人最新的问答预览，再确认复评。")
        if preview.get("unresolved") and not confirm_partial:
            raise UserMessage("还有未识别或超限的段落，请先核对并重新导入，或明确选择仅复评已核对部分。")
        items = preview.get("exchanges") or []
        if not 1 <= len(items) <= 20:
            raise UserMessage("待核对问答需有 1 至 20 组，请整理后重新导入。")
        valid = [{key: item[key] for key in ("kind", "question", "answer", "reference", "matched_question")
                  if key in item} for item in items]
        current = self.record(row)
        if current["revision"] != preview["revision"]:
            from models.interview import InterviewExchange

            normalized = [InterviewExchange.model_validate(item).model_dump() for item in valid]
            if (current.get("draft") or {}).get("exchanges") == normalized:
                return show(cards.review_draft(case, row, current))
            raise UserMessage("复评版本已变化，请重新核对后操作。")
        record = self.api.interview(row["batch_id"], row["candidate_id"], "",
                                    {"revision": current["revision"], "exchanges": valid})
        return show(cards.review_draft(case, row, record))

    def commit_review(self, case, row, op, revision):
        current = self.record(row)
        if current["revision"] != revision:
            already_applied = current["revision"] == revision + 1 and not current.get("draft") and (
                bool(current.get("confirmed")) == (op == "publish_review")
            )
            if not already_applied:
                raise UserMessage("审核记录已变化，打开最新复评后再确认。")
        elif op == "publish_review":
            self.api.interview(row["batch_id"], row["candidate_id"], "publish", {"revision": revision})
        else:
            self.api.interview(row["batch_id"], row["candidate_id"], "manage",
                               {"revision": revision, "action": "revoke_confirmed"})
        if case.get("final_card_key"):
            case["final_invalidated"] = True
        case.get("confirmed_selection", {}).pop(row["alias"], None)
        if op == "revoke_review":
            return text(f"{row['alias']} 的复评已撤销。重新比较时会读取更新后的有效结果。")
        if row["candidate_id"] in case["dirty_reviews"]:
            case["dirty_reviews"].remove(row["candidate_id"])
        case["previews"].pop(row["candidate_id"], None)
        return show(cards.card(f"{row['alias']} 的复评已审核", ["可查看当前岗位的终选建议和报告。"], [
            cards.button("终选建议", "final", case_id=case["id"]),
            cards.button("取 Word 复评报告", "report", case_id=case["id"], candidate=row["alias"]),
        ]))

    def file_payload(self, row, kind):
        try:
            self.api.file(row["batch_id"], row["candidate_id"], kind)
        except BackendError as error:
            if kind == "original" and error.status == 404:
                raise UserMessage("这条历史记录缺少原始简历。请在原工作台核对并补传原件。") from None
            raise
        return {"kind": "file", "batch_id": row["batch_id"], "candidate_id": row["candidate_id"], "format": kind}

    @staticmethod
    def selection_snapshot(case, rows):
        revisions = sorted((row["candidate_id"], row["review"].get("revision", 0),
                            row["review_pending"], cards.outcome(row).get("current_score")) for row in rows)
        return hashlib.sha256(repr((case["id"], case["hire_count"], revisions)).encode()).hexdigest()

    def confirm_selection(self, case, row, revision, snapshot):
        current = self.record(row)
        if not snapshot or snapshot != case.get("selection_snapshot") or snapshot != self.selection_snapshot(
            case, self.rows(case)
        ) or not current.get("confirmed") or row["review_pending"] or current["revision"] != revision:
            raise UserMessage("复评有变动，请重新打开终选建议再确认。")
        if case.get("confirmed_selection", {}).get(row["alias"]) == revision:
            return text(f"{row['alias']} 已确认，原件正在发送或已经发送。")
        result = self.file_payload(row, "original")
        case.setdefault("confirmed_selection", {})[row["alias"]] = revision
        return result

    def open_job(self, event, case):
        draft = job_drafts.get_draft(owner(event), case["draft_id"]) if case.get("draft_id") else None
        if draft and draft["status"] == "review":
            return show(cards.job_draft(draft, self.url(jobDraft=str(draft["id"]))))
        if draft and draft["status"] == "failed":
            return show(cards.card("岗位解析未完成", [cards.plain(draft.get("error") or "原文已保留，可重试。")], [
                cards.button("重试解析", "retry_jd", case_id=case["id"], draft_id=str(draft["id"])),
            ], color="orange"))
        if draft and draft["status"] == "saved":
            case["job"] = draft["saved_job_name"]
            return self.ready(case)
        return text("岗位正在解析，完成后会收到审核链接。" if draft else "当前没有待审核岗位。")

    def open_report(self, case, row):
        case["last_report"] = row["alias"]
        actions = [cards.button("回传 Word 报告", "report", case_id=case["id"], candidate=row["alias"])]
        if not self.public_workbench:
            actions.insert(0, cards.link("打开本机批次报告", self.url(historyBatch=row["batch_id"])))
        return show(cards.card(f"工作台报告 · {row['alias']}",
                               ["可查看这位候选人的报告或下载 Word。"], actions))

    def open_current(self, event, ctx, case):
        task = next((item for item in reversed(case["tasks"]) if item["status"] == "done"), None)
        draft = job_drafts.get_draft(owner(event), case["draft_id"]) if case.get("draft_id") else None
        options = []
        if draft and draft["status"] == "review":
            options.append(cards.link("打开岗位审核", self.url(jobDraft=case["draft_id"])))
        if task and not self.public_workbench:
            options.append(cards.link("打开分析报告", self.url(historyBatch=task["id"])))
        target_links = set((event.get("reply_context") or {}).get("links") or [])
        if target_links:
            matched = [item for item in options if item["url"] in target_links]
            if matched:
                options = matched
        if options:
            return show(cards.card("打开工作台", ["有多个入口，请选择。" if len(options) > 1 else "点击打开当前页面。"], options))
        if task and case.get("selected"):
            return self.open_report(case, self.select_row(case))
        return self.current(event, ctx)

    def pending(self, event, ctx):
        cases = list(ctx.get("cases", {}).values())[-8:][::-1]
        if not cases:
            return self.help()
        drafts = {str(draft["id"]): draft for draft in job_drafts.list_drafts(owner(event))}
        lines, actions = [], []
        for index, case in enumerate(cases, 1):
            draft = drafts.get(case.get("draft_id")) or {}
            title = case["job"] or ((draft.get("parsed") or {}).get("structured") or {}).get("role_title") or "未命名岗位"
            state = {"review": "待审岗位", "failed": "岗位解析失败", "parsing": "岗位解析中"}.get(draft.get("status"))
            if not state:
                current = case["tasks"][-1]["status"] if case["tasks"] else "collecting"
                state = {"done": "可比较", "processing": "分析中", "interrupted": "待重排",
                         "failed": "异常待处理"}.get(current, "收集简历")
                if case.get("previews") or case.get("dirty_reviews"):
                    state += " · 面试记录待处理"
            lines.append(f"{index}. {cards.plain(title)} · {state} · 待提交 {len(case['files'])} 份")
            actions.append(cards.button(f"继续任务 {index}", "resume_case", case_id=case["id"]))
        return show(cards.card("我的待处理", lines, actions))

    def current(self, event, ctx):
        case = active_case(event, ctx)
        if not case["job"]:
            if case.get("draft_id"):
                return self.open_job(event, case)
            return text(f"已收 {len(case['files'])} 份简历。下一步：选已有岗位或发送 JD。")
        if case["tasks"]:
            task = case["tasks"][-1]
            if task["status"] == "done":
                if case.get("selected"):
                    row = self.select_row(case)
                    if self.record(row).get("draft"):
                        return show(cards.review_draft(case, row, self.record(row)))
                    preview = case["previews"].get(row["candidate_id"])
                    if preview:
                        return show(cards.interview_preview(case, row, preview))
                return self.compare(case)
            return show(cards.progress(task, self.api.results(task["id"]),
                                       error=task["status"] in {"failed", "interrupted"}))
        return self.ready(case)
