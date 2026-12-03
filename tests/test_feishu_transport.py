import asyncio
import base64
import json
import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from feishu_bot.client import (
    FeishuAPIError,
    FeishuClient,
    _websocket_client_class,
    normalize_card_event,
    normalize_message_event,
)
from feishu_bot.store import Store


def message(message_id="om_resume", *, chat_id="oc_private", chat_type="p2p", sender_type="user"):
    return {
        "header": {"tenant_key": "tenant", "event_id": "message-event"},
        "event": {
            "sender": {"sender_type": sender_type, "sender_id": {"open_id": "ou_owner"}},
            "message": {
                "chat_id": chat_id,
                "chat_type": chat_type,
                "message_id": message_id,
                "message_type": "file",
                "content": json.dumps({"file_key": "file_v3_resume", "file_name": "测试.pdf"}),
            },
        },
    }


def test_normalize_private_file_and_ignore_non_user_messages():
    event = normalize_message_event(message())
    assert event["kind"] == "file"
    assert event["tenant_key"] == "tenant"
    assert event["open_id"] == "ou_owner"
    assert event["file_name"] == "测试.pdf"
    assert event["file_key"] == "file_v3_resume"
    with pytest.raises(TypeError):
        event["file_key"] = "other"
    assert normalize_message_event(message(chat_type="group")) is None
    assert normalize_message_event(message(sender_type="app")) is None


def test_normalize_card_action_uses_event_header_and_ignores_foreign_actor():
    payload = {
        "header": {"tenant_key": "tenant", "event_id": "action-event"},
        "event": {
            "operator": {"tenant_key": "tenant", "open_id": "ou_owner"},
            "context": {"open_chat_id": "oc_private", "open_message_id": "om_card"},
            "action": {"value": {"op": "submit", "version": 3}},
        },
    }
    event = normalize_card_event(payload)
    assert event["event_id"] == "action-event"
    assert event["open_id"] == "ou_owner"
    assert event["target_message_id"] == "om_card"
    assert dict(event["action"]) == {"op": "submit", "version": 3}
    with pytest.raises(TypeError):
        event["action"]["version"] = 4
    payload["event"]["operator"]["tenant_key"] = "another"
    assert normalize_card_event(payload) is None


def test_transport_uses_stable_uuid_for_replies_and_limits_download():
    requests = []

    def request(req):
        requests.append(req)
        if req.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "synthetic", "expire": 3600})
        if "/resources/" in req.url.path:
            assert req.url.params["type"] == "file"
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-test")
        assert req.headers["Authorization"] == "Bearer synthetic"
        assert req.url.path == "/open-apis/im/v1/messages/om_resume/reply"
        return httpx.Response(200, json={"code": 0, "data": {"message_id": "om_reply"}})

    with httpx.Client(transport=httpx.MockTransport(request)) as http:
        client = FeishuClient("cli_test", "synthetic", http=http)
        assert client.download_file("om_resume", "file_v3_resume", max_bytes=16) == b"%PDF-test"
        with pytest.raises(FeishuAPIError) as too_large:
            client.download_file("om_resume", "file_v3_resume", max_bytes=4)
        assert not too_large.value.retryable
        for _ in range(2):
            assert client.send_text("oc_private", "收到", reply_to="om_resume", dedupe_key="receipt") == "om_reply"

    sent = [json.loads(req.content) for req in requests if req.url.path.endswith("/reply")]
    assert sent[0] == sent[1]
    assert len(sent[0]["uuid"]) <= 50
    assert json.loads(sent[0]["content"]) == {"text": "收到"}
    assert len([req for req in requests if req.url.path.endswith("/internal")]) == 1


def test_transport_exposes_rate_limit_and_does_not_log_response_body():
    def request(req):
        if req.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "synthetic", "expire": 3600})
        return httpx.Response(429, headers={"Retry-After": "13"}, json={"msg": "private data"})

    with httpx.Client(transport=httpx.MockTransport(request)) as http:
        with pytest.raises(FeishuAPIError) as failure:
            FeishuClient("cli_test", "synthetic", http=http).send_text("oc_private", "收到")
    assert failure.value.retryable
    assert not failure.value.ambiguous
    assert failure.value.retry_after == 13
    assert "private data" not in str(failure.value)


