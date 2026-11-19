from io import BytesIO
import json
import asyncio
import threading
import time
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from agents import resume_agent
from agents import orchestrator
from agents.llm_client import ModelCallError
from models.schemas import JobDescriptionStructured, ScoringSchema
from server.main import app
from server.routes import resumes


def docx_file(text):
    doc = Document()
    doc.add_paragraph(text)
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def pdf_file(text):
    stream = BytesIO()
    pdf = Canvas(stream)
    pdf.showPage()
    pdf.drawString(30, 760, text)
    pdf.save()
    return stream.getvalue()


def test_batch_requires_a_configured_model_before_saving_uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(resumes.settings, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(resumes.settings, "XAI_API_KEY", "your_xai_api_key_here")
    response = TestClient(app).post("/api/resumes/process", data={"jd_text": "Sample job"},
                                    files={"files": ("sample.docx", docx_file("Sample candidate"))})
    assert response.status_code == 422
    assert "配置模型 API" in response.json()["detail"]
    assert not (tmp_path / "uploads").exists()


def test_model_permission_failure_stops_queued_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resumes.settings, "XAI_API_KEY", "synthetic-key")
    monkeypatch.setattr(orchestrator, "_worker_limit", asyncio.Semaphore(1))
    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: None)
    calls = []

    async def job(_):
        return "test", JobDescriptionStructured(role_title="开发"), ScoringSchema(dimensions=[
            {"name": "delivery", "label": "交付", "description": "实际交付", "max_points": 100},
        ])

    async def denied(_, inputs):
        calls.append(inputs["resume_text"])
        raise ModelCallError(403)

    monkeypatch.setattr(resumes, "parse_job_description", job)
    monkeypatch.setattr(resume_agent, "invoke_with_retry", denied)
    with TestClient(app) as client:
        response = client.post("/api/resumes/process", data={"jd_text": "测试岗位", "force_reanalysis": "true"},
                               files=[("files", (f"{idx}.docx", docx_file(f"合成简历 {idx}"))) for idx in range(3)])
        assert response.status_code == 200
        path = f"/api/resumes/results/{response.json()['session_id']}"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            batch = client.get(path).json()
            if batch["status"] == "done":
                break
            time.sleep(.05)
        else:
            pytest.fail("Batch did not finish")
        assert len(calls) == 1
        assert batch["failed"] == 3
        assert sum("未提交分析" in row["error"] for row in batch["results"]) == 2



