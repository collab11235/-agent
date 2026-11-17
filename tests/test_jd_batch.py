import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.prompts import ChatPromptTemplate

from agents import jd_agent, scoring_schema_agent
from agents.llm_client import load_prompt
from agents.scoring_schema_agent import _validated_schema
from core.model_settings import ModelConfig
from models.schemas import JobDescriptionStructured
from server.routes import jobs


def test_jd_prompt_only_requires_the_description():
    template = load_prompt("jd_parsing")
    prompt = ChatPromptTemplate.from_messages([("system", template["system_template"]), ("human", template["human_template"])])
    assert prompt.input_variables == ["job_description"]
    assert len(prompt.format_messages(job_description="示例岗位")) == 2


def test_jd_model_empty_collections_are_normalized_without_inventing_requirements(monkeypatch):
    async def invoke(_chain, _inputs):
        return {"role_title": "示例运维工程师", "required_skills": ["Linux"], "preferred_skills": None,
                "responsibilities": None, "keywords": None, "weighting_signals": None}

    async def rubric(structured, _jd_id):
        return _validated_schema({}, structured)

    monkeypatch.setattr(jd_agent, "_cache", {})
    monkeypatch.setattr(jd_agent, "_get_jd_chain", lambda: None)
    monkeypatch.setattr(jd_agent, "invoke_with_retry", invoke)
    monkeypatch.setattr(jd_agent, "generate_scoring_schema", rubric)
    _, structured, schema = asyncio.run(jd_agent.parse_job_description("岗位：示例运维工程师。"))
    assert structured.required_skills == ["Linux"]
    assert structured.preferred_skills == structured.responsibilities == structured.keywords == []
    assert structured.weighting_signals == {}
    assert sum(row.max_points for row in schema.dimensions) == 100


def test_invalid_generated_weights_are_normalized():
    jd = JobDescriptionStructured(role_title="运维工程师", required_skills=["Linux"])
    dimensions = [
        {"name": name, "label": name, "description": "结合项目核对", "max_points": weight,
         "anchors": ["无证据", "有关键词", "参与交付", "负责关键环节", "成果可核对"]}
        for name, weight in [("delivery", 51), ("systems", 31), ("results", 21)]
    ]
    schema = _validated_schema({"dimensions": dimensions}, jd)
    assert [row.name for row in schema.dimensions] == ["delivery", "systems", "results"]
    assert [row.max_points for row in schema.dimensions] == [50, 30, 20]
    assert schema.dimensions[1].anchors == [
        "0 分：无证据", "1–7 分：有关键词", "8–15 分：参与交付", "16–22 分：负责关键环节", "23–30 分：成果可核对",
    ]

    dimensions[1]["name"] = "delivery"
    fallback = _validated_schema({"dimensions": dimensions}, jd)
    assert sum(row.max_points for row in fallback.dimensions) == 100
    assert fallback.generation_source == "fallback"
    assert "Linux" in fallback.dimensions[0].description
    assert all(len(row.anchors) == 5 for row in fallback.dimensions)


def test_small_scoring_dimension_uses_only_nonempty_score_ranges():
    from agents.analysis_theme import score_example_ranges

    assert score_example_ranges(3) == [("0 分", 0), ("1 分", 2), ("2 分", 3), ("3 分", 4)]


def test_generated_scoring_keeps_its_source_when_read_from_cache(monkeypatch):
    jd = JobDescriptionStructured(role_title="运维工程师")
    responses = iter([
        {"dimensions": [
            {"name": name, "label": name, "description": "结合项目核对", "max_points": weight}
            for name, weight in [("delivery", 50), ("systems", 30), ("results", 20)]
        ]},
        {"dimensions": []},
    ])

    async def invoke(_chain, _inputs):
        return next(responses)

    monkeypatch.setattr(scoring_schema_agent, "_schema_cache", {})
    monkeypatch.setattr(scoring_schema_agent, "get_model_config", lambda: ModelConfig("", "test-model", ""))
    monkeypatch.setattr(scoring_schema_agent, "_get_schema_chain", lambda: None)
    monkeypatch.setattr(scoring_schema_agent, "invoke_with_retry", invoke)
    for jd_hash, source in [("valid", "ai"), ("empty", "fallback")]:
        first = asyncio.run(scoring_schema_agent.generate_scoring_schema(jd, jd_hash))
        cached = asyncio.run(scoring_schema_agent.generate_scoring_schema(jd, jd_hash))
        assert first == cached
        assert cached.generation_source == source


def test_jd_batch_preserves_order_and_reports_individual_failures(monkeypatch):
    calls = []

    async def parse(text):
        calls.append(text)
        if text == "模型失败":
            raise RuntimeError("model unavailable")
        jd = JobDescriptionStructured(role_title=text)
        return "jd-id", jd, _validated_schema({}, jd)

    monkeypatch.setattr(jobs, "parse_job_description", parse)
    app = FastAPI()
    app.include_router(jobs.router)
    client = TestClient(app)
    response = client.post("/api/jobs/parse/batch", json={"jobs": [
        {"jd_text": text} for text in ["运维工程师", " ", "模型失败", " 运维工程师 "]
    ]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert [row["index"] for row in results] == [0, 1, 2, 3]
    assert results[0]["result"]["structured"]["role_title"] == "运维工程师"
    assert results[3]["result"] == results[0]["result"]
    assert results[1]["error"] == "请输入岗位描述。"
    assert results[2]["error"].startswith("模型未能完成岗位解析")
    assert sorted(calls) == ["模型失败", "运维工程师"]

    single = client.post("/api/jobs/parse", json={"jd_text": " 运维工程师 "})
    assert single.status_code == 200
    assert single.json() == results[0]["result"]
    assert client.post("/api/jobs/parse/batch", json={"jobs": [{"jd_text": "岗位"}] * 11}).status_code == 422
