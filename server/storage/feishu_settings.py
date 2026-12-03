"""Protected PostgreSQL settings and evidence for the Feishu connection."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import re
from secrets import randbelow, token_urlsafe
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import InvalidToken

from core.config import get_settings
from core.model_settings import settings_cipher
from server.storage import configuration


CATEGORY = "feishu"
_SETTINGS_LOCK = 618510266
_CHALLENGE_LOCK = 618510267
HEARTBEAT_SECONDS = 4
STALE_AFTER_SECONDS = 15
CHALLENGE_SECONDS = 300


class FeishuConfigError(RuntimeError):
    pass


class FeishuConflict(FeishuConfigError):
    pass


def workbench_origin(value: str) -> str:
    url = urlsplit(value.strip())
    loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if not url.hostname or url.path not in {"", "/"} or any((url.username, url.password, url.query, url.fragment)):
        raise ValueError("请输入工作台源地址，例如 http://127.0.0.1:8193。")
    if url.scheme != "https" and not (url.scheme == "http" and loopback):
        raise ValueError("非本机的工作台地址需要使用 HTTPS。")
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    port = url.port
    default_port = 443 if url.scheme == "https" else 80
    suffix = f":{port}" if port not in {None, default_port} else ""
    return f"{url.scheme}://{host}{suffix}"


def split_users(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(filter(None, re.split(r"[\s,，]+", value.strip()))))


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str
    app_secret: str = field(repr=False)
    internal_token: str = field(repr=False)
    tenant_key: str
    allowed_open_ids: tuple[str, ...]
    workbench_url: str
    enabled: bool
    revision: str
    verified: bool = False
    managed: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.app_secret and self.internal_token
                    and self.tenant_key and self.allowed_open_ids)

    def permits(self, event) -> bool:
        return (event.get("app_id") == self.app_id and event.get("tenant_key") == self.tenant_key
                and event.get("open_id") in self.allowed_open_ids)


def _bootstrap(settings) -> FeishuConfig:
    app_id = settings.FEISHU_APP_ID.strip()
    secret = settings.FEISHU_APP_SECRET.get_secret_value()
    token = getattr(settings, "FEISHU_INTERNAL_TOKEN", None)
    internal = token.get_secret_value() if token is not None else ""
    tenant = settings.FEISHU_ALLOWED_TENANT.strip()
    users = split_users(settings.FEISHU_ALLOWED_OPEN_IDS)
    origin = settings.FEISHU_WORKBENCH_URL.rstrip("/")
    enabled = getattr(settings, "FEISHU_BOT_ENABLED", False)
    digest = hashlib.sha256(json.dumps((app_id, secret, internal, tenant, users, origin, enabled)).encode())
    return FeishuConfig(app_id, secret, internal, tenant, users, origin, enabled, "env-" + digest.hexdigest())


def load_config(settings=None, *, conn=None) -> FeishuConfig:
    target = settings if settings is not None else get_settings()
    row = None
    if conn is not None:
        row = configuration.load_on(conn, CATEGORY, "settings")
    elif get_settings().DATABASE_URL:
        row = configuration.load(CATEGORY, "settings")
    if not row:
        return _bootstrap(target)
    try:
        secrets = json.loads(settings_cipher().decrypt(row["encrypted"].encode()))
        return FeishuConfig(
            app_id=row["app_id"], app_secret=secrets["app_secret"], internal_token=secrets["internal_token"],
            tenant_key=row["tenant_key"], allowed_open_ids=tuple(row["allowed_open_ids"]),
            workbench_url=row["workbench_url"], enabled=row["enabled"],
            revision=row["revision"], verified=row["verified"], managed=True,
        )
    except (InvalidToken, OSError, ValueError, TypeError, KeyError):
        raise FeishuConfigError("无法读取飞书配置，请检查数据库和工作台加密密钥。") from None


def save_config(candidate: FeishuConfig, *, expected_revision: str) -> FeishuConfig:
    with configuration.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SETTINGS_LOCK,))
        current = load_config(conn=conn)
        if current.revision != expected_revision:
            raise FeishuConflict("配置已变化，请刷新后重试。")
        if not current.managed or current.app_secret != candidate.app_secret:
            try:
                encrypted = settings_cipher(create_key=not current.managed).encrypt(json.dumps({
                    "app_secret": candidate.app_secret, "internal_token": candidate.internal_token,
                }).encode()).decode()
            except (OSError, ValueError, InvalidToken):
                raise FeishuConfigError("无法加密飞书配置，请检查工作台的密钥和目录权限。") from None
        else:
            encrypted = configuration.load_on(conn, CATEGORY, "settings")["encrypted"]
        saved = replace(candidate, managed=True, revision=uuid4().hex)
        configuration.write_on(conn, CATEGORY, "settings", {
            "encrypted": encrypted, "app_id": saved.app_id, "tenant_key": saved.tenant_key,
            "allowed_open_ids": list(saved.allowed_open_ids), "workbench_url": saved.workbench_url,
            "enabled": saved.enabled, "revision": saved.revision, "verified": saved.verified,
        })
        return saved


def with_credentials(current: FeishuConfig, app_id: str, secret: str, tenant: str,
                     users: tuple[str, ...], origin: str) -> FeishuConfig:
    return replace(current, app_id=app_id, app_secret=secret, tenant_key=tenant,
                   allowed_open_ids=users, workbench_url=origin,
                   internal_token=current.internal_token or token_urlsafe(32),
                   enabled=False, verified=True)


def record_listener(revision: str, state: str, detail: str = "") -> None:
    configuration.write("feishu_listener", revision, {"state": state, "detail": detail, "time": time()})


def credential_status(config: FeishuConfig) -> str:
    latest = configuration.load("feishu_credential", config.revision) if config.app_id and get_settings().DATABASE_URL else None
    return latest["state"] if latest else ("passed" if config.verified else "unchecked")


def record_credentials(config: FeishuConfig, passed: bool) -> None:
    if get_settings().DATABASE_URL:
        configuration.write("feishu_credential", config.revision, {"state": "passed" if passed else "failed"})


def listener_status(config: FeishuConfig) -> tuple[str, str]:
    if not config.enabled:
        return "disabled", "监听尚未启动。"
    if not config.configured:
        return "error", "请先补齐应用配置和测试范围。"
    if not get_settings().DATABASE_URL:
        return "error", "PostgreSQL 尚未配置。"
    state = configuration.load("feishu_listener", config.revision)
    if not state:
        return "starting", "等待后台启动飞书长连接。"
    if state["state"] == "online" and time() - state["time"] > STALE_AFTER_SECONDS:
        return "reconnecting", "没有收到近期连接状态，请检查工作台进程和网络。"
    copy = {"starting": "正在建立飞书长连接。", "online": "飞书长连接已建立。",
            "reconnecting": "连接已断开，后台正在尝试重连。", "error": "飞书监听启动失败。"}
    return state["state"], state.get("detail") or copy[state["state"]]


def _challenge_state(row: dict | None) -> dict | None:
    if row and row["expires_at"] <= time() and row["state"] != "passed":
        return {**row, "state": "expired"}
    return row


def verification_status(config: FeishuConfig) -> dict | None:
    if not config.enabled or not get_settings().DATABASE_URL:
        return None
    row = _challenge_state(configuration.load("feishu_challenge", config.revision))
    return {"state": row["state"], "phrase": row["phrase"]} if row else None


def begin_challenge(config: FeishuConfig) -> None:
    with configuration.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_CHALLENGE_LOCK,))
        row = _challenge_state(configuration.load_on(conn, "feishu_challenge", config.revision))
        if row and row["state"] in {"waiting", "received"}:
            return
        code = f"{randbelow(10**8):08}"
        configuration.write_on(conn, "feishu_challenge", config.revision, {
            "id": uuid4().hex, "state": "waiting", "phrase": f"连接验收 {code}",
            "code": code, "expires_at": time() + CHALLENGE_SECONDS,
        })


def receive_challenge(config: FeishuConfig, event, message_key: str) -> dict | None:
    if not config.enabled or not config.permits(event):
        return None
    phrase = str(event.get("text") or "").strip()
    if not re.fullmatch(r"连接验收 \d{8}", phrase):
        return None
    with configuration.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_CHALLENGE_LOCK,))
        row = _challenge_state(configuration.load_on(conn, "feishu_challenge", config.revision))
        if not row or phrase != row["phrase"]:
            return None
        if row["state"] == "waiting":
            row = {**row, "state": "received", "message_key": message_key}
            configuration.write_on(conn, "feishu_challenge", config.revision, row)
        if row["state"] == "received" and row.get("message_key") == message_key:
            return {"id": row["id"], "code": row["code"]}
    return None


def mark_challenge_sent(revision: str, challenge_id: str, message_key: str) -> None:
    with configuration.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_CHALLENGE_LOCK,))
        row = _challenge_state(configuration.load_on(conn, "feishu_challenge", revision))
        if row and row["id"] == challenge_id and row["state"] == "received" and row["message_key"] == message_key:
            configuration.write_on(conn, "feishu_challenge", revision, {**row, "state": "passed"})
