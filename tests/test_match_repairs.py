import asyncio
import warnings

from agents.evidence import locate_quote, verified_quotes
from agents import evidence_repair
from agents.interview_review import BROWSER_REQUIREMENT, jd_requirement_warnings, metric_conflict_questions, prioritize_questions, required_items, verify_requirements
from agents.llm_client import ModelCallError, invoke_with_retry
from models.schemas import DimensionScore, InterviewQuestion, JobDescriptionStructured, RequirementCheck, ScoringSchema
from tools.parse_result import SourcePart


def test_report_serializes_secondary_evidence_in_scores_and_projects(monkeypatch):
    from agents import resume_agent
    from agents.orchestrator import _build_initial_state

    parts = [SourcePart("第 1 页", "部署检索服务", 1), SourcePart("第 2 页", "验证故障恢复", 2)]
    evidence = {"evidence": parts[0].text, "evidence_parts": [parts[1].text]}
    rubric = {"dimensions": [{"name": "ops", "label": "运维", "description": "服务交付", "max_points": 100}]}
    state = _build_initial_state("", "sample.pdf", "pdf", "test", "candidate", {"role_title": "服务开发"}, rubric)
    state.update(raw_text="\n".join(p.text for p in parts), source_parts=parts)

    async def reply(chain, inputs):
        return {"resume": {}, "scores": [{"name": "ops", "score": 80, "reason": "原文支持", **evidence}],
                "report": {"summary": "服务开发", "project_matches": [
                    {"title": "检索服务", "relation": "direct", "relevance": "交付与验证", **evidence}]}}

    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: None)
    monkeypatch.setattr(resume_agent, "invoke_with_retry", reply)
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message="Pydantic serializer warnings.*", category=UserWarning)
        result = asyncio.run(resume_agent.evaluate_node(state))
    evaluation = result["evaluation"]
    for row in (evaluation["dimensions"][0], evaluation["report"]["project_matches"][0]):
        assert row["evidence_refs"][0]["location"]["page"] == 2


def test_pdf_formatting_recovers_exact_page_excerpt_without_removing_meaningful_punctuation():
    parts = [SourcePart("第 1 页", "使⽤ ＬａｎｇGraph 编排\n工作流\n技能 C++", 1)]
    evidence, location = locate_quote("使用 LangGraph 编排工作流", parts)
    assert evidence == "使⽤ ＬａｎｇGraph 编排\n工作流"
    assert location.page == 1
    assert locate_quote("技能 C#", parts) is None
    assert locate_quote("使用 LangGraph 技能", parts) is None


def test_multiple_quotes_keep_separate_pages_and_reject_one_unverified_part():
    parts = [SourcePart("第 1 页", "搭建工作流", 1), SourcePart("第 2 页", "验证故障恢复", 2)]
    assert [loc.page for _, loc in verified_quotes("搭建工作流", ["验证故障恢复"], parts)] == [1, 2]
    assert verified_quotes("搭建工作流 验证故障恢复", [], parts) == []
    assert verified_quotes("搭建工作流", ["不存在"], parts) == []
    checks = verify_requirements(["恢复"], [
        RequirementCheck(requirement="恢复", status="supported", evidence="不存在"),
    ], parts, set())
    assert checks[0].status == "missing" and checks[0].evidence_status == "unverified"


def test_jd_alternatives_and_conflicting_education_are_not_independent_requirements():
    job = JobDescriptionStructured(role_title="工作流开发", required_skills=["JavaScript", "TypeScript", "Codex", "Claude Code"],
                                   education_requirements={"level": "Bachelor's", "required": True})
    jd = "条件：1-3年 / 本科\n任职要求：大专及以上学历。\n至少掌握Javascript、Typrscript一门。\n有 Codex、Claude Code 等 AI 编程工具实操经验。"
    assert required_items(job, [], jd) == ["JavaScript 或 TypeScript（至少一门）", "AI 编程工具实操（如 Codex 或 Claude Code）"]
    assert jd_requirement_warnings(jd)
    assert required_items(job, [], "")[-1] == "Bachelor's"


