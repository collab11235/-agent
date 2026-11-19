from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.config import get_settings
from server.routes.history import router
from server.storage import history


def test_feedback_preserves_analysis_retries_and_rejects_changed_payload(monkeypatch):
    batch_id, candidate_id = uuid4(), uuid4()
    analysis = {"fit_score": 72, "dimensions": [{"name": "Delivery", "score": 12, "reason": "Participated"}]}
    details = {"candidates": [{"candidate_id": str(candidate_id), "analysis": deepcopy(analysis)}],
               "configuration": {"job_description": "Lead deployment"}}

    class Connection:
        def execute(self, sql, params):
            if sql.startswith("SELECT details"):
                return self
            assert sql.startswith("UPDATE")
            details.update(params[0].obj)
            return self

        def fetchone(self):
            return [details]

    @contextmanager
    def connection():
        yield Connection()

    monkeypatch.setattr(history, "connection", connection)
    monkeypatch.setattr(history, "_initialize", lambda conn: None)
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    app = FastAPI()
    app.include_router(router)
    url = f"/api/history/{batch_id}/candidates/{candidate_id}/analysis-feedback"
    payload = {"request_id": str(uuid4()), "kind": "overstated", "section": "dimensions", "index": 0,
               "note": "Participation does not establish ownership", "evidence": "Participated"}
    with TestClient(app) as client:
        first = client.post(url, json=payload)
        assert first.status_code == 200
        assert first.json()["item_snapshot"] == analysis["dimensions"][0]
        assert client.post(url, json=payload).json() == first.json()
        assert len(details["analysis_feedback"][str(candidate_id)]) == 1
        assert client.post(url, json={**payload, "note": "Changed"}).status_code == 409
        assert client.post(url, json={**payload, "request_id": str(uuid4()), "index": 5}).status_code == 422
        assert client.post(url, json={**payload, "note": "   "}).status_code == 422
        assert client.post(url, json={**payload, "kind": "unknown"}).status_code == 422
        assert client.post(url.replace(str(candidate_id), str(uuid4())), json=payload).status_code == 404
        # New interview facts remain feedback until the separate confirmation flow is used.
        assert client.post(url, json={**payload, "request_id": str(uuid4()), "kind": "new_information"}).status_code == 200
    assert details["candidates"][0]["analysis"] == analysis
    assert "interview_reviews" not in details
    details["configuration"]["job_description"] = "Changed later"
    assert first.json()["configuration_snapshot"]["job_description"] == "Lead deployment"


def test_feedback_review_and_export_only_confirmed_errors(monkeypatch):
    batch_id, candidate_id = uuid4(), uuid4()
    feedback_id = uuid4()
    records = [
        {"request_id": str(feedback_id), "kind": "overstated", "status": "pending_review"},
        {"request_id": str(uuid4()), "kind": "new_information", "status": "accepted"},
        {"request_id": str(uuid4()), "kind": "missed_evidence", "status": "dismissed"},
    ]
    details = {"analysis_feedback": {str(candidate_id): records}}

    class Connection:
        def execute(self, sql, params):
            if sql.startswith("UPDATE"):
                details.update(params[0].obj)
            return self

        def fetchone(self):
            return [details]

    @contextmanager
    def connection():
        yield Connection()

    monkeypatch.setattr(history, "connection", connection)
    monkeypatch.setattr(history, "_initialize", lambda conn: None)
    monkeypatch.setattr(history, "get_batch", lambda key: details if key == batch_id else None)
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        export = f"/api/history/{batch_id}/analysis-feedback/dataset"
        assert client.get(export).json()["samples"] == []
        url = f"/api/history/{batch_id}/candidates/{candidate_id}/analysis-feedback/{feedback_id}"
        assert client.put(url, json={"status": "accepted", "reason": "Checked original evidence"}).status_code == 200
        response = client.get(export)
        assert response.headers["cache-control"] == "no-store"
        assert len(response.json()["samples"]) == 1
        assert response.json()["samples"][0]["request_id"] == str(feedback_id)
        assert client.put(url, json={"status": "invalid"}).status_code == 422
        assert client.put(url.replace(str(candidate_id), str(uuid4())), json={"status": "accepted", "reason": "Checked original evidence"}).status_code == 404
        assert client.put(url, json={"status": "dismissed", "reason": "Duplicate evidence"}).status_code == 200
        assert client.get(export).json()["samples"] == []


@pytest.mark.skipif(not __import__("os").environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_feedback_database_roundtrip_and_candidate_deletion(monkeypatch):
    import os
    from models.schemas import CandidateResult, SessionInfo, EvaluationResult, DimensionScore
    monkeypatch.setattr(get_settings(), "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    batch_id, candidate_id = uuid4(), uuid4()
    candidate = CandidateResult(candidate_id=str(candidate_id), file_name="synthetic.docx", stage="done", score=72,
        analysis=EvaluationResult(fit_score=72, explanation=[], dimensions=[DimensionScore(name="Delivery",score=12,reason="Participated")]))
    history.save_batch(SessionInfo(session_id=str(batch_id), jd_hash="synthetic", total_files=1), [candidate], {"job_name":"Synthetic job"}, 0)
    payload = {"request_id":str(uuid4()),"kind":"overstated","section":"dimensions","index":0,"note":"Participation", "evidence":""}
    try:
        saved = history.save_analysis_feedback(batch_id,candidate_id,payload)
        assert history.save_analysis_feedback(batch_id,candidate_id,payload) == saved
        assert len(history.get_batch(batch_id)["analysis_feedback"][str(candidate_id)]) == 1
        history.review_analysis_feedback(batch_id,candidate_id, __import__("uuid").UUID(payload["request_id"]),"accepted")
        assert history.get_batch(batch_id)["analysis_feedback"][str(candidate_id)][0]["status"] == "accepted"
        assert history.delete_candidate(batch_id,candidate_id)
        assert history.get_batch(batch_id) is None
    finally:
        history.delete_batch(batch_id)


def test_feedback_expected_labels_validate_types_and_legacy_defaults():
    from models.analysis_feedback import AnalysisFeedback
    from pydantic import ValidationError
    payload = dict(request_id=uuid4(), kind="overstated", section="required_checks", index=0, note="Correction")
    assert AnalysisFeedback(**payload).expected_status is None
    assert AnalysisFeedback(**payload, expected_status="partial").expected_status == "partial"
    with pytest.raises(ValidationError):
        AnalysisFeedback(**payload, expected_score=20)
    with pytest.raises(ValidationError):
        AnalysisFeedback(**{**payload, "kind": "new_information"}, expected_status="partial")
    with pytest.raises(ValidationError):
        AnalysisFeedback(**{**payload, "section": "dimensions"}, expected_score=2.5)
