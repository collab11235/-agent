"""Acceptance checks for the connected Feishu recruiting workflow."""
from __future__ import annotations

from collections import Counter
from io import BytesIO
import os
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from reportlab.pdfgen import canvas

from core.config import get_settings
from feishu_bot import cards
from feishu_bot.client import FeishuAPIError
from feishu_bot.conversation import Conversation, UserMessage, owner
from feishu_bot.resume_api import BackendError
from feishu_bot.store import Store
from feishu_bot.worker import Worker
from models.schemas import JobDescriptionStructured, SavedJobProfile, ScoringSchema
from server.storage.job_drafts import create_draft, finish_parse, get_draft, save_draft


def event(message, *, user="user-one", kind="text", value="", action=None, target=None):
    return {"tenant_key": "test-tenant", "chat_id": f"chat-{user}", "open_id": user,
            "message_id": target if kind == "action" else message, "event_id": message,
            "target_message_id": target, "kind": kind, "action": action,
            "text": value, "file_name": f"{message}.pdf", "file_key": "file-key"}


def fixture_pdf():
    stream = BytesIO()
    page = canvas.Canvas(stream)
    page.drawString(40, 740, "Example candidate supported deployment and rollback.")
    page.save()
    return stream.getvalue()


def candidate(name, score=85, *, stage="done", status="advance"):
    return {"candidate_id": str(uuid4()), "stage": stage, "name": name, "file_name": name + ".pdf",
            "outcome": {"status": status, "current_score": score},
            "analysis": None if stage == "error" else {
                "report": {"questions": [{"question": "如何实施回滚？", "evidence": "部署与回滚",
                                           "location": {"page": 2}}]},
                "dimensions": [{"name": "release", "score": 18, "evidence": "部署与回滚",
                                "evidence_status": "verified", "location": {"page": 2}}],
                "rubric": [{"name": "release", "label": "上线", "max_points": 20}],
                "required_checks": [],
            }}


class LocalFeishu:
    def __init__(self):
        self.messages = []
        self.patches = []
        self.uploaded = []
        self.file_data = fixture_pdf()

    def download_file(self, message_id, file_key, *, max_bytes):
        return self.file_data

    def send_text(self, chat, body, **kwargs):
        self.messages.append((chat, body, kwargs))
        return f"sent-{len(self.messages)}"

    def send_card(self, chat, card, **kwargs):
        return self.send_text(chat, card, **kwargs)

    def update_card(self, message_id, card):
        self.patches.append((message_id, card))

    def upload_file(self, filename, data):
        self.uploaded.append((filename, data))
        return "uploaded-key"

    def send_uploaded_file(self, chat, file_key, **kwargs):
        return self.send_text(chat, file_key, **kwargs)


class LocalAnalysis:
    def __init__(self):
        self.requests = Counter()
        self.batches = {}
        self.snapshots = {}
        self.bodies = []
        self.parse_fails = False

    def jobs(self):
        return [{"name": "AI 应用开发"}]

    def job(self, name):
        return {"name": name, "jd_text": "优先部署与回滚"}

    def parse_job(self, text):
        self.requests["parse"] += 1
        if self.parse_fails:
            raise BackendError("岗位解析超时", 504)
        return {"structured": {"role_title": "AI 应用开发", "conflicts": [{"id": "years"}]},
                "scoring_schema": {"dimensions": []}, "summary": "独立上线"}

    def submit(self, job_name, files, key, focus="", *, jd_text):
        self.requests["submit"] += 1
        job = str(uuid4())
        contents = [(file[1][0], file[1][1].read()) for file in files]
        rows = [candidate(f"候选人 {index:02d}", score=85 - index)
                for index in range(len(contents))]
        if len(rows) > 1:
            rows[-1] = candidate("解析失败", None, stage="error", status="other")
        self.batches[job] = {"candidates": rows, "interview_reviews": {}}
        self.snapshots[job] = {"status": "processing", "history_saved": False, "total": len(rows),
                               "queue_status": "running", "completed": 1, "progress": []}
        self.bodies.extend(contents)
        return {"session_id": job, "total_files": len(rows), "skipped": []}

    def results(self, task_id):
        return self.snapshots[task_id]

    def history(self, task_id):
        return self.batches[task_id]

    def retry(self, task_id):
        self.requests["retry"] += 1
        self.snapshots[task_id].update(status="processing", queue_status="queued")

    def file(self, batch, target, kind):
        self.requests[kind] += 1
        row = next(row for row in self.batches[batch]["candidates"] if row["candidate_id"] == target)
        if row.get("missing_file") and kind == "original":
            raise BackendError("missing", 404)
        return ("A.pdf", self.bodies[0][1]) if kind == "original" else ("复评.docx", b"WORD")

    def interview(self, batch, target, operation, body):
        self.requests[f"interview:{operation}"] += 1
        reviews = self.batches[batch]["interview_reviews"]
        record = reviews.setdefault(target, {"revision": 0, "draft": None, "confirmed": None})
        if operation == "import":
            return {"exchanges": [{"kind": "interviewer", "question": "如何回滚？", "answer": "我执行部署与回滚。",
                                    "reference": "", "matched_question": None, "start_line": 1, "end_line": 2}],
                    "unresolved": ["测试：还有一段待核对。"], "warning": "有未识别片段"}
        assert body["revision"] == record["revision"]
        record["revision"] += 1
        if operation == "publish":
            record["confirmed"] = record["draft"]
            record["draft"] = None
            row = next(row for row in self.batches[batch]["candidates"] if row["candidate_id"] == target)
            row["outcome"]["confirmed_at"] = "2026-11-21T00:00:00Z"
        elif operation == "manage":
            record["confirmed"] = None
        else:
            record["draft"] = {"exchanges": body["exchanges"], "original_score": 85, "proposed_score": 88,
                               "question_assessments": [{"exchange_index": 1, "reason": "本人回滚",
                                                         "quote": "我执行部署与回滚。"}]}
        return record

    def ask(self, batch, target, phrase, recent):
        self.requests["ask"] += 1
        return {"answer": "可以核实本人回滚职责", "evidence": [{"page": 2, "quote": "部署与回滚"}]}


