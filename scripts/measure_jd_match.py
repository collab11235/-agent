"""Compare independently labeled JD cases with the application's evaluation results."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


VERDICTS = {
    "strong": "advance", "moderate": "advance", "needs_review": "review",
    "low": "mismatch", "gate_conflict": "mismatch",
}


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def measure(gold, batches):
    candidates = {}
    for batch in batches:
        for result in batch["results"]:
            key = result["file_name"]
            if key in candidates:
                raise ValueError(f"结果中有重复文件标识：{key}")
            candidates[key] = result
    if not gold or len({item["file_name"] for item in gold}) != len(gold):
        raise ValueError("人工标签不能为空，文件标识必须唯一。")

    labels = defaultdict(Counter)
    requirements = Counter()
    scored = Counter()
    criterion_labels = {"supported", "partial", "missing", "conflict"}
    role_labels = set(VERDICTS.values())
    for item in gold:
        expected = item["decision"]
        if expected not in role_labels:
            raise ValueError(f"无效人工结论：{expected}")
        analysis = candidates.get(item["file_name"], {}).get("analysis") or {}
        match_summary = analysis.get("match_summary") or {}
        decision = VERDICTS.get(match_summary.get("verdict"), "unavailable")
        labels[expected][decision] += 1
        scored["outputs"] += decision != "unavailable"
        scored["false_rejects"] += expected == "advance" and decision == "mismatch"
        scored["missed_advances"] += expected == "advance" and decision != "advance"
        checks = {check["requirement"]: check for check in analysis.get("required_checks", [])}
        for name, label in item.get("requirements", {}).items():
            if label not in criterion_labels:
                raise ValueError(f"无效人工证据标签：{label}")
            check = checks.get(name, {})
            predicted = "unverified" if check.get("evidence_status") == "unverified" else check.get("status")
            requirements["total"] += 1
            requirements["correct"] += predicted == label
            requirements["gold_supported"] += label == "supported"
            requirements["predicted_supported"] += predicted == "supported"
            requirements["true_supported"] += predicted == label == "supported"

    return {
        "candidate_cases": len(gold),
        "result_coverage": ratio(scored["outputs"], len(gold)),
        "decision_accuracy": ratio(sum(labels[k][k] for k in role_labels), len(gold)),
        "false_reject_rate": ratio(scored["false_rejects"], sum(labels["advance"].values())),
        "missed_advance_rate": ratio(scored["missed_advances"], sum(labels["advance"].values())),
        "decision_confusion": {key: dict(value) for key, value in labels.items()},
        "requirement_cases": requirements["total"],
        "requirement_accuracy": ratio(requirements["correct"], requirements["total"]),
        "evidence_recall": ratio(requirements["true_supported"], requirements["gold_supported"]),
        "evidence_precision": ratio(requirements["true_supported"], requirements["predicted_supported"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gold", type=Path)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    gold = json.loads(args.gold.read_text(encoding="utf-8-sig"))
    results = json.loads(args.results.read_text(encoding="utf-8-sig"))
    print(json.dumps(measure(gold, results if isinstance(results, list) else [results]), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
