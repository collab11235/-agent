from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from feishu_bot.conversation import Conversation, create_case, text
from feishu_bot.dialogue import run_dialogue


def setup(tmp_path: Path):
    api = Mock()
    conv = Conversation(api, Mock(), tmp_path, "http://127.0.0.1:8194")
    event = {"kind": "text", "chat_id": "chat", "tenant_key": "tenant", "open_id": "user",
             "message_id": "msg", "text": "这几份齐了，就按刚才说的那个岗跑吧"}
    ctx = {}
    case = create_case(event, ctx, "Python 后端")
    return api, conv, event, ctx, case


def test_colloquial_request_calls_existing_submit_tool(tmp_path, monkeypatch):
    api, conv, event, ctx, case = setup(tmp_path)
    api.interpret.return_value = {"kind": "tools", "calls": [{"name": "start_analysis", "arguments": {}}]}
    submit = Mock(return_value=text("已提交"))
    monkeypatch.setattr(conv, "queue_batch", submit)
    assert run_dialogue(conv, event, ctx, SimpleNamespace(default_scope="current")) == text("已提交")
    submit.assert_called_once_with(event, ctx, case)
    assert api.interpret.call_args.args[0] == event["text"]


def test_progress_condition_leaves_second_query_pending(tmp_path, monkeypatch):
    api, conv, event, ctx, _ = setup(tmp_path)
    api.interpret.return_value = {"kind": "tools", "calls": [
        {"name": "get_progress", "arguments": {}},
        {"name": "search_candidates", "arguments": {}, "requires_previous_completed": True},
    ]}
    scoped = Mock(return_value={**text("还在跑"), "_task_completed": False})
    monkeypatch.setattr("feishu_bot.dialogue.run_query", scoped)
    assert run_dialogue(conv, event, ctx, SimpleNamespace(default_scope="current")) == text("还在跑")
    assert [call.args[3] for call in scoped.call_args_list] == ["get_progress"]


def test_file_with_language_enabled_uses_existing_attachment_entry(tmp_path, monkeypatch):
    api, conv, event, ctx, _ = setup(tmp_path)
    conv.dialogue_preferences = lambda: SimpleNamespace(enabled=True)
    attach = Mock(return_value=text("已识别 PDF"))
    monkeypatch.setattr(conv, "attachment", attach)
    event["kind"] = "file"
    assert conv.handle(event, ctx) == text("已识别 PDF")
    attach.assert_called_once_with(event, ctx)
    api.interpret.assert_not_called()
