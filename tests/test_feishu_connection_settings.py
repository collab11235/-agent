"""Feishu settings save, liveness and round-trip integration."""
import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from core.config import get_settings
from server.main import app


API = "/api/settings/feishu"
DIALOGUE_API = API + "/dialogue"
DRAFT = {
    "app_id": "cli_preview_test", "app_secret": "synthetic-test-secret-1234",
    "tenant_key": "tenant-test", "allowed_open_ids": "ou_allowed",
    "workbench_url": "http://127.0.0.1:8193",
}


def test_settings_reports_real_unconfigured_state_and_restricts_origin(monkeypatch):
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "")
    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.get(API)
    assert response.status_code == 200
    data = response.json()
    assert not data["configured"] and data["listener"] == "disabled"
    assert "app_secret" not in data and "internal_token" not in data
    assert client.get(API, headers={"Origin": "https://foreign.test"}).status_code == 403


def test_dialogue_defaults_and_local_admin_access(monkeypatch):
    monkeypatch.setattr(get_settings(), "DATABASE_URL", "")
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get(DIALOGUE_API).json() == {
        "enabled": False, "default_scope": "current", "quiet": False, "completion_reminder": False,
    }
    assert client.get(API).json()["card_action_verified_at"] is None
    headers = {"Origin": "https://foreign.test"}
    for method, url in (("GET", DIALOGUE_API), ("PUT", DIALOGUE_API), ("POST", DIALOGUE_API + "/interpret")):
        assert client.request(method, url, headers=headers).status_code == 403


def test_dialogue_preview_returns_only_intent_and_safe_filters(monkeypatch):
    from feishu_bot.language import LanguageDecision, LanguageRequest, ToolArguments, ToolCall
    from server.routes import feishu_language

    inputs = []

    async def interpret(body: LanguageRequest):
        inputs.append(body)
        return LanguageDecision(kind="tools", calls=[
            ToolCall(name="get_progress"),
            ToolCall(name="search_candidates", requires_previous_completed=True, arguments=ToolArguments(
                scope="mine", follow_up_status="awaiting_interview", limit=3, job="不应出现在预览中的任意字段",
            )),
        ])

    monkeypatch.setattr(feishu_language, "interpret_language", interpret)
    client = TestClient(app, base_url="http://127.0.0.1")
    body = {"text": "  分析完了就找我三位待面试的人  ", "default_scope": "mine", "quiet": True}
    assert client.post(DIALOGUE_API + "/interpret", json=body | {"text": " "}).status_code == 422
    assert not inputs
    preview = client.post(DIALOGUE_API + "/interpret", json=body)
    assert preview.status_code == 200
    assert inputs[0].text == body["text"].strip()
    assert inputs[0].context == {"default_scope": "mine", "quiet": True}
    assert preview.json() == {"kind": "tools", "calls": [
        {"name": "get_progress", "arguments": {}, "requires_previous_completed": False},
        {"name": "search_candidates", "arguments": {
            "scope": "mine", "follow_up_status": "awaiting_interview", "limit": 3,
        }, "requires_previous_completed": True},
    ]}


