from io import BytesIO
import json
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from agents import resume_agent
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
    pdf.drawString(30, 760, text)
    pdf.save()
    return stream.getvalue()


def test_batch_ranking_and_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resume_agent, "_eval_cache", {})
    monkeypatch.setattr(resume_agent, "_extract_cache", {})
    monkeypatch.setattr(resume_agent, "_get_resume_chain", lambda: "extract")
    monkeypatch.setattr(resume_agent, "_get_eval_chain", lambda: "evaluate")
    base = ScoringSchema(dimensions=[
        {"name": "python", "label": "Python", "description": "Python 自动化", "max_points": 100}
    ])

    calls = {"job": 0, "extract": 0, "evaluate": 0}

    async def job(_):
        calls["job"] += 1
        return "demo", JobDescriptionStructured(role_title="Python 开发"), base

    async def model(chain, inputs):
        calls[chain] += 1
        text = inputs["resume_text"]
        if chain == "extract":
            return {"personal_info": {"first_name": text.split()[0]}}
        rubric = json.loads(inputs["scoring_schema_json"])["dimensions"]
        scores = [
            {"name": d["name"], "reason": "简历陈述", "evidence": text,
             "score": d["max_points"] if d["name"] == "python" or
             (d["name"] == "theme_ownership" and text.startswith("甲")) or
             (d["name"] == "theme_impact" and text.startswith("乙")) else 0}
            for d in rubric
        ]
        return {"scores": scores, "report": {
            "summary": text,
            "observations": [{"label": "项目", "finding": "自动化经验", "evidence": text}],
            "questions": [{"target": "核验个人贡献", "question": "你负责哪一步？",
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
        assert batch["results"][0]["name"] == "甲"
        assert {r["stage"] for r in batch["results"]} == {"done", "skipped", "error"}
        report_base = f'/api/resumes/report/{sid}/{batch["results"][0]["candidate_id"]}'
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
        assert client.get(f"/api/resumes/report/{sid}/{uuid4()}.html").status_code == 404

        accepted = submit(client, files[:2], "impact")
        assert accepted.status_code == 200, accepted.text
        impact = complete(client, accepted.json()["session_id"])
        assert impact["results"][0]["name"] == "乙"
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
        assert repeated["results"][0]["analysis"] == impact["results"][0]["analysis"]
        assert calls == snapshot

        excluded = docx_file("本人没有 Python 项目经验。")
        rules = [{"requirement": "做过 Python 项目", "statement": "本人没有 Python 项目经验"}]
        response = client.post("/api/resumes/process", data={
            "jd_text": "Python 开发", "saved_job_name": "saved",
            "analysis_theme_json": '{"preset":"impact"}', "initial_rules_json": json.dumps(rules),
        }, files=[("files", ("excluded.docx", excluded)), ("files", ("b.DOCX", good_b))])
        assert response.status_code == 200, response.text
        screened = complete(client, response.json()["session_id"])
        assert screened["completed"] == 1 and screened["filtered"] == 1 and screened["failed"] == 0
        assert screened["results"][0]["analysis"] == impact["results"][0]["analysis"]
        excluded_row = screened["results"][1]
        assert excluded_row["score"] is None and excluded_row["stage"] == "filtered"
        assert excluded_row["initial_screen"]["evidence"] == "本人没有 Python 项目经验。"
        assert calls == snapshot