def test_model_permission_error_is_not_retried():
    class RejectedChain:
        calls = 0

        async def ainvoke(self, _):
            self.calls += 1
            raise ModelCallError(403)

    chain = RejectedChain()
    try:
        asyncio.run(invoke_with_retry(chain, {}))
    except ModelCallError as err:
        assert err.authorization_failed
    else:
        raise AssertionError("Expected model permission error")
    assert chain.calls == 1


def test_model_transport_failure_recovers_after_the_regular_retry_limit(monkeypatch):
    import httpx
    from openai import APIConnectionError
    from agents import llm_client
    from core.model_settings import ModelConfig

    monkeypatch.setattr(llm_client.settings, "MAX_LLM_RETRIES", 3)
    monkeypatch.setattr(llm_client.settings, "MAX_LLM_TRANSPORT_RETRIES", 5)
    monkeypatch.setattr(llm_client.settings, "LLM_RETRY_MAX_WAIT", 0)
    monkeypatch.setattr(llm_client, "get_model_config",
                        lambda: ModelConfig("https://example.invalid/v1", "synthetic", "test-key"))

    class UnstableConnection:
        calls = 0

        async def ainvoke(self, _):
            self.calls += 1
            if self.calls <= 3:
                raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid/v1"))
            return {"ok": True}

    chain = UnstableConnection()
    assert asyncio.run(invoke_with_retry(chain, {})) == {"ok": True}
    assert chain.calls == 4


def test_browser_competency_is_grouped_and_asked_once():
    job = JobDescriptionStructured(role_title="开发", required_skills=["HTTP", "浏览器请求抓取", "开发者工具抓包分析"])
    assert required_items(job, [], "负责使用浏览器及开发者工具抓包分析") == [BROWSER_REQUIREMENT]
    checks = [RequirementCheck(requirement=BROWSER_REQUIREMENT, status="missing")]
    items = [InterviewQuestion(topic="jd", target=target, question=f"怎么做{target}")
             for target in ("浏览器请求抓取", "开发者工具抓包", "HTTP")]
    assert len(prioritize_questions(items, checks)) == 1


def test_quantitative_result_conflict_yields_specific_followup():
    source = "将数据筛选时间从人工 1 小时压缩至 2 分钟。\n数据筛选效率提升 90%+（从 1 小时压缩至 5 分钟）。"
    question = metric_conflict_questions([SourcePart("第 3 页", source, 3)])[0]
    assert "2 分钟" in question.question and "5 分钟" in question.question
    assert question.location.page == 3
    assert not metric_conflict_questions([SourcePart("第 1 页", source.replace("5 分钟", "120 秒"), 1)])


def test_repair_reselects_only_failed_dimensions_and_does_not_raise_points(monkeypatch):
    from types import SimpleNamespace
    import json

    calls = []

    class Chain:
        async def ainvoke(self, payload):
            calls.append(json.loads(payload["repair_json"]))
            return {"scores": [
                {"name": "first", "score": 25, "reason": "负责上线", "citations": [{"page": "P1", "start": 1, "end": 1}]},
                {"name": "second", "score": 41, "reason": "超出原分", "citations": [{"page": "P1", "start": 1, "end": 1}]},
            ]}

    monkeypatch.setattr(evidence_repair, "get_model_config", lambda: SimpleNamespace(has_api_key=True))
    monkeypatch.setattr(evidence_repair, "build_chain", lambda *_: Chain())
    rows = [DimensionScore(name="first", score=30, reason="尚未定位", evidence="无法匹配"),
            DimensionScore(name="second", score=40, reason="尚未定位", evidence="无法匹配"),
            DimensionScore(name="third", score=10, reason="已核对", evidence="本人负责上线")]
    rubric = ScoringSchema(dimensions=[
        {"name": name, "label": name, "description": "交付", "max_points": points}
        for name, points in [("first", 35), ("second", 45), ("third", 20)]
    ])
    result = asyncio.run(evidence_repair.repair_scores(rows, rubric, [SourcePart("第 1 页", "本人负责上线", 1)]))
    assert [item.score for item in result] == [25, 40, 10]
    assert result[0].evidence == "本人负责上线"
    assert result[1].evidence == "本人负责上线"
    assert len(calls) == 1
    assert [item["dimension"]["name"] for item in calls[0]["dimensions"]] == ["first", "second"]
