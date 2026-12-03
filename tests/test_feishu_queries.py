"""Scoped Feishu reads against synthetic archived and running batches."""
from __future__ import annotations

from copy import deepcopy

import pytest

from feishu_bot.conversation import Conversation, UserMessage
from feishu_bot.conversation_queries import resolve_candidate, run_query
from feishu_bot.resume_api import BackendError


def candidate(candidate_id, name, score, *, status="advance"):
    return {
        "candidate_id": candidate_id, "name": name, "file_name": f"{name}.pdf", "stage": "done",
        "outcome": {"current_score": score, "status": status, "reason": "具备回滚经验"},
        "analysis": {"dimensions": [{"name": "上线", "score": 18, "evidence": "负责部署和回滚",
                                      "evidence_status": "verified", "location": {"page": 2}}]},
    }


def task(batch_id, job, *, status="done", total=1):
    return {"id": batch_id, "job": job, "status": status, "total": total, "type": "batch"}


def case(case_id, job, *tasks, files=()):
    return {"id": case_id, "job": job, "tasks": list(tasks), "aliases": {}, "files": list(files),
            "previews": {}, "dirty_reviews": [], "recent": {}, "hire_count": 1, "interview_count": 3}


def content(payload):
    return payload["text"] if payload["kind"] == "text" else payload["card"]["elements"][0]["text"]["content"]


class LocalAnalysis:
    def __init__(self):
        self.batches = {
            "previous-batch": {"id": "previous-batch", "created_at": "2026-11-20T16:05:00Z",
                               "candidates": [candidate("same-id", "同名候选人", 93),
                                              candidate("backup-id", "备选候选人", 79, status="backup")],
                               "candidate_follow_up": {"same-id": "interviewed"}},
            "recent-batch": {"id": "recent-batch", "created_at": "2026-11-21T16:05:00+00:00",
                             "candidates": [candidate("same-id", "同名候选人", 88)],
                             "candidate_follow_up": {"same-id": "reviewed"}},
            "unowned-batch": {"id": "unowned-batch", "created_at": "2026-11-21T07:05:00Z",
                              "candidates": [candidate("private-id", "无权访问候选人", 100)]},
        }
        self.snapshots = {"working-batch": {"status": "processing", "queue_status": "running", "total": 4,
                                            "completed": 2, "history_saved": False}}
        self.history_requests = []
        self.result_requests = []
        self.questions = []

    def history(self, batch_id):
        self.history_requests.append(batch_id)
        if batch_id not in self.batches:
            raise BackendError("archived record missing", 404)
        return deepcopy(self.batches[batch_id])

    def results(self, batch_id):
        self.result_requests.append(batch_id)
        return deepcopy(self.snapshots[batch_id])

    def jobs(self):
        return [{"name": "AI 应用开发"}, {"name": "数据工程"}, {"name": "共享测试岗位"}]

    def ask(self, batch_id, candidate_id, question, recent):
        self.questions.append((batch_id, candidate_id, question, recent))
        return {"answer": "报告中有部署经验。", "evidence": [{"page": 2, "quote": "负责部署和回滚"}]}


@pytest.fixture
def scenario(tmp_path):
    api = LocalAnalysis()
    conversation = Conversation(api, None, tmp_path, "http://127.0.0.1:8194")
    event = {"tenant_key": "synthetic-tenant", "chat_id": "synthetic-chat", "open_id": "synthetic-user",
             "message_id": "test-message", "kind": "text"}
    ctx = {"active": "recent-case", "cases": {
        "previous-case": case("previous-case", "AI 应用开发", task("previous-batch", "AI 应用开发", total=2)),
        "recent-case": case("recent-case", "数据工程", task("recent-batch", "数据工程")),
    }}
    return conversation, event, ctx


def test_search_date_uses_inclusive_shanghai_day_and_reports_full_count(scenario):
    conversation, event, ctx = scenario
    result = run_query(conversation, event, ctx, "search_candidates", {
        "scope": "mine", "date_from": "2026-11-21", "date_to": "2026-11-21", "limit": 1,
    })

    assert "2 位" in content(result)
    assert "93 分" in content(result)
    assert "88 分" not in content(result)
    assert "79 分" not in content(result)
    assert ctx["dialogue"]["candidate_ids"] == [
        {"batch_id": "previous-batch", "candidate_id": "same-id", "alias": "A"},
    ]
    assert "candidate" not in ctx["dialogue"]  # There are two matches even though only one is shown.
    assert set(conversation.api.history_requests) == {"previous-batch", "recent-batch"}


def test_search_inherits_only_explicitly_and_applies_workbench_status_filters(scenario):
    conversation, event, ctx = scenario
    run_query(conversation, event, ctx, "search_candidates", {"scope": "mine", "job": "AI 应用"})

    continued = run_query(conversation, event, ctx, "search_candidates", {
        "inherit_filters": True, "follow_up_status": "interviewed", "match_status": "advance", "min_score": 90,
    })
    fresh = run_query(conversation, event, ctx, "search_candidates", {})

    assert "93 分" in content(continued)
    assert "79 分" not in content(continued)
    assert "88 分" in content(fresh)
    assert "93 分" not in content(fresh)


def test_reply_reads_previous_case_without_changing_active_case(scenario):
    conversation, event, ctx = scenario
    event["reply_context"] = {"case_id": "previous-case", "candidate": "A"}

    result = run_query(conversation, event, ctx, "candidate_details", {})

    assert "负责部署和回滚" in content(result)
    assert "93 分" in content(result)
    assert ctx["active"] == "recent-case"
    assert result["reference"]["case_id"] == "previous-case"
    assert result["reference"]["batch_id"] == "previous-batch"
    assert result["reference"]["candidate_id"] == "same-id"


