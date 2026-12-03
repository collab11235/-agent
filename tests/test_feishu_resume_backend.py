from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from reportlab.pdfgen.canvas import Canvas


def _docx(text):
    document = Document()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _pdf(text=None):
    output = BytesIO()
    document = Canvas(output)
    if text:
        document.drawString(20, 400, text)
    document.showPage()
    document.save()
    return output.getvalue()


@pytest.mark.parametrize("extension,content,label", [
    (".pdf", _pdf("Synthetic resume"), "PDF 第 1 页"),
    (".DOCX", _docx("Synthetic resume"), "Word 第 1 段"),
])
def test_shared_parser_preserves_source_locations(extension, content, label):
    from tools.resume_parser import parse_resume

    result = parse_resume(content, "sample" + extension)
    assert result.error is None
    assert result.text == "Synthetic resume"
    assert result.method == "primary"
    assert result.parts[0].label == label


@pytest.mark.parametrize("filename,content", [
    ("corrupt.pdf", b"fake PDF"),
    ("corrupt.docx", b"fake Word"),
    ("empty.docx", b""),
    ("unsupported.doc", b"old Word"),
    ("oversized.pdf", b"x" * (20 * 1024 * 1024 + 1)),
])
def test_shared_parser_rejects_invalid_contents(filename, content):
    from tools.resume_parser import parse_resume

    result = parse_resume(content, filename)
    assert result.error
    assert not result.text


def test_empty_text_layer_invokes_ocr_and_keeps_missing_component_message(monkeypatch):
    from tools import resume_parser
    from tools.ocr_tool import OCR_UNAVAILABLE
    from tools.parse_result import ParseResult, SourcePart

    fallback_confidence = []

    def missing_ocr(data, filename):
        assert fallback_confidence == [0.0]
        return ParseResult(text="", confidence=0.0, method="ocr", error=OCR_UNAVAILABLE)

    monkeypatch.setattr(resume_parser, "parse_with_ocr", missing_ocr)
    scanned = _pdf()
    result = resume_parser.parse_resume(scanned, "scan.pdf", on_ocr_fallback=fallback_confidence.append)
    assert result.error == OCR_UNAVAILABLE
    assert result.method == "ocr"

    monkeypatch.setattr(resume_parser, "parse_with_ocr", lambda *args: ParseResult(
        text="OCR synthetic candidate", confidence=1.0, method="ocr",
        parts=[SourcePart("PDF 第 1 页", "OCR synthetic candidate", 1)],
    ))
    result = resume_parser.parse_resume(scanned, "scan.pdf")
    assert result.text == "OCR synthetic candidate"
    assert result.parts[0].page == 1


def _client():
    from server.routes import resumes

    app = FastAPI()
    app.include_router(resumes.router)
    return TestClient(app)


def _submit(client, content, key, token=None, **extra_fields):
    headers = {"X-HopeWise-Idempotency-Key": key}
    if token:
        headers["X-HopeWise-Internal-Token"] = token
    return client.post("/api/resumes/process", data={"queue": "true", "jd_text": "Synthetic role", **extra_fields},
                       files={"files": ("sample.docx", content)}, headers=headers)


def test_public_caller_cannot_choose_an_idempotency_key(monkeypatch):
    from pydantic import SecretStr
    from server.routes import resumes

    monkeypatch.setattr(resumes.settings, "FEISHU_INTERNAL_TOKEN", SecretStr("test-backend-token"), raising=False)
    response = _submit(_client(), _docx("Synthetic resume"), "feishu-replay", token="wrong-token")
    assert response.status_code == 403