@pytest.fixture
def isolated_settings(monkeypatch, tmp_path):
    from server.routes import feishu_settings as routes

    dsn = os.environ.get("HOPEWISE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires isolated PostgreSQL")
    schema = "feishu_settings_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as root:
        root.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            settings = get_settings()
            monkeypatch.setattr(settings, "DATABASE_URL", make_conninfo(dsn, options=f"-c search_path={schema}"))
            monkeypatch.setattr(settings, "CACHE_DIR", str(tmp_path))
            monkeypatch.setattr(routes, "_probes", {})
            yield TestClient(app, base_url="http://127.0.0.1")
        finally:
            root.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_dialogue_preferences_preserve_connection_and_card_evidence(isolated_settings, monkeypatch):
    from server.routes import feishu_settings as routes
    from server.storage import feishu_dialogue_settings as dialogue, feishu_settings as connection

    client = isolated_settings
    monkeypatch.setattr(routes, "probe_application", lambda *_: None)
    assert client.post(API + "/test", json={key: DRAFT[key] for key in ("app_id", "app_secret")}).status_code == 200
    assert client.put(API, json=DRAFT).status_code == 200
    revision = connection.load_config().revision
    dialogue.record_card_action("old-revision")
    assert client.get(API).json()["card_action_verified_at"] is None
    dialogue.record_card_action(revision)
    verified = client.get(API).json()["card_action_verified_at"]
    assert isinstance(verified, (int, float)) and verified > 0

    proposal = {"enabled": True, "default_scope": "mine", "quiet": True, "completion_reminder": True}
    assert client.put(DIALOGUE_API, json=proposal).json() == proposal
    assert client.get(DIALOGUE_API).json() == proposal
    assert dialogue.load_preferences().enabled
    assert connection.load_config().revision == revision
    assert client.get(API).json()["card_action_verified_at"] == verified
    error = client.put(DIALOGUE_API, json=proposal | {"default_scope": DRAFT["app_secret"]})
    assert error.status_code == 422 and DRAFT["app_secret"] not in error.text
    assert client.get(DIALOGUE_API).json() == proposal


def test_pending_configuration_keeps_secrets_and_reports_distinct_runtime_states(isolated_settings, monkeypatch):
    from server.routes import feishu_settings as routes
    from server.storage import configuration, feishu_settings as storage

    client = isolated_settings
    assert client.put(API, json=DRAFT).status_code == 409
    observed = []
    monkeypatch.setattr(routes, "probe_application", lambda app_id, secret: observed.append((app_id, secret)))
    assert client.post(API + "/test", json={key: DRAFT[key] for key in ("app_id", "app_secret")}).json() == {"ok": True}
    assert observed == [(DRAFT["app_id"], DRAFT["app_secret"])]
    saved = client.put(API, json=DRAFT)
    assert saved.status_code == 200, saved.text
    assert saved.json()["credentials"] == "passed"
    assert saved.json()["listener"] == "disabled"
    assert saved.json()["verification"] is None
    assert DRAFT["app_secret"] not in saved.text
    assert DRAFT["app_secret"] not in str(configuration.load("feishu", "settings"))
    assert storage.load_config().app_secret == DRAFT["app_secret"]
    assert storage.load_config().internal_token
    assert client.post(API + "/verify").status_code == 409
    started = client.post(API + "/enable", json={"enabled": True})
    assert started.json()["listener"] == "starting"
    current = storage.load_config()
    storage.record_listener(current.revision, "online")
    assert client.get(API).json()["listener"] == "online"
    waiting = client.post(API + "/verify").json()["verification"]
    phrase = waiting["phrase"]
    assert waiting["state"] == "waiting"
    assert client.post(API + "/verify").json()["verification"] == waiting
    assert not storage.receive_challenge(current, {"text": phrase, "tenant_key": "other",
                                                   "open_id": "ou_allowed", "app_id": current.app_id}, "wrong")
    event = {"text": phrase, "tenant_key": current.tenant_key, "open_id": "ou_allowed", "app_id": current.app_id}
    accepted = storage.receive_challenge(current, event, "message-a")
    assert accepted and storage.receive_challenge(current, event, "message-a") == accepted
    assert not storage.receive_challenge(current, event, "message-b")
    assert client.get(API).json()["verification"]["state"] == "received"
    storage.mark_challenge_sent(current.revision, accepted["id"], "message-a")
    assert client.get(API).json()["verification"]["state"] == "passed"
    storage.record_listener(current.revision, "reconnecting")
    assert client.get(API).json()["listener"] == "reconnecting"
    stopped = client.post(API + "/enable", json={"enabled": False})
    assert stopped.json()["listener"] == "disabled" and stopped.json()["verification"] is None
    storage.record_listener(current.revision, "online")
    assert client.get(API).json()["listener"] == "disabled"


