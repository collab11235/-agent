import io
import json
import os
import time
from uuid import uuid4
from zipfile import ZipFile

import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents import resume_agent
from core.config import get_settings
from server.routes.history import router
from server.storage import history


def test_history_reports_download_saved_selection(monkeypatch):
    batch_id = uuid4()

    def candidate(score, summary):
        return {
            "candidate_id": str(uuid4()), "file_name": "sample.docx", "name": "同名/候选人",
            "score": score, "analysis": {
                "fit_score": score, "explanation": [], "report": {"summary": summary},
            } if summary else None,
        }

    unscored = candidate(None, None)
    low = candidate(0, "Stored report for lower score")
    high = candidate(95, "Stored report for higher score")
    pending = candidate(None, "Stored report awaiting review")
    batch = {"role": "Engineer", "theme": "General", "candidates": [unscored, low, pending, high]}
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_batch", lambda key: batch if key == batch_id else None)

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url = f"/api/history/{batch_id}"
        candidates = client.get(url).json()["candidates"]
        assert [item["score"] for item in candidates] == [95, 0, None, None]
        assert client.get(f"{url}/report/{high['candidate_id']}.pdf").status_code in (404, 422)

        selected = client.post(f"{url}/reports", json={
            "candidate_ids": [low["candidate_id"], low["candidate_id"]], "formats": ["html"],
        })
        assert selected.status_code == 200, selected.text
        assert selected.headers["content-type"] == "application/zip"
        assert selected.headers["cache-control"] == "no-store"
        with ZipFile(io.BytesIO(selected.content)) as archive:
            names = archive.namelist()
            assert len(names) == 1 and names[0].endswith(".html")
            assert b"Stored report for lower score" in archive.read(names[0])

        all_reports = client.post(f"{url}/reports", json={
            "candidate_ids": [low["candidate_id"], pending["candidate_id"], high["candidate_id"]],
            "formats": ["html", "docx"],
        })
        assert all_reports.status_code == 200, all_reports.text
        with ZipFile(io.BytesIO(all_reports.content)) as archive:
            names = archive.namelist()
            assert len(set(names)) == 6
            assert all("/" not in name and "\\" not in name for name in names)
            summaries = ("Stored report for higher score", "Stored report for lower score", "Stored report awaiting review")
            assert [name.rsplit(".", 1)[-1] for name in names] == ["html", "docx"] * 3
            for index, summary in enumerate(summaries):
                html_name, word_name = names[index * 2:index * 2 + 2]
                assert summary.encode() in archive.read(html_name)
                doc = Document(io.BytesIO(archive.read(word_name)))
                assert summary in "\n".join(paragraph.text for paragraph in doc.paragraphs)
        for candidate_id in (unscored["candidate_id"], str(uuid4())):
            assert client.post(f"{url}/reports", json={
                "candidate_ids": [high["candidate_id"], candidate_id], "formats": ["html"],
            }).status_code == 404
        for formats in ([], ["pdf"]):
            assert client.post(f"{url}/reports", json={
                "candidate_ids": [high["candidate_id"]], "formats": formats,
            }).status_code == 422
        assert client.post(f"{url}/reports", json={"candidate_ids": [], "formats": ["docx"]}).status_code == 422


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_completed_batch_survives_session_cleanup(tmp_path, monkeypatch):
    from server.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resume_agent, "_eval_cache", {})
    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: "evaluate")

    async def synthetic_model(chain, inputs):
        return {"resume": {"personal_info": {"first_name": "Sample", "email": "sample@example.invalid"}},
                "scores": [{"name": "python", "score": 88, "reason": "报告自动化",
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
            assert saved["configuration"]["scoring_schema"]["dimensions"] == [
                {**schema["dimensions"][0], "anchors": []},
            ]
            assert candidate["score"] == 88 and "email" not in candidate
            review_url = f"/api/history/{sid}/candidates/{candidate['candidate_id']}/review"
            review = {"revision": 0, "note": "待补充上次发布记录", "questions": {
                "common-0": {"status": "verified", "note": "候选人说清了回滚职责"},
            }}
            updated = client.put(review_url, json=review)
            assert updated.status_code == 200, updated.text
            assert updated.json() == {**review, "revision": 1}
            assert client.put(review_url, json=review).status_code == 409
            assert client.put(review_url, json={**review, "revision": 1, "questions": {
                "common-6": {"status": "verified", "note": ""},
            }}).status_code == 422
            saved = client.get(f"/api/history/{sid}").json()
            assert saved["candidate_reviews"][candidate["candidate_id"]] == updated.json()
            report_url = f"/api/history/{sid}/report/{candidate['candidate_id']}"
            html = client.get(report_url + ".html")
            assert html.status_code == 200 and "Candidate built recurring Python reports" in html.text
            assert client.get(report_url + ".docx").content.startswith(b"PK")
            assert client.get(report_url + ".pdf").status_code in (404, 422)

            from server.routes import history as history_routes

            async def interview_model(chain, inputs):
                return {"dimensions": [
                    {"name": "python", "score": 95, "reason": "说明了本人如何验证报表结果。",
                     "exchange_index": 1, "quote": "用抽样对账验证输出"},
                ], "follow_ups": ["确认抽样范围"]}

            monkeypatch.setattr(history_routes, "build_chain", lambda *args: None, raising=False)
            monkeypatch.setattr(history_routes, "invoke_with_retry", interview_model, raising=False)
            monkeypatch.setattr(history_routes, "get_model_config", lambda: type("Config", (), {"has_api_key": True})(), raising=False)
            interview_url = f"/api/history/{sid}/candidates/{candidate['candidate_id']}/interview"
            exchanges = [{"kind": "interviewer", "question": "怎样核对报表？", "answer": "用抽样对账验证输出。"},
                         {"kind": "candidate", "question": "团队怎么验收？", "answer": "会安排复核。"}]
            draft = client.post(interview_url, json={"revision": 0, "exchanges": exchanges})
            assert draft.status_code == 200, draft.text
            assert draft.json()["draft"]["dimensions"][0]["original_score"] == 88
            assert draft.json()["draft"]["dimensions"][0]["suggestion"]["score"] == 95
            assert not draft.json().get("confirmed")
            confirmed = client.post(interview_url + "/confirm", json={"revision": 1, "dimensions": ["python"]})
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["confirmed"]["score"] == 95
            assert client.post(interview_url + "/confirm", json={"revision": 1, "dimensions": ["python"]}).status_code == 409
            after = client.get(f"/api/history/{sid}").json()
            assert after["candidates"][0]["score"] == 88
            assert after["interview_reviews"][candidate["candidate_id"]]["confirmed"]["exchanges"] == [
                {**row, "reference": "", "matched_question": None} for row in exchanges
            ]

            assert client.delete(f"/api/history/{sid}").status_code == 204
            assert client.get(report_url + ".html").status_code == 404
        finally:
            if sid:
                client.delete(f"/api/history/{sid}")
            client.delete(f"/api/jobs/saved/{name}")