def test_results_do_not_briefly_disappear_while_task_is_archived(monkeypatch):
    from server import analysis_queue
    from server.routes import resumes

    monkeypatch.setattr(resumes.settings, "DATABASE_URL", "postgresql://unused")
    task_id = uuid4()
    archives = iter([None, {"total": 1, "counts": {}}])
    monkeypatch.setattr(resumes, "get_batch", lambda _: next(archives))
    monkeypatch.setattr(analysis_queue, "get_task", lambda _: {"status": "done"})
    response = _client().get(f"/api/resumes/results/{task_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "done"
    assert response.json()["history_saved"]


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_concurrent_batch_submit_replays_archived_task_without_model_access(tmp_path, monkeypatch):
    from pydantic import SecretStr
    from models.schemas import JobDescriptionStructured, ScoreLines, ScoringSchema, SessionInfo
    from server import analysis_queue
    from server.routes import resumes
    from server.storage import history

    token = "test-backend-token"
    key = f"feishu-replay:{uuid4()}"
    monkeypatch.setattr(resumes.settings, "FEISHU_INTERNAL_TOKEN", SecretStr(token))
    monkeypatch.setattr(resumes.settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(resumes, "get_model_config", lambda: SimpleNamespace(has_api_key=True))
    monkeypatch.setattr(resumes, "score_line_settings", lambda *_: (ScoreLines(), False))
    monkeypatch.setattr(resumes, "lookup_job", lambda _: SimpleNamespace(
        jd_text="Synthetic role", structured=JobDescriptionStructured(role_title="Synthetic role"),
        scoring_schema=ScoringSchema(dimensions=[{
            "name": "delivery", "label": "Delivery", "description": "Evidence", "max_points": 100,
        }]),
        initial_rules=[], interview_focus="", hard_gates=[],
    ))
    content = _docx("Synthetic resume")
    task_id = None
    try:
        with ThreadPoolExecutor(max_workers=4) as workers:
            futures = [workers.submit(_submit, _client(), content, key, token, saved_job_name="Synthetic role")
                       for _ in range(4)]
            responses = [future.result() for future in futures]
        assert [response.status_code for response in responses] == [200] * 4
        first = responses[0].json()
        task_id = UUID(first["session_id"])
        assert all(response.json() == first for response in responses)
        assert len(list(tmp_path.iterdir())) == 1

        assert analysis_queue.claim()["id"] == task_id
        analysis_queue.reconcile()
        status = _client().get(f"/api/resumes/results/{task_id}")
        assert status.json()["status"] == "interrupted"
        assert _client().post(f"/api/resumes/queue/{task_id}/retry").status_code == 200
        assert analysis_queue.claim()["id"] == task_id

        session = SessionInfo(session_id=str(task_id), jd_hash="test", total_files=1, role_title="Synthetic role")
        history.save_batch(session, [], {"job_name": "Synthetic role"}, 0)
        analysis_queue.reconcile()
        assert not list(tmp_path.iterdir())
        assert _client().get(f"/api/resumes/results/{task_id}").json()["history_saved"]

        def model_unavailable():
            pytest.fail("An archived submission must be recoverable even without model access")

        monkeypatch.setattr(resumes, "get_model_config", model_unavailable)
        assert _submit(_client(), content, key, token, saved_job_name="Synthetic role").json() == first
        changed = _submit(_client(), _docx("Different resume"), key, token, saved_job_name="Synthetic role")
        assert changed.status_code == 409
        assert not list(tmp_path.iterdir())
    finally:
        if task_id:
            history.delete_batch(task_id)
            with analysis_queue.connect() as conn:
                conn.execute("DELETE FROM hopewise_analysis_queue WHERE id=%s", (task_id,))


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_single_resume_retry_key_replays_even_while_candidate_is_already_queued(tmp_path, monkeypatch):
    from pydantic import SecretStr
    from models.schemas import CandidateResult, SessionInfo
    from server import analysis_queue
    from server.routes import resumes
    from server.storage import history

    token = "test-backend-token"
    monkeypatch.setattr(resumes.settings, "FEISHU_INTERNAL_TOKEN", SecretStr(token))
    monkeypatch.setattr(resumes.settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(resumes.settings, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(resumes, "get_model_config", lambda: SimpleNamespace(has_api_key=True))
    batch_id, candidate_id = uuid4(), uuid4()
    original = tmp_path / "original.docx"
    original.write_bytes(_docx("Synthetic resume"))
    session = SessionInfo(session_id=str(batch_id), jd_hash="test", total_files=1, role_title="Synthetic role")
    candidate = CandidateResult(candidate_id=str(candidate_id), file_name=original.name, stage="error")
    history.save_batch(session, [candidate], {
        "job_description": "Synthetic JD", "job": {"role_title": "Synthetic role"},
        "scoring_schema": {"dimensions": [{
            "name": "delivery", "label": "Delivery", "description": "Evidence", "max_points": 100,
        }]},
    }, 0, {str(candidate_id): str(original)})
    retry_url = f"/api/resumes/history/{batch_id}/candidates/{candidate_id}/retry"
    headers = {"X-HopeWise-Internal-Token": token, "X-HopeWise-Idempotency-Key": f"retry:{uuid4()}"}
    task_id = None
    try:
        client = _client()
        initial = client.post(retry_url, headers=headers)
        assert initial.status_code == 200, initial.text
        task_id = UUID(initial.json()["session_id"])
        assert client.post(retry_url, headers=headers).json() == initial.json()

        another_key = {**headers, "X-HopeWise-Idempotency-Key": f"retry:{uuid4()}"}
        assert client.post(retry_url, headers=another_key).status_code == 409
        assert client.post(retry_url, headers=headers, data={"force_reanalysis": "true"}).status_code == 409
        assert len(list(uploads.iterdir())) == 1
    finally:
        history.delete_batch(batch_id)
        if task_id:
            with analysis_queue.connect() as conn:
                conn.execute("DELETE FROM hopewise_analysis_queue WHERE id=%s", (task_id,))