def visible(payload):
    if payload["kind"] == "text":
        return payload["text"]
    return str(payload["card"])


def action_from(payload, operation):
    return next(item["value"] for element in payload["card"]["elements"] if element["tag"] == "action"
                for item in element["actions"] if item.get("value", {}).get("op") == operation)


@pytest.mark.parametrize("patch_failure", [None, "permanent", "retryable"])
def test_saved_draft_replaces_the_review_card_or_sends_one_fallback(patch_failure):
    store, transport = Mock(), Mock()
    transport.send_card.return_value = "new-ready-card"
    if patch_failure:
        transport.update_card.side_effect = FeishuAPIError("update_card", retryable=patch_failure == "retryable")
    ready = cards.card("岗位已就绪", [])
    # Keep compatibility with a saved notification already queued before the update.
    item = {"id": 1, "lease_token": "lease", "chat_id": "chat", "dedupe_key": "draft-saved:draft-id",
            "payload": {"kind": "card", "card": ready, "progress_target": "review", "progress_card": ready}}
    worker = Worker(store, None, transport)

    if patch_failure == "retryable":
        with pytest.raises(FeishuAPIError):
            worker.deliver(item)
        store.mark_sent.assert_not_called()
    else:
        worker.deliver(item)
        store.mark_sent.assert_called_once_with(1, "lease", message_id="new-ready-card" if patch_failure else "review")
    transport.update_card.assert_called_once_with("review", ready)
    assert transport.send_card.call_count == (patch_failure == "permanent")


def test_completion_shows_every_score_and_reason_including_unmatched():
    eligible = {**candidate("甲"), "alias": "A"}
    eligible["outcome"]["match_points"] = [{"title": "上线", "detail": "有发布记录"}]
    unmatched = {**candidate("乙", 24, stage="filtered", status="filtered"), "alias": "B"}
    unmatched["outcome"]["reason"] = "缺少接口和数据库维护证据"
    unscored = {**candidate("丙", None, stage="error", status="other"), "alias": "C"}
    done = cards.completion({"job": "AI 应用开发", "id": "case"}, [eligible, unmatched, unscored], {"total": 3})

    content = done["elements"][0]["text"]["content"]
    assert "85 分" in content and "有发布记录" in content
    assert "岗位不匹配 · 24 分" in content and "缺少接口和数据库维护证据" in content
    assert "评分未生成" in content
    assert action_from({"card": done}, "plan")["candidate"] == "A"


def test_completion_keeps_the_last_result_in_a_full_batch():
    rows = []
    for index in range(60):
        row = {**candidate(f"{index:02d}" + "<&>" * 30, 24, stage="filtered", status="filtered"),
               "alias": f"{index:02d}"}
        row["outcome"]["reason"] = f"理由 {index:02d} " + "<&>" * 80
        rows.append(row)
    done = cards.completion({"job": "AI 应用开发", "id": "case"}, rows, {"total": 60})

    content = done["elements"][0]["text"]["content"]
    assert content.count("岗位不匹配 · 24 分") == 60
    assert "理由 59" in content


