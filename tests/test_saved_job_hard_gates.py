import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routes import jobs
from server.storage.saved_jobs import SavedJobStore


@pytest.fixture
def payload():
    return {
        "name": "维修岗",
        "jd_text": "维修岗；要求熟悉现场设备。",
        "structured": {"role_title": "维修岗", "required_skills": ["现场设备"]},
        "scoring_schema": {
            "dimensions": [{"name": "delivery", "label": "交付", "description": "项目证据", "max_points": 100}],
        },
    }


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(jobs.router)
    return TestClient(app)


def test_old_disk_job_defaults_empty_and_new_job_persists_confirmed_gates(client, payload, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.get_settings(), "DATABASE_URL", "")
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps({"维修岗": {**payload, "created_at": "old", "updated_at": "old"}}), encoding="utf-8")
    monkeypatch.setattr(jobs, "saved_job_store", SavedJobStore(str(path)))
    old = client.get("/api/jobs/saved/维修岗")
    assert old.status_code == 200
    assert old.json()["job"]["hard_gates"] == []

    new = client.post("/api/jobs/saved", json={
        **payload, "name": "电气维修岗", "hard_gates": ["  持有效低压电工作业证 ", " ", "持有效低压电工作业证"],
    })
    assert new.status_code == 200
    assert client.get("/api/jobs/saved/电气维修岗").json()["job"]["hard_gates"] == ["持有效低压电工作业证"]


def test_database_update_distinguishes_omitted_gates_from_explicit_clear(client, payload, monkeypatch):
    monkeypatch.setattr(jobs.get_settings(), "DATABASE_URL", "unused-in-test")
    rows = {}
    monkeypatch.setattr(jobs.configuration, "load", lambda _category, key: rows.get(key))

    def write(_category, key, data, *, create):
        rows[key] = data
        return True

    monkeypatch.setattr(jobs.configuration, "write", write)
    gates = ["持有效低压电工作业证"]
    created = client.post("/api/jobs/saved", json={**payload, "hard_gates": gates})
    assert created.status_code == 200
    assert created.json()["job"]["hard_gates"] == gates
    path = "/api/jobs/saved/维修岗"
    legacy_update = client.put(path, json={**payload, "interview_focus": "现场排障"})
    assert legacy_update.status_code == 200
    assert legacy_update.json()["job"]["hard_gates"] == gates
    cleared = client.put(path, json={**payload, "hard_gates": []})
    assert cleared.status_code == 200
    assert cleared.json()["job"]["hard_gates"] == []


@pytest.mark.parametrize("invalid", [["证" * 201], [str(i) for i in range(11)], [1], None])
def test_invalid_gates_are_rejected(client, payload, invalid):
    response = client.post("/api/jobs/saved", json={**payload, "hard_gates": invalid})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][:2] == ["body", "hard_gates"]