def test_retry_one_history_resume_uses_original_scoring_and_checks_file(tmp_path, monkeypatch):
    import hashlib

    original = docx_file("Synthetic candidate delivered Python automation.")
    fingerprint = hashlib.sha256(original).hexdigest()
    batch_id, candidate_id = uuid4(), uuid4()
    stored = {"candidate_id": str(candidate_id), "file_name": "original.docx", "stage": "error",
              "resume_fingerprint": fingerprint}
    configuration = {
        "job_name": "Original role", "job_description": "Original JD",
        "job": {"role_title": "Original role", "interview_focus": "Original focus",
                "score_lines": {"excellent_above": 84, "mismatch_below": 59}},
        "scoring_schema": {"dimensions": [
            {"name": "delivery", "label": "Delivery", "description": "Original rubric", "max_points": 100},
        ]},
    }
    monkeypatch.setattr(resumes.settings, "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resumes.settings, "XAI_API_KEY", "synthetic-key")
    monkeypatch.setattr(resumes, "get_batch", lambda key: {
        "role": "Original role", "configuration": configuration, "candidates": [stored],
    } if key == batch_id else None)
    monkeypatch.setattr(resumes, "get_original_resume", lambda *args: None)
    submitted = []

    def enqueue(task_id, payload):
        submitted.append(payload)
        return len(submitted) < 3

    monkeypatch.setattr(resumes.analysis_queue, "enqueue", enqueue)
    client = TestClient(app)
    uri = f"/api/resumes/history/{batch_id}/candidates/{candidate_id}/retry"
    assert client.post(uri).status_code == 422
    assert client.post(uri, files={"file": ("other.docx", docx_file("Wrong candidate"))}).status_code == 422
    assert not submitted
    response = client.post(uri, files={"file": ("original.docx", original)})
    assert response.status_code == 200, response.text
    assert submitted[0]["configuration"] == configuration
    assert submitted[0]["job"]["score_lines"]["excellent_above"] == 84
    assert submitted[0]["force_reanalysis"] and submitted[0]["retry_source"] == f"{batch_id}/{candidate_id}"
    assert submitted[0]["files"][0][2] == "docx"

    stored.update(stage="skipped", screening_outcome="duplicate")
    monkeypatch.setattr(resumes, "get_original_resume", lambda *args: ("original.docx", original))
    assert client.post(uri).status_code == 409 and len(submitted) == 1
    response = client.post(uri, data={"force_reanalysis": "true"})
    assert response.status_code == 200, response.text
    active = client.post(uri, data={"force_reanalysis": "true"})
    assert active.status_code == 409
    from pathlib import Path

    assert not Path(submitted[-1]["files"][0][0]).exists()


def test_batch_ranking_and_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resumes.settings, "XAI_API_KEY", "synthetic-key")
    monkeypatch.setattr(resume_agent, "_eval_cache", {})
    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: "evaluate")
    base = ScoringSchema(dimensions=[
        {"name": "python", "label": "Python", "description": "Python 自动化", "max_points": 100}
    ])

    calls = {"job": 0, "extract": 0, "evaluate": 0}
    release_slow = threading.Event()

    async def job(_):
        calls["job"] += 1
        return "demo", JobDescriptionStructured(role_title="Python 开发"), base

    async def model(chain, inputs):
        calls[chain] += 1
        text = inputs["resume_text"]
        round_focus = json.loads(inputs["focus_json"]).get("round_focus")
        if chain == "extract":
            return {"personal_info": {"first_name": text.split()[0]}}
        if text == "慢候选人":
            from asyncio import to_thread

            await to_thread(release_slow.wait, 10)
        rubric = json.loads(inputs["scoring_schema_json"])["dimensions"]
        scores = [
            {"name": d["name"], "reason": "简历陈述", "evidence": text,
             "score": d["max_points"] if d["name"] == "python" or
             (d["name"] == "theme_ownership" and text.startswith("甲")) or
             (d["name"] == "theme_impact" and text.startswith("乙")) else 0}
            for d in rubric
        ]
        checks = [{"requirement": "必须做过 Python 项目", "status": "conflict", "evidence": text}]
        customer_checks = [
            {"requirement": item, "status": "supported", "evidence": text if item == "自动化交付" else "简历未出现的内容"}
            for item in json.loads(inputs["customer_items_json"])
        ]
        return {"resume": {"personal_info": {"first_name": text.split()[0]}}, "scores": scores,
                "customer_checks": customer_checks,
                "required_checks": checks if text.startswith("本人没有") else [], "report": {
            "summary": text,
            "observations": [{"label": "项目", "finding": "自动化经验", "evidence": text}],
            "project_matches": [
                {"title": "自动化项目", "relation": "transferable", "relevance": "有自动化交付线索",
                 "gap": "待核实职责边界", "requirements": ["Python"], "evidence": text},
                {"title": "虚构项目", "relation": "direct", "relevance": "未在原文验证",
                 "evidence": "简历没有的段落"},
            ],
            "questions": [{"target": "核验个人贡献", "question": round_focus or "你负责哪一步？",
                           "follow_up": "遇到异常如何处理？", "signals": "能解释真实场景", "evidence": text}],
        }}

    monkeypatch.setattr(resumes, "parse_job_description", job)
    monkeypatch.setattr(resume_agent, "invoke_with_retry", model)
    good_a = docx_file("甲 独立交付 Python 自动化工具 <script>")
    good_b = docx_file("乙 Python 自动化节省 40 小时")
    files = [("a.docx", good_a), ("b.DOCX", good_b), ("duplicate.docx", good_a), ("bad.docx", b"broken")]
    files += [(f"sample-{i}.docx", docx_file(f"样本{i} Python 自动化")) for i in range(55)]
    files.append(("sample.pdf", pdf_file("Synthetic Python resume")))

    def submit(client, values, preset):
        return client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "analysis_theme_json": json.dumps({"preset": preset}),
        }, files=[("files", (name, body)) for name, body in values])

    def complete(client, session_id):
        import time
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            result = client.get(f"/api/resumes/results/{session_id}").json()
            if result["status"] == "done":
                return result
            time.sleep(.05)
        pytest.fail("Batch did not finish")

    with TestClient(app) as client:
        too_many = submit(client, files + [("extra.docx", good_b)], "delivery")
        assert too_many.status_code == 413
        accepted = submit(client, files, "delivery")
        assert accepted.status_code == 200, accepted.text
        sid = accepted.json()["session_id"]
        batch = complete(client, sid)
        assert batch["total"] == 60
        assert len(batch["results"]) == 60
        assert batch["completed"] == 58 and batch["failed"] == 1
        scored = [row for row in batch["results"] if row["score"] is not None]
        evidence_scores = [row["analysis"]["match_summary"]["evidence_score"] for row in scored]
        assert evidence_scores == sorted(evidence_scores, reverse=True)
        candidate_a = next(row for row in scored if row["file_name"] == "a.docx")
        assert candidate_a["name"] == "甲"
        assert candidate_a["analysis"]["match_summary"]["evidence_score"] == evidence_scores[0]
        assert candidate_a["analysis"]["analysis_source"] == "model"
        assert calls["evaluate"] == 58
        assert calls["extract"] == 0
        assert {r["stage"] for r in batch["results"]} == {"done", "skipped", "error"}
        pdf_candidate = next(row for row in batch["results"] if row["file_name"] == "sample.pdf")
        assert pdf_candidate["analysis"]["report"]["questions"][0]["location"]["page"] == 2
        pdf_candidate_html = client.get(f"/api/resumes/report/{sid}/{pdf_candidate['candidate_id']}.html")
        assert f"/api/resumes/preview-file/{sid}/{pdf_candidate['candidate_id']}#page=2" in pdf_candidate_html.text
        report_base = f'/api/resumes/report/{sid}/{candidate_a["candidate_id"]}'
        status_page = client.get(f"/api/resumes/status/{sid}")
        assert status_page.status_code == 200
        assert "分析已结束" in status_page.text and "已完成 58 / 60" in status_page.text
        assert "../report/" + report_base.split("/report/")[1] + ".docx" in status_page.text
        assert 'http-equiv="refresh"' not in status_page.text
        assert client.get(f"/api/resumes/status/{uuid4()}").status_code == 404
        html = client.get(report_base + ".html")
        assert html.status_code == 200
        assert "独立交付" in html.text and "你负责哪一步" in html.text
        assert "<script>" not in html.text and "&lt;script&gt;" in html.text
        word = client.get(report_base + ".docx")
        assert word.status_code == 200
        assert any("你负责哪一步" in p.text for p in Document(BytesIO(word.content)).paragraphs)
        assert client.get(report_base + ".pdf").status_code == 404
        assert client.get(report_base + ".txt").status_code == 404
        assert client.get(f"/api/resumes/report/{sid}/{uuid4()}.html").status_code == 404

        accepted = submit(client, files[:2], "impact")
        assert accepted.status_code == 200, accepted.text
        impact = complete(client, accepted.json()["session_id"])
        assert impact["results"][0]["analysis"]["rubric"] == batch["results"][0]["analysis"]["rubric"]
        from models.schemas import SavedJobProfile
        monkeypatch.setattr(resumes, "lookup_job", lambda _: SavedJobProfile(
            name="saved", jd_text="Python 开发\n",
            structured=JobDescriptionStructured(role_title="Python 开发"), scoring_schema=base,
            created_at="", updated_at="",
        ))
        snapshot = calls.copy()
        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved", "analysis_theme_json": '{"preset":"impact"}',
        }, files=[("files", ("b.DOCX", good_b))])
        assert response.status_code == 200, response.text
        repeated = complete(client, response.json()["session_id"])
        assert repeated["results"][0]["analysis"]["analysis_source"] == "cache"
        assert repeated["results"][0]["analysis"] == next(
            row["analysis"] for row in impact["results"] if row["file_name"] == "b.DOCX"
        )
        assert calls == snapshot

        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved", "round_focus": "故障复盘具体怎么做？",
        }, files=[("files", ("b.DOCX", good_b))])
        assert response.status_code == 200, response.text
        focused = complete(client, response.json()["session_id"])["results"][0]["analysis"]
        assert focused["fit_score"] == repeated["results"][0]["analysis"]["fit_score"]
        assert focused["rubric"] == repeated["results"][0]["analysis"]["rubric"]
        assert focused["report"]["questions"][0]["question"] == "故障复盘具体怎么做？"
        assert focused["analysis_source"] == "model"

        calls_before_refresh = calls["evaluate"]
        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved", "force_reanalysis": "true",
        }, files=[("files", ("b.DOCX", good_b))])
        assert response.status_code == 200, response.text
        refreshed = complete(client, response.json()["session_id"])["results"][0]
        assert refreshed["analysis"]["analysis_source"] == "model"
        assert calls["evaluate"] == calls_before_refresh + 1
        assert refreshed["analysis"]["fit_score"] == repeated["results"][0]["analysis"]["fit_score"]
        refreshed_report = client.get(f"/api/resumes/report/{response.json()['session_id']}/{refreshed['candidate_id']}.html")
        assert "本轮调用模型" in refreshed_report.text
        customer_run = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发\n客户要求：自动化交付；线上恢复",
        }, files=[("files", ("b.DOCX", good_b))])
        assert customer_run.status_code == 200, customer_run.text
        compared = complete(client, customer_run.json()["session_id"])["results"][0]["analysis"]
        assert [row["status"] for row in compared["customer_checks"]] == ["supported", "missing"]
        assert compared["fit_score"] == refreshed["analysis"]["fit_score"]
        assert compared["match_summary"] == refreshed["analysis"]["match_summary"]
        snapshot = calls.copy()

        excluded = docx_file("本人没有 Python 项目经验。")
        rules = [{"requirement": "做过 Python 项目", "statement": "本人没有 Python 项目经验"}]
        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved",
            "analysis_theme_json": '{"preset":"impact"}', "initial_rules_json": json.dumps(rules),
        }, files=[("files", ("excluded.docx", excluded)), ("files", ("b.DOCX", good_b))])
        assert response.status_code == 200, response.text
        screened = complete(client, response.json()["session_id"])
        assert screened["completed"] == 2 and screened["filtered"] == 0 and screened["failed"] == 0
        by_file = {row["file_name"]: row for row in screened["results"]}
        assert by_file["b.DOCX"]["analysis"]["report"]
        excluded_row = by_file["excluded.docx"]
        assert excluded_row["stage"] == "done" and excluded_row["analysis"]["report"]
        assert calls["evaluate"] == snapshot["evaluate"] + 1

        monkeypatch.setattr(resumes, "lookup_job", lambda _: SavedJobProfile(
            name="saved", jd_text="Python 开发",
            structured=JobDescriptionStructured(role_title="Python 开发", required_skills=["故障恢复"]),
            scoring_schema=base, created_at="", updated_at="", initial_rules=rules,
        ))
        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved",
        }, files=[("files", ("excluded.docx", excluded))])
        assert response.status_code == 200, response.text
        review = complete(client, response.json()["session_id"])["results"][0]
        assert review["stage"] == "review"
        assert review["score"] is None
        assert review["analysis"]["fit_score"] is None
        assert review["analysis"]["match_summary"]["evidence_score"] == 100
        assert review["analysis"]["match_summary"]["verdict"] == "needs_review"
        assert review["analysis"]["required_checks"][0]["status"] == "missing"
        assert review["analysis"]["dimensions"][0]["location"]["label"] == "Word 第 1 段"
        report = client.get(f"/api/resumes/report/{response.json()['session_id']}/{review['candidate_id']}.html")
        assert report.status_code == 200
        assert "优先复核" in report.text
        assert "高度匹配" not in report.text
        assert [row["title"] for row in review["analysis"]["report"]["project_matches"]] == ["自动化项目"]

        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved",
            "hard_gates_json": '["必须做过 Python 项目"]',
        }, files=[("files", ("candidate.docx", excluded))])
        assert response.status_code == 200, response.text
        gate_batch = complete(client, response.json()["session_id"])
        assert gate_batch["filtered"] == 1
        gate = gate_batch["results"][0]["analysis"]
        assert gate["required_checks"][0]["hard_gate"]
        assert gate["match_summary"]["verdict"] == "gate_conflict"
        assert gate["match_summary"]["evidence_score"] == 100

        response = submit(client, [("fast.docx", good_a), ("slow.docx", docx_file("慢候选人"))], "delivery")
        assert response.status_code == 200, response.text
        sid = response.json()["session_id"]
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                active = client.get(f"/api/resumes/results/{sid}").json()
                if active["results"]:
                    break
                time.sleep(0.05)
            assert active["status"] == "processing"
            assert [row["file_name"] for row in active["results"]] == ["fast.docx"]
            candidate_id = active["results"][0]["candidate_id"]
            assert client.get(f"/api/resumes/report/{sid}/{candidate_id}.html").status_code == 200
        finally:
            release_slow.set()
        assert complete(client, sid)["completed"] == 2
