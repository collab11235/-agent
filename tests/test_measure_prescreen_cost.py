from types import SimpleNamespace
from uuid import uuid4

from scripts.measure_prescreen_cost import ProviderCalls, compare, summarize


def test_count_evaluation_once_per_resume_and_keep_uncounted_retries_visible():
    tracker = ProviderCalls()
    for _ in range(2):
        run_id = uuid4()
        tracker.on_chat_model_start({}, [], run_id=run_id, metadata={"langgraph_node": "evaluate"})
    tracker.on_llm_error(TimeoutError(), run_id=run_id)
    first = next(iter(tracker.calls))
    msg = SimpleNamespace(usage_metadata={"input_tokens": 8, "output_tokens": 4, "total_tokens": 12})
    tracker.on_llm_end(SimpleNamespace(llm_output={}, generations=[[SimpleNamespace(message=msg)]]), run_id=first)
    cases = [{"sha256": "a", "stage": "done", "report": True, "calls": list(tracker.calls.values())}]
    off = {"cases": cases, "seconds": 5, **summarize(cases)}
    assert off["full_analysis_runs"] == 1 and off["model_calls"] == 2
    assert off["calls_without_usage"] == 1 and off["returned_tokens"]["total"] == 12
    assert compare({"on": off, "off": off})["net_tokens_saved"] is None


def test_net_savings_include_screening_tokens_and_can_be_negative():
    def arm(calls):
        cases = [{"sha256": "a", "stage": "done", "report": True, "calls": calls}]
        return {"cases": cases, "seconds": 3, **summarize(cases)}

    full = {"node": "evaluate", "input": 8, "output": 4, "total": 12}
    check = {"node": "parse_file", "input": 2, "output": 1, "total": 3}
    result = compare({"on": arm([check, full]), "off": arm([full])})
    assert result["net_tokens_saved"] == -3 and result["full_analysis_runs_avoided"] == 0
