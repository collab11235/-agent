import hashlib

import httpx
from fastapi.testclient import TestClient
from langchain_openai import ChatOpenAI

from agents import llm_client
from core.config import get_settings
from server.main import app


def test_saved_model_is_private_and_keeps_batch_snapshot(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "XAI_API_KEY", "old-test-key")
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/api/settings/model").status_code == 200

    from core.model_settings import get_model_config, use_model_config

    before = get_model_config()
    payload = {"base_url": "https://example.com/v1", "model": "example-model", "api_key": "new-test-key"}
    with use_model_config(before):
        saved = client.put("/api/settings/model", json=payload)
        assert saved.status_code == 200
        assert "new-test-key" not in saved.text
        assert get_model_config() == before

    updated = get_model_config()
    assert updated.model == "example-model"
    assert updated.api_key == "new-test-key"
    assert updated.cache_key != before.cache_key
    assert hashlib.sha256(b"new-test-key").hexdigest() not in updated.cache_key
    assert client.get("/api/settings/model").json()["has_api_key"] is True
    assert "new-test-key" not in client.get("/api/settings/model").text
    assert all(b"new-test-key" not in path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())

    payload["base_url"] = "https://other.example.com/v1"
    payload["api_key"] = ""
    assert client.put("/api/settings/model", json=payload).status_code == 422


def test_unknown_host_and_origin_cannot_change_model():
    payload = {"base_url": "https://example.com/v1", "model": "example-model", "api_key": "test-key"}
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.put("/api/settings/model", json=payload, headers={"Host": "outside.example"}).status_code == 403
    assert client.put("/api/settings/model", json=payload, headers={"Origin": "https://outside.example"}).status_code == 403


def test_header_model_status_checks_the_saved_configuration_and_reuses_fresh_result(monkeypatch):
    from core.model_settings import ModelConfig
    from server.routes import settings as routes

    config = ModelConfig("https://example.invalid/v1", "working", "synthetic-key")
    calls = []

    async def probe(current):
        calls.append(current.model)
        if current.model == "failing":
            raise ValueError("sensitive provider details")
        if current.model == "retry" and calls.count("retry") == 1:
            raise TimeoutError

    monkeypatch.setattr(routes, "_model_status_cache", None)
    monkeypatch.setattr(routes, "load_model_config", lambda: config)
    monkeypatch.setattr(routes, "probe_model", probe)
    endpoint = "/api/settings/model/status"
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get(endpoint).json()["status"] == "ok"
        assert client.get(endpoint).json()["status"] == "ok" and calls == ["working"]
        config = ModelConfig(config.base_url, "failing", config.api_key)
        unavailable = client.get(endpoint)
        assert unavailable.json()["status"] == "error" and "sensitive" not in unavailable.text
        config = ModelConfig(config.base_url, "retry", config.api_key)
        assert client.get(endpoint).json()["status"] == "ok"
        config = ModelConfig(config.base_url, "unconfigured", "your_xai_api_key_here")
        assert client.get(endpoint).json()["status"] == "error"
        assert calls == ["working", "failing", "failing", "retry", "retry"]


def test_mcp_config_and_probe_use_the_same_trusted_connector(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from server.routes import settings as routes

    python = Path(__file__).resolve()
    calls = []
    monkeypatch.setattr(routes, "_connector_python", lambda: python)

    def run(args, **options):
        calls.append((args, options))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(routes.subprocess, "run", run)
    client = TestClient(app, base_url="http://127.0.0.1:8188")
    config = client.get("/api/settings/mcp/config").json()["mcpServers"]["resume-analysis"]
    assert config["command"] == python.as_posix()
    assert config["args"] == ["-m", "workbuddy.mcp_server"]
    assert config["env"]["HOPEWISE_LOCAL_URL"] == "http://127.0.0.1:8188"
    assert client.post("/api/settings/mcp/check", json={"command": "ignored.exe"}).json()["ok"]
    args, options = calls[0]
    assert args == [str(python), "-m", "workbuddy.check", "--url", config["env"]["HOPEWISE_LOCAL_URL"]]
    assert Path(options["cwd"]).as_posix() == config["cwd"]
    assert client.get("/api/settings/mcp/config", headers={"host": "outside.example"}).status_code == 403


def test_manual_model_check_retries_transient_connection_error(monkeypatch):
    from openai import APIConnectionError
    from server.routes import settings as routes

    attempts = 0

    async def probe(config):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))

    monkeypatch.setattr(routes, "probe_model", probe)
    client = TestClient(app, base_url="http://localhost")
    response = client.post("/api/settings/model/test", json={
        "base_url": "https://example.invalid/v1", "model": "fixture", "api_key": "test-key",
    })
    assert response.json() == {"ok": True}
    assert attempts == 2


def test_model_probe_uses_draft_without_saving_and_hides_provider_error(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "CACHE_DIR", str(tmp_path))
    requests = []

    def transport(request):
        requests.append(request)
        if len(requests) == 2:
            return httpx.Response(401, json={"error": {"message": "draft-secret"}})
        return httpx.Response(200, json={
            "id": "probe", "model": "example-model",
            "choices": [{
                "index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"ok": true}'},
            }],
        })

    def build(config, *, timeout=None):
        return ChatOpenAI(
            model=config.model, openai_api_key=config.api_key, openai_api_base=config.base_url,
            timeout=timeout, max_retries=0, model_kwargs={"response_format": {"type": "json_object"}},
            http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
        )

    monkeypatch.setattr(llm_client, "_build_llm", build)
    client = TestClient(app, base_url="http://127.0.0.1")
    draft = {"base_url": "https://example.com/v1", "model": "example-model", "api_key": "draft-secret"}
    before = client.get("/api/settings/model").json()
    assert client.post("/api/settings/model/test", json=draft).json() == {"ok": True}
    assert requests[0].url == "https://example.com/v1/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer draft-secret"
    assert b"This is a connection test." in requests[0].content
    assert b"draft-secret" not in requests[0].content
    failed = client.post("/api/settings/model/test", json=draft)
    assert failed.status_code == 502
    assert "draft-secret" not in failed.text
    assert client.get("/api/settings/model").json() == before
    assert list(tmp_path.iterdir()) == []
