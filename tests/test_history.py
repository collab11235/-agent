import io
import hashlib
import json
import os
import time
from uuid import uuid4
from zipfile import ZipFile

import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from agents import resume_agent
from agents.interview_reassessment import interview_draft
from core.config import get_settings
from models.interview import InterviewExchange, InterviewModelOutput
from models.schemas import DimensionScore, EvaluationResult, ScoringDimension
from server.history_view import current_outcome
from server.routes.history import router
from server.routes.settings import router as settings_router
from server.storage import configuration
from server.storage import history


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_restore_legacy_docx_requires_original_bytes_and_supports_retry(monkeypatch):
    from models.schemas import CandidateResult, SessionInfo

    monkeypatch.setattr(get_settings(), "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    batch_id, candidate_id = uuid4(), uuid4()
    original = io.BytesIO()
    document = Document()
    document.add_paragraph("Synthetic original")
    document.save(original)
    content = original.getvalue()
    candidate = CandidateResult(candidate_id=str(candidate_id), file_name="original.docx", stage="error",
                                resume_fingerprint=hashlib.sha256(content).hexdigest())
    app = FastAPI()
    app.include_router(router)
    path = f"/api/history/{batch_id}/candidates/{candidate_id}/original"
    history.save_batch(SessionInfo(session_id=str(batch_id), jd_hash="test", total_files=1), [candidate], {}, 0)
    try:
        with TestClient(app) as client:
            assert client.put(path, files={"file": ("wrong.docx", b"other")}).status_code == 422
            assert client.get(path + ".docx").status_code == 404
            for _ in range(2):
                assert client.put(path, files={"file": ("original.docx", content)}).json() == {"format": "docx"}
            assert "Synthetic original" in client.get(path + ".docx").text
            assert client.get(path + ".docx?download=true").content == content
            assert history.get_batch(batch_id)["candidates"][0]["has_original_docx"] is True
    finally:
        history.delete_batch(batch_id)


@pytest.mark.parametrize(("score", "verdict", "lines", "status"), [
    (81, "strong", None, "advance"),
    (80, "needs_review", None, "backup"),
    (60, "needs_review", None, "backup"),
    (59, "needs_review", None, "filtered"),
    (86, "gate_conflict", None, "filtered"),
    (85, "needs_review", {"excellent_above": 84, "mismatch_below": 65}, "priority_review"),
    (64, "moderate", {"excellent_above": 84, "mismatch_below": 65}, "filtered"),
    (None, None, None, "other"),
])
def test_outcome_uses_the_batch_score_lines(score, verdict, lines, status):
    candidate = {"score": score, "analysis": {"match_summary": {"evidence_score": score, "verdict": verdict}}}
    assert current_outcome(candidate, score_lines=lines).status == status


def test_score_line_settings_support_defaults_job_overrides_and_reset(monkeypatch):
    stored = {}
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(configuration, "load_all", lambda category: stored)
    monkeypatch.setattr(configuration, "write", lambda category, key, value: stored.__setitem__(key, value))
    app = FastAPI()
    app.include_router(settings_router)
    url = "/api/settings/score-lines"
    with TestClient(app, base_url="http://localhost") as client:
        defaults = {"excellent_above": 80, "mismatch_below": 60}
        updated = {"excellent_above": 85, "mismatch_below": 65}
        custom = {"excellent_above": 90, "mismatch_below": 75}
        job = {"job": "AI 工作流开发工程师"}
        assert client.get(url).json() == {"lines": defaults, "custom": False}
        assert client.put(url, json={"lines": updated}).json() == {"lines": updated, "custom": True}
        assert client.get(url, params=job).json() == {"lines": updated, "custom": False}
        assert client.put(url, params=job, json={"lines": custom}).json() == {"lines": custom, "custom": True}
        invalid = {"excellent_above": 70, "mismatch_below": 80}
        assert client.put(url, params=job, json={"lines": invalid}).status_code == 422
        assert client.get(url, params=job).json()["lines"] == custom
        assert client.put(url, params=job, json={"lines": None}).json() == {"lines": updated, "custom": False}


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
    unscored["has_original_pdf"] = True
    pdf_content = b"%PDF-1.7\nsynthetic original"
    batch = {"id": str(batch_id), "role": "Engineer", "theme": "General", "candidates": [unscored, low, pending, high]}
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_batch", lambda key: batch if key == batch_id else None)
    monkeypatch.setattr(history, "get_original_pdf", lambda key, candidate_id: (
        ("模拟简历.pdf", pdf_content) if (key, str(candidate_id)) == (batch_id, unscored["candidate_id"]) else None
    ))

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
        for formats in ([], ["png"]):
            assert client.post(f"{url}/reports", json={
                "candidate_ids": [high["candidate_id"]], "formats": formats,
            }).status_code == 422
        assert client.post(f"{url}/reports", json={"candidate_ids": [], "formats": ["docx"]}).status_code == 422
        assert client.post(f"{url}/reports", json={
            "candidate_ids": [high["candidate_id"]], "formats": ["pdf"],
        }).status_code == 404
        for formats, expected in ((["pdf"], ["pdf"]), (["html", "docx", "pdf"], ["docx", "html", "pdf"])):
            mixed = client.post("/api/history/candidate-reports", json={
                "candidates": [{"batch_id": str(batch_id), "candidate_id": item["candidate_id"]}
                               for item in (unscored, high)],
                "formats": formats,
            })
            assert mixed.status_code == 200, mixed.text
            with ZipFile(io.BytesIO(mixed.content)) as archive:
                assert sorted(name.rsplit(".", 1)[-1] for name in archive.namelist()) == expected
                assert archive.read("01-模拟简历.pdf") == pdf_content


def test_zip_preserves_word_original_with_or_without_report(monkeypatch):
    batch_id, ready, skipped = uuid4(), uuid4(), uuid4()
    original = io.BytesIO()
    document = Document()
    document.add_paragraph("Original resume, not a report")
    document.save(original)
    candidates = [
        {"candidate_id": str(cid), "file_name": "同名.docx", "name": "同名", "has_original_docx": True,
         "analysis": {"fit_score": 72, "explanation": [], "report": {"summary": "Saved analysis"}} if cid == ready else None}
        for cid in (ready, skipped)
    ]
    batch = {"id": str(batch_id), "theme": "General", "role": "Engineer", "candidates": candidates}
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_batch", lambda key: batch)
    monkeypatch.setattr(history, "get_original_resume", lambda key, cid: ("同名.docx", original.getvalue()))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        result = client.post("/api/history/candidate-reports", json={
            "candidates": [{"batch_id": str(batch_id), "candidate_id": str(cid)} for cid in (ready, skipped)],
            "formats": ["docx", "original_docx"],
        })
        assert result.status_code == 200
        with ZipFile(io.BytesIO(result.content)) as archive:
            assert len(archive.namelist()) == 3
            assert archive.read("01-同名.docx") != original.getvalue()
            for name in ("原始简历/01-同名.docx", "原始简历/02-同名.docx"):
                assert archive.read(name) == original.getvalue()


def test_history_original_pdf_preview_and_download(monkeypatch):
    batch_id, candidate_id = uuid4(), uuid4()
    content = b"%PDF-1.7\nsynthetic test bytes"
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_original_pdf", lambda key, candidate: (
        ("模拟简历.pdf", content) if (key, candidate) == (batch_id, candidate_id) else None
    ), raising=False)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        original = f"/api/history/{batch_id}/candidates/{candidate_id}/original.pdf"
        preview = client.get(original)
        download = client.get(original, params={"download": True})
        assert preview.status_code == download.status_code == 200
        assert preview.content == download.content == content
        assert preview.headers["content-type"] == "application/pdf"
        assert preview.headers["content-disposition"].startswith("inline;")
        assert download.headers["content-disposition"].startswith("attachment;")
        assert "filename*=UTF-8''%E6%A8%A1" in download.headers["content-disposition"]
        assert preview.headers["cache-control"] == "no-store"
        assert client.get(f"/api/history/{batch_id}/candidates/{uuid4()}/original.pdf").status_code == 404


