"""Compare frozen human feedback labels against two saved batch JSON exports."""
import argparse
import hashlib
import json
from pathlib import Path


def results_by_identity(batch):
    rows = batch.get("candidates", batch.get("results", []))
    result = {}
    for row in rows:
        for identity in (row.get("candidate_id"), row.get("resume_fingerprint")):
            if identity:
                if identity in result and result[identity] is not row:
                    raise ValueError("Duplicate candidate identity in batch")
                result[identity] = row
    return result


def judge(samples, batch):
    rows = results_by_identity(batch)
    metrics = {"cases": len(samples), "available": 0, "status_cases": 0, "status_correct": 0,
               "score_cases": 0, "score_absolute_error": 0}
    cases = []
    for sample in samples:
        identity = sample.get("resume_fingerprint") or sample["candidate_id"]
        row = rows.get(identity, {})
        configuration = batch.get("configuration", {})
        for field in ("job_description", "scoring_schema", "hard_gates", "score_lines", "decision_policy"):
            original = sample.get("configuration_snapshot", {}).get(field)
            actual = configuration.get(field)
            if field == 'hard_gates':
                original, actual = sorted(original or []), sorted(actual or [])
            elif field == 'score_lines':
                original = original or {'excellent_above': 80, 'mismatch_below': 60}
                actual = actual or {'excellent_above': 80, 'mismatch_below': 60}
            elif field == 'decision_policy':
                original, actual = original or 'legacy', actual or 'legacy'
            if original is not None and actual != original:
                raise ValueError("Job criteria differ from frozen feedback labels")
        expected_status = sample.get("expected_status")
        expected_score = sample.get("expected_score")
        field = "score" if sample["section"] == "dimensions" else "status"
        name_field = "name" if field == "score" else "requirement"
        name = sample["item_snapshot"].get(name_field)
        matches = [item for item in (row.get("analysis") or {}).get(sample["section"], [])
                   if name and item.get(name_field) == name]
        prediction = matches[0].get(field) if len(matches) == 1 else None
        expected = expected_score if field == "score" else expected_status
        available = (isinstance(prediction, (int, float)) and not isinstance(prediction, bool)
                     and 0 <= prediction <= 100) if field == "score" else prediction in {"supported", "partial", "missing", "conflict"}
        metrics["available"] += available
        if field == "score":
            metrics["score_cases"] += 1
            # Missing predictions receive the maximum error and also fail coverage.
            metrics["score_absolute_error"] += abs(prediction - expected) if available else 100
        else:
            metrics["status_cases"] += 1
            metrics["status_correct"] += available and prediction == expected
        cases.append({"case_id": sample["request_id"], "expected": expected, "predicted": prediction,
                      "available": available, "correct": available and prediction == expected})
    return {**metrics, "details": cases}