def test_secret_is_not_reused_for_other_app_and_callback_origin_is_checked(isolated_settings, monkeypatch):
    from feishu_bot.client import FeishuAPIError
    from server.routes import feishu_settings as routes

    client = isolated_settings
    monkeypatch.setattr(routes, "probe_application", lambda *_: None)
    assert client.post(API + "/test", json={key: DRAFT[key] for key in ("app_id", "app_secret")}).status_code == 200
    assert client.put(API, json=DRAFT).status_code == 200
    assert client.post(API + "/test", json={"app_id": "cli_other"}).status_code == 422
    assert client.put(API, json={**DRAFT, "workbench_url": "https://person@site.test/?unsupported=1"}).status_code == 422
    broken = client.put(API, json={"app_id": DRAFT["app_id"], "app_secret": DRAFT["app_secret"]})
    assert broken.status_code == 422 and DRAFT["app_secret"] not in broken.text

    def reject(*_):
        raise FeishuAPIError("access_token", status_code=401)

    monkeypatch.setattr(routes, "probe_application", reject)
    assert client.post(API + "/test", json={"app_id": DRAFT["app_id"]}).status_code == 422
    assert client.get(API).json()["credentials"] == "failed"
    assert client.post(API + "/enable", json={"enabled": True}).status_code == 422


def test_worker_proves_receipt_and_delivery_as_two_steps(isolated_settings, monkeypatch):
    from feishu_bot.store import Store
    from feishu_bot.worker import Worker
    from server.routes import feishu_settings as routes
    from server.storage import feishu_settings as storage

    monkeypatch.setattr(routes, "probe_application", lambda *_: None)
    client = isolated_settings
    assert client.post(API + "/test", json={key: DRAFT[key] for key in ("app_id", "app_secret")}).status_code == 200
    assert client.put(API, json=DRAFT).status_code == 200
    assert client.post(API + "/enable", json={"enabled": True}).status_code == 200
    config = storage.load_config()
    storage.record_listener(config.revision, "online")
    phrase = client.post(API + "/verify").json()["verification"]["phrase"]

    class FeishuStub:
        sent = []

        def send_text(self, chat, reply, **kwargs):
            self.sent.append((chat, reply, kwargs["reply_to"]))
            return "om_realistic_mock_response"

    store = Store(get_settings().DATABASE_URL)
    store.initialize()
    transport = FeishuStub()
    worker = Worker(store, None, transport, settings=config)
    event = {"kind": "text", "app_id": config.app_id, "tenant_key": config.tenant_key, "open_id": "ou_allowed",
             "chat_id": "oc_demo", "message_id": "om_demo", "text": phrase}
    assert not worker.accept({**event, "open_id": "ou_unapproved"})
    assert worker.accept(event)
    worker.process(store.claim())
    assert transport.sent == []
    assert client.get(API).json()["verification"]["state"] == "received"
    worker.deliver(store.claim_outbox())
    assert transport.sent == [("oc_demo", "已收到 " + phrase.split()[-1], "om_demo")]
    assert client.get(API).json()["verification"]["state"] == "passed"


def test_supervisor_applies_live_enable_and_stop_events(monkeypatch):
    from server import main

    current = [SimpleNamespace(revision="off", enabled=False, configured=True)]
    running = []
    states = []

    class Process:
        active = True

        def poll(self):
            return None if self.active else 0

        def terminate(self):
            self.active = False

        def wait(self, timeout=None):
            return 0

    def spawn(args, **options):
        assert args[-2:] == ["--revision", "on"]
        running.append(Process())
        return running[-1]

    monkeypatch.setattr(main.feishu_settings, "load_config", lambda: current[0])
    monkeypatch.setattr(main.feishu_settings, "record_listener", lambda *args: states.append(args))
    monkeypatch.setattr(main, "find_spec", lambda name: True)
    monkeypatch.setattr(main.subprocess, "Popen", spawn)

    async def until(check):
        async with asyncio.timeout(5):
            while not check():
                await asyncio.sleep(.02)

    async def exercise():
        task = asyncio.create_task(main.supervise_feishu())
        try:
            await asyncio.sleep(.05)
            assert running == []
            current[0] = SimpleNamespace(revision="on", enabled=True, configured=True)
            await until(lambda: running and running[0].active)
            assert states == [("on", "starting")]
            current[0] = SimpleNamespace(revision="off-again", enabled=False, configured=True)
            await until(lambda: not running[0].active)
            assert len(running) == 1
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())