def test_history_original_docx_previews_text_and_downloads_unchanged(monkeypatch):
    batch_id, candidate_id = uuid4(), uuid4()
    source = Document()
    source.add_paragraph("项目交付与接口开发")
    content = io.BytesIO()
    source.save(content)
    original = content.getvalue()
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_original_resume", lambda key, candidate: (
        ("模拟简历.docx", original) if (key, candidate) == (batch_id, candidate_id) else None
    ))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url = f"/api/history/{batch_id}/candidates/{candidate_id}/original.docx"
        preview = client.get(url)
        download = client.get(url, params={"download": True})
        assert preview.status_code == download.status_code == 200
        assert "项目交付与接口开发" in preview.text
        assert "下载原始 DOCX" in preview.text
        assert download.content == original
        assert download.headers["content-disposition"].startswith("attachment;")


def test_history_index_and_export_follow_confirmed_scores(monkeypatch):
    dimension = {"name": "delivery", "label": "Delivery", "description": "Delivery", "max_points": 100}
    config = {"job_name": "Engineer", "job_description": "Build workflows",
              "scoring_schema": {"dimensions": [dimension]}}

    def candidate(score, verdict, evidence="Deployed a workflow"):
        return {
            "candidate_id": str(uuid4()), "file_name": "sample.docx", "score": score, "stage": "done",
            "has_report": True, "analysis": {"fit_score": score, "explanation": [], "rubric": [dimension],
                "dimensions": [{"name": "delivery", "score": score, "reason": "Delivery", "evidence": evidence}],
                "match_summary": {"verdict": verdict, "evidence_score": score,
                                  "covered_points": 100 if evidence else 0, "reason": "Initial evidence"},
                "report": {"summary": "Sample report"}},
        }

    promoted, demoted = candidate(76, "moderate"), candidate(86, "strong")
    low, missing, priority = candidate(30, "low"), candidate(30, "needs_review", ""), candidate(85, "needs_review")

    def draft(original, proposed):
        return {"revision": 1, "draft": {"original_score": original, "exchanges": [], "follow_ups": [],
                "dimensions": [{"name": "delivery", "label": "Delivery", "max_points": 100,
                                "original_score": original, "suggestion": {"name": "delivery", "score": proposed,
                                    "quote": "I described my deployment", "exchange_index": 1, "reason": "Interview"}}]}}

    def batch(candidates, reviews, configuration):
        return {"id": str(uuid4()), "role": "Engineer", "title": "Engineer", "theme": "General",
                "created_at": "2026-11-16T00:00:00+00:00", "total": len(candidates),
                "configuration": configuration, "candidates": candidates, "interview_reviews": reviews}

    first = batch([promoted, low, missing, priority], {promoted["candidate_id"]: draft(76, 84)}, config)
    second = batch([demoted], {demoted["candidate_id"]: draft(86, 72)},
                   {**config, "job_description": "Build\r\nworkflows",
                    "score_lines": {"excellent_above": 85, "mismatch_below": 73}})
    batches = {row["id"]: row for row in (first, second)}

    def save_review(key, candidate_id, revision, values):
        saved = {**values, "revision": revision + 1}
        batches[str(key)]["interview_reviews"][str(candidate_id)] = saved
        return saved

    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_batch", lambda key: batches.get(str(key)))
    monkeypatch.setattr(history, "list_candidate_batches", lambda: list(batches.values()))
    monkeypatch.setattr(history, "save_interview_review", save_review)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        def index():
            response = client.get("/api/history/candidate-index")
            assert response.status_code == 200
            return {item["candidate_id"]: item for item in response.json()["candidates"]}

        before = index()
        assert before[promoted["candidate_id"]]["outcome"]["current_score"] == 76
        assert before[promoted["candidate_id"]]["jd_version"] == before[demoted["candidate_id"]]["jd_version"]
        assert before[promoted["candidate_id"]]["rubric_version"] != before[demoted["candidate_id"]]["rubric_version"]
        assert [before[row["candidate_id"]]["outcome"]["status"] for row in (low, missing, priority)] == [
            "filtered", "filtered", "priority_review",
        ]
        selections = []
        for group, candidate_row, expected in ((first, promoted, 84), (second, demoted, 72)):
            cid = candidate_row["candidate_id"]
            response = client.post(f"/api/history/{group['id']}/candidates/{cid}/interview/confirm",
                                   json={"revision": 1, "dimensions": ["delivery"]})
            assert response.status_code == 200, response.text
            assert response.json()["confirmed"]["score"] == expected
            selections.append({"batch_id": group["id"], "candidate_id": cid})

        after = index()
        assert [after[row["candidate_id"]]["outcome"]["current_score"] for row in (promoted, demoted)] == [84, 72]
        assert after[promoted["candidate_id"]]["outcome"]["initial_score"] == 76
        assert after[promoted["candidate_id"]]["outcome"]["confirmed_at"]
        assert after[promoted["candidate_id"]]["outcome"]["status"] == "advance"
        assert after[demoted["candidate_id"]]["outcome"]["status"] == "filtered"
        assert client.get("/api/history").json()["stats"]["high"] == 2
        assert client.get(f"/api/history/{second['id']}").json()["counts"]["high"] == 0

        response = client.post("/api/history/candidate-reports", json={
            "candidates": selections + selections[:1], "formats": ["html", "docx"],
        })
        assert response.status_code == 200, response.text
        with ZipFile(io.BytesIO(response.content)) as archive:
            html_first, word_first, html_second, word_second = archive.namelist()
            assert "76 → 84" in archive.read(html_first).decode()
            assert "86 → 72" in archive.read(html_second).decode()
            for name, change in ((word_first, "76 → 84"), (word_second, "86 → 72")):
                doc = Document(io.BytesIO(archive.read(name)))
                assert any(change in paragraph.text for paragraph in doc.paragraphs)


