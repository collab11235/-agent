import base64
import hashlib
import json
import os
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr

from models.schemas import SaveJobProfileRequest
from server.routes import job_drafts, jobs
from server.storage import job_drafts as drafts


WORKBENCH_URL = "https://review.test"
OWNER = drafts.DraftOwner("tenant-one", "chat-one", "ou_owner")


@pytest.fixture
def draft_client(monkeypatch):
    settings = SimpleNamespace(
        FEISHU_APP_ID="cli_test",
        FEISHU_APP_SECRET=SecretStr("test-only-app-secret"),
        FEISHU_WORKBENCH_URL=WORKBENCH_URL,
        FEISHU_ALLOWED_OPEN_IDS="ou_owner,ou_other",
        FEISHU_ALLOWED_TENANT=OWNER.tenant_key,
        DATABASE_URL="not-used-by-auth-tests",
    )
    monkeypatch.setattr(job_drafts, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(job_drafts.router)
    return TestClient(app, base_url=WORKBENCH_URL, follow_redirects=False)


@pytest.fixture
def draft_row():
    return {
        "id": uuid4(), "original_text": "具备 2 年经验。\n具备 3 年经验。", "status": "review", "revision": 2,
        "parsed": {
            "jd_id": "parsed-jd", "summary": "开发",
            "structured": {"role_title": "开发", "conflicts": [{
                "question": "最低经验年限", "quotes": ["具备 2 年经验。", "具备 3 年经验。"],
            }]},
            "scoring_schema": {"dimensions": [
                {"name": "delivery", "label": "交付", "description": "项目证据", "max_points": 100},
            ]},
        },
        "error": None, "review_edits": None, "saved_job_name": None,
    }


def authorize(client, draft_id, *, code="test-code"):
    init = client.get(f"/api/job-drafts/{draft_id}/auth")
    assert init.status_code == 303
    state = parse_qs(urlsplit(init.headers["location"]).query)["state"][0]
    return client.get("/api/job-drafts/auth/callback", params={"state": state, "code": code})


def test_link_uuid_is_only_a_locator(draft_client, draft_row):
    path = f"/api/job-drafts/{draft_row['id']}"
    assert draft_client.get(path).status_code == 401
    assert draft_client.patch(path, json={"revision": 2, "edits": {}}).status_code == 401
    assert draft_client.get("/api/job-drafts/auth/callback", params={"state": "forged", "code": "x"}).status_code == 400


def test_signed_in_other_user_cannot_read_draft(draft_client, draft_row, monkeypatch):
    async def exchange(*_):
        return OWNER.tenant_key, "ou_other"

    monkeypatch.setattr(job_drafts, "_exchange_identity", exchange)
    monkeypatch.setattr(drafts, "owner_for_identity", lambda key, tenant, actor: (
        OWNER if (key, tenant, actor) == (draft_row["id"], OWNER.tenant_key, OWNER.open_id) else None
    ))
    assert authorize(draft_client, draft_row["id"]).status_code == 404
    assert draft_client.get(f"/api/job-drafts/{draft_row['id']}").status_code == 401


def test_owner_session_is_draft_bound_and_conflicts_cannot_be_omitted(draft_client, draft_row, monkeypatch):
    async def exchange(*_):
        return OWNER.tenant_key, OWNER.open_id

    monkeypatch.setattr(job_drafts, "_exchange_identity", exchange)
    monkeypatch.setattr(drafts, "owner_for_identity", lambda key, tenant, actor: OWNER)
    monkeypatch.setattr(drafts, "get_draft", lambda owner, key: draft_row if owner == OWNER and key == draft_row["id"] else None)

    login = authorize(draft_client, draft_row["id"])
    assert login.status_code == 303
    assert login.headers["location"] == f"{WORKBENCH_URL}/?jobDraft={draft_row['id']}"
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "Secure" in login.headers["set-cookie"]
    assert draft_client.get(f"/api/job-drafts/{uuid4()}").status_code == 401

    path = f"/api/job-drafts/{draft_row['id']}"
    review = draft_client.get(path).json()
    assert review["original_text"] == draft_row["original_text"]
    assert review["parsed"]["structured"]["conflicts"][0]["question"] == "最低经验年限"
    profile = {
        "name": "开发", "jd_text": review["original_text"], "structured": {"role_title": "开发"},
        "scoring_schema": review["parsed"]["scoring_schema"],
    }
    body = {"revision": 2, "profile": profile, "parse_proof": review["parse_proof"]}
    assert draft_client.post(path + "/save", json=body, headers={"Origin": "https://other.test"}).status_code == 403
    assert draft_client.post(path + "/save", json=body, headers={"Origin": WORKBENCH_URL}).status_code == 422


def test_oauth_exchange_uses_pkce_and_provider_identity(draft_client, draft_row, monkeypatch):
    init = draft_client.get(f"/api/job-drafts/{draft_row['id']}/auth")
    query = parse_qs(urlsplit(init.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    callback_url = f"{WORKBENCH_URL}/api/job-drafts/auth/callback"
    assert query["redirect_uri"] == [callback_url]

    def provider(request):
        if request.url.path == "/open-apis/authen/v2/oauth/token":
            request_body = json.loads(request.content)
            verifier = request_body["code_verifier"]
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            assert [challenge] == query["code_challenge"]
            assert request_body["redirect_uri"] == callback_url
            assert request_body["code"] == "provider-code"
            return httpx.Response(200, json={"code": "0", "access_token": "mock-access-token"})
        assert request.url.path == "/open-apis/authen/v1/user_info"
        assert request.headers["Authorization"] == "Bearer mock-access-token"
        return httpx.Response(200, json={"code": 0, "data": {"tenant_key": OWNER.tenant_key, "open_id": OWNER.open_id}})

    async_client = httpx.AsyncClient
    monkeypatch.setattr(job_drafts.httpx, "AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(provider), **kwargs,
    ))
    monkeypatch.setattr(drafts, "owner_for_identity", lambda key, tenant, actor: (
        OWNER if (key, tenant, actor) == (draft_row["id"], OWNER.tenant_key, OWNER.open_id) else None
    ))
    response = draft_client.get("/api/job-drafts/auth/callback", params={"state": query["state"][0], "code": "provider-code"})
    assert response.status_code == 303


def test_postgres_draft_retry_and_atomic_save(draft_row, monkeypatch):
    dsn = os.environ.get("HOPEWISE_JOB_DRAFT_TEST_DSN")
    if not dsn:
        pytest.skip("requires an explicitly configured isolated PostgreSQL test database")
    monkeypatch.setattr(jobs.get_settings(), "DATABASE_URL", dsn)
    owner = drafts.DraftOwner(f"test-{uuid4()}", "chat", "ou_test")
    draft = drafts.create_draft(owner, "event", draft_row["original_text"])
    key = draft["id"]
    assert drafts.create_draft(owner, "event", "duplicate event")["id"] == key
    assert drafts.get_draft(drafts.DraftOwner(owner.tenant_key, "another-chat", owner.open_id), key) is None
    first = drafts.finish_parse(owner, key, draft["revision"], error="解析超时")
    assert first["status"] == "failed"
    assert first["original_text"] == draft_row["original_text"]
    attempt = drafts.start_parse(owner, key, first["revision"])
    assert drafts.start_parse(owner, key, first["revision"]) is None
    review = drafts.finish_parse(owner, key, attempt["revision"], parsed=draft_row["parsed"])
    edits = {"jd_text": draft_row["original_text"], "save_name": "暂存名称"}
    later = drafts.defer_review(owner, key, review["revision"], edits)
    assert drafts.get_draft(owner, key)["review_edits"] == edits
    assert drafts.defer_review(owner, key, review["revision"], edits) is None

    profile = SaveJobProfileRequest.model_validate({
        "name": f"draft-test-{uuid4()}", "jd_text": draft_row["original_text"],
        "structured": {"role_title": "开发"}, "scoring_schema": draft_row["parsed"]["scoring_schema"],
    })

    def interrupted_create(conn):
        jobs.store_job(profile, create=True, conn=conn)
        raise HTTPException(409, "interrupted")

    with pytest.raises(HTTPException):
        drafts.save_draft(owner, key, later["revision"], interrupted_create)
    assert jobs.lookup_job(profile.name) is None
    assert drafts.get_draft(owner, key)["status"] == "review"
    assert drafts.pending_saved_drafts(owner) == []

    job = drafts.save_draft(owner, key, later["revision"], lambda conn: jobs.store_job(profile, create=True, conn=conn),
                            request_key="review-v1")
    assert jobs.lookup_job(profile.name) == job
    assert drafts.save_draft(owner, key, later["revision"], interrupted_create, request_key="review-v1") == job
    with pytest.raises(drafts.DraftStateConflict):
        drafts.save_draft(owner, key, later["revision"], interrupted_create, request_key="other-edits")
    assert [item["id"] for item in drafts.pending_saved_drafts(owner)] == [key]
    drafts.mark_saved_notified(owner, key)
    assert drafts.pending_saved_drafts(owner) == []
