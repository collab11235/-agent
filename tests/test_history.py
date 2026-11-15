import io
import json
import os
import time
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient

from agents import resume_agent
from core.config import get_settings
from server.main import app


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_completed_batch_survives_session_cleanup(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resume_agent, "_extract_cache", {})
    monkeypatch.setattr(resume_agent, "_eval_cache", {})
    monkeypatch.setattr(resume_agent, "_get_resume_chain", lambda: "extract")
    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: "evaluate")

    async def synthetic_model(chain, inputs):
        if chain == "extract":
            return {"personal_info": {"first_name": "Sample", "email": "sample@example.invalid"}}
        return {"scores": [{"name": "python", "score": 88, "reason": "报告自动化",
                            "evidence": "Built Python reports"}],
                "report": {"summary": "Candidate built recurring Python reports."}}

    monkeypatch.setattr(resume_agent, "invoke_with_retry", synthetic_model)
    name = f"History smoke {uuid4().hex}"
    jd = "Build and maintain scheduled Python reports."
    schema = {"dimensions": [{"name": "python", "label": "Python", "description": jd, "max_points": 100}]}
    profile = {"name": name, "jd_text": jd, "structured": {"role_title": name}, "scoring_schema": schema}
    buffer = io.BytesIO()
    document = Document()
    document.add_paragraph("Sample Candidate. Built Python reports.")
    document.save(buffer)
    sid = None
    with TestClient(app) as client:
        assert client.post("/api/jobs/saved", json=profile).status_code == 200
        try:
            result = client.post("/api/resumes/process", data={
                "jd_text": jd, "saved_job_name": name, "analysis_theme_json": json.dumps({"preset": "general"}),
            }, files={"files": ("sample.docx", buffer.getvalue())})
            assert result.status_code == 200, result.text
            sid = result.json()["session_id"]
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                live = client.get(f"/api/resumes/results/{sid}").json()
                if live["status"] == "done":
                    break
                time.sleep(0.1)
            else:
                pytest.fail("Batch did not complete")

            assert live["history_saved"] is True
            assert client.delete(f"/api/resumes/session/{sid}").status_code == 200
            assert client.get(f"/api/resumes/results/{sid}").status_code == 404
            list_result = client.get("/api/history").json()
            summary = next(row for row in list_result["batches"] if row["id"] == sid)
            assert summary["counts"]["passed"] == 1
            assert "candidates" not in summary
            assert client.patch(f"/api/history/{sid}", json={
                "title": "Reviewed", "status": "reviewed", "note": "Checked evidence",
            }).status_code == 204
            saved = client.get(f"/api/history/{sid}").json()
            candidate = saved["candidates"][0]
            assert saved["status"] == "reviewed" and saved["note"] == "Checked evidence"
            assert saved["configuration"]["scoring_schema"] == schema
            assert candidate["score"] == 88 and "email" not in candidate
            report_url = f"/api/history/{sid}/report/{candidate['candidate_id']}"
            html = client.get(report_url + ".html")
            assert html.status_code == 200 and "Candidate built recurring Python reports" in html.text
            assert client.get(report_url + ".docx").content.startswith(b"PK")

            assert client.delete(f"/api/history/{sid}").status_code == 204
            assert client.get(report_url + ".html").status_code == 404
        finally:
            if sid:
                client.delete(f"/api/history/{sid}")
            client.delete(f"/api/jobs/saved/{name}")
