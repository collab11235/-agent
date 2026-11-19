"""Measure paired, uncached resume runs using provider-reported usage, without uploading a batch."""
import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from langchain_core.callbacks import BaseCallbackHandler

from agents.orchestrator import _build_initial_state
from agents.resume_agent import resume_graph
from core.model_settings import get_model_config, use_model_config


class ProviderCalls(BaseCallbackHandler):
    """Collect counts only. Resume text, model output and credentials are never stored."""
    run_inline = True

    def __init__(self):
        self.calls = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        self.calls[run_id] = {"node": (metadata or {}).get("langgraph_node"), "status": "started"}

    def on_llm_end(self, response, *, run_id, **kwargs):
        call = self.calls[run_id]
        call["status"] = "returned"
        usage = (response.llm_output or {}).get("token_usage") or {}
        message = response.generations[0][0].message
        normalized = getattr(message, "usage_metadata", None) or {}
        for key, provider_key in (("input", "prompt_tokens"), ("output", "completion_tokens"), ("total", "total_tokens")):
            value = usage.get(provider_key, normalized.get(key + "_tokens"))
            if isinstance(value, int):
                call[key] = value
        hit = usage.get("prompt_cache_hit_tokens")
        if hit is None:
            hit = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        if isinstance(hit, int):
            call["cached_input"] = hit

    def on_llm_error(self, error, *, run_id, **kwargs):
        self.calls[run_id]["status"] = type(error).__name__


def summarize(cases):
    calls = [call for case in cases for call in case["calls"]]
    if not cases or any(not case["calls"] for case in cases):
        raise ValueError("存在未采集到模型调用的样本，不能计算节省量。")
    return {
        "returned_tokens": {key: sum(call[key] for call in calls if key in call)
                            for key in ("input", "output", "total")},
        "calls_without_usage": sum(not all(k in call for k in ("input", "output", "total")) for call in calls),
        "model_calls": len(calls),
        "full_analysis_runs": sum(any(c["node"] == "evaluate" for c in case["calls"]) for case in cases),
        "full_reports": sum(case["report"] for case in cases),
        "outcomes": dict(Counter(case["stage"] for case in cases)),
    }


def compare(arms):
    on, off = arms["on"], arms["off"]
    if {c["sha256"] for c in on["cases"]} != {c["sha256"] for c in off["cases"]}:
        raise ValueError("两组样本不一致。")
    delta = off["returned_tokens"]["total"] - on["returned_tokens"]["total"]
    complete = all(arm["calls_without_usage"] == 0 and not arm["outcomes"].get("error")
                   for arm in (on, off))
    return {"full_analysis_runs_avoided": off["full_analysis_runs"] - on["full_analysis_runs"],
            "observed_token_delta": delta, "complete_comparison": complete,
            "net_tokens_saved": delta if complete else None,
            "seconds_saved": round(off["seconds"] - on["seconds"], 2)}


async def run(args):
    model = get_model_config()
    if not model.has_api_key:
        raise ValueError("未配置本机模型。")
    with httpx.Client(base_url=args.url, trust_env=False) as client:
        response = client.get(f"/api/history/{args.batch}")
        response.raise_for_status()
        snapshot = response.json()["configuration"]
    job = snapshot["job"]
    policy = job.get("prescreen") or {}
    if job.get("manual_prescreen_override") or not (policy.get("conditions") or policy.get("skip_unrelated")):
        raise ValueError("请选择含有效初筛条件的原批次。")
    files = sorted(p for p in args.samples.iterdir() if p.suffix.lower() in {".docx", ".pdf"} and p.is_file())
    if not 1 <= len(files) <= 20:
        raise ValueError("对照实验需要 1 至 20 份简历。")
    digests = {p: sha256(p.read_bytes()).hexdigest() for p in files}
    if len(set(digests.values())) != len(files):
        raise ValueError("对照样本有重复文件。")
    data = {"model": model.model, "job": snapshot["job_name"], "rules": policy,
            "batch": str(args.batch), "concurrency": args.concurrency, "arms": {}}
    with args.output.open("x", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False)

    def save():
        temp = args.output.with_suffix(".partial")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(args.output)

    for mode in ("on", "off"):
        arm = {"cases": []}
        data["arms"][mode] = arm
        gate = asyncio.Semaphore(args.concurrency)
        settings = dict(job, prescreen=policy if mode == "on" else {"conditions": [], "skip_unrelated": False})

        async def execute(index, path):
            async with gate:
                tracker = ProviderCalls()
                state = _build_initial_state(str(path), path.name, path.suffix[1:].lower(), str(uuid4()),
                                             str(uuid4()), settings, snapshot["scoring_schema"], force_reanalysis=True)
                started = perf_counter()
                with use_model_config(model):
                    result = await resume_graph.ainvoke(state, config={"callbacks": [tracker]})
                calls = list(tracker.calls.values())
                arm["cases"].append({"sample": index, "sha256": digests[path],
                                     "stage": result["stage"], "outcome": result.get("screening_outcome"),
                                     "report": bool((result.get("evaluation") or {}).get("report")),
                                     "seconds": round(perf_counter()-started, 2), "calls": calls})
                save()

        started = perf_counter()
        await asyncio.gather(*(execute(i, path) for i, path in enumerate(files, 1)))
        arm["seconds"] = round(perf_counter()-started, 2)
        arm["cases"].sort(key=lambda case: case["sample"])
        arm.update(summarize(arm["cases"]))
        save()
        print(mode, arm["returned_tokens"], arm["outcomes"], flush=True)
    data["comparison"] = compare(data["arms"])
    save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8193")
    parser.add_argument("--batch", required=True, type=UUID)
    parser.add_argument("--samples", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--concurrency", type=int, choices=range(1, 6), default=5)
    asyncio.run(run(parser.parse_args()))
