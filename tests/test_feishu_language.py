import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda


@pytest.fixture
def interpreter(monkeypatch):
    from agents import llm_client
    from core.model_settings import ModelConfig
    from server.routes import feishu_language

    config = ModelConfig("https://example.invalid", "synthetic", "unused")
    monkeypatch.setattr(feishu_language.feishu_settings, "load_config",
                        lambda: SimpleNamespace(internal_token="test-token"))
    monkeypatch.setattr(feishu_language, "get_model_config", lambda: config)

    def configure(result):
        def respond(prompt):
            return AIMessage(content=result(prompt))

        monkeypatch.setattr(llm_client, "_get_llm", lambda _: RunnableLambda(respond))
        app = FastAPI()
        app.include_router(feishu_language.router)
        return TestClient(app)

    return configure


def test_interpret_requires_internal_token_before_calling_model(interpreter):
    client = interpreter(lambda _: pytest.fail("unauthorized request reached the model"))
    response = client.post("/api/feishu/internal/interpret", json={"text": "你好"})
    assert response.status_code == 403


def test_interpret_returns_only_validated_conditional_calls(interpreter):
    def model_response(prompt):
        assert '"default_scope":"mine"' in prompt.to_messages()[-1].content
        assert "看看这批弄好没，完了给我看两个分最高的" in prompt.to_messages()[-1].content
        return json.dumps({"kind": "tools", "reply": "", "calls": [
            {"name": "get_progress", "arguments": {}},
            {"name": "search_candidates", "arguments": {"scope": "current", "sort": "score_desc", "limit": 2},
             "requires_previous_completed": True},
        ]})

    response = interpreter(model_response).post(
        "/api/feishu/internal/interpret",
        headers={"X-Hopewise-Internal-Token": "test-token"},
        json={"text": "看看这批弄好没，完了给我看两个分最高的", "context": {"default_scope": "mine"}},
    )
    assert response.status_code == 200
    assert response.json() == {"kind": "tools", "reply": "", "calls": [
        {"name": "get_progress", "arguments": {}, "requires_previous_completed": False},
        {"name": "search_candidates", "arguments": {"scope": "current", "sort": "score_desc", "limit": 2},
         "requires_previous_completed": True},
    ]}


def test_interpret_preserves_explicit_filter_removal(interpreter):
    arguments = {"inherit_filters": True, "min_score": None, "date_from": "2026-11-15"}
    client = interpreter(lambda _: json.dumps({"kind": "tools", "calls": [
        {"name": "search_candidates", "arguments": arguments},
    ]}))
    response = client.post("/api/feishu/internal/interpret", headers={"X-Hopewise-Internal-Token": "test-token"},
                           json={"text": "沿用上面的条件，去掉最低分，时间从 2026 年 11 月 15 日起"})
    assert response.status_code == 200
    assert response.json()["calls"][0]["arguments"] == arguments


def test_interpret_can_acknowledge_collection_without_starting_analysis(interpreter):
    client = interpreter(lambda _: '{"kind":"tools","calls":[{"name":"collection_wait"}]}')
    response = client.post("/api/feishu/internal/interpret", headers={"X-Hopewise-Internal-Token": "test-token"},
                           json={"text": "这几份你就先收一下，我后面还会传"})
    assert response.status_code == 200
    assert response.json()["calls"][0]["name"] == "collection_wait"


@pytest.mark.parametrize("calls", [
    [{"name": "delete_candidate", "arguments": {}}],
    [{"name": "search_candidates", "arguments": {"date_from": "昨天"}}],
    [{"name": "search_candidates", "arguments": {"date_from": "2026-11-21", "date_to": "2026-11-20"}}],
    [{"name": "search_candidates", "arguments": {"limit": "2"}}],
    [{"name": "search_candidates", "arguments": {"min_score": 91, "max_score": 80}}],
    [{"name": "compare_candidates", "arguments": {"interview_count": 61}}],
    [{"name": "start_analysis", "arguments": {"focus": "字" * 101}}],
    [{"name": "search_candidates", "arguments": {"unknown_filter": "private data"}}],
    [{"name": "search_candidates", "requires_previous_completed": True}],
    [{"name": "get_progress"}, {"name": "retry_task", "requires_previous_completed": True}],
    [{"name": "get_progress"}] * 4,
    [],
])
def test_model_response_rejects_invalid_tool_contract(calls):
    from pydantic import ValidationError

    from feishu_bot.language import LanguageDecision

    with pytest.raises(ValidationError):
        LanguageDecision.model_validate({"kind": "tools", "reply": "", "calls": calls})


def test_interpret_sanitizes_untrusted_model_output(interpreter):
    client = interpreter(lambda _: '{"kind":"chat","reply":"secret upstream content","calls":[{"name":"get_progress"}]}')
    response = client.post("/api/feishu/internal/interpret", headers={"X-Hopewise-Internal-Token": "test-token"},
                           json={"text": "你好"})
    assert response.status_code == 502
    assert "secret upstream content" not in response.text


@pytest.mark.parametrize(("name", "field"), [("parse_job", "job_text"), ("import_interview", "question")])
def test_interpret_rejects_invented_source_material(interpreter, name, field):
    client = interpreter(lambda _: json.dumps({"kind": "tools", "calls": [
        {"name": name, "arguments": {field: "模型补写的内容"}},
    ]}))
    response = client.post("/api/feishu/internal/interpret", headers={"X-Hopewise-Internal-Token": "test-token"},
                           json={"text": "把这段文字放进草稿：只保留这里的真实内容"})
    assert response.status_code == 502
    assert "模型补写的内容" not in response.text


def test_model_response_disallows_speculative_tool_replies():
    from pydantic import ValidationError

    from feishu_bot.language import LanguageDecision

    with pytest.raises(ValidationError):
        LanguageDecision.model_validate({"kind": "tools", "reply": "已经导入成功", "calls": [{"name": "import_interview"}]})


@pytest.mark.parametrize("body", [
    {"text": " "},
    {"text": "x" * 20001},
    {"text": "你好", "context": {"oversized": "x" * 12001}},
])
def test_interpret_rejects_unbounded_input(interpreter, body):
    client = interpreter(lambda _: pytest.fail("bad request reached the model"))
    response = client.post("/api/feishu/internal/interpret", headers={"X-Hopewise-Internal-Token": "test-token"}, json=body)
    assert response.status_code == 422