def test_t06_comparison_needs_evidence_and_uses_confirmed_review():
    first = {**candidate("甲"), "alias": "A"}
    second = {**candidate("乙", 77, status="backup"), "alias": "B"}
    pending = {**candidate("丙", 95, status="priority_review"), "alias": "C"}
    assert [row["alias"] for row in cards.ranked([pending, second, first])] == ["A", "B"]
    assert not cards.ranked([first], final=True)
    first["outcome"]["confirmed_at"] = "today"
    assert cards.ranked([first, second], final=True) == [first]
    first["review_pending"] = True
    assert not cards.ranked([first], final=True)


def test_t01_and_t19_file_recognition_and_no_unsaved_job_submit(tmp_path):
    platform = LocalFeishu()
    api = LocalAnalysis()
    conv = Conversation(api, platform, tmp_path, "http://127.0.0.1:8193")
    ctx = {}
    outcome = conv.handle(event("file-one", kind="file"), ctx)
    assert "已识别并登记" in outcome["text"]
    assert len(ctx["cases"][ctx["active"]]["files"]) == 1
    with pytest.raises(UserMessage, match="尚未确认"):
        conv.handle(event("start", value="开始分析"), ctx)
    assert api.requests["submit"] == 0
    platform.file_data = b"invalid"
    with pytest.raises(UserMessage, match="扩展名"):
        conv.handle(event("invalid", kind="file"), ctx)


def test_t17_link_decides_by_context_and_public_access(tmp_path, monkeypatch):
    platform = LocalFeishu()
    api = LocalAnalysis()
    from server.storage import job_drafts

    monkeypatch.setattr(job_drafts, "get_draft", lambda *_: {"id": "draft-a", "status": "review"})
    conv = Conversation(api, platform, tmp_path, "http://127.0.0.1:8193")
    assert conv.url(jobDraft="draft-a").endswith("?jobDraft=draft-a")
    ctx = {}
    conv.choose_job(event("choose"), ctx, "AI 应用开发")
    case = ctx["cases"][ctx["active"]]
    case.update(draft_id="draft-a", tasks=[{"id": "batch-a", "status": "done"}])
    card = conv.handle(event("open", value="打开这个链接"), ctx)
    assert "有多个入口" in visible(card)
    assert "?jobDraft=draft-a" in visible(card)
    assert "?historyBatch=batch-a" in visible(card)
    secure = Conversation(api, platform, tmp_path, "https://workbench.example.test")
    assert "historyBatch" not in visible(secure.handle(event("secure", value="打开这个链接"), ctx))


def test_document_by_name_or_reply_avoids_active_candidate_mixup(tmp_path):
    api = LocalAnalysis()
    api.bodies = [("source.pdf", fixture_pdf())]
    alpha, beta = candidate("李四"), candidate("张三")
    api.batches["active"] = {"candidates": [alpha, beta], "interview_reviews": {}}
    other = candidate("旧批候选人")
    api.batches["old"] = {"candidates": [other], "interview_reviews": {}}
    conv = Conversation(api, LocalFeishu(), tmp_path, "http://127.0.0.1:8193")
    ctx = {}
    conv.choose_job(event("first-case"), ctx, "AI 应用开发")
    old_case = ctx["cases"][ctx["active"]]
    old_case["tasks"] = [{"id": "old", "status": "done"}]
    conv.choose_job(event("second-case"), ctx, "AI 应用开发", new=True)
    case = ctx["cases"][ctx["active"]]
    case["tasks"] = [{"id": "active", "status": "done"}]
    conv.select_row(case, "李四")
    named = conv.handle(event("named", value="把张三的原件发给我"), ctx)
    assert named["candidate_id"] == beta["candidate_id"]
    reply = event("reply-a", value="把他的原件发给我", target="old-card")
    reply["reply_context"] = {"case_id": old_case["id"], "candidate": "A"}
    found = conv.handle(reply, ctx)
    assert found["batch_id"] == "old"
    with pytest.raises(UserMessage, match="候选人代号"):
        conv.handle(event("missing", value="把他的原件发给我", target="unknown-card"), ctx)


