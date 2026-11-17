import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agents.orchestrator import get_session
from models.schemas import CandidateResult, SessionInfo
from server import analysis_queue as queue
from server.storage import history


@pytest.mark.skipif(not os.environ.get("HOPEWISE_TEST_DATABASE_URL"), reason="requires isolated PostgreSQL")
def test_queue_keeps_batch_order_and_recovers_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(queue.settings, "DATABASE_URL", os.environ["HOPEWISE_TEST_DATABASE_URL"])
    monkeypatch.setattr(queue.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(queue, "get_model_config", lambda: SimpleNamespace(has_api_key=True))
    ids = [uuid4(), uuid4()]
    sources = []
    for task_id, job_name, threshold in zip(ids, ["Data Analyst", "Workflow Engineer"], [82, 90]):
        source = tmp_path / f"{task_id}.docx"
        source.write_bytes(b"candidate resume")
        sources.append(source)
        job = {"score_lines": {"excellent_above": threshold}}
        queue.enqueue(str(task_id), {
            "files": [[str(source), "sample.docx", "docx"]], "upload_skipped": [],
            "job_name": job_name, "role_title": job_name, "jd_id": job_name,
            "job": job, "scoring_schema": {}, "configuration": {"job_name": job_name},
            "force_reanalysis": False,
        })

    async def pipeline(files, task_id, jd, rubric, configuration_snapshot, **kwargs):
        assert task_id == str(ids[1])
        assert jd["score_lines"]["excellent_above"] == 90
        assert Path(files[0][0]).read_bytes() == b"candidate resume"
        assert Path(files[0][0]) != sources[1]
        session = get_session(task_id)
        history.save_batch(session, [], configuration_snapshot, 0)
        session.history_saved = True

    monkeypatch.setattr(queue, "run_pipeline", pipeline)
    try:
        first = queue.claim()
        assert first["id"] == ids[0]
        assert next(task for task in queue.list_tasks() if task["id"] == ids[1])["position"] == 1
        queue.reconcile()
        assert next(task for task in queue.list_tasks() if task["id"] == ids[0])["status"] == "interrupted"
        assert sources[0].exists()
        assert queue.retry_task(ids[0])
        assert not queue.retry_task(ids[0])
        second = queue.claim()
        assert second["id"] == ids[1]
        asyncio.run(queue.run_task(second))
        assert history.get_batch(ids[1])["configuration"]["job_name"] == "Workflow Engineer"
        assert not sources[1].exists()
        assert queue.claim()["id"] == ids[0]
        # Simulate history committed before the worker could persist final status.
        session = SessionInfo(session_id=str(ids[0]), jd_hash="data", total_files=1, role_title="Data Analyst")
        rows = [
            CandidateResult(candidate_id=str(uuid4()), file_name="filtered.pdf", stage="filtered"),
            CandidateResult(candidate_id=str(uuid4()), file_name="duplicate.pdf", stage="skipped"),
        ]
        history.save_batch(session, rows, {"job_name": "Data Analyst"}, 0)
        queue.reconcile()
        assert all(task["status"] == "done" for task in queue.list_tasks() if task["id"] in ids)
        task = next(task for task in queue.list_tasks() if task["id"] == ids[0])
        assert (task["completed"], task["failed"], task["skipped"]) == (1, 0, 1)
        assert not sources[0].exists()
    finally:
        for task_id in ids:
            history.delete_batch(task_id)
        with queue.connect() as conn:
            conn.execute("DELETE FROM hopewise_analysis_queue WHERE id=ANY(%s)", (ids,))