def test_continuation_after_reply_reuses_the_replied_case(scenario):
    conversation, event, ctx = scenario
    run_query(conversation, {**event, "reply_context": {"case_id": "previous-case"}},
              ctx, "search_candidates", {})

    result = run_query(conversation, event, ctx, "search_candidates", {"inherit_filters": True, "min_score": 90})

    assert "93 分" in content(result)
    assert ctx["active"] == "recent-case"


def test_model_case_id_cannot_read_a_batch_outside_authenticated_context(scenario):
    conversation, event, ctx = scenario

    with pytest.raises(UserMessage, match="当前会话"):
        run_query(conversation, event, ctx, "search_candidates", {"case_id": "unowned-batch"})

    assert conversation.api.history_requests == []


def test_unknown_reply_does_not_use_active_case_as_a_substitute(scenario):
    conversation, event, ctx = scenario
    event["target_message_id"] = "unknown-card"

    with pytest.raises(UserMessage, match="被回复"):
        run_query(conversation, event, ctx, "candidate_details", {})

    assert conversation.api.history_requests == []


def test_same_name_needs_disambiguation_and_ordinal_uses_batch_pair(scenario):
    conversation, event, ctx = scenario

    with pytest.raises(UserMessage, match="同名"):
        run_query(conversation, event, ctx, "candidate_details", {"scope": "mine", "candidate": "同名候选人"})

    result = run_query(conversation, event, ctx, "candidate_details", {"ordinal": 2, "question": "部署证据是什么？"})

    assert "负责部署和回滚" in content(result)
    assert len(conversation.api.questions) == 1
    assert conversation.api.questions[0][:2] == ("recent-batch", "same-id")
    assert ctx["dialogue"]["candidate"]["batch_id"] == "recent-batch"


def test_resolver_rejects_an_ordinal_conflicting_with_the_replied_card(scenario):
    conversation, event, ctx = scenario
    run_query(conversation, event, ctx, "search_candidates", {"scope": "mine"})
    event["reply_context"] = {"case_id": "previous-case"}

    with pytest.raises(UserMessage, match="候选人"):
        resolve_candidate(conversation, event, ctx, {"ordinal": 2})


def test_candidate_pronoun_requires_clarification_after_multiple_matches(scenario):
    conversation, event, ctx = scenario
    run_query(conversation, event, ctx, "search_candidates", {"scope": "mine", "limit": 1})

    with pytest.raises(UserMessage, match="候选人"):
        run_query(conversation, event, ctx, "candidate_details", {"question": "他为什么得这个分数？"})

    assert conversation.api.questions == []


def test_reply_to_cross_case_list_cannot_silently_prefer_active_candidate(scenario):
    conversation, event, ctx = scenario
    original = run_query(conversation, event, ctx, "search_candidates", {"scope": "mine"})
    run_query(conversation, event, ctx, "search_candidates", {"job": "数据工程"})
    event["reply_context"] = original["reference"]

    with pytest.raises(UserMessage, match="同名"):
        run_query(conversation, event, ctx, "candidate_details", {"candidate": "同名候选人"})

    assert ctx["active"] == "recent-case"


def test_owned_deleted_batch_is_reported_without_hiding_other_results(scenario):
    conversation, event, ctx = scenario
    del conversation.api.batches["previous-batch"]

    result = run_query(conversation, event, ctx, "search_candidates", {"scope": "mine"})

    assert "1 位" in content(result)
    assert "88 分" in content(result)
    assert "有 1 个批次" in content(result)


def test_progress_reads_current_snapshot_and_exposes_conditional_completion(scenario):
    conversation, event, ctx = scenario
    ctx["cases"]["recent-case"]["tasks"] = [task("working-batch", "数据工程", status="processing", total=4)]

    active = run_query(conversation, event, ctx, "get_progress", {})
    conversation.api.snapshots["working-batch"].update(status="done", queue_status="done", completed=4,
                                                       history_saved=True)
    archived = run_query(conversation, event, ctx, "get_progress", {})

    assert "2 / 4" in content(active)
    assert active["_task_completed"] is False
    assert "4 / 4" in content(archived)
    assert archived["_task_completed"] is True


def test_search_can_read_known_archive_before_completion_card_updates_workflow_state(scenario):
    conversation, event, ctx = scenario
    ctx["cases"]["recent-case"]["tasks"][0]["status"] = "processing"
    conversation.api.snapshots["recent-batch"] = {"status": "done", "history_saved": True, "completed": 1}

    progress = run_query(conversation, event, ctx, "get_progress", {})
    search = run_query(conversation, event, ctx, "search_candidates", {})

    assert progress["_task_completed"] is True
    assert "88 分" in content(search)
    assert ctx["cases"]["recent-case"]["tasks"][0]["status"] == "processing"


def test_pending_excludes_completed_cases_and_list_jobs_can_stay_in_owned_scope(scenario):
    conversation, event, ctx = scenario
    ctx["cases"]["recent-case"]["files"] = [{"name": "new.pdf"}]

    pending = run_query(conversation, event, ctx, "get_pending", {"scope": "mine"})
    owned_jobs = run_query(conversation, event, ctx, "list_jobs", {"scope": "mine"})

    assert "数据工程" in content(pending)
    assert "AI 应用开发" not in content(pending)
    assert "AI 应用开发" in content(owned_jobs)
    assert "数据工程" in content(owned_jobs)
    assert "共享测试岗位" not in content(owned_jobs)
