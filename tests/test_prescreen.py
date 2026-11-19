import asyncio

import pytest

from agents import prescreen
from agents.llm_client import load_prompt


def test_prescreen_prompt_requests_json_for_json_object_provider():
    prompt = load_prompt("prescreen_check")
    assert "json" in prompt["system_template"].casefold()


@pytest.mark.parametrize(("model_result", "skip"), [
    ({"rule": "至少五年工作经验", "evidence": "三年工作经验", "reason": "未达到五年"}, True),
    ({"rule": "至少五年工作经验", "evidence": "两年工作经验", "reason": "未达到五年"}, False),
    ({"rule": "掌握 Java", "evidence": "三年工作经验", "reason": "岗位并无此条件"}, False),
    ({}, False),
])
def test_skipping_requires_a_confirmed_rule_and_original_evidence(monkeypatch, model_result, skip):
    async def reply(chain, inputs):
        return model_result

    monkeypatch.setattr(prescreen, "build_chain", lambda *_: object())
    monkeypatch.setattr(prescreen, "invoke_with_retry", reply)
    job = {"prescreen": {"conditions": ["至少五年工作经验"]}}
    result = asyncio.run(prescreen.screen_resume(job, "候选人自述有三年工作经验。"))
    assert bool(result) == skip
    if skip:
        assert "三年工作经验" in result and "至少五年工作经验" in result
