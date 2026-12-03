"""Feishu WebSocket callbacks and bounded IM API requests."""
from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Mapping
from http import HTTPStatus
from threading import Lock
from time import monotonic
from types import MappingProxyType
from uuid import NAMESPACE_URL, uuid5

import httpx

FEISHU_API = "https://open.feishu.cn/open-apis"
IM_MESSAGES = f"{FEISHU_API}/im/v1/messages"
FILE_UPLOAD_LIMIT = 30 * 1024 * 1024
_RESOURCE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_EXPIRED_TOKEN_CODES = {99991663, 99991668}
_RATE_LIMIT_CODES = {230020, 99991400}
_SEND_PENDING_CODE = 230049


def _get(obj, key):
    return obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)


def _required_string(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _base_event(header, chat_id, open_id, message_id, *, actor_tenant=None):
    tenant_key = _get(header, "tenant_key")
    if not all(_required_string(value) for value in (tenant_key, chat_id, open_id, message_id)):
        return None
    if actor_tenant and actor_tenant != tenant_key:
        return None
    return {
        "tenant_key": tenant_key,
        "app_id": _get(header, "app_id"),
        "chat_id": chat_id,
        "open_id": open_id,
        "message_id": message_id,
        "event_id": _get(header, "event_id"),
        "text": None,
        "file_key": None,
        "file_name": None,
        "target_message_id": None,
        "action": None,
    }


def normalize_message_event(data) -> Mapping | None:
    event = _get(data, "event")
    sender, message = _get(event, "sender"), _get(event, "message")
    if _get(sender, "sender_type") != "user" or _get(message, "chat_type") != "p2p":
        return None
    result = _base_event(
        _get(data, "header"), _get(message, "chat_id"), _get(_get(sender, "sender_id"), "open_id"),
        _get(message, "message_id"), actor_tenant=_get(sender, "tenant_key"),
    )
    kind, raw = _get(message, "message_type"), _get(message, "content")
    if result is None or kind not in ("text", "file") or not isinstance(raw, str):
        return None
    try:
        content = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if kind == "text":
        text = _get(content, "text")
        if not _required_string(text):
            return None
        parent = _get(message, "parent_id") or _get(message, "root_id")
        result.update(kind=kind, text=text, target_message_id=parent if _required_string(parent) else None)
    else:
        file_key, file_name = _get(content, "file_key"), _get(content, "file_name")
        if not (_required_string(file_key) and _required_string(file_name)):
            return None
        result.update(kind=kind, file_key=file_key, file_name=file_name)
    return _freeze(result)


def normalize_card_event(data) -> Mapping | None:
    """Normalize callback values; callers verify the originating private card."""
    event = _get(data, "event")
    operator, context = _get(event, "operator"), _get(event, "context")
    if _get(context, "chat_type") not in (None, "p2p"):
        return None
    target_message_id = _get(context, "open_message_id")
    result = _base_event(
        _get(data, "header"), _get(context, "open_chat_id"), _get(operator, "open_id"),
        target_message_id, actor_tenant=_get(operator, "tenant_key"),
    )
    values = _get(_get(event, "action"), "value")
    if result is None or not _required_string(result["event_id"]) or not isinstance(values, Mapping):
        return None
    result.update(kind="action", target_message_id=target_message_id, action=values)
    return _freeze(result)


class FeishuAPIError(RuntimeError):
    """Safe error details for retry decisions and production logs."""

    def __init__(self, operation, *, status_code=None, code=None, retryable=False, retry_after=None,
                 ambiguous=False):
        self.operation = operation
        self.status_code = status_code
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.ambiguous = ambiguous
        super().__init__(f"Feishu {operation} failed (HTTP {status_code}, code {code})")


def _api_error(operation, response, payload, *, affects_delivery=False):
    status = response.status_code
    code = _get(payload, "code")
    if type(code) is not int:
        code = None
    retry_after = None
    rate_limit = status == 429 or code in _RATE_LIMIT_CODES
    if rate_limit:
        for header in ("Retry-After", "X-Og-Tt-Ratelimit-Reset"):
            try:
                retry_after = max(1, int(response.headers[header]))
                break
            except (KeyError, ValueError):
                continue
    indeterminate = status >= 500 or status == 408 or code == _SEND_PENDING_CODE
    return FeishuAPIError(
        operation,
        status_code=status,
        code=code,
        retryable=rate_limit or indeterminate or (response.is_success and code is None),
        retry_after=retry_after,
        ambiguous=affects_delivery and (indeterminate or (response.is_success and code is None)),
    )


def _segment(value):
    if not isinstance(value, str) or not _RESOURCE_ID.fullmatch(value):
        raise FeishuAPIError("invalid_resource_id")
    return value


def _response_json(response):
    try:
        return response.json()
    except (ValueError, RecursionError):
        return None


class FeishuClient:
    def __init__(self, app_id: str, app_secret: str, *, timeout: float = 15.0, http=None):
        self.app_id = app_id
        self._app_secret = app_secret
        self._http = http if http is not None else httpx.Client(timeout=timeout, follow_redirects=False)
        self._owns_http = http is None
        self._token = None
        self._token_deadline = 0.0
        self._token_lock = Lock()

    def close(self):
        if self._owns_http:
            self._http.close()

    def check_credentials(self) -> None:
        self._get_token()

    def _get_token(self, *, rejected=None):
        with self._token_lock:
            if self._token and self._token != rejected and monotonic() < self._token_deadline:
                return self._token
            payload = self._request_json(
                "access_token", "POST", f"{FEISHU_API}/auth/v3/tenant_access_token/internal",
                authenticated=False, json={"app_id": self.app_id, "app_secret": self._app_secret},
            )
            token, expiry = payload.get("tenant_access_token"), payload.get("expire")
            if not _required_string(token) or not isinstance(expiry, (int, float)) or expiry <= 0:
                raise FeishuAPIError("access_token", retryable=True)
            self._token = token
            self._token_deadline = monotonic() + max(0, expiry - 60)
            return token

    def _request_json(self, operation, method, url, *, authenticated=True, affects_delivery=False, **options):
        token = self._get_token() if authenticated else None
        for attempt in range(2):
            try:
                response = self._http.request(
                    method, url, headers={"Authorization": f"Bearer {token}"} if token else None, **options,
                )
            except httpx.RequestError as exc:
                ambiguous = affects_delivery and not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                raise FeishuAPIError(operation, retryable=True, ambiguous=ambiguous) from None
            payload = _response_json(response)
            code = _get(payload, "code")
            if response.is_success and type(code) is int and code == 0:
                return payload
            error = _api_error(operation, response, payload, affects_delivery=affects_delivery)
            if token and attempt == 0 and (error.status_code == 401 or error.code in _EXPIRED_TOKEN_CODES):
                token = self._get_token(rejected=token)
                continue
            raise error

    def download_file(self, message_id: str, file_key: str, *, max_bytes: int) -> bytes:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        url = f"{IM_MESSAGES}/{_segment(message_id)}/resources/{_segment(file_key)}"
        token = self._get_token()
        for attempt in range(2):
            try:
                with self._http.stream(
                    "GET", url, params={"type": "file"}, headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    if response.is_success and "json" not in response.headers.get("Content-Type", "").lower():
                        return self._read_file(response, max_bytes)
                    # Bound the error body too. It may contain sensitive data and is not exposed.
                    try:
                        payload = json.loads(self._read_file(response, 32 * 1024))
                    except (FeishuAPIError, ValueError, RecursionError):
                        payload = None
                    error = _api_error("download_file", response, payload)
            except httpx.RequestError:
                raise FeishuAPIError("download_file", retryable=True) from None
            if attempt == 0 and (error.status_code == 401 or error.code in _EXPIRED_TOKEN_CODES):
                token = self._get_token(rejected=token)
                continue
            raise error

    @staticmethod
    def _read_file(response, max_bytes):
        length = response.headers.get("Content-Length", "")
        if length.isdecimal() and int(length) > max_bytes:
            raise FeishuAPIError("file_too_large")
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=64 * 1024):
            if len(data) + len(chunk) > max_bytes:
                raise FeishuAPIError("file_too_large")
            data.extend(chunk)
        return bytes(data)

    def _send(self, chat_id, msg_type, content, *, dedupe_key, reply_to) -> str:
        payload = {"msg_type": msg_type, "content": json.dumps(content, ensure_ascii=False, separators=(",", ":"))}
        if dedupe_key is not None:
            payload["uuid"] = str(uuid5(NAMESPACE_URL, f"hopewise:feishu:{self.app_id}:{chat_id}:{dedupe_key}"))
        if reply_to:
            result = self._request_json(
                "reply_message", "POST", f"{IM_MESSAGES}/{_segment(reply_to)}/reply",
                json=payload, affects_delivery=True,
            )
        else:
            payload["receive_id"] = chat_id
            result = self._request_json(
                "send_message", "POST", IM_MESSAGES, params={"receive_id_type": "chat_id"},
                json=payload, affects_delivery=True,
            )
        message_id = _get(result.get("data"), "message_id")
        if not _required_string(message_id):
            raise FeishuAPIError("missing_message_id", retryable=True, ambiguous=True)
        return message_id

    def send_text(self, chat_id, text, *, dedupe_key=None, reply_to=None) -> str:
        return self._send(chat_id, "text", {"text": text}, dedupe_key=dedupe_key, reply_to=reply_to)

    def send_card(self, chat_id, card, *, dedupe_key=None, reply_to=None) -> str:
        return self._send(chat_id, "interactive", card, dedupe_key=dedupe_key, reply_to=reply_to)

    def update_card(self, message_id, card) -> None:
        self._request_json(
            "update_card", "PATCH", f"{IM_MESSAGES}/{_segment(message_id)}",
            json={"content": json.dumps(card, ensure_ascii=False, separators=(",", ":"))},
        )

    def upload_file(self, filename: str, data: bytes) -> str:
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if not filename or any(ord(char) < 32 for char in filename) or not 0 < len(data) <= FILE_UPLOAD_LIMIT:
            raise FeishuAPIError("invalid_upload")
        result = self._request_json(
            "upload_file", "POST", f"{FEISHU_API}/im/v1/files",
            data={"file_type": "stream", "file_name": filename},
            files={"file": (filename, data, "application/octet-stream")},
        )
        file_key = _get(result.get("data"), "file_key")
        if not _required_string(file_key):
            raise FeishuAPIError("missing_file_key", retryable=True)
        return file_key

    def send_uploaded_file(self, chat_id, file_key, *, dedupe_key=None, reply_to=None) -> str:
        return self._send(chat_id, "file", {"file_key": file_key}, dedupe_key=dedupe_key, reply_to=reply_to)

    def send_file(self, chat_id, filename, data, *, dedupe_key=None, reply_to=None) -> str:
        return self.send_uploaded_file(
            chat_id, self.upload_file(filename, data), dedupe_key=dedupe_key, reply_to=reply_to,
        )


def _websocket_client_class(on_state=None):
    from lark_oapi.core.const import UTF_8
    from lark_oapi.core.json import JSON
    from lark_oapi.ws import client as sdk

    class CardWebSocketClient(sdk.Client):
        async def _connect(self):
            await super()._connect()
            if on_state and self._conn is not None:
                on_state("online")

        async def _disconnect(self):
            if on_state:
                on_state("reconnecting")
            await super()._disconnect()

        # In the pinned SDK, EVENT frames dispatch through the handler but CARD
        # frames return without dispatching or acknowledging the callback.
        async def _handle_data_frame(self, frame):
            headers = frame.headers
            if sdk._get_by_key(headers, sdk.HEADER_TYPE) != sdk.MessageType.CARD.value:
                return await super()._handle_data_frame(frame)

            payload = frame.payload
            total = int(sdk._get_by_key(headers, sdk.HEADER_SUM))
            if total > 1:
                message_id = sdk._get_by_key(headers, sdk.HEADER_MESSAGE_ID)
                index = int(sdk._get_by_key(headers, sdk.HEADER_SEQ))
                payload = self._combine(message_id, total, index, payload)
                if payload is None:
                    return

            response = sdk.Response(code=HTTPStatus.OK)
            try:
                started = monotonic()
                result = self._event_handler._do_without_validation(payload)
                elapsed = headers.add()
                elapsed.key = sdk.HEADER_BIZ_RT
                elapsed.value = str(int((monotonic() - started) * 1000))
                if result is not None:
                    response.data = base64.b64encode(JSON.marshal(result).encode(UTF_8))
            except Exception:
                response = sdk.Response(code=HTTPStatus.INTERNAL_SERVER_ERROR)
            frame.payload = JSON.marshal(response).encode(UTF_8)
            await self._write_message(frame.SerializeToString())

    return CardWebSocketClient


def run_websocket(app_id: str, app_secret: str, on_event: Callable[[Mapping], bool | None],
                  on_state: Callable[[str], None] | None = None) -> None:
    """Run the official SDK listener. The callback only validates and persists."""
    import lark_oapi as lark
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse

    def dispatch(normalized):
        if normalized is None or normalized["app_id"] != app_id:
            return False
        try:
            return on_event(normalized) is not False
        except Exception:
            raise RuntimeError("Feishu event could not be persisted") from None

    def on_message(data):
        dispatch(normalize_message_event(data))

    def on_card(data):
        accepted = dispatch(normalize_card_event(data))
        toast = {"type": "info", "content": "已收到，正在处理。"} if accepted else {
            "type": "warning", "content": "此操作当前不可用。",
        }
        return P2CardActionTriggerResponse({"toast": toast})

    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_card_action_trigger(on_card)
        .build()
    )
    client_class = _websocket_client_class(on_state)
    client_class(app_id, app_secret, event_handler=handler, log_level=lark.LogLevel.WARNING).start()