def test_t02_to_t19_combined_workflow_with_real_postgres(tmp_path, monkeypatch):
    dsn = os.environ.get("HOPEWISE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires isolated PostgreSQL")
    monkeypatch.setattr(get_settings(), "DATABASE_URL", dsn)
    platform = LocalFeishu()
    api = LocalAnalysis()
    store = Store(dsn)
    store.initialize()
    conv = Conversation(api, platform, tmp_path, "http://127.0.0.1:8193", save_pending=store.update_context)
    worker = Worker(store, conv, platform)
    user = f"workflow-{uuid4()}"
    actor = event("identity", user=user)
    context_key = (actor["tenant_key"], actor["chat_id"], actor["open_id"])

    def drain():
        while row := store.claim_outbox():
            worker.deliver(row)

    def poll():
        worker.poll_owner(actor)
        drain()
        return platform.messages[-1]

    def send(message, **kwargs):
        item = event(f"{user}-{message}", user=user, **kwargs)
        assert worker.accept(item)
        worker.process(store.claim())
        drain()
        assert platform.messages[-1][0] == actor["chat_id"]
        return platform.messages[-1]

    send("jd", value="解析岗位：独立部署，经验 2 年或 3 年")
    assert "后台解析" in platform.messages[-1][1]
    ctx = store.get_context(*context_key)
    draft_id = ctx["cases"][ctx["active"]]["draft_id"]
    poll()
    assert f"jobDraft={draft_id}" in str(platform.messages[-1][1])
    review_card_id = f"sent-{len(platform.messages)}"
    draft = get_draft(owner(actor), draft_id)
    assert draft["status"] == "review"
    send("early-file", kind="file")
    send("too-early", value="开始分析")
    assert "尚未确认" in platform.messages[-1][1]
    job = SavedJobProfile.model_construct(name="AI 应用开发", jd_text="独立部署",
                                          structured=JobDescriptionStructured(role_title="AI 应用开发"),
                                          scoring_schema=ScoringSchema(dimensions=[]), summary="",
                                          interview_focus="", hard_gates=[], initial_rules=[],
                                          created_at="2026-11-21T08:00:00", updated_at="2026-11-21T08:00:00")
    save_draft(owner(actor), draft_id, draft["revision"], lambda _: job)
    before = len(platform.messages)
    poll()
    assert len(platform.messages) == before
    assert platform.patches[-1][0] == review_card_id
    assert "岗位已就绪" in str(platform.patches[-1][1])
    assert store.card_reference(*context_key, review_card_id)["links"] == []
    for index in range(9):
        send(f"file-{index}", kind="file")
    send("submit", value="开始分析")
    ctx = store.get_context(*context_key)
    case = ctx["cases"][ctx["active"]]
    job_id = case["tasks"][0]["id"]
    poll()
    assert any("已处理 1 / 10" in str(update) for _, update in platform.patches)
    api.snapshots[job_id].update(status="interrupted", queue_status="interrupted")
    poll()
    assert "已中断" in str(platform.messages[-1][1])
    send("retry", value="重新排队")
    assert api.requests["retry"] == 1
    api.snapshots[job_id].update(status="done", queue_status="done", history_saved=True, completed=9, failed=1)
    before = len(platform.messages)
    poll()
    assert len(platform.messages) == before
    assert "分析完成" in str(platform.patches[-1][1])
    assert "失败 1" in str(platform.patches[-1][1])
    poll()
    assert len(platform.messages) == before
    send("compare", value="只招一位，比较 A 和 B")
    assert "招聘 1 人" in str(platform.messages[-1][1])
    assert api.requests["submit"] == 1
    send("plan", value="生成 A 的面试提纲")
    assert "回滚" in str(platform.messages[-1][1])
    send("question", value="为什么推荐他？")
    assert api.requests["ask"] == 1
    send("import", value="上传 A 的面试记录")
    send("transcript", value="面试官：如何回滚？\n候选人：我执行部署与回滚。")
    preview = {"kind": "card", "card": platform.messages[-1][1]}
    assert "未识别" in visible(preview)
    card_id = f"sent-{len(platform.messages)}"
    send("generate", kind="action", target=card_id, action=action_from(preview, "generate_review"))
    draft_msg = {"kind": "card", "card": platform.messages[-1][1]}
    assert "待审核" in visible(draft_msg)
    send("publish", kind="action", target=f"sent-{len(platform.messages)}", action=action_from(draft_msg, "publish_review"))
    send("final", value="终选建议")
    final = {"kind": "card", "card": platform.messages[-1][1]}
    send("file-return", kind="action", target=f"sent-{len(platform.messages)}", action=action_from(final, "confirm_selection"))
    assert platform.uploaded[-1] == ("A.pdf", platform.file_data)
    original_card = f"sent-{len(platform.messages) - 1}"
    send("file-return-again", kind="action", target=original_card, action=action_from(final, "confirm_selection"))
    assert len(platform.uploaded) == 1
    assert "已经发送" in platform.messages[-1][1]
    send("reopen", value="只重做 A 的复盘")
    poll()
    assert "待复核" in str(platform.patches[-1][1])
    send("pending", value="继续刚才")
    assert all(record[0] == actor["chat_id"] for record in platform.messages)
    assert not worker.accept(event(f"{user}-retry", user=user, value="重新排队"))