def test_card_frame_dispatches_and_acks_through_pinned_sdk(monkeypatch):
    lark = pytest.importorskip("lark_oapi")
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
    from lark_oapi.ws import client as sdk

    received = []

    def on_card(callback):
        received.append(normalize_card_event(callback))
        return P2CardActionTriggerResponse({"toast": {"type": "info", "content": "收到"}})

    handler = lark.EventDispatcherHandler.builder("", "").register_p2_card_action_trigger(on_card).build()
    sent = []

    async def capture(data):
        result = sdk.Frame()
        result.ParseFromString(data)
        sent.append(json.loads(result.payload))

    frame = sdk.Frame(SeqID=1, LogID=1, service=1, method=sdk.FrameType.DATA.value)
    for key, value in ((sdk.HEADER_TYPE, sdk.MessageType.CARD.value), (sdk.HEADER_SUM, "1")):
        header = frame.headers.add()
        header.key, header.value = key, value
    frame.payload = json.dumps({
        "schema": "2.0",
        "header": {"event_type": "card.action.trigger", "event_id": "evt_1", "tenant_key": "tenant"},
        "event": {
            "operator": {"open_id": "ou_owner", "tenant_key": "tenant"},
            "context": {"open_chat_id": "oc_private", "open_message_id": "om_card"},
            "action": {"value": {"op": "submit"}},
        },
    }).encode()

    async def dispatch():
        client = _websocket_client_class()("cli_test", "synthetic", event_handler=handler)
        monkeypatch.setattr(client, "_write_message", capture)
        await client._handle_message(frame.SerializeToString())

    asyncio.run(dispatch())
    assert received[0]["target_message_id"] == "om_card"
    assert sent[0]["code"] == 200
    assert json.loads(base64.b64decode(sent[0]["data"]))["toast"]["content"] == "收到"


@pytest.fixture
def postgres_store():
    dsn = os.environ.get("HOPEWISE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires isolated PostgreSQL")
    schema_name = f"feishu_test_{uuid4().hex}"
    schema = sql.Identifier(schema_name)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            store = Store(make_conninfo(dsn, options=f"-c search_path={schema_name}"))
            store.initialize()
            store.initialize()
            yield store
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_persistent_session_queue_acknowledges_event_and_outbox_together(postgres_store):
    store = postgres_store
    first = normalize_message_event(message("om_first"))
    second = normalize_message_event(message("om_second"))
    other = normalize_message_event(message("om_other", chat_id="oc_other"))
    assert store.enqueue(first)
    assert not store.enqueue(first)
    assert store.enqueue(second)
    assert store.enqueue(other)
    claim = store.claim()
    assert claim["event"]["message_id"] == "om_first"
    assert store.claim()["event"]["message_id"] == "om_other"
    assert store.claim() is None
    assert not store.ack_event(claim["id"], uuid4(), first, {"file_count": 100})
    assert store.get_context("tenant", "oc_private", "ou_owner") == {}
    assert store.ack_event(
        claim["id"], claim["lease_token"], first, {"file_count": 1},
        dedupe_key="first-receipt", payload={"kind": "card", "card": {}},
    )
    assert store.get_context("tenant", "oc_private", "ou_owner") == {"file_count": 1}
    assert store.get_context("tenant", "oc_private", "ou_other") == {}
    assert not store.enqueue(first)
    assert store.claim()["event"]["message_id"] == "om_second"
    reply = store.claim_outbox()
    assert reply["dedupe_key"] == "first-receipt"
    assert store.mark_sent(reply["id"], reply["lease_token"], message_id="om_reply")
    assert store.get_sent_message("first-receipt") == "om_reply"
    assert store.owns_sent_message("oc_private", "om_reply")
    assert not store.owns_sent_message("oc_other", "om_reply")
    assert not store.add_outbox("oc_private", reply["payload"], reply["dedupe_key"])


def test_outbox_suspends_uncertain_retries_outside_feishu_dedupe_window(postgres_store):
    store = postgres_store
    assert store.add_outbox("oc_private", {"kind": "text", "text": "收到"}, "old-receipt")
    row = store.claim_outbox()
    assert store.fail_outbox(row["id"], row["lease_token"], "timeout", ambiguous=True, delay_seconds=0)
    with psycopg.connect(store.dsn) as conn:
        conn.execute("UPDATE hopewise_feishu_outbox SET uncertain_since=now() - interval '61 minutes'")
    assert store.claim_outbox() is None
    with psycopg.connect(store.dsn) as conn:
        assert conn.execute("SELECT status FROM hopewise_feishu_outbox").fetchone() == ("uncertain",)