def test_interview_draft_and_publication_keep_scores_and_reasons_in_sync(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from server.routes import history as routes

    batch_id, candidate_id = uuid4(), uuid4()
    dim = {"name": "delivery", "label": "Delivery", "description": "Delivery", "max_points": 100}
    batch = {
        "id": str(batch_id), "role": "Engineer", "theme": "General", "title": "Engineering batch",
        "created_at": "2026-11-17T00:00:00+00:00", "configuration": {"job_description": "Own deployment"},
        "candidates": [{"candidate_id": str(candidate_id), "file_name": "sample.docx", "score": 76,
                        "stage": "done", "analysis": {"fit_score": 76, "explanation": [], "rubric": [dim],
                        "dimensions": [{"name": "delivery", "score": 76, "reason": "Initial", "evidence": "Deployment"}],
                        "report": {"summary": "Stored report"}}}],
        "interview_reviews": {},
    }
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(history, "get_batch", lambda _: batch)
    monkeypatch.setattr(history, "list_candidate_batches", lambda: [batch])
    monkeypatch.setattr(routes, "get_model_config", lambda: SimpleNamespace(has_api_key=True))
    monkeypatch.setattr(routes, "use_model_config", lambda _: nullcontext())
    monkeypatch.setattr(routes, "build_chain", lambda *args: None)
    suggestions = iter([(86, "I owned the recovery"), (57, "I only watched"), (40, "Deployment")])

    async def invoke(*args):
        score, quote = next(suggestions)
        return {"dimensions": [{"name": "delivery", "score": score, "reason": "Interview evidence",
                                "exchange_index": 2, "quote": quote}]}

    monkeypatch.setattr(routes, "invoke_with_retry", invoke)

    def save(_key, candidate, revision, values):
        record = {**values, "revision": revision + 1}
        batch["interview_reviews"][str(candidate)] = record
        return record

    monkeypatch.setattr(history, "save_interview_review", save)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        base = f"/api/history/{batch_id}"
        parsed = client.post(f"{base}/candidates/{candidate_id}/interview/import", json={
            "text": "面试官：你负责哪些工作？\n候选人：我只旁听了评审。",
        })
        assert parsed.status_code == 200, parsed.text
        assert parsed.json()["exchanges"][0]["answer"] == "我只旁听了评审。"
        previous = 76
        for iteration, answer, score, band in (
            (0, "I owned the recovery", 86, "high"),
            (1, "I only watched", 57, "filtered"),
            (2, "Deployment.", 76, "scored"),
        ):
            revision = iteration * 2
            interview = f"{base}/candidates/{candidate_id}/interview"
            request = {
                "revision": revision,
                "exchanges": [{"kind": "candidate", "question": "How is the team structured?", "answer": "Small"},
                              {"question": "What did you own?", "answer": answer}],
            }
            result = client.post(interview, json=request)
            assert result.status_code == 200, result.text
            draft = result.json()
            assert draft["draft"]["proposed_score"] == score
            assert draft["draft"]["question_assessments"][0]["exchange_index"] == 2
            assert client.post(interview, json={**request, "revision": draft["revision"]}).json() == draft
            assert "recent_drafts" not in client.get(base).json()["interview_reviews"][str(candidate_id)]
            assert client.get(base).json()["candidates"][0]["outcome"]["current_score"] == previous
            pending_html = client.get(f"{base}/report/{candidate_id}.html").text
            if iteration == 0:
                assert "面试复评依据" not in pending_html
            else:
                assert f"76 → {previous}" in pending_html
                assert answer not in pending_html
            assert client.post(interview + "/publish", json={"revision": revision + 2}).status_code == 409
            published = client.post(interview + "/publish", json={"revision": draft["revision"]})
            assert published.status_code == 200, published.text
            record = published.json()
            assert record["draft"] is None and record["revision"] == revision + 2
            assert record["confirmed"]["score"] == score
            assert bool(record["confirmed"]["accepted_dimensions"]) == (score != 76)
            visible = client.get("/api/history/candidate-index").json()["candidates"][0]["outcome"]
            assert visible["current_score"] == score and visible["confirmed_at"]
            assert client.get(base).json()["counts"][band] == 1
            for extension in ("html", "docx"):
                report = client.get(f"{base}/report/{candidate_id}.{extension}")
                assert report.status_code == 200
                body = report.text if extension == "html" else "\n".join(
                    p.text for p in Document(io.BytesIO(report.content)).paragraphs)
                assert f"76 → {score}" in body
                assert "面试复评依据" in body
                assert "What did you own?" in body
                assert ("Interview evidence" in body) == (score != 76)
                assert (answer in body) == (score != 76)
            archive = client.post("/api/history/candidate-reports", json={
                "candidates": [{"batch_id": str(batch_id), "candidate_id": str(candidate_id)}],
                "formats": ["html", "docx"],
            })
            assert archive.status_code == 200
            with ZipFile(io.BytesIO(archive.content)) as files:
                for name in files.namelist():
                    content = files.read(name)
                    text = content.decode() if name.endswith(".html") else "\n".join(
                        p.text for p in Document(io.BytesIO(content)).paragraphs)
                    assert f"76 → {score}" in text and "面试复评依据" in text
            previous = score
        stale = client.post(f"{base}/candidates/{candidate_id}/interview/reassess", json={
            "revision": 0, "exchanges": [{"question": "What changed?", "answer": "I owned the rollout."}],
        })
        assert stale.status_code == 409
        reused = client.post(interview, json={"revision": record["revision"], "exchanges": [
            {"kind": "candidate", "question": "How is the team structured?", "answer": "Small"},
            {"question": "What did you own?", "answer": "I owned  the recovery"},
        ]})
        assert reused.status_code == 200, reused.text
        assert reused.json()["draft"]["proposed_score"] == 86
        discarded = client.post(interview + "/manage", json={
            "revision": reused.json()["revision"], "action": "discard_draft",
        })
        assert discarded.status_code == 200
        assert discarded.json()["draft"] is None and discarded.json()["confirmed"]["score"] == 76
        revoked = client.post(interview + "/manage", json={
            "revision": discarded.json()["revision"], "action": "revoke_confirmed",
        })
        assert revoked.status_code == 200 and revoked.json()["confirmed"] is None
        outcome = client.get("/api/history/candidate-index").json()["candidates"][0]["outcome"]
        assert outcome["current_score"] == 76 and not outcome["confirmed_at"]
        assert "面试复评依据" not in client.get(f"{base}/report/{candidate_id}.html").text
        word = client.get(f"{base}/report/{candidate_id}.docx")
        assert not any("面试复评依据" in p.text for p in Document(io.BytesIO(word.content)).paragraphs)


def test_interview_draft_requires_relevant_answer_quotes_and_bounded_scores():
    names = ["workflow", "integration", "delivery", "impact"]
    analysis = EvaluationResult(
        fit_score=40, explanation=[],
        rubric=[ScoringDimension(name=name, label=name, description=name, max_points=25) for name in names],
        dimensions=[DimensionScore(name=name, score=10, reason="Initial evidence") for name in names],
    )
    exchanges = [
        InterviewExchange(question="你如何防止同一笔订单重复退款？", answer="我用工单号做幂等键。",
                          reference="超时后先向支付接口查询退款状态。"),
        InterviewExchange(kind="candidate", question="团队怎么验证上线？", answer="每周执行回归测试。"),
        InterviewExchange(question="哪些场景会触发重试？", answer="支付超时后会重试。"),
        InterviewExchange(question="监控了哪些指标？", answer="没有记录。"),
        InterviewExchange(question="如何回滚？", answer=""),
    ]
    suggestions = InterviewModelOutput.model_validate({"dimensions": [
        {"name": "workflow", "score": 19, "exchange_index": 1, "quote": "我用工单号做幂等键。", "reason": "实际回答"},
        {"name": "integration", "score": 19, "exchange_index": 1,
         "quote": "超时后先向支付接口查询退款状态。", "reason": "误引参考答案"},
        {"name": "delivery", "score": 19, "exchange_index": 2, "quote": "每周执行回归测试。", "reason": "误引面试官回答"},
        {"name": "impact", "score": 26, "exchange_index": 1, "quote": "我用工单号做幂等键。", "reason": "超过维度上限"},
    ], "question_assessments": [
        {"exchange_index": 3, "status": "new_evidence", "reason": "补充了重试场景",
         "quote": "支付超时后会重试", "dimension_names": ["workflow", "unknown"]},
        {"exchange_index": 4, "status": "new_evidence", "reason": "虚构了指标",
         "quote": "错误率降到了 1%", "dimension_names": ["impact"]},
    ]})

    draft = interview_draft(analysis, exchanges, suggestions)
    assert draft.original_score == 40
    assert {row.name: row.suggestion.score for row in draft.dimensions if row.suggestion} == {"workflow": 19}
    assessments = {row.exchange_index: row for row in draft.question_assessments}
    assert {index: row.status for index, row in assessments.items()} == {
        1: "new_evidence", 3: "new_evidence", 4: "insufficient", 5: "unanswered",
    }
    assert assessments[3].dimension_names == ["workflow"] and not assessments[4].quote


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_completed_batch_survives_session_cleanup(tmp_path, monkeypatch):
    from server.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "XAI_API_KEY", "synthetic-key")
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
    document = Canvas(buffer)
    document.drawString(32, 760, "Sample Candidate. Built Python reports.")
    document.save()
    sid = None
    with TestClient(app) as client:
        assert client.post("/api/jobs/saved", json=profile).status_code == 200
        try:
            result = client.post("/api/resumes/process", data={
                "jd_text": jd, "saved_job_name": name, "analysis_theme_json": json.dumps({"preset": "general"}),
            }, files={"files": ("示例简历.pdf", buffer.getvalue(), "application/pdf")})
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
            pid = live["results"][0]["candidate_id"]
            live_pdf = client.get(f"/api/resumes/preview-file/{sid}/{pid}")
            assert live_pdf.status_code == 200 and live_pdf.content == buffer.getvalue()
            assert client.delete(f"/api/resumes/session/{sid}").status_code == 200
            restored_response = client.get(f"/api/resumes/results/{sid}")
            assert restored_response.status_code == 200
            restored = restored_response.json()
            assert restored["status"] == "done" and restored["history_saved"] is True
            assert restored["results"][0]["candidate_id"] == pid
            assert restored["results"][0]["score"] == 88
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
            assert candidate["has_original_pdf"] is True
            index = client.get("/api/history/candidate-index").json()["candidates"]
            assert next(row for row in index if row["candidate_id"] == pid)["has_original_pdf"] is True
            original_pdf = f"/api/history/{sid}/candidates/{pid}/original.pdf"
            assert client.get(original_pdf).content == buffer.getvalue()
            assert client.get(original_pdf, params={"download": True}).content == buffer.getvalue()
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
            assert client.patch(f"/api/history/{sid}/status", json={"status": "completed"}).status_code == 204
            changed = client.get(f"/api/history/{sid}").json()
            assert (changed["status"], changed["title"], changed["note"]) == ("completed", "Reviewed", "Checked evidence")
            follow_up_url = f"/api/history/{sid}/candidates/{pid}/follow-up"
            assert client.put(follow_up_url, json={"status": "interviewed"}).status_code == 200
            entries = client.get("/api/history/candidate-index").json()["candidates"]
            indexed = next(row for row in entries if row["candidate_id"] == pid)
            assert indexed["follow_up_status"] == "interviewed"
            assert indexed["outcome"]["current_score"] == 95

            assert client.delete(f"/api/history/{sid}").status_code == 204
            assert client.get(report_url + ".html").status_code == 404
            assert client.get(original_pdf).status_code == 404
        finally:
            if sid:
                client.delete(f"/api/history/{sid}")
            client.delete(f"/api/jobs/saved/{name}")
