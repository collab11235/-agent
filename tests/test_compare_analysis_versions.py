from copy import deepcopy

import pytest

from scripts.compare_analysis_versions import compare


def sample_data():
    sample = {"request_id": "case-1", "candidate_id": "person-1", "resume_fingerprint": "resume-hash",
              "kind": "overstated", "status": "accepted", "section": "required_checks", "index": 0,
              "item_snapshot": {"requirement": "Own deployment"}, "expected_status": "partial",
              "configuration_snapshot": {"job_description": "JD", "scoring_schema": {"dimensions": []}}}
    batch = {"configuration": sample["configuration_snapshot"], "candidates": [{"candidate_id": "new-person-id",
             "resume_fingerprint": "resume-hash", "analysis": {"required_checks": [
                 {"requirement": "Another condition", "status": "missing"},
                 {"requirement": "Own deployment", "status": "supported"}]}}]}
    return {"samples": [sample]}, batch


def test_compare_matches_resume_content_and_requirement_after_reordering():
    dataset, old = sample_data()
    new = deepcopy(old)
    new["candidates"][0]["analysis"]["required_checks"][1]["status"] = "partial"
    result = compare(dataset, old, new, "v1", "v2")
    assert result["sample_improved"] and result["sample_check_passed"]
    assert result["candidate"]["status_correct"] == 1
    assert result["release_status"] == "requires_human_review"
    assert len(result["dataset_sha256"]) == 64


def test_compare_missing_outputs_and_changed_criteria_cannot_pass():
    dataset, old = sample_data()
    missing = deepcopy(old)
    missing["candidates"] = []
    assert not compare(dataset, old, missing, "v1", "v2")["sample_check_passed"]
    changed = deepcopy(old)
    changed["configuration"]["job_description"] = "Different job"
    with pytest.raises(ValueError, match="criteria"):
        compare(dataset, old, changed, "v1", "v2")


def test_compare_excludes_new_information_and_requires_human_labels():
    dataset, old = sample_data()
    dataset["samples"][0]["kind"] = "new_information"
    with pytest.raises(ValueError, match="human-labeled"):
        compare(dataset, old, old, "v1", "v2")
    with pytest.raises(ValueError, match="distinct"):
        compare(dataset, old, old, "v1", "v1")


def test_repeated_feedback_counts_once_and_conflicting_labels_require_review():
    dataset, batch = sample_data()
    duplicate = {**dataset["samples"][0], "request_id": "case-2"}
    dataset["samples"].append(duplicate)
    result = compare(dataset, batch, batch, "v1", "v2")
    assert result["labeled_cases"] == 1 and result["excluded_cases"] == 1
    duplicate["expected_status"] = "supported"
    with pytest.raises(ValueError, match="Conflicting"):
        compare(dataset, batch, batch, "v1", "v2")