def compare(dataset, baseline, candidate, baseline_version, candidate_version):
    if not baseline_version.strip() or not candidate_version.strip() or baseline_version == candidate_version:
        raise ValueError("Provide distinct baseline and candidate version names")
    all_samples = dataset.get('samples')
    if not isinstance(all_samples, list) or not all(isinstance(s, dict) for s in all_samples):
        raise ValueError('Invalid sample list')
    for batch in (baseline, candidate):
        rows = batch.get('candidates', batch.get('results'))
        if not isinstance(rows, list) or not isinstance(batch.get('configuration', {}), dict):
            raise ValueError('Invalid batch structure')
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('analysis') or {}, dict):
                raise ValueError('Invalid candidate structure')
            for section in ('dimensions', 'required_checks', 'customer_checks'):
                items = (row.get('analysis') or {}).get(section, [])
                if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                    raise ValueError('Invalid analysis items')
    for s in all_samples:
        if (not isinstance(s.get('request_id'), str) or not isinstance(s.get('candidate_id'), str)
            or not isinstance(s.get('item_snapshot'), dict) or not isinstance(s.get('configuration_snapshot', {}), dict)
            or s.get('section') not in ('dimensions', 'required_checks', 'customer_checks')):
            raise ValueError('Invalid sample structure')
        if s.get('kind') not in ('missed_evidence', 'overstated', 'new_information') or s.get('status') not in ('pending_review', 'accepted', 'dismissed'):
            raise ValueError('Invalid feedback classification')
        if (s['section'] == 'dimensions' and s.get('expected_status') is not None
            or s['section'] != 'dimensions' and s.get('expected_score') is not None):
            raise ValueError('Label field does not match analysis section')
        if s.get('kind') != 'new_information' and s.get('status') == 'accepted':
            score = s.get('expected_score')
            if s['section'] == 'dimensions' and score is not None:
                if type(score) is not int or not 0 <= score <= 100:
                    raise ValueError('Invalid human score')
            elif s.get('expected_status') is not None and s['expected_status'] not in ('supported', 'partial', 'missing', 'conflict'):
                raise ValueError('Invalid human status')
    samples = [item for item in all_samples if item.get("status") == "accepted"
               and item["kind"] != "new_information"
               and (item.get("expected_status") is not None or item.get("expected_score") is not None)]
    if not samples or len({item["request_id"] for item in samples}) != len(samples):
        raise ValueError("Need unique, confirmed, human-labeled cases")
    unique = {}
    for sample in samples:
        identity = sample.get("resume_fingerprint") or sample["candidate_id"]
        name_field = "name" if sample["section"] == "dimensions" else "requirement"
        criteria = json.dumps(sample.get("configuration_snapshot", {}), sort_keys=True, ensure_ascii=False)
        key = (identity, sample["section"], sample["item_snapshot"].get(name_field), criteria)
        prior = unique.get(key)
        expected = (sample.get("expected_status"), sample.get("expected_score"))
        if prior and (prior.get("expected_status"), prior.get("expected_score")) != expected:
            raise ValueError("Conflicting human labels for the same analysis item")
        unique[key] = sample
    samples = list(unique.values())
    old = judge(samples, baseline)
    new = judge(samples, candidate)
    changes = []
    for sample, before, after in zip(samples, old['details'], new['details']):
        expected = before['expected']
        def error(row):
            if not row['available']:
                return 101
            return abs(row['predicted'] - expected) if sample['section'] == 'dimensions' else int(not row['correct'])
        a, b = error(before), error(after)
        changes.append({'case_id': sample['request_id'], 'requirement': sample['item_snapshot'].get('requirement') or sample['item_snapshot'].get('name'),
                        'evidence': sample.get('evidence') or sample['item_snapshot'].get('evidence', ''), 'expected': expected,
                        'baseline': before['predicted'], 'candidate': after['predicted'],
                        'change': 'improved' if b < a else 'regressed' if b > a else 'same'})
    no_regression = (new["available"] == len(samples) and new["status_correct"] >= old["status_correct"]
                     and new["score_absolute_error"] <= old["score_absolute_error"])
    improved = (new["available"] > old["available"] or new["status_correct"] > old["status_correct"]
                or new["score_absolute_error"] < old["score_absolute_error"])
    digest = hashlib.sha256(json.dumps(dataset, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    no_regression = no_regression and not any(c['change'] == 'regressed' for c in changes)
    return {"changes": changes, **{key: sum(c['change'] == key for c in changes) for key in ('improved', 'regressed', 'same')},
            "dataset_sha256": digest, "labeled_cases": len(samples), "excluded_cases": len(all_samples) - len(samples),
            "baseline_version": baseline_version, "candidate_version": candidate_version,
            "baseline": old, "candidate": new, "sample_check_passed": no_regression,
            "sample_improved": no_regression and improved,
            "release_status": "requires_human_review"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--baseline-version", required=True)
    parser.add_argument("--candidate-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))
    report = compare(read(args.dataset), read(args.baseline), read(args.candidate), args.baseline_version, args.candidate_version)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("labeled_cases", "sample_check_passed", "sample_improved", "release_status")}))


if __name__ == "__main__":
    main()
